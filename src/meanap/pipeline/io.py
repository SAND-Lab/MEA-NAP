"""I/O helpers for MEA-NAP pipeline files.

Reads raw recordings in three layouts, so users don't have to pre-convert
anything to MATLAB before running the pipeline:

* ``.mat`` v7.3 (HDF5) holding ``dat``/``channels``/``fs`` — what
  ``convertMCSh5toMat.m`` and the Axion converter write for large recordings
* ``.mat`` v7 (the older non-HDF5 format) with the same variables — what those
  converters write for recordings under 2 GB; ``h5py`` cannot read these
* ``.h5`` straight off a Multi Channel Systems recorder — converted on read by
  :func:`load_mcs_h5`, reproducing ``convertMCSh5toMat.m`` exactly
* ``.raw.h5`` from a MaxWell Biosystems MaxOne/MaxTwo — the voltage of every
  routed electrode, in µV, via :mod:`meanap.pipeline.maxwell` (needs MaxWell's
  HDF5 compression plugin)
* ``.raw`` either from an Axion plate (:mod:`meanap.pipeline.axion_raw`) or
  exported by Multi Channel Systems' MC_DataTool (:mod:`meanap.pipeline.mcs_raw`,
  reproducing ``MEA_load_bin.m``) — told apart by content
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import h5py
import numpy as np
import scipy.io as sio

from meanap.pipeline.atomic import atomic_savez
from meanap.pipeline.axion_raw import (
    is_axion_raw,
    load_axion_well,
    read_axion_metadata,
    split_well_suffix,
)
from meanap.pipeline.mcs_raw import count_mcs_raw_samples, is_mcs_raw, load_mcs_raw


# ── Raw recording files ───────────────────────────────────────────────────────

#: Raw recording extensions the pipeline understands, in preference order.
#: ``.mat`` comes first so a folder holding both a recording and its conversion
#: keeps using the conversion — same data, cheaper to read. ``.raw.h5`` is
#: MaxWell's, listed whole so a sheet can name ``Trace_…`` without the
#: ``.raw`` (a sheet built from the folder names it ``Trace_….raw``, which the
#: plain ``.h5`` finds).
RAW_EXTENSIONS = (".mat", ".h5", ".raw", ".raw.h5")


@dataclass(frozen=True)
class RawSource:
    """A recording's location: a file, plus which well of it, if it holds many.

    Most formats store one recording per file, so ``well`` is ``None``. An Axion
    ``.raw`` holds a whole plate, and MEA-NAP treats each well as its own
    recording — there ``well`` says which one.
    """

    path: Path
    well: str | None = None

    @property
    def name(self) -> str:
        return self.path.name if self.well is None else f"{self.path.name} [{self.well}]"

    def __fspath__(self) -> str:
        return str(self.path)


def find_raw_file(raw_dir: str | Path, filename: str) -> RawSource | None:
    """Locate the raw recording for ``filename``, whatever format it's in.

    Spreadsheets name recordings without an extension, so every step has to
    guess. A name ending in a well (``…_A1``) also matches an Axion ``.raw``
    holding that well — which is exactly how ``rawConvertFunc.m`` names the
    per-well ``.mat`` files it writes, so spreadsheets built for the converted
    workflow keep working against the unconverted plate.

    Returns ``None`` when no supported file exists, letting callers report a
    skip rather than raising.
    """
    if not raw_dir:
        return None
    raw_dir = Path(raw_dir)

    for ext in RAW_EXTENSIONS:
        candidate = raw_dir / f"{filename}{ext}"
        if candidate.exists():
            return RawSource(candidate)

    split = split_well_suffix(filename)
    if split is not None:
        stem, well = split
        candidate = raw_dir / f"{stem}.raw"
        if candidate.exists() and is_axion_raw(candidate):
            return RawSource(candidate, well)
    return None


def is_mcs_h5(path: str | Path) -> bool:
    """True if ``path`` is a Multi Channel Systems HDF5 recording."""
    try:
        with h5py.File(path, "r") as f:
            return _find_mcs_stream_name(f) is not None
    except OSError:
        return False


def load_raw_recording(path: str | Path, *, compact: bool = False
                       ) -> tuple[np.ndarray, np.ndarray, float]:
    """Load a raw MEA recording, dispatching on its actual format.

    Accepts a ``.mat`` (v7 or v7.3) holding ``dat``/``channels``/``fs``, a Multi
    Channel Systems ``.h5`` or MC_DataTool ``.raw``, a MaxWell ``.raw.h5``, or
    an Axion ``.raw`` —
    dispatch is by file content, not extension, since recordings are sometimes
    renamed.

    Pass a :class:`RawSource` (what :func:`find_raw_file` returns) for an Axion
    plate, so the well is known; a bare path works for single-recording formats.

    ``compact=True`` lets a format whose float32 copy would be very large
    hand back something smaller that reads like it: a MaxWell recording comes
    back as a :class:`~meanap.pipeline.maxwell.MaxwellTraces`, its uint16
    counts scaled to µV a channel at a time. It supports ``shape``,
    ``dat[:, ch]``, ``dat[:, [chs]]`` and ``np.asarray`` — what step 1's
    detection and checks use — and nothing else, so only callers that stick to
    those should ask for it. Every other format ignores the flag.

    Returns
    -------
    dat : (n_samples, n_channels) float32 array — raw voltage traces. Units
        follow the source: µV for MCS and MaxWell, volts for Axion, matching
        what each format's converter wrote (set "Potential difference unit" to
        suit).
    channels : (n_channels,) int array — channel IDs; for MaxWell, the routed
        electrodes' numbers (see :func:`meanap.pipeline.maxwell.node_ids`)
    fs : float — sampling frequency in Hz
    """
    from meanap.pipeline import maxwell

    well = path.well if isinstance(path, RawSource) else None
    path = Path(path)

    if is_axion_raw(path):
        meta = read_axion_metadata(path)
        if well is None:
            raise ValueError(
                f"{path.name} is an Axion plate holding {len(meta.wells())} wells; "
                f"name the recording '<file>_<well>' in your spreadsheet to pick one "
                f"(available: {', '.join(meta.wells())})."
            )
        return load_axion_well(path, well, metadata=meta)

    if is_mcs_raw(path):
        return load_mcs_raw(path)

    try:
        f = h5py.File(path, "r")
    except OSError:
        # Not HDF5 at all — a v7 .mat, which scipy handles.
        return _load_raw_mat_v7(path)

    with f:
        stream_name = _find_mcs_stream_name(f)
        if stream_name is not None:
            return _load_mcs_h5_open(f, stream_name)
        is_maxwell = "dat" not in f and maxwell.is_maxwell_open(f)
        if not is_maxwell and "dat" not in f:
            raise ValueError(
                f"{path.name}: HDF5 file is neither a MEA-NAP .mat (no 'dat' variable), "
                f"a Multi Channel Systems recording (no AnalogStream), nor a "
                f"MaxWell recording."
            )
    if is_maxwell:
        traces, meta = maxwell.load_maxwell_traces(path, compact=compact)
        return traces, maxwell.node_ids(meta), meta.fs

    with h5py.File(path, "r") as f:
        dat = _read_deflate_parallel(f["dat"], path)
        if dat is None:
            dat = f["dat"][()].astype(np.float32)
        dat = dat.T   # (n_channels, n_samples) → (n_samples, n_channels)
        channels = f["channels"][()].flatten().astype(int)
        fs = float(f["fs"][()].flatten()[0])
    return dat, channels, fs


#: Below this many threads h5py's own reader wins: its per-chunk decompression
#: is faster than zlib driven from Python, so splitting only pays when it buys
#: real parallelism.
_PARALLEL_READ_MIN_THREADS = 3


def _read_deflate_parallel(dset: "h5py.Dataset", path: Path) -> np.ndarray | None:
    """Read a gzip-chunked dataset as float32, decompressing chunks on threads.

    MATLAB writes v7.3 ``.mat`` variables in very small gzip chunks (64 x 127
    samples for a 64-channel recording: ~59,000 chunks for ten minutes), and
    h5py inflates them one at a time on one core: about 6 s per recording, as
    long as detecting its spikes. ``zlib`` releases the GIL, so the raw chunk
    bytes are read through one file handle per thread and inflated in
    parallel, into a float32 array cast the same way ``astype`` would cast
    it. The result is identical; peak memory is lower too, since the float64
    copy the plain read needed is never made.

    Returns None whenever the dataset is not plain deflate-only chunked data
    (no shuffle, no other filter, no chunk with a filter skipped) or there
    are too few cores for it to pay; the caller then reads it as before.
    """
    from meanap.pipeline.parallel import compute_threads

    workers = compute_threads()
    if (workers < _PARALLEL_READ_MIN_THREADS or dset.chunks is None
            or dset.ndim != 2 or dset.dtype.kind not in "iuf"):
        return None
    try:
        dcpl = dset.id.get_create_plist()
        filters = [dcpl.get_filter(i)[0] for i in range(dcpl.get_nfilters())]
        if filters != [h5py.h5z.FILTER_DEFLATE]:
            return None
        chunks: list[tuple[tuple[int, ...], int, int]] = []

        def visit(info) -> None:
            if info.filter_mask:
                raise _ChunkLayoutUnsupported
            chunks.append((info.chunk_offset, info.byte_offset, info.size))

        dset.id.chunk_iter(visit)
    except (_ChunkLayoutUnsupported, AttributeError):
        # AttributeError: an HDF5 too old for chunk_iter.
        return None
    n_chunks = int(np.prod([-(-n // c) for n, c in zip(dset.shape, dset.chunks)]))
    if len(chunks) != n_chunks:
        # Unwritten chunks read as the fill value; leave that to h5py.
        return None

    import zlib
    from concurrent.futures import ThreadPoolExecutor

    out = np.empty(dset.shape, dtype=np.float32)
    rows, cols = dset.chunks
    n_rows, n_cols = dset.shape
    dtype = dset.dtype

    def read(part: list[tuple[tuple[int, ...], int, int]]) -> None:
        with open(path, "rb") as fh:
            for (r0, c0), byte_offset, size in part:
                fh.seek(byte_offset)
                block = np.frombuffer(zlib.decompress(fh.read(size)),
                                      dtype=dtype).reshape(rows, cols)
                # HDF5 stores edge chunks at full size; keep the part inside.
                r1, c1 = min(n_rows, r0 + rows), min(n_cols, c0 + cols)
                out[r0:r1, c0:c1] = block[:r1 - r0, :c1 - c0]

    # Contiguous runs of chunks, several per thread so a slow one balances out.
    step = max(1, -(-len(chunks) // (workers * 8)))
    parts = [chunks[i:i + step] for i in range(0, len(chunks), step)]
    with ThreadPoolExecutor(max_workers=workers) as pool:
        list(pool.map(read, parts))
    return out


class _ChunkLayoutUnsupported(Exception):
    pass


def _load_raw_mat_v7(path: Path) -> tuple[np.ndarray, np.ndarray, float]:
    """Load a pre-v7.3 ``.mat`` recording via scipy.

    Unlike the v7.3 branch, scipy already returns ``dat`` as
    (n_samples, n_channels) — MATLAB's own orientation — so no transpose.
    """
    try:
        mat = sio.loadmat(path, variable_names=("dat", "channels", "fs"))
    except Exception as exc:  # scipy raises bare ValueError/NotImplementedError
        raise ValueError(f"{path.name}: could not be read as a raw recording ({exc})") from exc
    missing = [k for k in ("dat", "channels", "fs") if k not in mat]
    if missing:
        raise ValueError(f"{path.name}: .mat is missing variable(s) {', '.join(missing)}")
    dat = np.asarray(mat["dat"], dtype=np.float32)
    channels = np.asarray(mat["channels"]).flatten().astype(int)
    fs = float(np.asarray(mat["fs"]).flatten()[0])
    return dat, channels, fs


# ── Multi Channel Systems HDF5 ────────────────────────────────────────────────

def _find_mcs_stream_name(f: "h5py.File") -> str | None:
    """Path to the analog stream holding the electrode data, or None.

    MCS files nest one or more recordings, each with one or more analog
    streams (raw, filtered, auxiliary). We take the first stream that carries
    both ``ChannelData`` and ``InfoChannel``, matching what
    ``convertMCSh5toMat.m`` does when it indexes ``AnalogStream{1}``.
    """
    data = f.get("Data")
    if not isinstance(data, h5py.Group):
        return None
    for rec_name in _in_index_order(data.keys()):
        streams = data.get(f"{rec_name}/AnalogStream")
        if not isinstance(streams, h5py.Group):
            continue
        for stream_name in _in_index_order(streams.keys()):
            stream = streams[stream_name]
            if isinstance(stream, h5py.Group) and "ChannelData" in stream and "InfoChannel" in stream:
                return f"Data/{rec_name}/AnalogStream/{stream_name}"
    return None


def _in_index_order(names: Any) -> list[str]:
    """Sort ``Recording_N``/``Stream_N`` names by N, not lexicographically.

    Plain sorting would put ``Stream_10`` ahead of ``Stream_2`` and pick the
    wrong stream in a file with ten or more of them.
    """
    def key(name: str) -> tuple[int, int | str]:
        _, _, suffix = name.rpartition("_")
        return (0, int(suffix)) if suffix.isdigit() else (1, name)
    return sorted(names, key=key)


def load_mcs_h5(path: str | Path) -> tuple[np.ndarray, np.ndarray, float]:
    """Load a Multi Channel Systems ``.h5`` recording directly.

    Reproduces ``Functions/convertMCSh5toMat.m`` without going through the
    McsHDF5 MATLAB toolbox: ADC counts become µV via the per-channel
    ``ConversionFactor``/``ADZero``/``Exponent`` stored in ``InfoChannel``, and
    the electrode number is the last token of each channel's label.
    """
    with h5py.File(path, "r") as f:
        stream_name = _find_mcs_stream_name(f)
        if stream_name is None:
            raise ValueError(f"{Path(path).name}: no Multi Channel Systems analog stream found")
        return _load_mcs_h5_open(f, stream_name)


def _load_mcs_h5_open(f: "h5py.File", stream_name: str) -> tuple[np.ndarray, np.ndarray, float]:
    stream = f[stream_name]
    info = stream["InfoChannel"][()]
    channel_data = stream["ChannelData"]          # (n_channels, n_samples) ADC counts

    channels = np.array([_mcs_label_to_channel(lbl) for lbl in info["Label"]], dtype=int)
    fs = _mcs_sampling_rate(info)

    conv = info["ConversionFactor"].astype(np.float64)
    adzero = info["ADZero"].astype(np.float64)
    # MEA-NAP works in µV; MCS stores units of 10^Exponent V, so scaling by
    # 10^(exponent - (exponent + 6)) == 1e-6 lands on µV whatever the exponent.
    exponent = info["Exponent"].astype(np.float64)
    scale = conv * 10.0 ** (exponent - (exponent + 6))

    n_channels, n_samples = channel_data.shape
    dat = np.empty((n_samples, n_channels), dtype=np.float32)
    # Convert in blocks of samples rather than in one shot: the float64
    # intermediate for a 25 kHz hour-long 60-electrode recording is ~4 GB, twice
    # the size of the result. Blocks span *all* channels because MCS chunks do
    # (60 x ~2000 samples, gzipped) — reading channel by channel would
    # decompress the whole file once per channel.
    block = _mcs_block_size(channel_data)
    for start in range(0, n_samples, block):
        stop = min(start + block, n_samples)
        raw = channel_data[:, start:stop].astype(np.float64)   # (n_channels, block)
        dat[start:stop, :] = ((raw - adzero[:, None]) * scale[:, None]).T

    return dat, channels, fs


def _mcs_block_size(channel_data: "h5py.Dataset", target_bytes: int = 256 << 20) -> int:
    """Samples per conversion block: ~256 MB of float64, snapped to chunk edges."""
    n_channels = channel_data.shape[0]
    block = max(1, target_bytes // (n_channels * 8))
    chunk = channel_data.chunks
    if chunk is not None and chunk[1] > 0:
        block = max(chunk[1], (block // chunk[1]) * chunk[1])
    return block


def _mcs_label_to_channel(label: Any) -> int:
    """Electrode number from an MCS channel label, e.g. ``b'E-00223 47'`` → 47.

    The reference electrode is labelled ``Ref`` instead of a number; MEA-NAP
    assigns it 15, matching ``convertMCSh5toMat.m``.
    """
    if isinstance(label, bytes):
        label = label.decode("utf-8", "replace")
    token = str(label).split(" ")[-1].strip()
    if token == "Ref":
        return 15
    try:
        return int(token)
    except ValueError as exc:
        raise ValueError(f"could not read an electrode number from MCS label {label!r}") from exc


def _mcs_sampling_rate(info: np.ndarray) -> float:
    """Sampling rate in Hz from the per-channel sample interval (``Tick``, µs)."""
    ticks = np.unique(info["Tick"].astype(np.int64))
    if len(ticks) != 1:
        raise ValueError(f"MCS channels disagree on sampling interval: ticks {ticks.tolist()}")
    if ticks[0] <= 0:
        raise ValueError(f"MCS sampling interval is not positive: {ticks[0]}")
    return 1e6 / float(ticks[0])


# ── Spike detection output files ──────────────────────────────────────────────

def load_spike_times_mat(path: str | Path) -> dict[int, dict[str, np.ndarray]]:
    """Read spike times from a MEA-NAP ``_spikes.mat`` (HDF5/v7.3) file.

    Returns
    -------
    spike_times : dict[channel_index, dict[method, times_in_seconds]]
        ``channel_index`` is 0-based.  ``method`` is e.g. ``'bior1p5'``,
        ``'thr4'``, ``'thr5'``.
    """
    result: dict[int, dict[str, np.ndarray]] = {}
    with h5py.File(path, "r") as f:
        st = f["spikeTimes"]
        n_channels = st.shape[0]
        for ch_idx in range(n_channels):
            ref = st[ch_idx, 0]
            group = f[ref]
            if isinstance(group, h5py.Group):
                result[ch_idx] = {
                    k: _read_maybe_empty(group[k])
                    for k in group.keys()
                }
            else:
                result[ch_idx] = {"default": _read_maybe_empty(group)}
    return result


def _read_maybe_empty(dset: "h5py.Dataset") -> np.ndarray:
    """Read a v7.3 dataset, honoring MATLAB's empty-array marker.

    MATLAB stores an empty array ``[]`` as a small dataset holding the *shape*
    (e.g. ``[0 0]``) plus a ``MATLAB_empty`` attribute — reading it naively
    yields spurious ``[0, 0]``/``[0, 1]`` "values". Return an empty array in
    that case.
    """
    if int(dset.attrs.get("MATLAB_empty", 0)):
        return np.array([])
    return dset[()].flatten()


def save_spike_times_npz(
    path: str | Path,
    spike_times: dict[int, dict[str, np.ndarray]],
    channels: np.ndarray,
    fs: float,
    params: dict[str, Any] | None = None,
    duration_s: float | None = None,
    waveforms: dict[int, dict[str, np.ndarray]] | None = None,
    thresholds: dict[int, dict[str, float]] | None = None,
    bursts: dict[str, np.ndarray] | None = None,
    units: dict[str, np.ndarray] | None = None,
    electrodes: dict[str, np.ndarray] | None = None,
    notes: str | None = None,
) -> None:
    """Save spike detection results to a ``.npz`` file.

    Saved arrays
    ------------
    ``channels`` — channel IDs
    ``fs`` — sampling frequency
    ``duration_s`` — recording duration in seconds (omitted if not supplied)
    ``spike_times_{ch}_{method}`` — spike times in seconds for each channel/method
    ``waveforms_{ch}_{method}`` — the spikes themselves, when given
    ``threshold_{ch}_{method}`` — the value each method detected at, when given
    ``README`` — what the keys mean, as text, with *notes* appended. For whoever
    opens the file without this code: ``{ch}`` is a column index, not an
    electrode ID, which is the mistake the file invites. Every reader here
    looks keys up by name or prefix, so it is invisible to them.

    Also saves a text file ``{stem}_params.txt`` alongside if ``params`` given.

    ``duration_s`` is stored so Steps 2-4 don't have to re-open the raw
    recording just to recover it — which is what makes resuming from a previous
    run work when the raw data isn't mounted (see ``read_duration_npz``).

    ``waveforms`` and ``thresholds`` are optional because the pipeline does not
    need them — it wants times — while anything *looking* at a detection does:
    a file saved without them reopens with no waveform, amplitude or threshold
    to show. They are written as float32, since they exist to be drawn. A reader
    that predates them is unaffected: it looks only at the ``spike_times_``
    keys.

    ``bursts`` is a flat name→array mapping written under a ``burst_`` prefix
    and handed back verbatim as :attr:`SpikeFile.bursts`. Flat because burst
    results are ragged — a variable number of bursts, each over a variable set
    of channels — and ``npz`` stores arrays, not structures; whoever writes it
    decides how to lay it out and gets it back the same way.

    ``units`` is the same idea for a *sorted* file: a flat name→array mapping
    written under a ``unit_`` prefix and handed back as :attr:`SpikeFile.units`.
    In such a file every node is a unit, ``channels`` holds each unit's parent
    electrode (so an electrode ID repeats when a sorter found several neurons
    on it — which is what keeps grounding and the electrode heatmaps working
    unchanged), and ``units`` carries what distinguishes them: an ID, the
    electrode's column index, plotting coordinates, quality metrics and the
    curation label. See :mod:`meanap.pipeline.spike_sorting`.

    ``electrodes`` is the recording's own electrode table, written under an
    ``electrode_`` prefix (``ids``, ``coords`` in plot units, ``coords_um``).
    An array with no fixed layout — a MaxWell HD-MEA, where each recording
    routes its own electrodes — has nowhere else to keep where its channels
    are; ``channel_layout = "FromFile"`` reads it back
    (:func:`meanap.pipeline.channel_layout.recording_layout`).
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)

    from meanap.pipeline.bundle_readme import SPIKE_FILE_README

    arrays: dict[str, Any] = {
        "README": np.array(SPIKE_FILE_README + (f"\n{notes}" if notes else "")),
        "channels": channels,
        "fs": np.array([fs]),
    }
    if duration_s is not None:
        arrays["duration_s"] = np.array([float(duration_s)])
    for ch_idx, methods in spike_times.items():
        for method, times in methods.items():
            arrays[f"spike_times_{ch_idx}_{method}"] = times
    for ch_idx, methods in (waveforms or {}).items():
        for method, waves in methods.items():
            if np.size(waves):
                arrays[f"waveforms_{ch_idx}_{method}"] = np.asarray(
                    waves, dtype=np.float32)
    for ch_idx, methods in (thresholds or {}).items():
        for method, value in methods.items():
            arrays[f"threshold_{ch_idx}_{method}"] = np.array([value], dtype=float)
    for name, value in (bursts or {}).items():
        arrays[f"burst_{name}"] = np.asarray(value)
    for name, value in (units or {}).items():
        arrays[f"unit_{name}"] = np.asarray(value)
    for name, value in (electrodes or {}).items():
        arrays[f"electrode_{name}"] = np.asarray(value)

    atomic_savez(path, **arrays)

    if params is not None:
        params_path = path.with_name(path.stem + "_params.txt")
        with open(params_path, "w") as fh:
            for k, v in params.items():
                fh.write(f"{k}: {v}\n")


