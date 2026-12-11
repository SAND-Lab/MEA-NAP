"""Export a run's *data* — spike times, stimulus times, tables, matrices — as
plain files for someone's own analysis.

The figure export (:mod:`meanap.pipeline.export`) answers "show me". This
answers the other request that comes with a bundle: "give me the numbers", for
a run that often stopped at step 2 precisely because the person only wanted
the spikes. Everything it writes is already in the run; what it adds is a
format nobody has to decode:

* spike times one row per spike, by **electrode ID** rather than column index,
  for the method the analysis used only;
* stimulus times as trials (the table the analysis used) and as every
  detected pulse, unpacked from the figure payloads;
* the results tables, cut to the recordings chosen;
* connectivity matrices one file per lag, rows and columns labelled.

Each comes as CSV or as a MATLAB ``.mat`` in a folder with a ``README.md``
describing exactly the files it holds, or all of it in a single NumPy
``.npz`` whose ``README`` entry does the same. The descriptions shown
in the GUI before exporting are the same strings (:attr:`DataItem.formats`),
so the page and the folder cannot disagree.

It reads a bundle or an output folder and needs nothing past step 1, unlike
the viewer, which wants step 4's metrics before it opens a run at all.
"""

from __future__ import annotations

import csv
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import numpy as np

from meanap.pipeline.bundle_readme import _TABLE_SUFFIXES, _TABLES, _analysed_method, _drops_stim_artifacts

__all__ = ["FORMATS", "SINGLE_FILE", "DataItem", "DataCatalogue", "DataExportResult", "catalogue",
           "default_data_dest", "export_data"]

#: ``(format, label)`` the data export can write.
FORMATS = (("csv", "CSV (spreadsheets, R, Python)"),
           ("mat", "MATLAB .mat"),
           ("npz", "NumPy .npz (one file)"))

#: Formats that write one file rather than a folder of them.
SINGLE_FILE = frozenset({"npz"})

SPIKES = "Spikes"
STIMULATION = "Stimulation"
TABLES = "Results tables"
MATRICES = "Connectivity matrices"
SECTIONS = (SPIKES, STIMULATION, TABLES, MATRICES)

_SPIKE_DIR = Path("1_SpikeDetection") / "1A_SpikeDetectedData"
_INDIV_DIR = Path("2_NeuronalActivity") / "2A_IndividualNeuronalAnalysis"
_MAT_DIR = Path("ExperimentMatFiles")

#: Section label for a table, by the top folder it sits in.
_TABLE_FOLDERS = {
    "1_SpikeDetection": "spike detection",
    "2_NeuronalActivity": "activity",
    "4_NetworkActivity": "network",
    "5_StatsAndML": "statistics",
}

#: Columns that are labels even when every value looks like a number: a
#: condition named ``45`` in one recording is ``12>13`` in the next, and a
#: column must not change type in MATLAB between the two.
_TEXT_COLUMNS = frozenset({"FileName", "Grp", "recording", "group", "condition",
                           "condition_electrodes", "electrodes", "unit_id", "verdict"})

#: Columns that name a table row's recording, in the order they are tried.
_RECORDING_COLUMNS = ("FileName", "recording", "Recording")


@dataclass(frozen=True)
class DataItem:
    """One kind of data a run holds, and how it is written."""

    key: str
    section: str
    title: str
    #: One line, shown beside the item.
    summary: str
    #: ``{fmt: what the file(s) look like}``, shown before exporting and
    #: written into the export's README.
    formats: dict[str, str]
    #: One file per recording, rather than one for the run.
    per_recording: bool = True
    #: Which recordings have it; empty for a run-level item.
    recordings: tuple[str, ...] = ()


@dataclass
class DataCatalogue:
    """What a run holds that can be exported."""

    root: Path
    recordings: list[str]
    items: list[DataItem]
    params: dict = field(default_factory=dict)

    def item(self, key: str) -> DataItem:
        return next(i for i in self.items if i.key == key)


@dataclass
class DataExportResult:
    dest: Path
    files: list[Path] = field(default_factory=list)
    #: ``(what, why)`` for anything chosen that could not be written.
    skipped: list[tuple[str, str]] = field(default_factory=list)


# ── What is there ─────────────────────────────────────────────────────────────

