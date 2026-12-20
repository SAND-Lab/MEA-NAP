"""Test the PCA dimensionality metrics and the components figures.

Run from the repo root::

    uv run python python/test_pipeline_pca.py

Checked against answers known by construction, not stored outputs:

  A. ``cal_pca`` — recovers the number of planted assemblies (0, 1, 3) with
     either method; its variance fractions sum to 1; the participation ratio
     is 1 for one shared signal and N for N independent ones; a silent channel
     is left out; "correlation" does not care how a channel is scaled and
     "covariance" does; the same seed gives the same count;
  B. ``pca_decompose`` — unit-length orthogonal loadings, scores that are the
     projection, components that sit on the planted electrodes, a fixed sign;
  C. the figures — ``PCA_components`` and ``nNMF`` are drawn with positions and without,
     and the NMF figure's rank-3 fit finds the three planted assemblies;
  D. a step-4 pipeline run — the columns reach the JSON and the recording CSV,
     the per-component curves stay out of the node CSV, the figures land in
     the recording's folder (not in a lag folder), and switching PCA off
     removes them and moves no other metric;
  E. a CAT-NAP run — the same on the one-second matrix, with the figure drawn
     from the state a resumed run reads;
  F. both settings round-trip through the GUI panel and stay live in CAT-NAP
     mode.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

import numpy as np

REPO_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(REPO_ROOT / "src"))
sys.path.insert(0, str(REPO_ROOT / "python"))

from meanap.params import Params  # noqa: E402
from meanap.pipeline.pca import (  # noqa: E402
    bin_activity, binned_spike_counts, cal_pca, cal_pca_from_matrix, pca_decompose,
)

Check = tuple[str, bool, str]
PCA_SCALARS = ("num_pca_components", "pcaComponentsRelNS", "num_pca_components_var95",
               "pcaVarExplainedPC1", "pcaParticipationRatio")


def _report(title: str, checks: list[Check]) -> tuple[int, int]:
    print(f"\n{title}")
    n_pass = 0
    for name, ok, detail in checks:
        suffix = "" if ok else (f"  [{detail}]" if detail else "")
        print(f"  {'✓' if ok else '✗'} {name}{suffix}")
        n_pass += bool(ok)
    print(f"  → {n_pass}/{len(checks)} passed")
    return n_pass, len(checks)


def _assembly_recording(rng, groups: list[np.ndarray], n_ch: int = 64,
                        duration_s: float = 300.0, n_events=(120, 80, 60)):
    """Poisson background plus shared bursts within each group of channels."""
    st = [list(rng.uniform(0, duration_s, rng.poisson(0.5 * duration_s))) for _ in range(n_ch)]
    for gi, g in enumerate(groups):
        for t in rng.uniform(0, duration_s, n_events[gi % len(n_events)]):
            for ch in g:
                if rng.random() < 0.8:
                    st[ch].extend(t + rng.uniform(0, 0.05, rng.integers(2, 6)))
    st = [np.sort(np.clip(np.asarray(s), 0, duration_s - 1e-6)) for s in st]
    return st, np.array([len(s) for s in st]), duration_s


def _layout_groups() -> tuple[np.ndarray, list[np.ndarray]]:
    """Axion64 positions and three assemblies that are regions of the array."""
    from meanap.pipeline.channel_layout import get_coords_from_layout

    _, xy = get_coords_from_layout("Axion64")
    x, y = xy[:, 0], xy[:, 1]
    left = np.nonzero(x < np.percentile(x, 30))[0]
    right = np.nonzero(x > np.percentile(x, 70))[0]
    top = np.nonzero((y > np.percentile(y, 70)) & (x >= np.percentile(x, 30))
                     & (x <= np.percentile(x, 70)))[0]
    return xy, [left, right, top]


def section_a() -> list[Check]:
    checks: list[Check] = []
    for k in (0, 1, 3):
        for method in ("correlation", "covariance"):
            rng = np.random.default_rng(10 + k)
            groups = list(np.array_split(np.arange(64), max(k, 1)))[:k]
            st, sc, dur = _assembly_recording(rng, groups)
            r = cal_pca(st, sc, dur, 10.0, 12500.0, method=method, rng=np.random.default_rng(1))
            checks.append((f"{k} planted assemblies → {k} components ({method})",
                           r["num_pca_components"] == k, str(r["num_pca_components"])))

    rng = np.random.default_rng(3)
    st, sc, dur = _assembly_recording(rng, list(np.array_split(np.arange(64), 3)))
    r = cal_pca(st, sc, dur, 10.0, 12500.0, rng=np.random.default_rng(1))
    v = r["pca_var_explained"]
    checks.append(("variance fractions sum to 1 and fall with rank",
                   np.isclose(v.sum(), 1) and np.all(np.diff(v) <= 1e-12), f"{v.sum()}"))
    checks.append(("pcaVarExplainedPC1 is the first of them",
                   np.isclose(r["pcaVarExplainedPC1"], v[0]), ""))
    checks.append(("pcaComponentsRelNS = count / active channels",
                   np.isclose(r["pcaComponentsRelNS"], r["num_pca_components"] / 64), ""))
    n95 = r["num_pca_components_var95"]
    checks.append(("num_pca_components_var95 is the first rank past 95%",
                   np.cumsum(v)[n95 - 1] >= 0.95 > np.cumsum(v)[n95 - 2], str(n95)))
    checks.append(("the surrogate curve is on the same scale, one value per component",
                   len(r["pcaRandVarExplained"]) == len(v)
                   and 0 < r["pcaRandVarExplained"][0] < v[0], ""))
    again = cal_pca(st, sc, dur, 10.0, 12500.0, rng=np.random.default_rng(1))
    checks.append(("same seed, same result",
                   all(np.array_equal(r[k], again[k]) for k in r), ""))

    rng = np.random.default_rng(4)
    shared = rng.standard_normal((2000, 1)) * np.ones((1, 12))
    indep = rng.standard_normal((20000, 12))
    pr_one = cal_pca_from_matrix(shared + 1e-6 * rng.standard_normal(shared.shape),
                                 rng=rng)["pcaParticipationRatio"]
    pr_all = cal_pca_from_matrix(indep, rng=rng)["pcaParticipationRatio"]
    checks.append(("participation ratio ≈ 1 for one shared signal", abs(pr_one - 1) < 1e-3,
                   f"{pr_one}"))
    checks.append(("participation ratio ≈ N for N independent signals", abs(pr_all - 12) < 0.2,
                   f"{pr_all}"))

    st2 = list(st)
    st2[5] = np.array([])
    sc2 = np.array([len(s) for s in st2])
    r2 = cal_pca(st2, sc2, dur, 10.0, 12500.0, rng=np.random.default_rng(1))
    checks.append(("a silent channel is left out of the decomposition",
                   len(r2["pca_var_explained"]) == 63, str(len(r2["pca_var_explained"]))))

    x = binned_spike_counts(st, dur, 10.0, 12500.0)
    scaled = x.copy()
    scaled[:, 0] *= 50
    corr = [cal_pca_from_matrix(m, method="correlation", rng=np.random.default_rng(2))
            ["pcaVarExplainedPC1"] for m in (x, scaled)]
    cov = [cal_pca_from_matrix(m, method="covariance", rng=np.random.default_rng(2))
           ["pcaVarExplainedPC1"] for m in (x, scaled)]
    checks.append(("correlation PCA ignores a channel's scale", np.isclose(*corr), f"{corr}"))
    checks.append(("covariance PCA is dominated by a rescaled channel", cov[1] > 0.9 > cov[0],
                   f"{cov}"))

    empty = cal_pca_from_matrix(np.zeros((100, 4)))
    checks.append(("nothing varying: counts are 0 and fractions NaN, no exception",
                   empty["num_pca_components"] == 0 and np.isnan(empty["pcaVarExplainedPC1"])
                   and len(empty["pca_var_explained"]) == 0, ""))
    try:
        cal_pca_from_matrix(x, method="nope")
        checks.append(("an unknown method is refused", False, "no error"))
    except ValueError:
        checks.append(("an unknown method is refused", True, ""))

    frames = np.arange(60.0).reshape(30, 2)
    binned = bin_activity(frames, 30.0, 10.0)
    checks.append(("bin_activity averages whole frames per bin",
                   binned.shape == (10, 2) and np.allclose(binned[0], frames[:3].mean(axis=0)), ""))
    checks.append(("bin_activity never upsamples",
                   bin_activity(frames, 5.0, 10.0).shape == (30, 2), ""))
    return checks


def section_b() -> list[Check]:
    checks: list[Check] = []
    xy, groups = _layout_groups()
    st, sc, dur = _assembly_recording(np.random.default_rng(0), groups)
    x = binned_spike_counts(st, dur, 10.0, 12500.0)
    d = pca_decompose(x, n_components=3)
    load, scores = d["loadings"], d["scores"]
    checks.append(("three loadings over every channel, three time courses over every bin",
                   load.shape == (3, 64) and scores.shape == (x.shape[0], 3), ""))
    checks.append(("loadings are unit length and orthogonal",
                   np.allclose(load @ load.T, np.eye(3), atol=1e-8), ""))
    z = (x - x.mean(axis=0)) / x.std(axis=0, ddof=1)
    checks.append(("scores are the z-scored activity projected on the loadings",
                   np.allclose(scores, z @ load.T), ""))
    checks.append(("each score's variance is its share of the total",
                   np.allclose(scores.var(axis=0, ddof=1) / 64, d["var_explained"][:3]), ""))
    checks.append(("each component's loadings sum to a positive number",
                   bool(np.all(load.sum(axis=1) > 0)), ""))
    # The three components span the three planted regions: every assembly's
    # indicator is almost entirely inside their span.
    inside = []
    for g in groups:
        ind = np.zeros(64)
        ind[g] = 1 / np.sqrt(len(g))
        inside.append(float(np.sum((load @ ind) ** 2)))
    checks.append(("the components sit on the planted electrodes", min(inside) > 0.9,
                   f"{np.round(inside, 3)}"))
    x0 = x.copy()
    x0[:, 7] = 0
    checks.append(("a channel with no variance has NaN loadings, the rest are fitted",
                   bool(np.all(np.isnan(pca_decompose(x0)["loadings"][:, 7]))
                        and np.isfinite(np.delete(pca_decompose(x0)["loadings"], 7, axis=1)).all()),
                   ""))
    return checks


def section_c() -> list[Check]:
    from meanap.pipeline.nmf import cal_nmf
    from meanap.pipeline.plotting_components import (
        nmf_component_set, pca_component_set, plot_activity_components,
    )

    checks: list[Check] = []
    xy, groups = _layout_groups()
    st, sc, dur = _assembly_recording(np.random.default_rng(0), groups)
    x = binned_spike_counts(st, dur, 10.0, 12500.0)
    m = cal_pca(st, sc, dur, 10.0, 12500.0, rng=np.random.default_rng(1))
    m.update(cal_nmf(st, sc, dur, 10.0, 12500.0, rng=np.random.default_rng(1),
                     plateau_gain=0.005))
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        pca = pca_component_set(x, m, "correlation")
        nmf = nmf_component_set(x, sc > 1, m, seed=3)
        for name, comp, coords in (("PCA_components", pca, xy), ("nNMF", nmf, xy), ("PCA_bars", pca, None)):
            ok = plot_activity_components(x, 0.1, comp, tmp / f"{name}.png", coords=coords)
            checks.append((f"{name} is drawn", ok and (tmp / f"{name}.png").stat().st_size > 20000,
                           ""))
        empty = pca_component_set(np.zeros((50, 4)), {}, "correlation")
        checks.append(("nothing to decompose draws nothing",
                       not plot_activity_components(np.zeros((50, 4)), 0.1, empty,
                                                    tmp / "none.png")
                       and not (tmp / "none.png").exists(), ""))
    checks.append(("the NMF figure fits three components, non-negative, unit length",
                   nmf.loadings.shape == (3, 64) and np.nanmin(nmf.loadings) >= 0
                   and np.allclose(np.nansum(nmf.loadings ** 2, axis=1), 1), ""))
    found = [int(np.argmax([np.nansum(nmf.loadings[i, g] ** 2) for g in groups]))
             for i in range(3)]
    purity = [float(np.nansum(nmf.loadings[i, groups[found[i]]] ** 2)) for i in range(3)]
    checks.append(("each NMF component is one planted assembly",
                   sorted(found) == [0, 1, 2] and min(purity) > 0.9,
                   f"{found} {np.round(purity, 2)}"))
    checks.append(("no NMF metrics, no NMF figure",
                   nmf_component_set(x, sc > 1, {}, seed=3) is None, ""))
    return checks


def _seed_step4_inputs(root: Path, recs: list[str]) -> None:
    """Spike trains with three regional assemblies, and an adjacency to match."""
    from meanap.pipeline.atomic import atomic_savez
    from meanap.pipeline.channel_layout import get_coords_from_layout
    from meanap.pipeline.io import save_spike_times_npz

    channels, _ = get_coords_from_layout("Axion64")
    _, groups = _layout_groups()
    for i, rec in enumerate(recs):
        rng = np.random.default_rng(50 + i)
        st, _, dur = _assembly_recording(rng, groups, duration_s=120.0, n_events=(60, 40, 30))
        save_spike_times_npz(
            root / "1_SpikeDetection" / "1A_SpikeDetectedData" / f"{rec}_spikes.npz",
            {ch: {"bior1p5": t} for ch, t in enumerate(st)}, channels, 12500.0, duration_s=dur)
        adj = np.zeros((64, 64))
        for g in groups:
            adj[np.ix_(g, g)] = rng.uniform(0.3, 0.9, (len(g), len(g)))
        adj = (adj + adj.T) / 2
        np.fill_diagonal(adj, 0)
        atomic_savez(root / "ExperimentMatFiles" / f"{rec}_adjM.npz", channels=channels,
                     adjM25mslag=adj, adjM50mslag=adj)


def section_d() -> list[Check]:
    import pandas as pd

    from meanap.pipeline.output_folders import create_output_folders
    from meanap.pipeline.runner import run_pipeline

    recs = ["rec_A", "rec_B"]
    checks: list[Check] = []
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        pd.DataFrame([{"Recording Filename": r, "DIV group": 14, "Genotype": "WT"}
                      for r in recs]).to_csv(tmp / "recs.csv", index=False)

        def run(name: str, **kw) -> tuple[dict, Path]:
            root = create_output_folders(tmp, name, ["WT"])
            _seed_step4_inputs(root, recs)
            p = Params(output_data_folder=str(tmp), output_data_folder_name=name,
                       spreadsheet_file_name=str(tmp / "recs.csv"),
                       spreadsheet_range="2:100", raw_data=str(tmp / "no-raw"),
                       start_analysis_step=4, stop_analysis_step=4,
                       func_con_lag_val=[25, 50], channel_layout="Axion64",
                       random_seed=5, recording_workers=1, compute_eff_rank=False)
            for k, v in kw.items():
                setattr(p, k, v)
            out = run_pipeline(p, log=lambda m: None)
            return json.load(open(out / "4_NetworkActivity" / "netmet_results.json")), out

        on, on_root = run("On")
        off, off_root = run("Off", compute_pca=False)
        cov, _ = run("Cov", pca_method="covariance", compute_nmf=False)

        m = on["rec_A"]["25mslag"]
        checks.append(("the PCA metrics are in the results",
                       set(PCA_SCALARS) | {"pca_var_explained", "pcaRandVarExplained"} <= set(m),
                       str(sorted(k for k in m if "pca" in k.lower()))))
        checks.append(("three regional assemblies → three components, in both recordings",
                       [on[r]["25mslag"]["num_pca_components"] for r in recs] == [3, 3],
                       str([on[r]["25mslag"]["num_pca_components"] for r in recs])))
        checks.append(("every lag carries the same values (PCA does not depend on the lag)",
                       all(on["rec_A"]["25mslag"][k] == on["rec_A"]["50mslag"][k]
                           for k in PCA_SCALARS), ""))
        checks.append(("pca_method reaches the computation",
                       cov["rec_A"]["25mslag"]["pcaVarExplainedPC1"] != m["pcaVarExplainedPC1"],
                       ""))

        net = on_root / "4_NetworkActivity"
        rec_csv = pd.read_csv(net / "NetworkActivity_RecordingLevel.csv")
        node_csv = pd.read_csv(net / "NetworkActivity_NodeLevel.csv")
        checks.append(("the recording CSV has a column per PCA metric",
                       set(PCA_SCALARS) <= set(rec_csv.columns), ""))
        checks.append(("the per-component curves are in neither CSV",
                       not {"pca_var_explained", "pcaRandVarExplained"}
                       & (set(rec_csv.columns) | set(node_csv.columns)), ""))

        rec_dir = net / "4A_IndividualNetworkAnalysis" / "WT" / "rec_A"
        checks.append(("PCA_components and nNMF are in the recording's folder",
                       (rec_dir / "PCA_components.png").is_file() and (rec_dir / "nNMF.png").is_file(),
                       str(sorted(p.name for p in rec_dir.iterdir()))))
        checks.append(("and in no lag folder",
                       not list(rec_dir.glob("*/PCA_components.png")) + list(rec_dir.glob("*/nNMF.png")), ""))
        group_figs = [p.name for p in (net / "4B_GroupComparisons").rglob("*PCA*")]
        checks.append(("the group comparisons draw the PCA metrics", len(group_figs) >= 5,
                       str(len(group_figs))))

        off_m = off["rec_A"]["25mslag"]
        off_dir = off_root / "4_NetworkActivity" / "4A_IndividualNetworkAnalysis" / "WT" / "rec_A"
        checks.append(("switched off: no PCA fields, no PCA_components figure, nNMF still drawn",
                       not [k for k in off_m if "pca" in k.lower()]
                       and not (off_dir / "PCA_components.png").exists()
                       and (off_dir / "nNMF.png").is_file(), ""))
        moved = [k for k in off_m if json.dumps(off_m[k]) != json.dumps(m.get(k))]
        checks.append(("switching PCA off moves no other metric (NMF included)", not moved,
                       str(moved)))

        from meanap.pipeline.report import describe_plot
        checks.append(("the report describes both figures",
                       all(describe_plot(f"{n}.png") is not None for n in ("PCA_components", "nNMF")), ""))
    return checks


def section_e() -> list[Check]:
    from meanap.catnap.pipeline import run_catnap_pipeline
    from meanap.catnap.store import load_recording_state
    from meanap.pipeline.output_folders import create_output_folders
    from meanap.pipeline.spreadsheet import RecordingInfo
    from test_spatiotemporal import _write_spatial_suite2p

    checks: list[Check] = []
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        recs = []
        for i in range(2):
            name = f"CULT{i:02d}_DIV14"
            _write_spatial_suite2p(tmp / "raw" / name / "suite2p" / "plane0", 200 + i)
            recs.append(RecordingInfo(filename=name, div=14.0, group="WT"))

        def run(name: str, activity: str, **kw) -> tuple[dict, Path]:
            out = create_output_folders(tmp, name, ["WT"])
            p = Params(suite2p_mode=True, raw_data=str(tmp / "raw"),
                       twop_activity=activity, twop_activities=(activity,),
                       func_con_lag_val=[500], prob_thresh_rep_num=8,
                       min_number_of_nodes_to_cal_net_met=4, num_2p_traces=0,
                       twop_network_background=False, random_seed=7, recording_workers=1)
            for k, v in kw.items():
                setattr(p, k, v)
            run_catnap_pipeline(p, recs, out, lambda m: None)
            return json.load(open(out / "4_NetworkActivity" / "netmet_results.json")), out

        on, on_root = run("F_on", "F")
        off, off_root = run("F_off", "F", compute_pca=False)
        pk, pk_root = run("Peaks", "peaks")

        name = recs[0].filename
        m = on[name]["500mslag"]
        checks.append(("CAT-NAP results carry the PCA metrics", set(PCA_SCALARS) <= set(m), ""))
        checks.append(("distance-correlated cells give at least one component",
                       m["num_pca_components"] >= 1, str(m["num_pca_components"])))
        fig = ("4_NetworkActivity", "4A_IndividualNetworkAnalysis", "WT", name, "PCA_components.png")
        checks.append(("PCA_components is drawn for a continuous measure",
                       on_root.joinpath(*fig).is_file(), ""))
        checks.append(("and for peaks", pk_root.joinpath(*fig).is_file()
                       and set(PCA_SCALARS) <= set(pk[name]["500mslag"]), ""))
        off_m = off[name]["500mslag"]
        moved = [k for k in off_m if json.dumps(off_m[k]) != json.dumps(m.get(k))]
        checks.append(("switched off: no fields, no figure, nothing else moved",
                       not [k for k in off_m if "pca" in k.lower()]
                       and not off_root.joinpath(*fig).exists() and not moved, str(moved)))
        from meanap.catnap.pipeline import ADJM_SUBDIR, CATNAP_SUFFIX
        state = load_recording_state(
            on_root / ADJM_SUBDIR / f"{name}{CATNAP_SUFFIX}", tmp)[0]
        checks.append(("the metrics round-trip through the state a resumed run reads",
                       state.lag_independent.get("num_pca_components") == m["num_pca_components"],
                       str(state.lag_independent.get("num_pca_components"))))
    return checks


def section_f() -> list[Check]:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtWidgets import QApplication

    from meanap.gui.panels.connectivity import ConnectivityPanel

    app = QApplication.instance() or QApplication([])  # noqa: F841
    fields = ("compute_pca", "pca_method")
    checks: list[Check] = [("PCA is on by default, on the correlation matrix",
                            Params().compute_pca and Params().pca_method == "correlation", "")]
    for label, values in [("defaults", Params()),
                          ("non-defaults", Params(compute_pca=False, pca_method="covariance"))]:
        panel = ConnectivityPanel()
        panel.load(values)
        out = Params()
        panel.save(out)
        got = tuple(getattr(out, f) for f in fields)
        want = tuple(getattr(values, f) for f in fields)
        checks.append((f"GUI round trip keeps the {label}", got == want, f"{got} vs {want}"))
    panel = ConnectivityPanel()
    panel.set_pipeline("catnap")
    checks.append(("both stay live in CAT-NAP mode (both pipelines read them)",
                   panel.compute_pca.isEnabled() and panel.pca_method.isEnabled(), ""))
    return checks


def main() -> int:
    total_pass = total = 0
    for title, fn in [
        ("A. PCA metrics", section_a),
        ("B. Components", section_b),
        ("C. Components figures", section_c),
        ("D. Step 4 pipeline run (Axion64)", section_d),
        ("E. CAT-NAP pipeline run", section_e),
        ("F. GUI settings", section_f),
    ]:
        p, t = _report(title, fn())
        total_pass += p
        total += t
    print(f"\nTOTAL: {total_pass}/{total} passed")
    return 0 if total_pass == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