def raw_electrode_table(path: str | Path) -> dict[str, np.ndarray] | None:
    """Where a recording's channels sit, when the file itself says.

    Only a MaxWell file does: each recording routes its own electrodes, so no
    fixed layout can place them. Returns the table
    :func:`save_spike_times_npz` writes as ``electrodes`` (what
    ``channel_layout = "FromFile"`` reads back), or ``None`` for a format whose
    positions come from a layout instead.
    """
    from meanap.pipeline.maxwell import electrode_table, is_maxwell_h5, read_maxwell_meta

    path = Path(path)
    if is_axion_raw(path) or not h5py.is_hdf5(path) or not is_maxwell_h5(path):
        return None
    return electrode_table(read_maxwell_meta(path))


def count_raw_samples(path: str | Path, n_channels: int) -> int:
    """Number of samples in a raw recording, without reading the traces.

    ``n_channels`` disambiguates the axis order: raw files are usually
    (n_samples, n_channels), but v7.3 ``.mat`` stores them transposed and MCS
    ``.h5`` always writes (n_channels, n_samples).
    """
    path = Path(path)

    if is_axion_raw(path):
        return read_axion_metadata(path).n_samples
    if is_mcs_raw(path):
        return count_mcs_raw_samples(path)

    try:
        f = h5py.File(path, "r")
    except OSError:
        # v7 .mat — scipy has no lazy shape read, so load just this variable.
        return int(np.asarray(sio.loadmat(path, variable_names=("dat",))["dat"]).shape[0])

    with f:
        stream_name = _find_mcs_stream_name(f)
        if stream_name is not None:
            return int(f[f"{stream_name}/ChannelData"].shape[1])
        from meanap.pipeline.maxwell import is_maxwell_open
        shape = f["dat"].shape if "dat" in f or not is_maxwell_open(f) else None
    if shape is None:
        from meanap.pipeline.maxwell import read_maxwell_meta
        return read_maxwell_meta(path).n_frames

    n_samples = shape[0]
    if len(shape) > 1 and n_samples == n_channels:
        n_samples = shape[1]
    return int(n_samples)