def _read_json(path: Path) -> dict:
    try:
        value = json.loads(path.read_text())
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def _recordings(root: Path) -> list[str]:
    """The run's recordings: from the manifest, else from what is on disk."""
    names = [str(r.get("filename")) for r in
             _read_json(root / "manifest.json").get("recordings", []) if r.get("filename")]
    found = [p.name[:-len("_spikes.npz")] for p in (root / _SPIKE_DIR).glob("*_spikes.npz")]
    found += [p.name[:-len("_adjM.npz")] for p in (root / _MAT_DIR).glob("*_adjM.npz")]
    found += [p.name[:-len("_catnap.npz")] for p in (root / _MAT_DIR).glob("*_catnap.npz")]
    found += [p.parent.name for p in (root / _INDIV_DIR).glob("*/*/stim_events.csv")]
    return list(dict.fromkeys(names + sorted(set(found))))


def _which(root: Path, recordings: list[str], pattern: str) -> tuple[str, ...]:
    return tuple(r for r in recordings if (root / pattern.format(rec=r)).is_file())


def _stim_events_path(root: Path, recording: str) -> Path | None:
    return next(iter(sorted((root / _INDIV_DIR).glob(f"*/{recording}/stim_events.csv"))), None)


def _pulse_source(root: Path, recording: str) -> tuple[Path, str, str, str] | None:
    """The payload holding *recording*'s pulses, with its value, offset and ID keys."""
    figures = root / _MAT_DIR / f"{recording}_stimFigures.npz"
    if figures.is_file():
        return figures, "stim_times", "stim_times_offsets", "channel_name"
    checks = root / _MAT_DIR / f"{recording}_stimChecks.npz"
    if checks.is_file():
        return checks, "stim_times", "stim_offsets", "channel_names"
    return None


def _table_title(rel: Path, all_rels: list[Path]) -> str:
    """``NeuronalActivity_NodeLevel.csv`` → ``Neuronal activity · node level``."""
    words = [re.sub(r"(?<=[a-z])(?=[A-Z])", " ", part).lower() for part in rel.stem.split("_")]
    title = (" ".join(words) if rel.stem == rel.stem.lower()   # snake_case: one phrase
             else " · ".join(w for w in words if w))
    title = title[:1].upper() + title[1:]
    if sum(1 for r in all_rels if r.name == rel.name) > 1:
        title += f" ({rel.parent.as_posix()})"
    return title


def _is_per_recording_table(rel: Path, recordings: list[str]) -> str | None:
    """The recording a per-recording table belongs to (``<rec>_signal_quality.csv``)."""
    for rec in sorted(recordings, key=len, reverse=True):
        if rel.name.startswith(f"{rec}_"):
            return rec
    return None


