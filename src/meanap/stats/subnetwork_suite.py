"""The MEA-NAP network metrics on each cell type's own network (5H4, 5H5).

For every recording and marker, the network metrics step 4 computes on the
whole network (density, degree, efficiency, clustering, small-worldness,
modularity, participation, controllability) are computed again on the
``marker+`` cells' induced network and on the ``marker-`` cells'.

Almost all of them change with how many cells a network has, and the two
types rarely come in equal numbers, so a raw ``+`` vs ``-`` difference can be
group size and nothing else. Each value therefore comes with a same-size
reference: the labels are shuffled among the same labelled cells (which keeps
both group sizes), the metrics recomputed, and the observed value reported as
a z against those shuffles. The difference ``+ minus -`` gets the same
treatment, so its z asks whether the two types' networks differ by more than
two random cell sets of their sizes would.

The metrics take up to a few seconds per network, so the reference uses far
fewer shuffles than the 5H1 statistics do (20 by default): enough to separate
a real difference from a size effect, not to resolve small p-values. The
normalised participation coefficient, which needs null networks of its own
for every network it scores, is optional and off by default; see
:data:`SUITE_METRICS` and :func:`pc_norm_cost`.
"""

from __future__ import annotations

import warnings
from pathlib import Path

import numpy as np
import pandas as pd

from meanap.pipeline.rng import make_rng

__all__ = ["SUITE_METRICS", "OPTIONAL_METRICS", "SIDES", "metric_label", "recording_suite",
           "suite_table", "suite_effects", "DEFAULT_NULL", "DEFAULT_PC_NULLS",
           "pc_norm_cost"]

#: Shuffles per recording and marker.
DEFAULT_NULL = 20

#: Null networks per network for the optional normalised participation
#: coefficient. Fewer than step 4's 100: the suite uses only each network's
#: mean, whose Monte Carlo error at 20 nulls (SD <= 0.0025 on networks of
#: 50-460 cells) is a small fraction of the spread between cells (0.14-0.20).
#: Per-cell values need more; step 4's 100 gives per-cell SD 0.003-0.006.
DEFAULT_PC_NULLS = 20

#: Step-4 recording-level metric -> label, computed the way step 4 computes
#: them. Mean local efficiency is left out, being too slow to repeat for every
#: shuffle on a network of hundreds of cells (they can pass 500): ~1 minute on a
#: 437-cell network, 40 times over. Small-worldness stays: its two null
#: networks take well under a second even at 400+ cells.
#:
#: The normalised participation coefficient (``PCmean``) is in
#: :data:`OPTIONAL_METRICS`: computed only when asked for, being the one
#: metric whose cost scales with a second count, its null networks.
#:
#: The viewer's per-cell-type figures still draw all of them for one network.
SUITE_METRICS = {
    "aN": "Cells in the network",
    "Dens": "Density",
    "NDmean": "Mean node degree",
    "NSmean": "Mean node strength",
    "sigEdgesMean": "Mean edge weight",
    "Eglob": "Global efficiency",
    "CC_rawMean": "Clustering coefficient",
    "PL_raw": "Path length",
    "CC": "Normalised clustering",
    "PL": "Normalised path length",
    "SW": "Small-worldness (SW)",
    "SWw": "Small-worldness (SWw)",
    "Q": "Modularity (Q)",
    "nMod": "Number of modules",
    "PC_rawMean": "Mean participation coefficient (raw)",
    "PCmean": "Mean participation coefficient (normalised)",
    "aveControlMean": "Mean average controllability",
    "modalControlMean": "Mean modal controllability",
}

#: Metrics of :data:`SUITE_METRICS` computed only on request.
OPTIONAL_METRICS = ("PCmean",)

#: Which network a row describes. The difference is ``+`` minus ``-``.
SIDES = ("+", "-", "+ minus -")


def metric_label(metric: str) -> str:
    return SUITE_METRICS.get(metric, metric)