def resolve_duration_s(
    spike_data: "np.lib.npyio.NpzFile",
    raw_path: str | Path | None,
    fs: float,
    n_channels: int,
) -> tuple[float | None, str]:
    """Recording duration in seconds, with the source it came from.

    Prefers the value Step 1 stored in the spike ``.npz``; falls back to the
    sample count in the raw recording for files written before that field
    existed (or by an external spike detector). Returns ``(None, "unavailable")``
    when neither is readable, so callers can decide whether to skip or warn
    rather than silently inventing a duration — every firing rate in Step 2 and
    every surrogate in Step 3 scales with this number.
    """
    if "duration_s" in spike_data.files:
        value = float(np.asarray(spike_data["duration_s"]).flatten()[0])
        if value > 0:
            return value, "spike file"

    if raw_path is None:
        return None, "unavailable"
    try:
        return count_raw_samples(raw_path, n_channels) / fs, "raw file"
    except Exception:
        return None, "unavailable"


def truncation_window(
    duration_s: float, trunc_rec: bool, trunc_length: float, trunc_keep: str,
) -> tuple[float, float] | None:
    """The ``(start, end)`` seconds of a recording that truncation keeps.

    ``None`` when nothing is cut: truncation is off, or the recording is no
    longer than ``trunc_length`` (MATLAB's ``formatSpikeTimes`` then keeps the
    recording's own duration rather than claiming the longer one).
    ``trunc_keep`` is ``"first"`` or ``"last"``.
    """
    if not trunc_rec or duration_s <= trunc_length:
        return None
    if trunc_keep == "first":
        return 0.0, float(trunc_length)
    if trunc_keep == "last":
        return float(duration_s - trunc_length), float(duration_s)
    raise ValueError(f"trunc_keep must be 'first' or 'last', not {trunc_keep!r}")