def catalogue(root: Path | str) -> DataCatalogue:
    """Everything in the output folder at *root* that can be exported."""
    root = Path(root)
    params = _read_json(root / "params.json")
    recordings = _recordings(root)
    items: list[DataItem] = []

    spikes = _which(root, recordings, f"{_SPIKE_DIR.as_posix()}/{{rec}}_spikes.npz")
    if spikes:
        method = _analysed_method(params)
        artifacts = (" Detections inside each stimulus's blanking window were removed "
                     "before saving." if _drops_stim_artifacts(params) else "")
        items.append(DataItem(
            "spike_times", SPIKES, "Spike times",
            f"every spike the analysis used (method {method}), by electrode",
            {"csv": "`spikes/<recording>_spike_times.csv`, one row per spike, sorted by "
                    "electrode then time. Columns: `electrode` (the electrode ID), "
                    "`time_s` (seconds from the start of the recording); for spike-sorted "
                    f"runs also `unit_id`. Method `{method}` only.{artifacts}",
             "mat": "`spikes/<recording>_spike_times.mat` with `channels` (n x 1 electrode "
                    "IDs), `spikeTimes` (n x 1 cell; `spikeTimes{k}` is electrode "
                    "`channels(k)`, in seconds), `method`, `fs` (Hz) and `duration_s`; for "
                    f"spike-sorted runs also `unitIds`. Method `{method}` only.{artifacts}",
             "npz": "`spikes/<recording>/electrode` and `spikes/<recording>/time_s`, one "
                    "entry per spike (sorted by electrode then time), so electrode 45's spikes "
                    "are `time_s[electrode == 45]`; for spike-sorted runs also `unit_id`. "
                    "`spikes/<recording>/channels` lists every electrode, silent ones too, and "
                    "`fs`, `duration_s` and `method` sit beside them. Method "
                    f"`{method}` only.{artifacts}"},
            recordings=spikes))

    events = tuple(r for r in recordings if _stim_events_path(root, r) is not None)
    if events:
        items.append(DataItem(
            "stim_events", STIMULATION, "Stimulus times (trials)",
            "one row per stimulus, with its condition — what the analysis used",
            {"csv": "`stimulation/<recording>_stim_events.csv`. Columns: `time_s` (onset: the "
                    "first pulse, seconds), `condition` (named by its electrodes, e.g. `45`, "
                    "`12+13` together, `12>13` a sequence, or the spreadsheet label), "
                    "`pattern_id` (the condition's number in this recording); for electrical "
                    "stimulation also `electrodes` and `last_pulse_ms` (last pulse after the "
                    "first). Electrical stimuli seen fewer than 3 times are left out.",
             "mat": "`stimulation/<recording>_stim_events.mat`, one variable per column: "
                    "`time_s`, `condition` (cell of text), `pattern_id`, and for electrical "
                    "stimulation `electrodes` (cell of text) and `last_pulse_ms`.",
             "npz": "`stim_events/<recording>/<column>`, one array per column of the CSV "
                    "(`time_s`, `condition` as text, `pattern_id`, and for electrical "
                    "stimulation `electrodes` and `last_pulse_ms`); "
                    "`stim_events/<recording>/_columns` gives their order."},
            recordings=events))

    pulses = tuple(r for r in recordings if _pulse_source(root, r) is not None)
    if pulses:
        items.append(DataItem(
            "stim_pulses", STIMULATION, "Stimulation pulses (per electrode)",
            "every pulse detected, on the electrode it was delivered to",
            {"csv": "`stimulation/<recording>_stim_pulses.csv`, one row per pulse. Columns: "
                    "`electrode` (ID), `time_s` (seconds).",
             "mat": "`stimulation/<recording>_stim_pulses.mat` with `channels` (n x 1 "
                    "electrode IDs) and `stimTimes` (n x 1 cell; `stimTimes{k}` is the pulses "
                    "on electrode `channels(k)`, in seconds; empty if it was not stimulated).",
             "npz": "`stim_pulses/<recording>/electrode` and `stim_pulses/<recording>/time_s`, "
                    "one entry per pulse, in time order."},
            recordings=pulses))

    tables = sorted(p.relative_to(root) for p in root.rglob("*.csv")
                    if p.name != "stim_events.csv" and not p.name.startswith("._"))
    run_tables = [t for t in tables if _is_per_recording_table(t, recordings) is None]
    for rel in run_tables:
        folder = _TABLE_FOLDERS.get(rel.parts[0], "stimulation" if rel.name.startswith("Stim")
                                    else "")
        desc = _TABLES.get(rel.name, "")
        items.append(DataItem(
            f"table:{rel.as_posix()}", TABLES, _table_title(rel, run_tables),
            desc or (f"{folder} table" if folder else "table"),
            {"csv": f"`tables/{rel.name}`: the run's `{rel.as_posix()}`, cut to the chosen "
                    "recordings (by its `FileName` column).",
             "mat": f"`tables/{rel.stem}.mat`: the same table, one variable per column "
                    "(numbers as vectors, text as cells). Column names that are not valid "
                    "MATLAB names are changed to ones that are.",
             "npz": f"`tables/{rel.stem}/<column>`, one array per column (numbers as floats, "
                    f"text as strings), cut to the chosen recordings; `tables/{rel.stem}/_columns` "
                    "gives their order."},
            per_recording=False))
    per_rec = {}
    for rel in tables:
        rec = _is_per_recording_table(rel, recordings)
        if rec is not None:
            per_rec.setdefault(rel.name[len(rec):], []).append(rec)
    for suffix, recs in sorted(per_rec.items()):
        desc = next((d for s, d in _TABLE_SUFFIXES.items() if s == suffix), "")
        stem = suffix.lstrip("_").rsplit(".", 1)[0]
        items.append(DataItem(
            f"rectable:{suffix}", TABLES, stem.replace("_", " ").capitalize() + " (per recording)",
            desc or "one table per recording",
            {"csv": f"`tables/<recording>{suffix}`, as the run wrote it.",
             "mat": f"`tables/<recording>_{stem}.mat`, one variable per column.",
             "npz": f"`tables/<recording>{suffix[:-4]}/<column>`, one array per column, "
                    "with `_columns` giving their order."},
            recordings=tuple(dict.fromkeys(recs))))

    adj = _which(root, recordings, f"{_MAT_DIR.as_posix()}/{{rec}}_adjM.npz")
    if adj:
        items.append(DataItem(
            "adjacency", MATRICES, "Functional connectivity (STTC)",
            "each recording's adjacency matrix at every lag",
            {"csv": "`matrices/<recording>_adjM_<lag>ms.csv` (thresholded, as the network "
                    "metrics used) and `_adjM_<lag>ms_raw.csv` (before thresholding). The "
                    "first row and column are electrode IDs.",
             "mat": "`matrices/<recording>_adjM.mat` with `channels` (electrode IDs) and one "
                    "matrix per lag: `adjM_<lag>ms` (thresholded) and `adjM_<lag>ms_raw`. "
                    "Rows and columns follow `channels`.",
             "npz": "`adjM/<recording>/channels` (electrode IDs) and one matrix per lag: "
                    "`adjM/<recording>/<lag>ms` (thresholded) and `adjM/<recording>/<lag>ms_raw`. "
                    "Rows and columns follow `channels`."},
            recordings=adj))

    return DataCatalogue(root, recordings, items, params)


