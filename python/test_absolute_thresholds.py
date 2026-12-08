"""Absolute spike-detection thresholds: fixed lines in µV below zero.

Each value runs as its own method (``absthr_20``), alongside the relative
thresholds, named as MATLAB names it. The value is µV whatever the recording's
units, converted by Potential difference unit, so the same setting finds the
same spikes in a µV recording and in a volts one.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from meanap.pipeline.spike_detection import (  # noqa: E402
    SpikeDetectionParams,
    absolute_threshold_method_name,
    absolute_threshold_microvolts,
    detect_spikes_recording,
    is_threshold_method,
    parse_absolute_thresholds,
)

FS = 25000
DURATION_S = 10


def synthetic(seed: int = 0) -> tuple[np.ndarray, np.ndarray, dict[int, np.ndarray]]:
    """Three channels of ~4 µV noise; channel 0 has 60 µV spikes, channel 1
    25 µV ones, channel 2 none. Returns ``(dat in µV, channels, spike frames)``."""
    rng = np.random.default_rng(seed)
    n = FS * DURATION_S
    dat = rng.normal(0, 4.0, size=(n, 3))
    truth = {}
    for col, depth in ((0, 60.0), (1, 25.0)):
        frames = np.sort(rng.choice(np.arange(2000, n - 2000, 400), 60, replace=False))
        for f in frames:
            dat[f:f + 12, col] -= depth * np.hanning(12) * 1.6   # trough ~depth after filtering
        truth[col] = frames
    return dat, np.array([12, 13, 14]), truth


# ── Names and parsing ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("value, name", [(20, "absthr_20"), (-20, "absthr_20"),
                                         (12.5, "absthr_12p5"), (-12.5, "absthr_12p5"),
                                         (20.0, "absthr_20")])
def test_method_names_match_matlab(value, name):
    assert absolute_threshold_method_name(value) == name
    assert absolute_threshold_microvolts(name) == abs(value)


def test_other_methods_are_not_absolute():
    assert absolute_threshold_microvolts("thr4") is None
    assert absolute_threshold_microvolts("bior1p5") is None
    assert is_threshold_method("thr4p5") and is_threshold_method("absthr_20")
    assert not is_threshold_method("bior1p5")


def test_parse_field():
    assert parse_absolute_thresholds("") == []
    assert parse_absolute_thresholds(" 20, -30.5 ;40 µV, 20") == [20.0, 30.5, 40.0]
    with pytest.raises(ValueError, match="'abc' is not a number"):
        parse_absolute_thresholds("20, abc")
    with pytest.raises(ValueError, match="zero"):
        parse_absolute_thresholds("0")


# ── Detection ─────────────────────────────────────────────────────────────────

def _detect(dat, channels, abs_uv, uv_per_unit=1.0, thresholds=(5.0,)):
    params = SpikeDetectionParams(fs=FS, thresholds=list(thresholds), wname_list=[],
                                  abs_thresholds_uv=abs_uv, uv_per_unit=uv_per_unit,
                                  filter_low_pass=600, filter_high_pass=8000)
    return detect_spikes_recording(dat, channels, FS, params)


def test_fixed_line_finds_spikes_deeper_than_it():
    dat, channels, truth = synthetic()
    result = _detect(dat, channels, [15.0, 40.0, 200.0])
    shallow, deep, never = "absthr_15", "absthr_40", "absthr_200"
    # Run alongside the relative threshold, not instead of it.
    assert set(result.spike_times[0]) == {"thr5", shallow, deep, never}
    for col, frames in truth.items():
        found = result.spike_times[col][shallow]
        assert len(found) == len(frames)
        np.testing.assert_allclose(np.sort(found), frames / FS, atol=1e-3)
    assert len(result.spike_times[0][deep]) == len(truth[0])     # 60 µV spikes
    assert len(result.spike_times[1][deep]) == 0                 # 25 µV ones are above it
    assert all(len(result.spike_times[c][never]) == 0 for c in range(3))
    assert len(result.spike_times[2][shallow]) <= 1              # noise alone: ~4 µV
    # The same line on every channel, saved in the traces' units.
    assert {result.thresholds[c][deep] for c in range(3)} == {-40.0}


def test_volts_recording_gives_the_same_spikes():
    dat, channels, _ = synthetic()
    in_uv = _detect(dat, channels, [15.0])
    in_v = _detect(dat * 1e-6, channels, [15.0], uv_per_unit=1e6)
    for c in range(3):
        np.testing.assert_array_equal(in_uv.spike_times[c]["absthr_15"],
                                      in_v.spike_times[c]["absthr_15"])
    assert in_v.thresholds[0]["absthr_15"] == pytest.approx(-15e-6)


# ── Through step 1 ────────────────────────────────────────────────────────────

def _run_step1(tmp_path: Path, dat: np.ndarray, channels: np.ndarray, **overrides):
    import pandas as pd
    import scipy.io as sio

    from meanap.params import Params
    from meanap.pipeline.runner import run_pipeline

    raw = tmp_path / "raw"
    raw.mkdir(exist_ok=True)
    sio.savemat(raw / "Synth_DIV10.mat", {"dat": dat, "channels": channels, "fs": float(FS)})
    sheet = tmp_path / "batch.csv"
    pd.DataFrame([{"Recording filename": "Synth_DIV10", "DIV": 10, "Group": "A"}]).to_csv(
        sheet, index=False)
    kw = dict(raw_data=str(raw), output_data_folder=str(tmp_path),
              output_data_folder_name="Run", spreadsheet_file_name=str(sheet),
              spreadsheet_range="2:100", channel_layout="MCS60", random_seed=1,
              overwrite_existing_output=True, thresholds=[5.0], wname_list=["None"],
              spikes_method="absthr_15", abs_thresholds=[15.0, 40.0], express_mode=True,
              stop_analysis_step=1, potential_difference_unit="uV")
    kw.update(overrides)
    messages: list[str] = []
    run_pipeline(Params(**kw), log=messages.append)
    return messages


def test_step1_saves_and_checks_absolute_methods(tmp_path):
    from meanap.pipeline.bundle import open_bundle
    from meanap.pipeline.io import load_spike_file
    from meanap.pipeline.plotting import CHECKS_SUFFIX, load_spike_check_data

    dat, channels, truth = synthetic()
    messages = _run_step1(tmp_path, dat, channels)
    spike_dir = open_bundle(tmp_path / "Run.meanap").root / "1_SpikeDetection" / \
        "1A_SpikeDetectedData"
    sf = load_spike_file(spike_dir / "Synth_DIV10_spikes.npz")
    assert set(sf.spike_times[0]) == {"thr5", "absthr_15", "absthr_40"}
    assert len(sf.spike_times[0]["absthr_15"]) == len(truth[0])
    # The detection checks summarise every method, the absolute ones included.
    checks = load_spike_check_data(spike_dir / f"Synth_DIV10{CHECKS_SUFFIX}")
    assert {"absthr_15", "absthr_40"} <= set(checks.methods)
    assert not any("Potential difference unit" in m for m in messages)


def test_wrong_unit_is_warned_about(tmp_path):
    dat, channels, _ = synthetic()
    # µV data declared as volts: 15 µV becomes 1.5e-5 of a µV, inside the noise.
    messages = _run_step1(tmp_path, dat, channels, potential_difference_unit="V")
    assert any("absthr_15" in m and "Potential difference unit" in m for m in messages)


def test_zero_threshold_stops_the_run(tmp_path):
    dat, channels, _ = synthetic()
    with pytest.raises(ValueError, match="non-zero"):
        _run_step1(tmp_path, dat, channels, abs_thresholds=[0.0])


# ── The settings panel ────────────────────────────────────────────────────────

def test_panel_lists_methods_and_flags_bad_entries():
    from PyQt6.QtWidgets import QApplication

    from meanap.gui.panels.spike_detection import SpikeDetectionPanel
    from meanap.params import Params

    QApplication.instance() or QApplication([])
    panel = SpikeDetectionPanel()
    panel.abs_thresholds.setText("20, -12.5")
    assert {"absthr_20", "absthr_12p5"} <= set(panel.detected_methods())
    assert "absthr_12p5" in panel.abs_thresholds_hint.text()
    assert panel.abs_thresholds_error() is None
    methods = [panel.spikes_method.itemData(i) for i in range(panel.spikes_method.count())]
    assert "absthr_20" in methods

    params = Params()
    panel.save(params)
    assert params.abs_thresholds == [20.0, 12.5]

    panel.abs_thresholds.setText("20, abc")
    assert "'abc' is not a number" in panel.abs_thresholds_error()
    assert "'abc' is not a number" in panel.abs_thresholds_hint.text()
    panel.save(params)                 # never fails; keeps what is valid
    assert params.abs_thresholds == [20.0]

    panel.load(Params(abs_thresholds=[-30.0, 15.0]))
    assert panel.abs_thresholds.text() == "30, 15"