def truncate_spike_times(
    spike_times_dict: dict[int, np.ndarray],
    duration_s: float,
    params,
) -> tuple[dict[int, np.ndarray], float]:
    """Apply ``params.trunc_rec`` to one recording's spike times.

    Port of the truncation in ``formatSpikeTimes.m``, extended to keep the last
    ``trunc_length`` seconds as well as the first. Spike times kept from the
    end are shifted to start at 0, so everything downstream — firing rates,
    rasters, STTC surrogates — sees a recording that runs ``[0, duration)``
    either way. Returns the spike times and the duration they now span.
    """
    window = truncation_window(duration_s, params.trunc_rec,
                               params.trunc_length, params.trunc_keep)
    if window is None:
        return spike_times_dict, duration_s
    start, end = window
    out = {}
    for ch, times in spike_times_dict.items():
        times = np.asarray(times, dtype=float)
        out[ch] = times[(times >= start) & (times <= end)] - start
    return out, end - start


def load_spike_times_npz(path: str | Path) -> dict[int, dict[str, np.ndarray]]:
    """Load spike times saved by ``save_spike_times_npz``."""
    data = np.load(path)
    result: dict[int, dict[str, np.ndarray]] = {}
    prefix = "spike_times_"
    for key in data.files:
        if not key.startswith(prefix):
            continue
        rest = key[len(prefix):]
        parts = rest.split("_", 1)
        if len(parts) != 2:
            continue
        ch_idx = int(parts[0])
        method = parts[1]
        if ch_idx not in result:
            result[ch_idx] = {}
        result[ch_idx][method] = data[key]
    return result


