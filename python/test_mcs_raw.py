"""MC_DataTool ``.raw`` exports, read with no conversion.

No real export ships with the repo, so each test writes one in the documented
layout (text header, ``EOH``, interleaved 16-bit samples) with known counts and
checks the reader returns what ``MEA_load_bin.m`` would save: (count - ADC
zero) * µV/AD, as (n_samples, n_channels), channels in stream order.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from meanap.pipeline import mcs_raw  # noqa: E402
from meanap.pipeline.axion_raw import is_axion_raw  # noqa: E402
from meanap.pipeline.io import (  # noqa: E402
    count_raw_samples,
    find_raw_file,
    load_raw_recording,
)
from meanap.pipeline.mcs_raw import is_mcs_raw, load_mcs_raw, read_mcs_raw_header  # noqa: E402
from meanap.pipeline.recording_probe import channel_samples, probe_recording  # noqa: E402

MCS60_STREAMS = [f"El_{c}{r}" for c in range(1, 9) for r in range(1, 9)
                 if (c, r) not in {(1, 1), (1, 8), (8, 1), (8, 8)}]


def write_export(path: Path, counts: np.ndarray, streams: list[str], *,
                 fs: int = 25000, adc_zero: int = 32768, signed: bool = True,
                 scale: str = "0.0610", unit: bytes = b"\xb5",
                 newline: bytes = b"\r\n") -> Path:
    """Write ``counts`` (n_samples, n_streams) the way MC_DataTool does.

    MC_DataTool writes ``ADC zero = 32768`` for signed exports too, so the
    header can't say which ``signed`` chose.
    """
    lines = [
        b"MC_DataTool binary conversion",
        b"Version 2.6.15",
        b'MC_REC file = "C:\\data\\rec.mcd"',
        f"Sample rate = {fs}".encode(),
        f"ADC zero = {adc_zero}".encode(),
        b"El = " + scale.encode() + unit + b"V/AD",
        b"Streams = " + ";".join(streams).encode(),
        b"EOH",
    ]
    dtype = "<i2" if signed else "<u2"
    path.write_bytes(newline.join(lines) + newline
                     + np.ascontiguousarray(counts, dtype=dtype).tobytes())
    return path


def random_counts(n_samples: int, n_streams: int, *, signed: bool = True) -> np.ndarray:
    """Noise filling a quarter of the ADC's range, around its zero."""
    rng = np.random.default_rng(0)
    counts = rng.integers(-8192, 8192, size=(n_samples, n_streams))
    return counts.astype(np.int16) if signed else (counts + 32768).astype(np.uint16)


def test_signed_export_scaled_to_microvolts(tmp_path):
    counts = random_counts(1000, 60)
    path = write_export(tmp_path / "rec.raw", counts, MCS60_STREAMS)
    assert read_mcs_raw_header(path).signed
    dat, channels, fs = load_raw_recording(path)
    assert dat.dtype == np.float32 and dat.shape == (1000, 60)
    np.testing.assert_allclose(dat, counts * 0.0610, rtol=1e-6)
    assert channels.tolist() == [int(s[3:]) for s in MCS60_STREAMS]
    assert fs == 25000.0


def test_unsigned_export_centred_on_adc_zero(tmp_path):
    counts = random_counts(500, 60, signed=False)
    path = write_export(tmp_path / "rec.raw", counts, MCS60_STREAMS, signed=False)
    assert not read_mcs_raw_header(path).signed
    dat, _, _ = load_mcs_raw(path)
    np.testing.assert_allclose(dat, (counts.astype(float) - 32768) * 0.0610, rtol=1e-6)


@pytest.mark.parametrize("unit, factor", [(b"\xb5", 1.0), (b"\xc2\xb5", 1.0),
                                          (b"m", 1e3), (b"", 1e6)])
def test_scale_unit_prefix(tmp_path, unit, factor):
    counts = random_counts(10, 3)
    path = write_export(tmp_path / "rec.raw", counts, ["El_12", "El_13", "El_14"],
                        unit=unit, scale="0.5")
    assert read_mcs_raw_header(path).uv_per_count == pytest.approx(0.5 * factor)


def test_header_adc_zero_of_zero_means_signed(tmp_path):
    counts = random_counts(100, 3)
    path = write_export(tmp_path / "rec.raw", counts, ["El_12", "El_13", "El_14"], adc_zero=0)
    dat, _, _ = load_mcs_raw(path)
    np.testing.assert_allclose(dat, counts * 0.0610, rtol=1e-6)


def test_signedness_survives_large_spikes(tmp_path):
    counts = random_counts(2000, 4) // 64                 # quiet: ~±128 counts
    counts[::50] = np.int16(-30000)                       # 2% of samples near full scale
    path = write_export(tmp_path / "rec.raw", counts, [f"El_{i}" for i in range(12, 16)])
    assert read_mcs_raw_header(path).signed


def test_reference_and_non_electrode_streams(tmp_path):
    streams = ["El_12", "El_Ref", "El_16", "An_1", "El_17"]
    counts = random_counts(200, len(streams))
    path = write_export(tmp_path / "rec.raw", counts, streams)
    dat, channels, _ = load_mcs_raw(path)
    assert channels.tolist() == [12, 15, 16, 17]
    np.testing.assert_allclose(dat, counts[:, [0, 1, 2, 4]] * 0.0610, rtol=1e-6)


