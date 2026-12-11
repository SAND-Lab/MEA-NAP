"""The README a bundle carries, and the notes inside its .npz files.

People open bundles without MEA-NAP, often by asking an LLM to pull the spike or
stimulus times out. What has to survive that is the handful of facts the arrays
cannot say for themselves: a spike key's number is a column, not an electrode;
only one of the stored methods was analysed; a stimulation run's artifacts were
dropped before saving; and the stimulus table lives four folders down.

Run: ``uv run pytest python/test_bundle_readme.py``
"""

from __future__ import annotations

import json
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import numpy as np  # noqa: E402

from meanap.params import Params, save_params  # noqa: E402
from meanap.pipeline.bundle import build_manifest, open_bundle, write_bundle  # noqa: E402
from meanap.pipeline.bundle_readme import README_NAME, build_readme  # noqa: E402
from meanap.pipeline.io import (  # noqa: E402
    load_spike_file, load_spike_times_npz, save_spike_times_npz,
)
from meanap.pipeline.spreadsheet import RecordingInfo  # noqa: E402

REC = "Stim_A1"
CHANNELS = np.array([47, 12, 33])


def _folder(root: Path, **params) -> Path:
    p = Params(**params)
    root.mkdir(parents=True)
    save_params(p, root)
    spikes = {i: {"bior1p5": np.array([0.1 * (i + 1), 1.0]), "thr4": np.array([0.5])}
              for i in range(len(CHANNELS))}
    save_spike_times_npz(root / "1_SpikeDetection" / "1A_SpikeDetectedData" / f"{REC}_spikes.npz",
                         spikes, CHANNELS, 25000.0, duration_s=2.0)
    if p.stimulation_mode:
        ev = root / "2_NeuronalActivity" / "2A_IndividualNeuronalAnalysis" / "WT" / REC
        ev.mkdir(parents=True)
        (ev / "stim_events.csv").write_text(
            "time_s,condition,pattern_id,electrodes,last_pulse_ms\n0.5,12,1,12,0.0\n")
    (root / "StimActivity_NodeLevel.csv").write_text("FileName,channel_id\nStim_A1,12\n")
    return root


def _bundle(root: Path, params: Params) -> Path:
    rec = RecordingInfo(filename=REC, group="WT", div=14.0)
    return write_bundle(root, build_manifest(params, [rec], mode="ephys"))


def _readme(bundle: Path) -> tuple[str, list[str]]:
    with zipfile.ZipFile(bundle) as zf:
        return zf.read(README_NAME).decode(), zf.namelist()


def test_stim_bundle_readme_says_what_the_arrays_cannot(tmp_path):
    params = dict(stimulation_mode=True, spikes_method="bior1p5")
    root = _folder(tmp_path / "Run", **params)
    text, names = _readme(_bundle(root, Params(**params)))

    assert names[0] == README_NAME, "the README is the first thing a listing shows"
    assert "MEA-Stim" in text
    assert "`spike_times_0_*` is electrode 47, not electrode 0" in text
    assert "`bior1p5`, `thr4`" in text and "never pool them" in text
    assert "The analysis used `bior1p5`" in text
    assert "Stimulation artifacts were removed" in text
    assert f"2_NeuronalActivity/2A_IndividualNeuronalAnalysis/WT/{REC}/stim_events.csv" in text
    assert "| `StimActivity_NodeLevel.csv` |" in text
    # Describes the bundle, not the machine it was made on.
    assert str(tmp_path) not in text


def test_plain_run_has_no_stimulation_claims(tmp_path):
    root = _folder(tmp_path / "Run", spikes_method="thr4")
    text = build_readme(root, build_manifest(Params(spikes_method="thr4"), [], mode="ephys"))
    assert "The analysis used `thr4`" in text
    assert "Stimulation artifacts" not in text
    assert "## Stimulus times" not in text


def test_event_driven_stimulation_keeps_its_spikes(tmp_path):
    params = dict(stimulation_mode=True, stim_detection_method="maxwellTTL")
    root = _folder(tmp_path / "Run", **params)
    text = build_readme(root, build_manifest(Params(**params), [], mode="ephys"))
    assert "Stimulation artifacts were removed" not in text
    assert "## Stimulus times" in text


def test_folder_readme_is_replaced_not_duplicated(tmp_path):
    root = _folder(tmp_path / "Run")
    (root / README_NAME).write_text("stale\n")
    text, names = _readme(_bundle(root, Params()))
    assert names.count(README_NAME) == 1
    assert text != "stale\n"
    # And a bundle carrying one still opens.
    with open_bundle(root.with_suffix(".meanap")) as b:
        assert (b.root / README_NAME).is_file()


def test_spike_file_explains_itself_and_still_reads(tmp_path):
    path = tmp_path / "x_spikes.npz"
    save_spike_times_npz(path, {0: {"thr4": np.array([0.2])}}, np.array([47]), 25000.0,
                         notes="extra note")
    with np.load(path) as d:
        note = str(d["README"])
    assert "NOT an electrode ID" in note and "channels[<i>]" in note
    assert note.rstrip().endswith("extra note")
    assert list(load_spike_times_npz(path)) == [0]
    sf = load_spike_file(path)
    assert sf.methods == ["thr4"] and list(sf.channels) == [47]


if __name__ == "__main__":
    import pytest
    raise SystemExit(pytest.main([__file__, "-q"]))