class MissingSpikeMethod(ValueError):
    """The spike method chosen for analysis is not in a recording's spike file."""


def require_spike_method(spike_times: dict[int, dict[str, np.ndarray]], method: str,
                         recording: str) -> None:
    """Stop if *method* is not among the methods a spike file holds.

    Every later step reads one method's trains; read a method that was never
    detected and every electrode is silently empty — zero firing rates, no
    networks, and nothing to say why. A file with no electrodes at all has
    nothing to check.
    """
    present = sorted({m for methods in spike_times.values() for m in methods})
    if present and method not in present:
        raise MissingSpikeMethod(
            f"Spike method {method!r} is not in {recording}'s spike file, which holds "
            f"{', '.join(present)}. Choose one of those as the spike method for "
            f"analysis, or detect {method!r} by running step 1 again.")


# ── Whole spike files, for inspection ─────────────────────────────────────────

@dataclass
class SpikeFile:
    """Everything a detected-spike file holds, not just the times.

    :func:`load_spike_times_mat` answers the pipeline's question — where are the
    spikes — and drops the rest. Judging a detection needs the rest: the
    waveforms to see whether they are spikes at all, the threshold each method
    settled on to draw against the trace, and the sampling rate and duration to
    turn frames into seconds and counts into rates.

    ``spike_times`` and the two dicts beside it are keyed the same way
    :func:`load_spike_times_mat` keys its result: 0-based channel index, then
    method name. ``waveforms[ch][method]`` is ``(n_spikes, n_samples)``.
    """

    path: Path
    spike_times: dict[int, dict[str, np.ndarray]]
    waveforms: dict[int, dict[str, np.ndarray]]
    thresholds: dict[int, dict[str, float]]
    channels: np.ndarray
    fs: float
    duration_s: float | None = None
    coords: np.ndarray | None = None
    #: Scalar detection settings recovered from the file, under their MATLAB
    #: names (``filterLowPass``, ``refPeriod``, …). Empty for a ``.npz``.
    params: dict[str, Any] = field(default_factory=dict)
    #: Burst detection results, exactly as whoever saved them laid them out.
    #: Empty unless the file was written with some.
    bursts: dict[str, np.ndarray] = field(default_factory=dict)
    #: Per-unit arrays of a spike-*sorted* file (``id``, ``channel_index``,
    #: ``coords``, ``label``, quality metrics…), aligned with ``channels``.
    #: Empty for a detected file, which is how a reader tells the two apart.
    units: dict[str, np.ndarray] = field(default_factory=dict)
    #: The recording's own electrode table (``ids``, ``coords``,
    #: ``coords_um``) when the array has no fixed layout. Empty otherwise.
    electrodes: dict[str, np.ndarray] = field(default_factory=dict)

    @property
    def sorted(self) -> bool:
        """Whether the nodes are sorted units rather than electrodes."""
        return bool(self.units)

    @property
    def methods(self) -> list[str]:
        """Method names present, in the order the first channel lists them."""
        seen: list[str] = []
        for per_method in self.spike_times.values():
            for name in per_method:
                if name not in seen:
                    seen.append(name)
        return seen