# ── Writing ───────────────────────────────────────────────────────────────────

def _savemat(path: Path, data: dict) -> None:
    from scipy.io import savemat

    savemat(path, data, oned_as="column", do_compression=True)


def _cell(seqs) -> np.ndarray:
    out = np.empty(len(seqs), dtype=object)
    for i, s in enumerate(seqs):
        out[i] = np.asarray(s, float).reshape(-1, 1)
    return out


def _matlab_name(name: str, taken: set[str]) -> str:
    base = re.sub(r"\W", "_", name) or "column"
    if not base[0].isalpha():
        base = "x" + base
    base = base[:63]
    out, n = base, 2
    while out in taken:
        out = f"{base[:60]}_{n}"
        n += 1
    taken.add(out)
    return out


def _columns_to_mat(header: list[str], rows: list[list[str]]) -> dict:
    taken: set[str] = set()
    out = {}
    for j, name in enumerate(header):
        values = [r[j] if j < len(r) else "" for r in rows]
        try:
            if name in _TEXT_COLUMNS:
                raise ValueError(name)
            out[_matlab_name(name, taken)] = np.array(
                [float(v) if v not in ("", "nan", "NaN") else np.nan for v in values])
        except ValueError:
            cells = np.empty(len(values), dtype=object)
            cells[:] = values
            out[_matlab_name(name, taken)] = cells
    return out


def _read_csv(path: Path) -> tuple[list[str], list[list[str]]]:
    with open(path, newline="") as fh:
        reader = csv.reader(fh)
        header = next(reader, [])
        return header, list(reader)


class _Npz(dict):
    """The arrays of a single-file export, keyed by their path in the ``.npz``."""


def _columns_to_npz(header: list[str], rows: list[list[str]]) -> dict[str, np.ndarray]:
    """One array per column: floats where every value is a number, else strings.

    Strings are a fixed-width unicode dtype, never objects, so the file loads
    without ``allow_pickle``.
    """
    out = {"_columns": np.array(header, dtype=str)}
    for j, name in enumerate(header):
        values = [r[j] if j < len(r) else "" for r in rows]
        try:
            if name in _TEXT_COLUMNS:
                raise ValueError(name)
            out[name] = np.array([float(v) if v not in ("", "nan", "NaN") else np.nan
                                  for v in values], dtype=float)
        except ValueError:
            out[name] = np.array(values, dtype=str)
    return out


def _put(sink: _Npz, prefix: str, arrays: dict) -> list[str]:
    keys = []
    for name, value in arrays.items():
        key = f"{prefix}/{name}"
        sink[key] = np.asarray(value)
        keys.append(key)
    return keys


def _write_table(header, rows, dest, fmt: str):
    if fmt == "npz":
        sink, prefix = dest
        return _put(sink, prefix, _columns_to_npz(header, rows))
    dest.parent.mkdir(parents=True, exist_ok=True)
    if fmt == "csv":
        with open(dest.with_suffix(".csv"), "w", newline="") as fh:
            writer = csv.writer(fh)
            writer.writerow(header)
            writer.writerows(rows)
        return dest.with_suffix(".csv")
    _savemat(dest.with_suffix(".mat"), _columns_to_mat(header, rows))
    return dest.with_suffix(".mat")


