"""Multi Channel Systems ``.raw`` recordings, as MC_DataTool exports them.

MC_DataTool's "bin" export (File → Open Multiple → bin → All, with "Write
header" ticked) writes a short text header followed by interleaved 16-bit
samples. The MATLAB pipeline converts these with ``MEAbatchConvert.m`` /
``MEA_load_bin.m``; this module reads them directly and returns what that
converter saves: ``dat`` in µV as (n_samples, n_channels), the electrode
numbers, and the sampling rate.

The header looks like::

    MC_DataTool binary conversion
    Version 2.6.15
    MC_REC file = "C:\\data\\rec.mcd"
    Sample rate = 25000
    ADC zero = 32768
    El = 0.0610µV/AD
    Streams = El_12;El_13;...;El_87
    EOH

``ADC zero`` describes the unsigned counts and stays 32768 whether or not
"Signed 16bit" was ticked: a signed export holds int16 samples centred on 0,
an unsigned one uint16 samples centred on 32768. The header doesn't say which,
so the reader looks at the samples (see :func:`_looks_signed`) and converts
either to ``(count - centre) * El`` µV.

Where this reader differs from ``MEA_load_bin.m``, the MATLAB converter gives
wrong data rather than different data:

* ``MEA_load_bin.m`` reads int16 and subtracts ``ADC zero`` whatever the
  export, so a signed export (the one its instructions ask for) comes out
  offset by a constant ``-32768 * El`` µV (about -2 mV), and an unsigned one
  wraps. Here both are centred on zero. Filtered traces, and so spikes, are
  unaffected by the offset.
* It reads the header values at fixed character positions, so a scale written
  with more than four decimals (``El = 0.11528µV/AD``) is truncated; here it
  is parsed whole.
* The reference electrode's stream (``El_Ref``) has no number. The MATLAB
  converter drops its label but not its samples, so every channel after it is
  shifted; here it becomes electrode 15, as ``convertMCSh5toMat.m`` does.

Streams that are not electrodes (analog inputs, digital bits) are left out.
An Axion ``.raw`` shares the extension; :func:`is_mcs_raw` tells them apart by
content.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import numpy as np

#: First bytes of every MC_DataTool binary export with a header.
MAGIC = b"MC_DataTool binary conversion"

#: The header is a few lines plus one label per stream; 256 streams of
#: ``El_XX;`` fit many times over.
_MAX_HEADER_BYTES = 1 << 16

#: Samples converted per block, bounding the temporary copies while scaling.
_BLOCK_SAMPLES = 1 << 20

#: Samples (per channel) inspected to tell a signed export from an unsigned one.
_SIGN_CHECK_SAMPLES = 50_000

#: Electrode number MEA-NAP gives the reference electrode (``convertMCSh5toMat.m``).
REF_CHANNEL = 15

#: µV per unit of each SI prefix the header's ``El = …V/AD`` line can use.
_UV_PER_UNIT = {"": 1e6, "m": 1e3, "µ": 1.0, "u": 1.0, "n": 1e-3, "p": 1e-6}


@dataclass(frozen=True)
class McsRawHeader:
    """What an MC_DataTool binary header says about the samples after it."""

    fs: float
    adc_zero: int
    uv_per_count: float
    streams: tuple[str, ...]
    data_offset: int
    #: Whether the samples are int16 centred on 0 ("Signed 16bit" ticked) or
    #: uint16 centred on ``adc_zero``; read from the samples, not the header.
    signed: bool = True

    @property
    def dtype(self) -> np.dtype:
        return np.dtype("<i2" if self.signed else "<u2")

    @property
    def centre(self) -> int:
        """The count that means 0 V."""
        return 0 if self.signed else self.adc_zero

    def electrode_columns(self) -> tuple[np.ndarray, np.ndarray]:
        """``(columns, channels)``: which streams are electrodes, and their numbers."""
        columns, channels = [], []
        for i, label in enumerate(self.streams):
            prefix, _, number = label.partition("_")
            if prefix != "El":
                continue
            columns.append(i)
            channels.append(_electrode_number(label, number))
        if not columns:
            raise ValueError(f"no electrode streams (El_…) among {list(self.streams)}")
        return np.asarray(columns), np.asarray(channels, dtype=int)


def _electrode_number(label: str, number: str) -> int:
    if number == "Ref":
        return REF_CHANNEL
    try:
        return int(number)
    except ValueError as exc:
        raise ValueError(
            f"could not read an electrode number from MCS stream {label!r}") from exc


def is_mcs_raw(path: str | Path) -> bool:
    """True if ``path`` starts with MC_DataTool's binary-export header."""
    try:
        with open(path, "rb") as fh:
            return fh.read(len(MAGIC)) == MAGIC
    except OSError:
        return False