def test_unix_newlines_and_truncated_tail(tmp_path):
    counts = random_counts(100, 4)
    path = write_export(tmp_path / "rec.raw", counts, ["El_12", "El_13", "El_14", "El_15"],
                        newline=b"\n")
    with open(path, "ab") as fh:
        fh.write(b"\x01\x02\x03")          # part of a sample: dropped
    dat, _, _ = load_mcs_raw(path)
    np.testing.assert_allclose(dat, counts * 0.0610, rtol=1e-6)
    assert count_raw_samples(path, 4) == 100


def test_blocks_join_seamlessly(tmp_path, monkeypatch):
    monkeypatch.setattr(mcs_raw, "_BLOCK_SAMPLES", 7)
    counts = random_counts(100, 5)
    path = write_export(tmp_path / "rec.raw", counts, [f"El_{i}" for i in range(12, 17)])
    dat, _, _ = load_mcs_raw(path)
    np.testing.assert_allclose(dat, counts * 0.0610, rtol=1e-6)


def test_found_and_probed_like_any_recording(tmp_path):
    path = write_export(tmp_path / "DIV14_A1.raw", random_counts(300, 60), MCS60_STREAMS,
                        fs=10000)
    assert is_mcs_raw(path) and not is_axion_raw(path)
    assert find_raw_file(tmp_path, "DIV14_A1").path == path
    # a well-suffixed name must not resolve to an MCS export as if it were a plate
    assert find_raw_file(tmp_path, "DIV14_A1_B2") is None
    probe = probe_recording(path)
    assert (probe.format, probe.fs, probe.n_channels) == ("mcs", 10000.0, 60)
    assert channel_samples(path) == 60 * 300


def test_export_without_header_is_refused(tmp_path):
    path = tmp_path / "rec.raw"
    path.write_bytes(b"MC_DataTool binary conversion\r\nSample rate = 25000\r\n")
    with pytest.raises(ValueError, match="Write header"):
        load_mcs_raw(path)


def test_step1_detects_planted_spikes(tmp_path):
    """A whole step-1 run on an export, with spikes planted at known times."""
    import pandas as pd

    from meanap.params import Params
    from meanap.pipeline.bundle import open_bundle
    from meanap.pipeline.runner import run_pipeline
    from meanap.pipeline.io import load_spike_file

    fs, n = 25000, 25000 * 10
    rng = np.random.default_rng(1)
    counts = rng.normal(0, 80, size=(n, 60))                 # ~5 µV noise at 0.061 µV/AD
    times = np.sort(rng.choice(np.arange(1000, n - 1000, 200), 50, replace=False))
    spiking = [0, 17, 42]
    for col in spiking:
        for t in times:
            counts[t:t + 10, col] -= 1500 * np.hanning(10)    # ~-90 µV
    raw = tmp_path / "raw"
    raw.mkdir()
    write_export(raw / "MCS_DIV10.raw", counts.round().astype(np.int16), MCS60_STREAMS)
    sheet = tmp_path / "batch.csv"
    pd.DataFrame([{"Recording filename": "MCS_DIV10", "DIV": 10, "Group": "Synth"}]).to_csv(
        sheet, index=False)
    params = Params(raw_data=str(raw), output_data_folder=str(tmp_path),
                    output_data_folder_name="Run", spreadsheet_file_name=str(sheet),
                    spreadsheet_range="2:100", channel_layout="MCS60", random_seed=1,
                    overwrite_existing_output=True, thresholds=[5.0], wname_list=["None"],
                    spikes_method="thr5", express_mode=True, stop_analysis_step=1)
    run_pipeline(params, log=lambda m: None)

    out = open_bundle(tmp_path / "Run.meanap").root
    sf = load_spike_file(out / "1_SpikeDetection" / "1A_SpikeDetectedData"
                         / "MCS_DIV10_spikes.npz")
    assert sf.fs == fs and sf.duration_s == pytest.approx(10.0)
    assert sf.channels.tolist() == [int(s[3:]) for s in MCS60_STREAMS]
    for row in range(60):
        found = sf.spike_times[row]["thr5"]
        if row in spiking:
            assert len(found) == len(times)
            np.testing.assert_allclose(np.sort(found), times / fs, atol=5e-4)
        else:
            assert len(found) <= 1


# ── A real export ─────────────────────────────────────────────────────────────

#: Real MC_DataTool exports, each beside the .mat MEA_load_bin.m made of it;
#: kept out of the repo (local/ is ignored), so the test skips without them.
REAL_DIR = Path(__file__).resolve().parent.parent / "local/raw-MCS"
REAL_PAIRS = sorted(p for p in REAL_DIR.glob("*.raw")
                    if p.with_suffix(".mat").exists()) if REAL_DIR.is_dir() else []


@pytest.mark.skipif(not REAL_PAIRS, reason="no real MC_DataTool export with its .mat")
@pytest.mark.parametrize("raw", REAL_PAIRS, ids=lambda p: p.stem)
def test_real_export_matches_matlab_conversion_up_to_its_offset(raw):
    import h5py

    header = read_mcs_raw_header(raw)
    assert header.adc_zero == 32768 and header.signed     # signed, yet ADC zero 32768
    dat, channels, fs = load_mcs_raw(raw)
    with h5py.File(raw.with_suffix(".mat")) as f:
        np.testing.assert_array_equal(channels, f["channels"][()].ravel())
        assert fs == float(f["fs"][()].ravel()[0])
        assert dat.shape == f["dat"].shape[::-1]
        offset = -float(f["ADCz"][()].ravel()[0]) * float(f["uV"][()].ravel()[0])
        n = 1_000_000
        np.testing.assert_allclose(f["dat"][:, :n].T - offset, dat[:n], atol=1e-3)