def _spike_times(cat: DataCatalogue, rec: str, out: Path, fmt: str) -> list[Path]:
    method = _analysed_method(cat.params)
    with np.load(cat.root / _SPIKE_DIR / f"{rec}_spikes.npz") as d:
        channels = np.asarray(d["channels"]).ravel()
        missing = [i for i in range(len(channels)) if f"spike_times_{i}_{method}" not in d.files]
        if len(missing) == len(channels) and len(channels):
            present = sorted({k.split("_", 3)[3] for k in d.files
                              if k.startswith("spike_times_")})
            raise ValueError(f"no '{method}' spikes in the file (it holds "
                             f"{', '.join(present) or 'none'})")
        trains = [np.sort(np.asarray(d[key], float).ravel())
                  if (key := f"spike_times_{i}_{method}") in d.files else np.zeros(0)
                  for i in range(len(channels))]
        fs = float(np.asarray(d["fs"]).ravel()[0]) if "fs" in d.files else np.nan
        duration = (float(np.asarray(d["duration_s"]).ravel()[0])
                    if "duration_s" in d.files else np.nan)
        unit_ids = (np.asarray(d["unit_id"]).astype(str).ravel()
                    if "unit_id" in d.files else None)
    if fmt == "npz":
        counts = [len(t) for t in trains]
        arrays = {"electrode": np.repeat(channels.astype(np.int64), counts),
                  "time_s": np.concatenate(trains) if trains else np.zeros(0)}
        if unit_ids is not None:
            arrays["unit_id"] = np.repeat(unit_ids.astype(str), counts)
        arrays.update(channels=channels.astype(np.int64), fs=np.float64(fs),
                      duration_s=np.float64(duration), method=np.str_(method))
        return _put(out, f"spikes/{rec}", arrays)
    dest = out / "spikes" / f"{rec}_spike_times"
    dest.parent.mkdir(parents=True, exist_ok=True)
    if fmt == "csv":
        header = (["unit_id"] if unit_ids is not None else []) + ["electrode", "time_s"]
        rows = []
        for k, (ch, t) in enumerate(zip(channels, trains)):
            prefix = [unit_ids[k]] if unit_ids is not None else []
            rows += [prefix + [int(ch), repr(float(x))] for x in t]
        return [_write_table(header, rows, dest, "csv")]
    data = {"channels": channels.astype(float).reshape(-1, 1), "spikeTimes": _cell(trains),
            "method": method, "fs": fs, "duration_s": duration}
    if unit_ids is not None:
        cells = np.empty(len(unit_ids), dtype=object)
        cells[:] = list(unit_ids)
        data["unitIds"] = cells
    _savemat(dest.with_suffix(".mat"), data)
    return [dest.with_suffix(".mat")]


def _stim_events(cat: DataCatalogue, rec: str, out: Path, fmt: str) -> list[Path]:
    header, rows = _read_csv(_stim_events_path(cat.root, rec))
    if fmt == "npz":
        return _write_table(header, rows, (out, f"stim_events/{rec}"), fmt)
    return [_write_table(header, rows, out / "stimulation" / f"{rec}_stim_events", fmt)]


def _stim_pulses(cat: DataCatalogue, rec: str, out: Path, fmt: str) -> list[Path]:
    path, values, offsets, ids = _pulse_source(cat.root, rec)
    with np.load(path) as d:
        v, off = np.asarray(d[values], float), np.asarray(d[offsets], int)
        channels = np.asarray(d[ids]).ravel()
    pulses = [np.sort(v[off[i]:off[i + 1]]) for i in range(len(channels))]
    if fmt == "npz":
        electrode = np.repeat(channels.astype(np.int64), [len(p) for p in pulses])
        times = np.concatenate(pulses) if pulses else np.zeros(0)
        order = np.lexsort((electrode, times))
        return _put(out, f"stim_pulses/{rec}",
                    {"electrode": electrode[order], "time_s": times[order]})
    dest = out / "stimulation" / f"{rec}_stim_pulses"
    if fmt == "csv":
        rows = sorted(([int(ch), repr(float(t))] for ch, ts in zip(channels, pulses) for t in ts),
                      key=lambda r: (float(r[1]), r[0]))
        return [_write_table(["electrode", "time_s"], rows, dest, "csv")]
    dest.parent.mkdir(parents=True, exist_ok=True)
    _savemat(dest.with_suffix(".mat"), {"channels": channels.astype(float).reshape(-1, 1),
                                        "stimTimes": _cell(pulses)})
    return [dest.with_suffix(".mat")]