def pc_norm_cost(n_shuffles: int, n_nulls: int) -> int:
    """Null networks the normalised participation coefficient builds per
    recording and marker: both types' networks, observed and every shuffle.

    The running time is this count times the time of one null network, which
    grows faster than the network's edge count. On one core, one takes ~0.1 s
    at 131 cells and 66% density, ~1.2 s at 445 cells and 38% density, and
    ~9 s at 460 cells fully connected.
    """
    return 2 * (n_shuffles + 1) * n_nulls


def network_metrics(sub: np.ndarray, rng: np.random.Generator,
                    pc_nulls: int = 0) -> dict[str, float]:
    """:data:`SUITE_METRICS` of one weighted network, as step 4 computes them.

    *sub* is the network's adjacency (negative and missing weights count as
    absent); cells with no connection inside it are dropped first, as step 4
    drops them. ``PCmean``, the normalised participation coefficient, is
    computed only with *pc_nulls* > 0, against that many null networks.
    """
    from meanap.pipeline import network_metrics as nm
    from meanap.pipeline.modularity import mod_consensus_cluster_iterate

    sub = np.nan_to_num(np.asarray(sub, dtype=float))
    sub[sub < 0] = 0
    np.fill_diagonal(sub, 0)
    keep = sub.sum(axis=0) != 0
    sub = sub[np.ix_(keep, keep)]
    n = len(sub)
    out = dict.fromkeys(_metric_keys(pc_nulls), np.nan)
    out["aN"] = float(n)
    if n < 3:
        return out
    with warnings.catch_warnings(), np.errstate(divide="ignore", invalid="ignore"):
        warnings.simplefilter("ignore")
        nd, _mew = nm.find_node_deg_edge_weight(sub, exclude_zeros=True)
        out["Dens"] = float(nm.density_und(sub))
        out["NDmean"] = float(np.nanmean(nd))
        out["NSmean"] = float(np.nanmean(nm.strengths_und(sub)))
        sig = sub[sub > 0]
        out["sigEdgesMean"] = float(sig.mean()) if sig.size else np.nan
        out["CC_rawMean"] = float(np.mean(nm.clustering_coef_wu(sub)))
        dist = nm.distance_wei(nm.weight_conversion_lengths(sub))
        out["PL_raw"] = float(nm.charpath(dist)[0])
        out["Eglob"] = float(nm.efficiency_wei_global(sub))
        # Step 4's small-worldness: a lattice and a random null of this network
        # (only for more than three cells, as step 4 requires).
        if n > 3:
            from scipy.spatial.distance import pdist, squareform

            from meanap.pipeline.null_models import latmio_und_v2, randmio_und_v2

            lattice = latmio_und_v2(sub, 10000, squareform(pdist(sub)), rng=rng)
            random_net = randmio_und_v2(sub, 5000, rng=rng)
            sw, sww, cc, pl = nm.small_worldness_rl_wu(sub, random_net, lattice)
            out.update(SW=float(sw), SWw=float(sww), CC=float(cc), PL=float(pl))
        ci, q, _ = mod_consensus_cluster_iterate(sub, threshold=0.4, rep_num=50, rng=rng)
        out["Q"] = float(q)
        out["nMod"] = float(np.max(ci))
        out["PC_rawMean"] = float(np.mean(nm.participation_coef(sub, ci)))
        if pc_nulls > 0:
            pc_norm = nm.participation_coef_norm(sub, ci, n_iter=pc_nulls, rng=rng)[0]
            out["PCmean"] = float(np.mean(pc_norm))
        out["aveControlMean"] = float(np.mean(nm.average_controllability(sub)))
        out["modalControlMean"] = float(np.mean(nm.modal_controllability(sub)))
    return out


def _metric_keys(pc_nulls: int) -> list[str]:
    return [m for m in SUITE_METRICS if pc_nulls > 0 or m not in OPTIONAL_METRICS]


def _metrics(adj, idx, spike_counts, duration_s, params, rng, pc_nulls=0) -> dict[str, float]:
    # The cells are already the network's (they passed step 4's activity
    # filter), so spike counts and params are not needed again here.
    return network_metrics(adj[np.ix_(idx, idx)], rng, pc_nulls)