def load_spike_file(path: str | Path) -> SpikeFile:
    """Read a ``_spikes.mat`` or a ``.npz`` from :func:`save_spike_times_npz`.

    Dispatch is by extension, since the two formats are written by different
    halves of the project and never share one.
    """
    path = Path(path)
    if path.suffix.lower() == ".npz":
        return _load_spike_file_npz(path)
    return _load_spike_file_mat(path)


#: Detection settings worth recovering from a ``_spikes.mat``, so a viewer
#: opening one starts from the settings that produced it rather than from
#: defaults. Names are MATLAB's, as written into ``spikeDetectionResult.params``.
_SPIKE_PARAM_SCALARS = (
    "fs", "duration", "filterLowPass", "filterHighPass", "refPeriod", "nSpikes",
    "costList", "L", "nScales", "minPeakThrMultiplier", "maxPeakThrMultiplier",
    "posPeakThrMultiplier", "minSpikeNetworkBurst", "minChannelNetworkBurst",
    "singleChannelBurstMinSpike", "multiplier",
)


def _load_spike_file_mat(path: Path) -> SpikeFile:
    spike_times: dict[int, dict[str, np.ndarray]] = {}
    waveforms: dict[int, dict[str, np.ndarray]] = {}
    thresholds: dict[int, dict[str, float]] = {}

    with h5py.File(path, "r") as f:
        n_channels = f["spikeTimes"].shape[0]
        for ch_idx in range(n_channels):
            spike_times[ch_idx] = _cellstruct_row(f, "spikeTimes", ch_idx)
            waveforms[ch_idx] = {
                # MATLAB writes (n_spikes, n_samples); HDF5 stores it
                # transposed, so every waveform matrix comes back on its side.
                name: value.reshape(-1) if value.ndim == 1 else value.T
                for name, value in _cellstruct_row(f, "spikeWaveforms", ch_idx,
                                                   flatten=False).items()
            }
            thresholds[ch_idx] = {
                name: float(value.ravel()[0]) if value.size else float("nan")
                for name, value in _cellstruct_row(f, "thresholds", ch_idx).items()
            }

        channels = f["channels"][()].ravel().astype(int) if "channels" in f else \
            np.arange(n_channels)
        coords = f["coords"][()].T if "coords" in f else None
        params = _read_spike_params(f)

    fs = float(params.get("fs", 0.0)) or 25000.0
    duration = params.get("duration")
    return SpikeFile(
        path=path, spike_times=spike_times, waveforms=waveforms,
        thresholds=thresholds, channels=channels, fs=fs,
        duration_s=float(duration) if duration else None,
        coords=np.asarray(coords, float) if coords is not None else None,
        params=params,
    )