def _adjacency(cat: DataCatalogue, rec: str, out: Path, fmt: str) -> list[Path]:
    with np.load(cat.root / _MAT_DIR / f"{rec}_adjM.npz") as d:
        channels = np.asarray(d["channels"]).ravel()
        mats = {}
        for k in d.files:
            m = re.fullmatch(r"adjM(\d+)mslag(_raw)?", k)
            if m:
                mats[f"adjM_{m.group(1)}ms{m.group(2) or ''}"] = np.asarray(d[k], float)
    if fmt == "npz":
        return _put(out, f"adjM/{rec}", {"channels": channels.astype(np.int64),
                                         **{k[len("adjM_"):]: v for k, v in mats.items()}})
    dest_dir = out / "matrices"
    dest_dir.mkdir(parents=True, exist_ok=True)
    if fmt == "mat":
        path = dest_dir / f"{rec}_adjM.mat"
        _savemat(path, {"channels": channels.astype(float).reshape(-1, 1), **mats})
        return [path]
    written = []
    ids = [str(int(c)) for c in channels]
    for name, m in mats.items():
        rows = [[ids[i]] + [repr(float(x)) for x in row] for i, row in enumerate(m)]
        written.append(_write_table(["electrode"] + ids, rows,
                                    dest_dir / f"{rec}_{name}", "csv"))
    return written


def _run_table(cat: DataCatalogue, rel: Path, recordings: set[str], out: Path,
               fmt: str) -> list[Path]:
    header, rows = _read_csv(cat.root / rel)
    col = next((header.index(c) for c in _RECORDING_COLUMNS if c in header), None)
    if col is not None:
        rows = [r for r in rows if col < len(r) and r[col] in recordings]
    if fmt == "npz":
        return _write_table(header, rows, (out, f"tables/{rel.stem}"), fmt)
    return [_write_table(header, rows, out / "tables" / rel.stem, fmt)]


def _rec_table(cat: DataCatalogue, suffix: str, rec: str, out: Path, fmt: str) -> list[Path]:
    path = next((p for p in cat.root.rglob(f"{rec}{suffix}")), None)
    if path is None:
        return []
    header, rows = _read_csv(path)
    if fmt == "npz":
        return _write_table(header, rows, (out, f"tables/{rec}{suffix[:-4]}"), fmt)
    return [_write_table(header, rows, out / "tables" / f"{rec}{suffix[:-4]}", fmt)]


_PER_RECORDING = {"spike_times": _spike_times, "stim_events": _stim_events,
                  "stim_pulses": _stim_pulses, "adjacency": _adjacency}


def npz_path(dest: Path | str) -> Path:
    """Where a single-file export into *dest* goes: ``Run_data`` → ``Run_data.npz``."""
    dest = Path(dest)
    return dest if dest.suffix == ".npz" else dest.with_name(f"{dest.name}.npz")


def default_data_dest(source: Path | str) -> Path:
    """``Run.meanap`` or ``Run/`` → ``Run_data`` beside it, stepping past one that exists.

    The name serves every format: a folder ``Run_data`` for CSV and MATLAB,
    ``Run_data.npz`` for NumPy, so it steps past either already being there.
    """
    source = Path(source)
    base = source.with_name(f"{source.stem if source.is_file() else source.name}_data")

    def free(p: Path) -> bool:
        return not p.exists() and not npz_path(p).exists()

    if free(base):
        return base
    for n in range(2, 100):
        candidate = base.with_name(f"{base.name}_{n}")
        if free(candidate):
            return candidate
    return base.with_name(f"{base.name}_new")