def _pair(adj, pos_idx, neg_idx, spike_counts, duration_s, params, rng, pc_nulls=0) -> dict:
    pos = _metrics(adj, pos_idx, spike_counts, duration_s, params, rng, pc_nulls)
    neg = _metrics(adj, neg_idx, spike_counts, duration_s, params, rng, pc_nulls)
    return {"+": pos, "-": neg,
            "+ minus -": {k: pos[k] - neg[k] for k in _metric_keys(pc_nulls)}}


def recording_suite(adj, positive_idx, negative_idx, spike_counts, duration_s, params,
                    *, n_null: int = DEFAULT_NULL, pc_nulls: int = 0,
                    rng: np.random.Generator | None = None) -> pd.DataFrame:
    """One recording and marker: every metric on each type's network, with its
    size-matched reference.

    *adj* covers all of the recording's cells and *positive_idx* /
    *negative_idx* index into it. Returns one row per side and metric:
    ``Observed``, ``NullMean``, ``NullSD``, ``Z`` and a two-sided empirical
    ``P`` over the *n_null* shuffles. With *pc_nulls* > 0 the normalised
    participation coefficient is included, each network's against that many
    null networks (see :func:`pc_norm_cost`).
    """
    rng = rng if rng is not None else np.random.default_rng()
    adj = np.nan_to_num(np.asarray(adj, dtype=float))
    pos_idx = np.asarray(positive_idx, dtype=int)
    neg_idx = np.asarray(negative_idx, dtype=int)
    observed = _pair(adj, pos_idx, neg_idx, spike_counts, duration_s, params, rng, pc_nulls)
    metrics = _metric_keys(pc_nulls)
    pool = np.concatenate([pos_idx, neg_idx])
    k = len(pos_idx)
    null = {s: {m: [] for m in metrics} for s in SIDES}
    for _ in range(n_null):
        perm = rng.permutation(pool)
        drawn = _pair(adj, np.sort(perm[:k]), np.sort(perm[k:]), spike_counts,
                      duration_s, params, rng, pc_nulls)
        for s in SIDES:
            for m in metrics:
                null[s][m].append(drawn[s][m])
    rows = []
    for s in SIDES:
        for m in metrics:
            obs = observed[s][m]
            vals = np.asarray(null[s][m], dtype=float)
            vals = vals[np.isfinite(vals)]
            mean = float(vals.mean()) if vals.size else np.nan
            sd = float(vals.std(ddof=1)) if vals.size > 1 else np.nan
            z = (obs - mean) / sd if np.isfinite(obs) and sd and sd > 0 else np.nan
            p = (float((np.sum(np.abs(vals - mean) >= abs(obs - mean)) + 1)
                       / (vals.size + 1)) if np.isfinite(obs) and vals.size else np.nan)
            rows.append({"CellType": s, "Metric": m, "Observed": obs, "NullMean": mean,
                         "NullSD": sd, "Z": z, "P": p, "NNull": int(vals.size)})
    return pd.DataFrame(rows)


def _one_recording(name: str, path: Path, lag, active: np.ndarray,
                   states: dict[str, dict[int, str]], params, n_null: int,
                   min_cells: int, seed: int, pc_nulls: int = 0) -> list[dict]:
    from meanap.stats.subnetworks import _adjacency

    try:  # one process per recording already: no nested thread pools
        import numba

        numba.set_num_threads(1)
    except Exception:
        pass
    adj, channels, _coords = _adjacency(path, lag)
    if adj is None or channels is None:
        return []
    spike_counts, duration_s = _activity(path, len(channels))
    active = np.asarray(active, dtype=int)
    active = active[(active >= 0) & (active < len(channels))]
    rows = []
    for marker, by_channel in states.items():
        state = np.array([by_channel.get(int(c)) for c in channels[active]], dtype=object)
        pos_idx = active[state == "+"]
        neg_idx = active[state == "-"]
        if len(pos_idx) < min_cells or len(neg_idx) < min_cells:
            continue
        rng = make_rng(seed, "stats-subnetwork-suite", name, marker, str(lag))
        table = recording_suite(adj, pos_idx, neg_idx, spike_counts, duration_s,
                                params, n_null=n_null, pc_nulls=pc_nulls, rng=rng)
        table.insert(0, "FileName", name)
        table.insert(1, "Marker", marker)
        table.insert(2, "NPositive", int(len(pos_idx)))
        table.insert(3, "NNegative", int(len(neg_idx)))
        rows.extend(table.to_dict("records"))
    return rows