def _cellstruct_row(f: "h5py.File", name: str, ch_idx: int, *,
                    flatten: bool = True) -> dict[str, np.ndarray]:
    """One channel's entry of a MATLAB cell-of-struct, as {field: array}.

    Missing variables and channels holding a bare array rather than a struct
    both yield an empty dict: a file written by an older MEA-NAP, or a channel
    that was grounded, is a thing to display as empty, not to fail on.
    """
    if name not in f:
        return {}
    group = f[f[name][ch_idx, 0]]
    if not isinstance(group, h5py.Group):
        return {}
    out = {}
    for key in group.keys():
        dataset = group[key]
        if flatten:
            out[key] = _read_maybe_empty(dataset)
        elif int(dataset.attrs.get("MATLAB_empty", 0)):
            # A channel with no spikes of that method has no waveforms either,
            # and MATLAB's empty marker holds a shape, not data — transposing
            # it would hand the caller two fictional waveforms.
            out[key] = np.zeros((0, 0))
        else:
            out[key] = dataset[()]
    return out


def _read_spike_params(f: "h5py.File") -> dict[str, Any]:
    if "spikeDetectionResult" not in f:
        return {}
    group = f["spikeDetectionResult"]
    if "params" not in group:
        return {}
    params_group = group["params"]
    out: dict[str, Any] = {}
    for key in _SPIKE_PARAM_SCALARS:
        if key not in params_group:
            continue
        try:
            values = np.asarray(params_group[key][()]).ravel()
        except (TypeError, OSError):
            continue
        if values.size == 1:
            out[key] = float(values[0])
        elif values.size > 1 and np.issubdtype(values.dtype, np.number):
            out[key] = values.astype(float).tolist()
    return out