def _readme(cat: DataCatalogue, items: list[DataItem], recordings: list[str], fmt: str,
            source: str) -> str:
    out = ["# Data exported from a MEA-NAP run", "",
           f"From `{source}`, as {dict(FORMATS)[fmt]}. Times are in seconds from the start "
           "of each recording; electrodes are identified by their electrode ID.", "",
           "Recordings: " + ", ".join(f"`{r}`" for r in recordings), ""]
    if fmt == "npz":
        out += ["Every entry is a plain array (text as fixed-width strings), so the file "
                "loads without `allow_pickle`. Entry names are paths: `<kind>/<recording>/"
                "<array>`, or `tables/<table>/<column>`. `recordings` lists the recordings.", "",
                "```python", "import numpy as np", "",
                'd = np.load("<this file>.npz")',
                'print(d["README"])                      # this text',
                'rec = d["recordings"][0]',
                'e, t = d[f"spikes/{rec}/electrode"], d[f"spikes/{rec}/time_s"]',
                "spikes_on_45 = t[e == 45]",
                "",
                "# a table as a DataFrame",
                "import pandas as pd",
                'cols = d["tables/<table>/_columns"]',
                'df = pd.DataFrame({c: d[f"tables/<table>/{c}"] for c in cols})',
                "```", ""]
    for section in SECTIONS:
        chosen = [i for i in items if i.section == section]
        if not chosen:
            continue
        out += [f"## {section}", ""]
        for item in chosen:
            out += [f"**{item.title}** — {item.formats[fmt]}", ""]
    return "\n".join(out).rstrip() + "\n"


def export_data(source: Path | str, dest: Path | str, keys: list[str] | set[str],
                recordings: list[str] | set[str] | None = None, *, fmt: str = "csv",
                source_label: str | None = None,
                log: Callable[[str], None] = lambda _m: None) -> DataExportResult:
    """Write the items named by *keys* for *recordings* (``None``: all) into *dest*.

    *source* is a bundle or an output folder; *source_label* is what the README
    calls it (an opened bundle's extracted folder has a temporary name). Files
    already in *dest* with the same names are replaced; nothing else there is
    touched. For ``fmt="npz"`` everything goes into the one file
    :func:`npz_path` of *dest*, its README as the entry ``README``.
    """
    from meanap.pipeline.bundle import is_bundle, open_bundle

    if fmt not in dict(FORMATS):
        raise ValueError(f"unknown format {fmt!r}")
    source = Path(source)
    dest = Path(dest)
    bundle = open_bundle(source) if is_bundle(source) else None
    try:
        cat = catalogue(bundle.root if bundle else source)
        recs = [r for r in cat.recordings if recordings is None or r in set(recordings)]
        items = [i for i in cat.items if i.key in set(keys)]
        single = fmt in SINGLE_FILE
        result = DataExportResult(npz_path(dest) if single else dest)
        sink = _Npz() if single else None
        target = sink if single else dest
        if not single:
            dest.mkdir(parents=True, exist_ok=True)
        for item in items:
            for rec in (recs if item.per_recording else [None]):
                if rec is not None and rec not in item.recordings:
                    continue
                what = f"{item.title}" + (f" · {rec}" if rec else "")
                try:
                    if item.key in _PER_RECORDING:
                        files = _PER_RECORDING[item.key](cat, rec, target, fmt)
                    elif item.key.startswith("table:"):
                        files = _run_table(cat, Path(item.key[len("table:"):]), set(recs),
                                           target, fmt)
                    elif item.key.startswith("rectable:"):
                        files = _rec_table(cat, item.key[len("rectable:"):], rec,
                                           target, fmt)
                    else:
                        files = []
                except Exception as e:                      # noqa: BLE001
                    result.skipped.append((what, str(e) or type(e).__name__))
                    log(f"  ! {what}: {e}")
                    continue
                if single:
                    log(f"  {what} → {len(files)} array(s)")
                    continue
                result.files += files
                log(f"  {what} → {len(files)} file(s)")
        if single:
            if sink:
                result.dest.parent.mkdir(parents=True, exist_ok=True)
                sink["README"] = np.str_(_readme(cat, items, recs, fmt,
                                                 source_label or source.name))
                sink["recordings"] = np.array(recs, dtype=str)
                tmp = result.dest.with_name(result.dest.name + ".part")
                with open(tmp, "wb") as fh:
                    np.savez_compressed(fh, **sink)
                tmp.replace(result.dest)
                result.files.append(result.dest)
            return result
        if result.files:
            readme = dest / "README.md"
            readme.write_text(_readme(cat, items, recs, fmt, source_label or source.name))
            result.files.append(readme)
        return result
    finally:
        if bundle is not None:
            bundle.close()