def _activity(path: Path, n: int) -> tuple[np.ndarray, float]:
    """Spike (event) counts and duration, for the metric step's activity filter.

    A file without them gets counts of one over a second: the cells are already
    the network's, so the filter should keep every one of them.
    """
    if path.suffix == ".npz":
        with np.load(path, allow_pickle=True) as data:
            if "spike_counts" in data.files and "duration_s" in data.files:
                return (np.asarray(data["spike_counts"], dtype=float).ravel(),
                        float(np.asarray(data["duration_s"]).ravel()[0]))
    return np.ones(n), 1.0


def suite_table(root: Path | str, calls: pd.DataFrame, nodes: pd.DataFrame,
                markers: list[str], params, *, lag=None, activity=None,
                n_null: int = DEFAULT_NULL, pc_nulls: int = 0, min_cells: int = 5,
                seed: int = 0, n_jobs: int = -1, log=None) -> pd.DataFrame:
    """:func:`recording_suite` over every labelled recording of a run, in parallel."""
    from joblib import Parallel, delayed

    from meanap.stats.density_sweep import _adjacency_files
    from meanap.stats.subnetworks import _states

    if lag is not None and "Lag" in nodes.columns:
        nodes = nodes[nodes["Lag"].astype(str) == str(lag)]
    if activity is not None and "ActivityType" in nodes.columns:
        nodes = nodes[nodes["ActivityType"] == activity]
    active = {f: g["activeChannelIndex"].to_numpy(dtype=int)
              for f, g in nodes.groupby("FileName", sort=False)}
    states_by_rec: dict[str, dict[str, dict[int, str]]] = {}
    for marker in markers:
        part = calls.assign(State=_states(calls, marker)).dropna(subset=["State"])
        for f, g in part.groupby("FileName", sort=False):
            states_by_rec.setdefault(f, {})[marker] = dict(
                zip(g["Channel"].astype(int), g["State"]))
    files = [(n, p) for n, p in _adjacency_files(Path(root))
             if n in active and n in states_by_rec]
    if log is not None:
        log(f"    network metrics per cell type: {len(files)} recordings, "
            f"{n_null} same-size shuffles each")
        if pc_nulls > 0:
            log(f"    normalised participation coefficient: {pc_nulls} null networks "
                f"per network, {pc_norm_cost(n_null, pc_nulls)} per recording and marker")
    results = Parallel(n_jobs=n_jobs, prefer="processes")(
        delayed(_one_recording)(name, path, lag, active[name], states_by_rec[name],
                                params, n_null, min_cells, seed, pc_nulls)
        for name, path in files)
    table = pd.DataFrame([row for rows in results for row in rows])
    if not table.empty:
        table.insert(1, "Lag", lag)
    return table


def suite_effects(table: pd.DataFrame, *, group_order=None) -> pd.DataFrame:
    """Mean z per marker, side, metric, group and age, and group contrasts.

    The same models as :func:`meanap.stats.subnetworks.subnetwork_effects`
    (culture random intercept pooled over age; culture-clustered OLS per age),
    with ``CellType`` and ``Metric`` columns in place of ``Statistic``.
    """
    from meanap.stats.subnetworks import subnetwork_effects

    if table.empty:
        return pd.DataFrame()
    t = table.assign(Statistic=table["Metric"] + "|" + table["CellType"])
    eff = subnetwork_effects(t, group_order=group_order)
    if eff.empty:
        return eff
    split = eff["Statistic"].str.rsplit("|", n=1, expand=True)
    eff.insert(1, "Metric", split[0])
    eff.insert(2, "CellType", split[1])
    return eff.drop(columns="Statistic")

