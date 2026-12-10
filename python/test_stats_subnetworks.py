"""Cell-type sub-networks: the null has to be right before any result means anything.

Each test plants (or withholds) a structure in a synthetic network and checks
the statistic reads it correctly:

* same-type preference planted -> positive segregation;
* labels independent of the network -> z ~ N(0, 1), p uniform;
* a type that clusters in space, weights that fall with distance, no
  preference -> the plain score is fooled, the distance-corrected one is not.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from meanap.stats import subnetworks as sn


def _random_weights(n, rng, density=0.6):
    w = rng.random((n, n)) * (rng.random((n, n)) < density)
    w = np.triu(w, 1)
    return w + w.T


def test_planted_preference_is_detected():
    rng = np.random.default_rng(1)
    n = 60
    positive = np.arange(n) < 25
    w = _random_weights(n, rng)
    same = positive[:, None] == positive[None, :]
    w = np.where(same, w * 1.5, w)          # same-type pairs 50% stronger
    np.fill_diagonal(w, 0)
    stats = sn.recording_statistics(w, positive, n_permutations=500, rng=rng).set_index("Statistic")
    assert stats.loc["segregation", "Z"] > 4
    assert stats.loc["segregation", "P"] < 0.01
    assert stats.loc["within_pos", "Observed"] > stats.loc["between", "Observed"]


def test_null_is_calibrated_when_labels_are_random():
    rng = np.random.default_rng(2)
    zs, ps = [], []
    for _ in range(150):
        n = int(rng.integers(30, 70))
        w = _random_weights(n, rng)
        positive = rng.random(n) < rng.uniform(0.3, 0.7)
        if positive.sum() < 5 or (~positive).sum() < 5:
            continue
        s = sn.recording_statistics(w, positive, n_permutations=300, rng=rng).set_index("Statistic")
        zs.append(s.loc["segregation", "Z"])
        ps.append(s.loc["segregation", "P"])
    zs, ps = np.array(zs), np.array(ps)
    assert abs(zs.mean()) < 0.25
    assert 0.75 < zs.std() < 1.25
    assert np.mean(ps < 0.05) < 0.1


def test_distance_correction_removes_spatial_clustering_of_a_type():
    rng = np.random.default_rng(4)
    z_raw, z_adj = [], []
    for _ in range(20):
        n = 70
        coords = rng.random((n, 2)) * 100
        # positive cells on the left half: the type clusters in space
        positive = coords[:, 0] < 50
        d = np.linalg.norm(coords[:, None] - coords[None, :], axis=-1)
        w = np.exp(-d / 20) * rng.uniform(0.5, 1.5, (n, n))
        w = np.triu(w, 1)
        w = w + w.T
        s = sn.recording_statistics(w, positive, coords, n_permutations=300, rng=rng).set_index("Statistic")
        z_raw.append(s.loc["segregation", "Z"])
        z_adj.append(s.loc["segregation_distadj", "Z"])
    assert np.mean(z_raw) > 3
    assert abs(np.mean(z_adj)) < 1.5 and np.mean(z_adj) < np.mean(z_raw) / 3


def test_a_type_that_is_only_more_connected_is_not_called_segregated():
    # w_ij = s_i s_j: positive cells are twice as strong but have no
    # preference for each other. The uncorrected score is fooled
    # ((s+ - s-)^2 / 2 > 0); the strength-corrected one must not be.
    rng = np.random.default_rng(7)
    z_raw, z = [], []
    for _ in range(20):
        n = 60
        positive = rng.random(n) < 0.4
        s = np.where(positive, 2.0, 1.0) * rng.uniform(0.7, 1.3, n)
        w = np.outer(s, s) * rng.uniform(0.8, 1.2, (n, n))
        w = np.triu(w, 1)
        w = w + w.T
        st = sn.recording_statistics(w, positive, n_permutations=300, rng=rng).set_index("Statistic")
        z_raw.append(st.loc["segregation_raw", "Z"])
        z.append(st.loc["segregation", "Z"])
    assert np.mean(z_raw) > 3
    assert abs(np.mean(z)) < 0.6


def test_block_means_match_a_direct_count():
    rng = np.random.default_rng(5)
    w = _random_weights(15, rng)
    x = rng.random(15) < 0.4
    got = sn.edge_mix(w, x)
    iu = np.triu_indices(15, 1)
    a, b, v = x[iu[0]], x[iu[1]], w[iu]
    assert np.isclose(got["within_pos"][0], v[a & b].mean())
    assert np.isclose(got["within_neg"][0], v[~a & ~b].mean())
    assert np.isclose(got["between"][0], v[a != b].mean())


def test_effects_find_a_group_that_segregates_and_one_that_does_not():
    rng = np.random.default_rng(6)
    rows = []
    for grp, shift in (("WT", 0.0), ("KO", 2.0)):
        for c in range(8):
            for div in (14, 21):
                rows.append({"FileName": f"{grp}_{c}_{div}", "Marker": "PV",
                             "Grp": grp, "DIV": div, "Culture": f"{grp}_{c}",
                             "Statistic": "segregation", "Observed": 0.1,
                             "NullMean": 0.0, "Z": rng.normal(shift, 1)})
    eff = sn.subnetwork_effects(pd.DataFrame(rows), group_order=["WT", "KO"])
    pooled = eff[eff["Scope"] == "pooled"].set_index(["Group", "Contrast"])
    assert pooled.loc[("WT", "vs shuffle"), "PValue"] > 0.01
    assert pooled.loc[("KO", "vs shuffle"), "PValue"] < 0.01
    assert pooled.loc[("KO", "KO vs WT"), "Estimate"] > 1
    assert {"DIV 14", "DIV 21"} <= set(eff["Scope"])


def test_markers_need_both_states_in_enough_networks():
    calls = pd.DataFrame({
        "FileName": np.repeat([f"r{i}" for i in range(4)], 12),
        "Channel": np.tile(np.arange(1, 13), 4),
        "celltype_Mecp2": np.tile(["+"] * 6 + ["-"] * 6, 4),
        "celltype_SST": np.tile(["+"] * 1 + ["-"] * 11, 4),   # too few positives
        "celltype_NeuN": np.tile(["+"] * 11 + ["-"], 4),
    })
    nodes = calls[["FileName", "Channel"]]
    assert sn.markers_to_analyse(calls, nodes) == ["Mecp2"]
    # NeuN- cells leave the other markers' pools: Mecp2 loses one negative.
    state = sn._states(calls, "Mecp2")
    assert state.isna().sum() == 4


def test_marker_figure_draws_and_refuses_too_few_cells(tmp_path):
    from meanap.catnap.subnetwork_plotting import plot_marker_subnetworks

    rng = np.random.default_rng(8)
    n = 40
    w = _random_weights(n, rng, density=0.9)
    coords = rng.random((n, 2)) * 100
    labelled = np.ones(n, bool)
    labelled[:3] = False
    positive = rng.random(n) < 0.5
    out = plot_marker_subnetworks(w, coords, positive, labelled,
                                  tmp_path / "fig.png", marker="Mecp2")
    assert out is not None and out.exists() and out.stat().st_size > 10_000
    # One positive cell: no sub-network to draw.
    few = np.zeros(n, bool)
    few[5] = True
    assert plot_marker_subnetworks(w, coords, few, labelled, tmp_path / "none.png",
                                   marker="Mecp2") is None


def _suite_params():
    from meanap.params import Params

    # Quick settings: the test is about the reference, not the null models.
    return Params(min_activity_level=0.0, min_number_of_nodes_to_cal_net_met=3)


def test_metric_suite_ignores_size_and_finds_a_stronger_type():
    from meanap.stats.subnetwork_suite import recording_suite

    rng = np.random.default_rng(9)
    n = 36
    counts, dur = np.full(n, 50.0), 100.0
    pos, neg = np.arange(10), np.arange(10, n)       # 10 vs 26 cells
    plain = _random_weights(n, rng, density=0.5)
    t = recording_suite(plain, pos, neg, counts, dur, _suite_params(), n_null=12,
                        rng=rng).set_index(["Metric", "CellType"])
    # The sizes differ, so raw values do; against same-size shuffles they don't.
    assert abs(t.loc[("aN", "+ minus -"), "Observed"]) >= 10
    assert abs(t.loc[("NSmean", "+ minus -"), "Z"]) < 2.5

    strong = plain.copy()
    strong[np.ix_(pos, pos)] = np.minimum(strong[np.ix_(pos, pos)] * 3 + 0.3, 1.0)
    np.fill_diagonal(strong, 0)
    t = recording_suite(strong, pos, neg, counts, dur, _suite_params(), n_null=12,
                        rng=rng).set_index(["Metric", "CellType"])
    assert t.loc[("Eglob", "+"), "Z"] > 2
    assert t.loc[("Eglob", "+ minus -"), "Z"] > 2


def test_normalised_pc_is_added_only_when_asked_for():
    from meanap.stats.subnetwork_suite import pc_norm_cost, recording_suite

    rng = np.random.default_rng(10)
    n = 24
    w = _random_weights(n, rng, density=0.6)
    pos, neg = np.arange(8), np.arange(8, n)
    counts, dur = np.full(n, 50.0), 100.0
    plain = recording_suite(w, pos, neg, counts, dur, _suite_params(), n_null=3, rng=rng)
    assert "PCmean" not in set(plain["Metric"])
    with_pc = recording_suite(w, pos, neg, counts, dur, _suite_params(), n_null=3,
                              pc_nulls=5, rng=rng).set_index(["Metric", "CellType"])
    for side in ("+", "-"):
        value = with_pc.loc[("PCmean", side), "Observed"]
        assert 0 <= value <= 1
    assert np.isclose(with_pc.loc[("PCmean", "+ minus -"), "Observed"],
                      with_pc.loc[("PCmean", "+"), "Observed"]
                      - with_pc.loc[("PCmean", "-"), "Observed"])
    assert pc_norm_cost(20, 20) == 840


def test_recording_markers_are_those_with_figures_at_any_lag(monkeypatch):
    from meanap.pipeline import render

    by_lag = {10: {"PV": None}, 25: {"PV": None, "Mecp2": None}, 50: {}}
    monkeypatch.setattr(render, "_marker_labels", lambda ctx, rec, lag: by_lag[lag])
    assert render.recording_markers(None, "rec", [10, 25, 50]) == ["Mecp2", "PV"]
    assert render.recording_markers(None, "rec", [50]) == []
    assert render.recording_markers(None, "rec", []) == []


def test_overlay_figure_draws_and_refuses_too_few_cells(tmp_path):
    from meanap.catnap.subnetwork_plotting import plot_marker_overlay

    rng = np.random.default_rng(9)
    n = 40
    w = _random_weights(n, rng, density=0.9)
    coords = rng.random((n, 2)) * 100
    labelled = np.ones(n, bool)
    labelled[:3] = False
    positive = rng.random(n) < 0.5
    values = rng.random(n)
    values[4] = np.nan                       # a cell with no value is still placed
    out = plot_marker_overlay(w, coords, positive, labelled, values,
                              tmp_path / "fig.png", marker="PV", metric="PC",
                              metric_label="Participation coefficient")
    assert out is not None and out.exists() and out.stat().st_size > 10_000
    few = np.zeros(n, bool)
    few[5] = True
    assert plot_marker_overlay(w, coords, few, labelled, values, tmp_path / "none.png",
                               marker="PV", metric="PC", metric_label="PC") is None


def test_overlay_and_type_network_figures_sort_under_their_own_headings():
    from meanap.pipeline import render

    assert render.celltype_network_group("8_CellTypeOverlay_PV__ND") == "PV+ and PV- overlaid"
    assert render.celltype_network_group("7_CellTypeNetwork_PV_neg__2_MEA_NetworkPlot") \
        == "PV- network"
    assert render.celltype_network_group("6_Subnetworks_PV") is None


def test_side_by_side_type_networks_share_their_scales(monkeypatch):
    from meanap.pipeline import render

    # A small + network and a larger - one, whose values do not overlap.
    networks = {"+": {"ND": np.array([2.0, 6.0]), "aveControl": np.array([1.30, 1.41])},
                "-": {"ND": np.array([11.0, 33.0]), "aveControl": np.array([1.00, 1.20])}}
    monkeypatch.setattr(render, "_celltype_network",
                        lambda ctx, rec, lag, marker, sign: (np.arange(2), networks[sign]))
    bounds = render._celltype_shared_bounds(None, "rec", 1000, "PV")
    assert bounds["ND"] == (2.0, 33.0)
    assert bounds["aveControl"] == (1.00, 1.41)
    # A metric neither network has leaves that scale to the figure.
    assert bounds["Eloc"] is None