def read_mcs_raw_header(path: str | Path) -> McsRawHeader:
    """Parse the text header of an MC_DataTool ``.raw``."""
    path = Path(path)
    with open(path, "rb") as fh:
        head = fh.read(_MAX_HEADER_BYTES)
    if not head.startswith(MAGIC):
        raise ValueError(f"{path.name} is not an MC_DataTool binary export "
                         f"(it does not start with {MAGIC.decode()!r})")
    end = re.search(rb"(?:\r\n|\n|\r)EOH(\r\n|\n|\r)", head)
    if end is None:
        raise ValueError(f"{path.name}: no end of header (EOH) in the first "
                         f"{_MAX_HEADER_BYTES} bytes; was it exported with "
                         f"'Write header' ticked?")
    # Windows writes the µ of "µV/AD" as one Latin-1 byte.
    text = head[:end.start()].decode("latin-1")

    def field(pattern: str, what: str) -> re.Match:
        match = re.search(pattern, text, flags=re.MULTILINE)
        if match is None:
            raise ValueError(f"{path.name}: header has no {what}")
        return match

    fs = float(field(r"^Sample rate\s*=\s*([0-9.eE+-]+)", "'Sample rate'").group(1))
    adc_zero = int(field(r"^ADC zero\s*=\s*(-?\d+)", "'ADC zero'").group(1))
    scale = field(r"^El\s*=\s*([0-9.eE+-]+)\s*([^\sV]{0,2})V/AD", "electrode scale 'El = …V/AD'")
    prefix = scale.group(2).replace("\u00c2", "")   # µ read as UTF-8 gives "Âµ"
    if prefix not in _UV_PER_UNIT:
        raise ValueError(f"{path.name}: unknown unit '{prefix}V/AD' in the header")
    uv_per_count = float(scale.group(1)) * _UV_PER_UNIT[prefix]
    streams_text = field(r"^Streams\s*=\s*(.*)$", "'Streams'").group(1)
    streams = tuple(s.strip() for s in re.split(r"[;,]", streams_text) if s.strip())
    if not streams:
        raise ValueError(f"{path.name}: header lists no streams")
    header = McsRawHeader(fs=fs, adc_zero=adc_zero, uv_per_count=uv_per_count,
                          streams=streams, data_offset=end.end())
    signed = adc_zero == 0 or _looks_signed(path, header)
    return McsRawHeader(fs=fs, adc_zero=adc_zero, uv_per_count=uv_per_count,
                        streams=streams, data_offset=end.end(), signed=signed)


def _looks_signed(path: Path, header: McsRawHeader) -> bool:
    """True if the samples are int16 around 0 rather than uint16 around 32768.

    Read as int16, a signed export's samples sit near 0, while an unsigned
    one's sit near 32768, which int16 wraps to near ±32768: the typical
    magnitude is either far below or near 2**15, with nothing in between for
    a recording whose signal stays within half the ADC's range.
    """
    n_streams = len(header.streams)
    with open(path, "rb") as fh:
        fh.seek(header.data_offset)
        raw = fh.read(2 * n_streams * _SIGN_CHECK_SAMPLES)
    counts = np.frombuffer(raw[: len(raw) // 2 * 2], dtype="<i2")
    if counts.size == 0:
        return True
    return float(np.median(np.abs(counts.astype(np.int32)))) < 2 ** 14


def _sample_matrix(path: Path, header: McsRawHeader) -> np.ndarray:
    """The file's counts as a read-only (n_samples, n_streams) memory map."""
    n_streams = len(header.streams)
    n_bytes = path.stat().st_size - header.data_offset
    n_samples = n_bytes // (header.dtype.itemsize * n_streams)
    if n_samples == 0:
        return np.zeros((0, n_streams), dtype=header.dtype)
    return np.memmap(path, dtype=header.dtype, mode="r", offset=header.data_offset,
                     shape=(n_samples, n_streams))


def count_mcs_raw_samples(path: str | Path) -> int:
    """Samples per channel, from the file size — no trace is read."""
    path = Path(path)
    header = read_mcs_raw_header(path)
    n_bytes = path.stat().st_size - header.data_offset
    return int(n_bytes // (header.dtype.itemsize * len(header.streams)))


def load_mcs_raw(path: str | Path) -> tuple[np.ndarray, np.ndarray, float]:
    """Load an MC_DataTool ``.raw`` as ``(dat, channels, fs)``.

    ``dat`` is float32 (n_samples, n_electrodes) in µV, the electrodes in the
    file's stream order, as ``MEA_load_bin.m`` saves it. A trailing partial
    sample (a truncated file) is dropped, as there.
    """
    path = Path(path)
    header = read_mcs_raw_header(path)
    columns, channels = header.electrode_columns()
    counts = _sample_matrix(path, header)
    dat = np.empty((counts.shape[0], len(columns)), dtype=np.float32)
    all_columns = len(columns) == counts.shape[1]
    for start in range(0, counts.shape[0], _BLOCK_SAMPLES):
        block = counts[start:start + _BLOCK_SAMPLES]
        if not all_columns:
            block = block[:, columns]
        out = dat[start:start + _BLOCK_SAMPLES]
        np.subtract(block, header.centre, out=out, dtype=np.float32, casting="unsafe")
        out *= np.float32(header.uv_per_count)
    del counts
    return dat, channels, header.fs