def _load_spike_file_npz(path: Path) -> SpikeFile:
    data = np.load(path)
    spike_times = load_spike_times_npz(path)
    channels = data["channels"].ravel().astype(int) if "channels" in data.files \
        else np.arange(len(spike_times))
    fs = float(data["fs"].ravel()[0]) if "fs" in data.files else 25000.0
    duration = float(data["duration_s"].ravel()[0]) if "duration_s" in data.files else None

    # Present only in files written by something that had them to write — a
    # pipeline run saves times alone, so both come back empty for those.
    waveforms: dict[int, dict[str, np.ndarray]] = {}
    thresholds: dict[int, dict[str, float]] = {}
    bursts = {key[len("burst_"):]: data[key]
              for key in data.files if key.startswith("burst_")}
    units = {key[len("unit_"):]: data[key]
             for key in data.files if key.startswith("unit_")}
    electrodes = {key[len("electrode_"):]: data[key]
                  for key in data.files if key.startswith("electrode_")}
    for key in data.files:
        for prefix, store in (("waveforms_", waveforms), ("threshold_", thresholds)):
            if not key.startswith(prefix):
                continue
            parts = key[len(prefix):].split("_", 1)
            if len(parts) != 2:
                continue
            value = data[key]
            store.setdefault(int(parts[0]), {})[parts[1]] = (
                float(value.ravel()[0]) if prefix == "threshold_" else value)

    return SpikeFile(
        path=path, spike_times=spike_times, waveforms=waveforms,
        thresholds=thresholds, channels=channels, fs=fs, duration_s=duration,
        bursts=bursts, units=units, electrodes=electrodes,
    )
