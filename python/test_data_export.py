"""Exporting a run's data — spike times, stimulus times, tables, matrices — as
plain CSV or MATLAB files, or one NumPy ``.npz``.

What has to hold: spikes come out by electrode ID (never the column index the
spike file keys them by) and for the analysed method only; tables are cut to
the recordings chosen; text columns stay text in MATLAB; and a bundle that
stopped at step 2 — which the viewer cannot open — exports all the same.

Run: ``uv run pytest python/test_data_export.py``
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from scipy.io import loadmat  # noqa: E402

from meanap.params import Params, save_params  # noqa: E402
from meanap.pipeline.bundle import build_manifest, write_bundle  # noqa: E402
from meanap.pipeline.data_export import catalogue, default_data_dest, export_data  # noqa: E402
from meanap.pipeline.io import save_spike_times_npz  # noqa: E402
from meanap.pipeline.spreadsheet import RecordingInfo  # noqa: E402

RECS = ("Rec_A", "Rec_B")
CHANNELS = np.array([47, 12, 33])


def _run(root: Path, *, step4: bool = True) -> Path:
    """A small stim run: spikes in two methods, trials, pulses, tables, matrices."""
    p = Params(stimulation_mode=True, spikes_method="bior1p5")
    root.mkdir(parents=True)
    save_params(p, root)
    for r, rec in enumerate(RECS):
        spikes = {i: {"bior1p5": np.array([1.0 + i, 0.5 + i]),   # unsorted on purpose
                      "thr4": np.array([9.0])}
                  for i in range(len(CHANNELS))}
        save_spike_times_npz(root / "1_SpikeDetection" / "1A_SpikeDetectedData"
                             / f"{rec}_spikes.npz", spikes, CHANNELS, 25000.0, duration_s=10.0)
        ev = root / "2_NeuronalActivity" / "2A_IndividualNeuronalAnalysis" / "WT" / rec
        ev.mkdir(parents=True)
        (ev / "stim_events.csv").write_text(
            "time_s,condition,pattern_id,electrodes,last_pulse_ms\n"
            "0.5,12,1,12,0.0\n5.5,12,1,12,0.0\n")
        mats = root / "ExperimentMatFiles"
        mats.mkdir(exist_ok=True)
        # stimChecks layout: electrode i's pulses are stim_times[off[i]:off[i+1]].
        np.savez(mats / f"{rec}_stimChecks.npz", channel_names=CHANNELS,
                 stim_times=np.array([0.5, 5.5]), stim_offsets=np.array([0, 0, 2, 2]))
        if step4:
            np.savez(mats / f"{rec}_adjM.npz", channels=CHANNELS,
                     adjM10mslag=np.eye(3) * (r + 1), adjM10mslag_raw=np.ones((3, 3)))
    act = root / "2_NeuronalActivity"
    pd.DataFrame({"FileName": [RECS[0]] * 3 + [RECS[1]] * 3, "Channel": list(CHANNELS) * 2,
                  "FR": np.arange(6.0)}).to_csv(act / "NeuronalActivity_NodeLevel.csv",
                                               index=False)
    return root


def _bundle(root: Path) -> Path:
    recs = [RecordingInfo(filename=r, group="WT", div=14.0) for r in RECS]
    return write_bundle(root, build_manifest(Params(stimulation_mode=True), recs, mode="ephys"))


def test_catalogue_lists_what_the_run_holds(tmp_path):
    cat = catalogue(_run(tmp_path / "Run"))
    keys = {i.key for i in cat.items}
    assert cat.recordings == list(RECS)
    assert {"spike_times", "stim_events", "stim_pulses", "adjacency",
            "table:2_NeuronalActivity/NeuronalActivity_NodeLevel.csv"} <= keys
    assert "bior1p5" in cat.item("spike_times").summary
    assert "blanking window" in cat.item("spike_times").formats["csv"]


def test_csv_spikes_are_by_electrode_for_the_analysed_method(tmp_path):
    root = _run(tmp_path / "Run")
    out = tmp_path / "out"
    res = export_data(root, out, ["spike_times"], [RECS[0]], fmt="csv")
    assert not res.skipped
    df = pd.read_csv(out / "spikes" / f"{RECS[0]}_spike_times.csv")
    assert list(df.columns) == ["electrode", "time_s"]
    # Column 0 of the file is electrode 47: its bior1p5 spikes, sorted, and no thr4.
    assert df[df.electrode == 47].time_s.tolist() == [0.5, 1.0]
    assert set(df.electrode) == set(CHANNELS) and 9.0 not in df.time_s.tolist()
    assert not (out / "spikes" / f"{RECS[1]}_spike_times.csv").exists()
    assert "Spike times" in (out / "README.md").read_text()


def test_stimulus_trials_pulses_tables_and_matrices_as_csv(tmp_path):
    root = _run(tmp_path / "Run")
    out = tmp_path / "out"
    cat = catalogue(root)
    res = export_data(root, out, [i.key for i in cat.items], [RECS[1]], fmt="csv")
    assert not res.skipped
    pulses = pd.read_csv(out / "stimulation" / f"{RECS[1]}_stim_pulses.csv")
    assert pulses.electrode.tolist() == [12, 12] and pulses.time_s.tolist() == [0.5, 5.5]
    trials = pd.read_csv(out / "stimulation" / f"{RECS[1]}_stim_events.csv")
    assert trials.time_s.tolist() == [0.5, 5.5]
    table = pd.read_csv(out / "tables" / "NeuronalActivity_NodeLevel.csv")
    assert set(table.FileName) == {RECS[1]}, "cut to the chosen recordings"
    adj = pd.read_csv(out / "matrices" / f"{RECS[1]}_adjM_10ms.csv", index_col=0)
    assert list(adj.columns) == [str(c) for c in CHANNELS] and adj.loc[47, "47"] == 2.0
    assert (out / "matrices" / f"{RECS[1]}_adjM_10ms_raw.csv").is_file()


def test_mat_files_load_with_cells_and_text(tmp_path):
    root = _run(tmp_path / "Run")
    out = tmp_path / "out"
    keys = ["spike_times", "stim_events", "stim_pulses",
            "table:2_NeuronalActivity/NeuronalActivity_NodeLevel.csv"]
    res = export_data(root, out, keys, fmt="mat")
    assert not res.skipped
    s = loadmat(out / "spikes" / f"{RECS[0]}_spike_times.mat")
    assert s["channels"].ravel().tolist() == CHANNELS.tolist()
    assert s["spikeTimes"].shape == (3, 1)
    assert s["spikeTimes"][0, 0].ravel().tolist() == [0.5, 1.0]
    assert str(s["method"][0]) == "bior1p5"
    e = loadmat(out / "stimulation" / f"{RECS[0]}_stim_events.mat")
    # "12" looks like a number, but a condition is a label: it must stay text.
    assert e["condition"].dtype == object and str(e["condition"][0, 0][0]) == "12"
    t = loadmat(out / "tables" / "NeuronalActivity_NodeLevel.mat")
    assert t["FR"].ravel().tolist() == list(np.arange(6.0))


def test_npz_is_one_file_that_loads_without_pickle(tmp_path):
    root = _run(tmp_path / "Run")
    cat = catalogue(root)
    res = export_data(root, tmp_path / "Run_data", [i.key for i in cat.items], fmt="npz")
    assert not res.skipped
    assert res.dest == tmp_path / "Run_data.npz" and res.files == [res.dest]
    assert not (tmp_path / "Run_data").exists(), "no folder beside the file"
    with np.load(res.dest) as d:                      # allow_pickle defaults to False
        everything = {k: d[k] for k in d.files}
    assert "Spike times" in str(everything["README"])
    assert everything["recordings"].tolist() == list(RECS)
    rec = RECS[0]
    e, t = everything[f"spikes/{rec}/electrode"], everything[f"spikes/{rec}/time_s"]
    assert t[e == 47].tolist() == [0.5, 1.0] and 9.0 not in t.tolist()
    assert everything[f"spikes/{rec}/channels"].tolist() == CHANNELS.tolist()
    assert str(everything[f"spikes/{rec}/method"]) == "bior1p5"
    assert everything[f"stim_pulses/{rec}/time_s"].tolist() == [0.5, 5.5]
    assert everything[f"stim_pulses/{rec}/electrode"].tolist() == [12, 12]
    cond = everything[f"stim_events/{rec}/condition"]
    assert cond.dtype.kind == "U" and cond.tolist() == ["12", "12"], "labels stay text"
    assert everything[f"adjM/{RECS[1]}/10ms"][0, 0] == 2.0
    assert f"adjM/{RECS[1]}/10ms_raw" in everything
    table = "tables/NeuronalActivity_NodeLevel"
    cols = everything[f"{table}/_columns"].tolist()
    df = pd.DataFrame({c: everything[f"{table}/{c}"] for c in cols})
    assert list(df.columns) == ["FileName", "Channel", "FR"] and len(df) == 6
    # The next default name steps past the file as it would past a folder.
    assert default_data_dest(tmp_path / "Run") == tmp_path / "Run_data_2"


def test_a_step2_bundle_exports_without_step4(tmp_path):
    bundle = _bundle(_run(tmp_path / "Run", step4=False))
    cat_keys = {"spike_times", "stim_events", "stim_pulses"}
    out = default_data_dest(bundle)
    assert out.name == "Run_data"
    res = export_data(bundle, out, cat_keys, fmt="csv", source_label=bundle.name)
    assert not res.skipped
    assert (out / "spikes" / f"{RECS[0]}_spike_times.csv").is_file()
    assert f"From `{bundle.name}`" in (out / "README.md").read_text()


def test_dialog_defaults_to_spikes_and_stimulation(tmp_path):
    from PyQt6.QtWidgets import QApplication

    from meanap.gui.data_export_dialog import DataExportDialog

    app = QApplication.instance() or QApplication([])
    cat = catalogue(_run(tmp_path / "Run"))
    dialog = DataExportDialog(cat, tmp_path / "out")
    assert set(dialog.chosen_keys()) == {"spike_times", "stim_events", "stim_pulses"}
    assert dialog.chosen_recordings() == list(RECS)
    assert "electrode" in dialog.description.text()
    assert dialog.output_path() == tmp_path / "out"
    next(b for b in dialog._formats.buttons() if b.property("fmt") == "npz").setChecked(True)
    assert dialog.output_path() == tmp_path / "out.npz"
    assert dialog.dest_label.text().endswith("out.npz")
    assert "spikes/<recording>/time_s" in dialog.description.text()
    dialog._set_recordings(False)
    assert not dialog.export_button.isEnabled()
    app.processEvents()


def test_view_results_page_offers_export_for_a_step2_bundle(tmp_path):
    from PyQt6.QtWidgets import QApplication

    from meanap.gui.simple_results import ResultsPage

    app = QApplication.instance() or QApplication([])
    bundle = _bundle(_run(tmp_path / "Run", step4=False))
    page = ResultsPage("meastim")
    asked = []
    page.export_data_requested.connect(asked.append)
    opened = []
    page.native_viewer_requested.connect(lambda *a: opened.append(a))
    page.set_source(bundle)
    assert opened == [], "the results viewer cannot open a step-2 run: not tried"
    assert "Export data" in page.serving.text()
    assert "export_data" in page.viewer_keys()
    assert page.viewer_enabled("export_data")
    assert not page.viewer_enabled("network"), "no step 4, no networks"
    page.open_viewer("export_data")
    assert asked == [str(bundle.resolve())]
    app.processEvents()


if __name__ == "__main__":
    import pytest
    raise SystemExit(pytest.main([__file__, "-q"]))
