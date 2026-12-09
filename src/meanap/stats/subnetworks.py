"""Cell-type sub-networks: do cells of one type wire to each other?

The mosaic analysis (:mod:`meanap.stats.celltypes`) asks whether a cell's own
metrics depend on its type. This one asks about the *connections between*
typed cells, which no per-cell metric can show:

* **Edge mixing.** Among the cells labelled for a marker, the mean connection
  weight within ``marker+`` pairs, within ``marker-`` pairs and between the
  two. *Segregation* is the within-type mean minus the between-type mean:
  positive when cells prefer partners of their own type.

Whether one type's *own network* is special (its efficiency, clustering and
the rest of the step-4 metrics, against same-size cell sets) is a separate
question, answered by :mod:`meanap.stats.subnetwork_suite` (5H4, 5H5). This
module used to carry an efficiency and a clustering difference as well; on
a large test run they repeated 5H4's (Spearman 0.96-0.97) and, being uncorrected
for strength, mostly restated the within-type weights (0.9).

**The null.** Shuffling the labels among the labelled cells of a recording
keeps each group's size and the network itself. Every statistic is reported
as a z-score against those shuffles.

**Strength.** A type whose cells are simply more connected overall makes the
plain score positive with no preference at all: if every weight is the product
of its two cells' strengths, ``w_ij = s_i s_j``, then within-minus-between is
``(s+ - s-)^2 / 2``. So the main *segregation* score is computed on what is
left after subtracting each pair's expected weight given the two cells'
strengths, ``s_i s_j / sum(s)`` (the expectation weighted modularity uses):
preference beyond how connected each cell is. ``segregation_raw`` keeps the
uncorrected score, and the gap between the two is the strength part.

**Distance.** Nearby cells are more strongly correlated, so if a type clusters
in space, shuffling labels would read proximity as preference. The
distance-corrected segregation fits strength and the weight-distance curve
together (:func:`expected_weights`) and scores what is left.

Weights are the stored adjacency the network step measured, restricted to that
network's cells (``activeChannelIndex`` in the node table). Connection weights
are used rather than presence/absence because the binary networks can be
nearly complete (a median density above 0.9 is not unusual in mature cultures), where who is
connected to whom carries almost no information.

**Inference.** A recording is the unit, so each statistic's z is modelled
across recordings with a random intercept per culture (a culture imaged at
several ages contributes several recordings), once pooled and once per age.
When a marker is labelled in more than one group, the groups' z-scores are
also compared with one another.
"""

from __future__ import annotations

import time
import warnings
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

from meanap.pipeline.rng import make_rng

__all__ = [
    "MIN_CELLS",
    "STATISTICS",
    "SubnetworkResults",
    "edge_mix",
    "markers_to_analyse",
    "recording_statistics",
    "run_subnetworks",
    "subnetwork_effects",
    "summary_lines",
]

#: Fewest cells of each state a recording needs for its marker to be scored.
#: Below this a block mean rests on a handful of pairs, and the shuffles have
#: too few distinct arrangements to be a null.
MIN_CELLS = 5

#: ``key -> (label template, description)``. ``{m}`` is the marker's name.
#: The order is the presentation order.
STATISTICS: dict[str, tuple[str, str]] = {
    "segregation": (
        "Segregation",
        "within-type minus between-type weight, beyond each cell's strength"),
    "segregation_distadj": (
        "Segregation, distance-corrected",
        "segregation beyond each cell's strength and each pair's distance"),
    "segregation_raw": (
        "Segregation, uncorrected",
        "within-type minus between-type mean weight, as measured"),
    "within_pos": ("{m}+ to {m}+", "mean weight between two {m}+ cells"),
    "within_neg": ("{m}- to {m}-", "mean weight between two {m}- cells"),
    "between": ("{m}+ to {m}-", "mean weight between a {m}+ and a {m}- cell"),
}

_CALLS = "2_NeuronalActivity/CellTypeCalls.csv"
_NODES = "4_NetworkActivity/NetworkActivity_NodeLevel.csv"
_PREFIX = "celltype_"
#: A cell stained as not a neuron is out of every other marker's pool, as in
#: the mosaic analysis: a glial cell is neither type of neuron.
_NEURON_MARKER = "NeuN"


def statistic_label(key: str, marker: str) -> str:
    return STATISTICS[key][0].format(m=marker)


# ── one recording ────────────────────────────────────────────────────────────

def expected_weights(w: np.ndarray, dist: np.ndarray | None = None, *,
                     n_bins: int = 20, max_iter: int = 200) -> np.ndarray:
    """Each pair's expected weight given the two cells' strengths (and distance).

    A gravity model, ``E_ij = f_i f_j g(d_ij)``: the factors ``f`` are chosen so
    every cell's expected strength equals its observed one,
    ``sum_{j != i} E_ij = s_i``, and with *dist* the curve ``g`` is fitted at
    the same time (mean ratio of weight to ``f_i f_j`` per distance quantile,
    interpolated between quantile centres so it has no steps). Without *dist*
    this is modularity's ``s_i s_j / sum(s)`` minus its self-pairs, which a
    network has none of; the plain formula leaves a bias that grows with the
    spread of strengths.

    Fitting both at once matters: cells near the middle of a field of view are
    both closer to everyone and more strongly connected, so removing strength
    and distance one after the other double-counts the overlap.
    """
    n = len(w)
    s = w.sum(axis=1)
    if s.sum() <= 0:
        return np.zeros_like(w)
    g = np.ones_like(w)
    if dist is not None:
        iu = np.triu_indices(n, 1)
        d = dist[iu]
        edges = np.unique(np.quantile(d, np.linspace(0, 1, n_bins + 1)))
        if len(edges) < 3:
            dist = None
        else:
            bins = np.clip(np.searchsorted(edges, d, side="right") - 1, 0, len(edges) - 2)
            counts = np.maximum(np.bincount(bins, minlength=len(edges) - 1), 1)
            centres = np.bincount(bins, weights=d, minlength=len(edges) - 1) / counts
            w_bin = np.bincount(bins, weights=w[iu], minlength=len(edges) - 1)
    np.fill_diagonal(g, 0.0)
    f = s / np.sqrt(s.sum())
    for _ in range(max_iter):
        if dist is not None:
            ff = np.outer(f, f)[iu]
            denom = np.bincount(bins, weights=ff, minlength=len(edges) - 1)
            ratio = np.where(denom > 0, w_bin / np.maximum(denom, 1e-300), 0.0)
            g = np.zeros_like(w)
            g[iu] = np.interp(d, centres, ratio)
            g = g + g.T
        nxt = s / np.maximum(g @ f, 1e-300)
        nxt[s == 0] = 0.0
        done = np.allclose(nxt, f, rtol=1e-9, atol=1e-14)
        f = nxt
        if done:
            break
    expected = np.outer(f, f) * g
    np.fill_diagonal(expected, 0.0)
    return expected


def _block_means(w: np.ndarray, x: np.ndarray) -> tuple[np.ndarray, ...]:
    """Mean weight within +, within - and between, for each column of *x*.

    *x* is ``(n_cells, n_labelings)`` of 0/1. *w* is symmetric with a zero
    diagonal, so ``x' W x / 2`` sums each within-+ pair once.
    """
    n_pos = x.sum(axis=0)
    n_neg = x.shape[0] - n_pos
    wx = w @ x
    total = w.sum() / 2
    s_pp = (x * wx).sum(axis=0) / 2
    s_pn = wx.sum(axis=0) - 2 * s_pp
    s_nn = total - s_pp - s_pn
    with np.errstate(invalid="ignore", divide="ignore"):
        return (s_pp / (n_pos * (n_pos - 1) / 2),
                s_nn / (n_neg * (n_neg - 1) / 2),
                s_pn / (n_pos * n_neg))


def _segregation(w: np.ndarray, x: np.ndarray) -> np.ndarray:
    pp, nn, pn = _block_means(w, x)
    return (pp + nn) / 2 - pn


def edge_mix(w: np.ndarray, x: np.ndarray, coords: np.ndarray | None = None,
             *, _cache: dict | None = None) -> dict:
    """The mixing statistics for labelings *x* (one column per labeling).

    The block means are raw weights. ``segregation`` is scored on what is left
    after each pair's expected weight given its cells' strengths
    (:func:`expected_weights`), ``segregation_distadj`` after the expectation
    given strengths and distance together (only with *coords*), and
    ``segregation_raw`` on the weights themselves.
    """
    x = np.asarray(x, dtype=float)
    if x.ndim == 1:
        x = x[:, None]
    cache = _cache if _cache is not None else {}
    if "strength" not in cache:
        cache["strength"] = w - expected_weights(w)
        cache["distance"] = None
        if coords is not None and len(coords) >= 3:
            from scipy.spatial.distance import pdist, squareform

            dist = squareform(pdist(np.asarray(coords, dtype=float)))
            cache["distance"] = w - expected_weights(w, dist)
    pp, nn, pn = _block_means(w, x)
    out = {"within_pos": pp, "within_neg": nn, "between": pn,
           "segregation_raw": (pp + nn) / 2 - pn,
           "segregation": _segregation(cache["strength"], x)}
    if cache["distance"] is not None:
        out["segregation_distadj"] = _segregation(cache["distance"], x)
    return out


def shuffle_null(
    w: np.ndarray, positive: np.ndarray, coords: np.ndarray | None = None, *,
    n_permutations: int = 500, rng: np.random.Generator | None = None,
) -> tuple[dict[str, float], dict[str, np.ndarray]]:
    """Each statistic as observed, and under *n_permutations* label shuffles.

    *w* is the weighted adjacency among the labelled cells and *positive*
    their marker state. Returns ``(observed, null)`` keyed by statistic, the
    null holding one value per shuffle. A shuffle keeps how many cells are
    ``+``, so it asks what the statistic would be if which cells carry the
    marker had nothing to do with how they connect.
    """
    rng = rng if rng is not None else np.random.default_rng(0)
    w = np.nan_to_num(np.asarray(w, dtype=float), nan=0.0)
    w[w < 0] = 0.0
    np.fill_diagonal(w, 0.0)
    positive = np.asarray(positive, dtype=bool)
    cache: dict = {}

    observed = {k: float(v[0]) for k, v in edge_mix(w, positive, coords,
                                                     _cache=cache).items()}

    shuffles = np.stack([rng.permutation(positive) for _ in range(n_permutations)],
                        axis=1)
    null = {k: np.asarray(v, dtype=float)
            for k, v in edge_mix(w, shuffles, coords, _cache=cache).items()}
    return observed, null


def null_summary(observed: float, null: np.ndarray) -> dict:
    """``NullMean``, ``NullSD``, ``Z`` and a two-sided ``P`` for one statistic."""
    values = null[np.isfinite(null)]
    mean = float(values.mean()) if values.size else np.nan
    sd = float(values.std(ddof=1)) if values.size > 1 else np.nan
    z = (observed - mean) / sd if sd and np.isfinite(sd) and sd > 0 else np.nan
    extreme = np.abs(values - mean) >= abs(observed - mean) - 1e-12
    return {"NullMean": mean, "NullSD": sd, "Z": z,
            "P": (int(extreme.sum()) + 1) / (values.size + 1),
            "NPermutations": int(values.size)}


def recording_statistics(
    w: np.ndarray, positive: np.ndarray, coords: np.ndarray | None = None, *,
    n_permutations: int = 500, rng: np.random.Generator | None = None,
) -> pd.DataFrame:
    """Every statistic for one recording and marker, with its shuffle null.

    *w* is the weighted adjacency among the labelled cells, *positive* their
    marker state, scored against *n_permutations* label shuffles. Returns one
    row per statistic: ``Observed``, ``NullMean``, ``NullSD``, ``Z`` and a
    two-sided ``P``.
    """
    observed, null = shuffle_null(w, positive, coords,
                                  n_permutations=n_permutations, rng=rng)
    rows = []
    for key in STATISTICS:
        if key not in observed or key not in null:
            continue
        rows.append({"Statistic": key, "Observed": observed[key],
                     **null_summary(observed[key], null[key])})
    return pd.DataFrame(rows)


# ── a whole run ──────────────────────────────────────────────────────────────

def _states(calls: pd.DataFrame, marker: str) -> pd.Series:
    """Each cell's ``+``/``-`` call for *marker*, NaN when unlabelled or excluded."""
    state = calls[f"{_PREFIX}{marker}"].where(calls[f"{_PREFIX}{marker}"].isin(["+", "-"]))
    neuron = f"{_PREFIX}{_NEURON_MARKER}"
    if marker != _NEURON_MARKER and neuron in calls.columns:
        state = state.where(calls[neuron] != "-")
    return state


def markers_to_analyse(calls: pd.DataFrame, nodes: pd.DataFrame,
                       requested=(), *, min_cells: int = MIN_CELLS,
                       min_recordings: int = 3) -> list[str]:
    """The markers with enough recordings holding both states among network cells.

    *requested* narrows the choice; empty means every marker in the calls.
    """
    available = [c[len(_PREFIX):] for c in calls.columns if c.startswith(_PREFIX)]
    wanted = [m for m in (requested or available) if m in available]
    keep = []
    in_network = nodes[["FileName", "Channel"]].drop_duplicates()
    for marker in wanted:
        state = _states(calls, marker)
        labelled = calls.assign(State=state).dropna(subset=["State"])
        labelled = labelled.merge(in_network, on=["FileName", "Channel"])
        counts = labelled.groupby(["FileName", "State"]).size().unstack(fill_value=0)
        if {"+", "-"} <= set(counts.columns):
            usable = ((counts["+"] >= min_cells) & (counts["-"] >= min_cells)).sum()
            if usable >= min_recordings:
                keep.append(marker)
    return keep


def _adjacency(path: Path, lag) -> tuple[np.ndarray | None, np.ndarray | None,
                                         np.ndarray | None]:
    """``(adjacency, channels, coords)`` for one lag of a stored recording.

    The thresholded matrix the network step measured: CAT-NAP stores it as
    ``adj__adjM<lag>``, ephys as ``adjM<lag>``.
    """
    lag_key = f"adjM{lag}" if lag is not None and not str(lag).startswith("adjM") else str(lag)
    if path.suffix == ".npz":
        with np.load(path, allow_pickle=True) as data:
            keys = set(data.files)
            key = next((k for k in (f"adj__{lag_key}", lag_key) if k in keys), None)
            if key is None:
                return None, None, None
            adj = np.asarray(data[key], dtype=float)
            channels = np.asarray(data["channels"]).ravel() if "channels" in keys else None
            coords = np.asarray(data["coords"], dtype=float) if "coords" in keys else None
        return adj, channels, coords
    from scipy.io import loadmat

    data = loadmat(path)
    if lag_key not in data:
        return None, None, None
    channels = np.asarray(data["channels"]).ravel() if "channels" in data else None
    coords = np.asarray(data["coords"], dtype=float) if "coords" in data else None
    return np.asarray(data[lag_key], dtype=float), channels, coords


def _one_recording(name: str, path: Path, lag, active: np.ndarray,
                   states: dict[str, dict[int, str]], n_permutations: int,
                   min_cells: int, seed: int) -> list[dict]:
    adj, channels, coords = _adjacency(path, lag)
    if adj is None or channels is None:
        return []
    active = np.asarray(active, dtype=int)
    active = active[(active >= 0) & (active < len(channels))]
    rows = []
    for marker, by_channel in states.items():
        state = np.array([by_channel.get(int(c)) for c in channels[active]], dtype=object)
        labelled = np.flatnonzero(pd.notna(state))
        positive = state[labelled] == "+"
        n_pos, n_neg = int(positive.sum()), int((~positive).sum())
        if n_pos < min_cells or n_neg < min_cells:
            continue
        cells = active[labelled]
        # Its own stream per recording and marker, so results don't depend on
        # how recordings are spread over workers or which markers ran.
        rng = make_rng(seed, "stats-subnetworks", name, marker, str(lag))
        stats = recording_statistics(
            adj[np.ix_(cells, cells)], positive,
            coords[cells] if coords is not None and len(coords) == len(channels) else None,
            n_permutations=n_permutations, rng=rng)
        stats.insert(0, "FileName", name)
        stats.insert(1, "Marker", marker)
        stats.insert(2, "NPositive", n_pos)
        stats.insert(3, "NNegative", n_neg)
        stats.insert(4, "NNetwork", int(len(active)))
        rows.extend(stats.to_dict("records"))
    return rows


def recording_table(root: Path | str, calls: pd.DataFrame, nodes: pd.DataFrame,
                    markers: list[str], *, lag=None, activity=None,
                    n_permutations: int = 500,
                    min_cells: int = MIN_CELLS, seed: int = 0, n_jobs: int = -1,
                    log=None) -> pd.DataFrame:
    """Per-recording statistics for every marker, over a run's stored networks.

    *root* holds the ``ExperimentMatFiles`` of the measure being analysed;
    *nodes* is that measure's node table, read only for ``activeChannelIndex``
    (which cells are in each network) — its ``Channel`` column is not trusted,
    since CAT-NAP before 1.35.1 wrote a row counter there.
    """
    from joblib import Parallel, delayed

    from meanap.stats.density_sweep import _adjacency_files

    if lag is not None and "Lag" in nodes.columns:
        nodes = nodes[nodes["Lag"].astype(str) == str(lag)]
    if activity is not None and "ActivityType" in nodes.columns:
        nodes = nodes[nodes["ActivityType"] == activity]
    active = {f: g["activeChannelIndex"].to_numpy(dtype=int)
              for f, g in nodes.groupby("FileName", sort=False)}
    states_by_rec: dict[str, dict[str, dict[int, str]]] = {}
    for marker in markers:
        state = _states(calls, marker)
        part = calls.assign(State=state).dropna(subset=["State"])
        for f, g in part.groupby("FileName", sort=False):
            states_by_rec.setdefault(f, {})[marker] = dict(
                zip(g["Channel"].astype(int), g["State"]))
    files = [(n, p) for n, p in _adjacency_files(Path(root))
             if n in active and n in states_by_rec]
    if log is not None:
        log(f"    {len(files)} recordings with labelled network cells; "
            f"{n_permutations} label shuffles each")
    results = Parallel(n_jobs=n_jobs, prefer="processes")(
        delayed(_one_recording)(name, path, lag, active[name], states_by_rec[name],
                                n_permutations, min_cells, seed)
        for name, path in files)
    table = pd.DataFrame([row for rows in results for row in rows])
    if not table.empty:
        table.insert(1, "Lag", lag)
    return table


# ── across recordings ────────────────────────────────────────────────────────

def _fit_mean(data: pd.DataFrame, formula: str, mixed: bool):
    """Mixed model with a culture intercept, with culture-clustered OLS as a floor.

    The mixed model's standard errors can come out far too small: on one
    real dataset one converged with a 95% CI of +/-0.08 where the clustered OLS on
    the same rows gave +/-0.4, and called a 0.3 z difference q < 0.001. So
    both are fitted and each coefficient gets the larger of the two SEs
    (``Fit`` says ``"mixedlm"`` only when the mixed model's held).
    """
    import statsmodels.formula.api as smf

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        codes = pd.factorize(data["Culture"])[0]
        if len(np.unique(codes)) > 1:
            ols = smf.ols(formula, data).fit(cov_type="cluster",
                                             cov_kwds={"groups": codes})
        else:
            ols = smf.ols(formula, data).fit()
        if mixed and data["Culture"].nunique() < len(data):
            try:
                res = smf.mixedlm(formula, data, groups=data["Culture"]).fit(reml=True)
                if res.converged and np.all(np.isfinite(res.bse_fe)):
                    se = res.bse_fe.reindex(ols.bse.index)
                    floor = ols.bse > se
                    fit = "mixedlm" if not floor.any() else "mixedlm, clustered-OLS SE"
                    return (res.fe_params.reindex(ols.params.index),
                            se.where(~floor, ols.bse), fit)
            except (ValueError, np.linalg.LinAlgError):
                pass
        return ols.params, ols.bse, "ols-cluster"


#: Fewer cultures than this and a mean gets no p-value: two cultures with
#: near-identical values give an SE of nearly zero and a spurious q < 0.05.
MIN_CULTURES = 3


def _row(est, se, df, **extra) -> dict:
    from scipy import stats

    if extra.get("NCultures", MIN_CULTURES) < MIN_CULTURES:
        se = np.nan
    t = est / se if se and np.isfinite(se) and se > 0 else np.nan
    p = float(2 * stats.t.sf(abs(t), df)) if np.isfinite(t) and df > 0 else np.nan
    crit = stats.t.ppf(0.975, df) if df > 0 else np.nan
    return dict(extra, Estimate=float(est), SE=float(se), CILow=float(est - crit * se),
                CIHigh=float(est + crit * se), PValue=p)


def subnetwork_effects(table: pd.DataFrame, *, group_col: str = "Grp",
                       age_col: str = "DIV", group_order=None) -> pd.DataFrame:
    """Mean z per marker, group, statistic and age, and group contrasts.

    ``Contrast`` is ``"vs shuffle"`` for a group's mean z (is the statistic
    different from a random labelling?), or ``"<group> vs <reference>"`` for
    the difference between groups' mean z. ``Excess`` is the mean of
    observed minus shuffle mean, in the statistic's own units.
    """
    from meanap.stats.comparisons import fdr_correct

    if table.empty:
        return pd.DataFrame()
    t = table.dropna(subset=["Z"]).copy()
    t["Excess"] = t["Observed"] - t["NullMean"]
    rows = []
    for (marker, stat), part in t.groupby(["Marker", "Statistic"], sort=False):
        groups = [g for g in (group_order or []) if g in set(part[group_col])]
        groups += [g for g in pd.unique(part[group_col]) if g not in groups]
        ages = sorted(part[age_col].dropna().unique())
        scopes = [("pooled", part)] + [(f"DIV {a:g}", part[part[age_col] == a])
                                        for a in ages]
        for scope, sub in scopes:
            for group in groups:
                g = sub[sub[group_col] == group]
                if len(g) < 2:
                    continue
                params, bse, fit = _fit_mean(g.rename(columns={"Z": "y"}), "y ~ 1",
                                             mixed=scope == "pooled")
                df = max(g["Culture"].nunique() - 1, 1)
                rows.append(_row(params["Intercept"], bse["Intercept"], df,
                                 Marker=marker, Statistic=stat, Scope=scope,
                                 Group=group, Contrast="vs shuffle", NRecordings=len(g),
                                 NCultures=int(g["Culture"].nunique()),
                                 Excess=float(g["Excess"].mean()), Fit=fit))
            present = [g for g in groups if (sub[group_col] == g).sum() >= 2]
            if len(present) < 2:
                continue
            ref = present[0]
            data = sub[sub[group_col].isin(present)].rename(columns={"Z": "y"})
            data["G"] = pd.Categorical(data[group_col], categories=present)
            params, bse, fit = _fit_mean(
                data, f"y ~ C(G, Treatment('{ref}'))", mixed=scope == "pooled")
            df = max(data["Culture"].nunique() - len(present), 1)
            for other in present[1:]:
                term = f"C(G, Treatment('{ref}'))[T.{other}]"
                if term not in params.index:
                    continue
                rows.append(_row(params[term], bse[term], df, Marker=marker,
                                 Statistic=stat, Scope=scope, Group=other,
                                 Contrast=f"{other} vs {ref}",
                                 NRecordings=int(data[group_col].isin([ref, other]).sum()),
                                 NCultures=int(data.loc[data[group_col].isin([ref, other]),
                                                        "Culture"].nunique()),
                                 Excess=np.nan, Fit=fit))
    out = pd.DataFrame(rows)
    if out.empty:
        return out
    # FDR across statistics within one marker, group, contrast and scope: the
    # family a reader scans when asking "what does this marker's wiring show?"
    out["PValueFDR"] = np.nan
    for _, idx in out.groupby(["Marker", "Group", "Contrast", "Scope"]).groups.items():
        out.loc[idx, "PValueFDR"] = fdr_correct(out.loc[idx, "PValue"].to_numpy())
    return out


@dataclass
class SubnetworkResults:
    """One lag's sub-network analysis, as written and as read back."""

    #: One row per recording, marker and statistic (z against the shuffles).
    recordings: pd.DataFrame = field(default_factory=pd.DataFrame)
    #: Mean z per marker, group, statistic and age, and group contrasts.
    effects: pd.DataFrame = field(default_factory=pd.DataFrame)
    markers: list[str] = field(default_factory=list)
    group_order: list[str] = field(default_factory=list)
    reason: str = ""

    #: The step-4 metrics on each type's network (:mod:`.subnetwork_suite`).
    suite: pd.DataFrame = field(default_factory=pd.DataFrame)
    suite_effects: pd.DataFrame = field(default_factory=pd.DataFrame)

    FILES = {"recordings": "subnetwork_recordings.csv",
             "effects": "subnetwork_effects.csv"}
    SUITE_FILES = {"suite": "subnetwork_metrics_recordings.csv",
                   "suite_effects": "subnetwork_metrics_effects.csv"}

    @property
    def ran(self) -> bool:
        return not self.recordings.empty


def run_subnetworks(
    source_root: Path | str, dataset, *, lag=None, activity=None, markers=(),
    n_permutations: int = 500,
    min_cells: int = MIN_CELLS, seed: int = 0, n_jobs: int = -1, log=None,
    calls_root: Path | str | None = None, metric_suite: bool = False,
    suite_shuffles: int = 20, suite_pc_nulls: int = 0, params=None,
) -> SubnetworkResults:
    """The whole analysis for one lag (and measure) of a run.

    *source_root* holds that measure's ``ExperimentMatFiles`` and node table;
    *calls_root* (default: the same) holds ``CellTypeCalls.csv``, which lives
    at the run's top level even in a multi-measure run. *dataset* is the
    recording-level :class:`~meanap.stats.dataset.StatsDataset`, for each
    recording's group, age and culture. With *metric_suite*, the step-4
    metrics are also recomputed on each type's network
    (:mod:`meanap.stats.subnetwork_suite`), using the run's *params*; with
    *suite_pc_nulls* > 0 they include the normalised participation
    coefficient, against that many null networks per network.
    """
    source_root = Path(source_root)
    calls_path = Path(calls_root or source_root) / _CALLS
    nodes_path = source_root / _NODES
    res = SubnetworkResults()
    if not calls_path.is_file():
        res.reason = "no cell-type calls in this run"
        return res
    if not nodes_path.is_file():
        res.reason = "no network node table in this run"
        return res
    calls = pd.read_csv(calls_path)
    nodes = pd.read_csv(nodes_path)
    if "activeChannelIndex" not in nodes.columns:
        res.reason = "the node table does not record which cells are in each network"
        return res
    # Which cells are in a network, by their real ids, to choose markers with.
    nodes_real = _nodes_with_ids(source_root, nodes)
    chosen = markers_to_analyse(calls, nodes_real, markers, min_cells=min_cells)
    if not chosen:
        res.reason = (f"no marker has {min_cells}+ cells of both states in "
                      "three or more networks")
        return res
    res.markers = chosen
    if log is not None:
        log(f"  cell-type sub-networks: {', '.join(chosen)}")
    table = recording_table(source_root, calls, nodes, chosen, lag=lag,
                            activity=activity, n_permutations=n_permutations,
                            min_cells=min_cells, seed=seed, n_jobs=n_jobs, log=log)
    if table.empty:
        res.reason = "no recording had enough labelled cells of both states"
        return res
    ds = dataset
    info = ds.table[["FileName", ds.group_col, ds.age_col, "Culture"]].drop_duplicates(
        "FileName")
    # Fixed column names, whatever the run calls its group and age columns,
    # so the CSV and the figures read the same way for every run.
    info = info.rename(columns={ds.group_col: "Grp", ds.age_col: "DIV"})
    table = table.merge(info, on="FileName", how="left")
    lead = ["FileName", "Lag", "Marker", "Grp", "DIV", "Culture"]
    table = table[lead + [c for c in table.columns if c not in lead]]
    res.recordings = table
    res.group_order = [str(g) for g in pd.unique(ds.table[ds.group_col].dropna())]
    res.effects = subnetwork_effects(table, group_order=res.group_order)
    if metric_suite:
        from meanap.params import Params
        from meanap.stats import subnetwork_suite as suite

        t0 = time.perf_counter()
        st = suite.suite_table(source_root, calls, nodes, chosen, params or Params(),
                               lag=lag, activity=activity, n_null=suite_shuffles,
                               pc_nulls=suite_pc_nulls,
                               min_cells=min_cells, seed=seed, n_jobs=n_jobs, log=log)
        if not st.empty:
            st = st.merge(info, on="FileName", how="left")
            st = st[lead + [c for c in st.columns if c not in lead]]
            res.suite = st
            res.suite_effects = suite.suite_effects(st, group_order=res.group_order)
        if log is not None:
            log(f"    network metrics per cell type: {time.perf_counter() - t0:.0f} s")
    return res


def _nodes_with_ids(root: Path, nodes: pd.DataFrame) -> pd.DataFrame:
    """The node table with ``Channel`` rebuilt from ``activeChannelIndex``.

    Uses the stored channel list of each recording, so it is right whatever
    the table's own ``Channel`` column holds.
    """
    from meanap.stats.density_sweep import _adjacency_files

    lists: dict[str, np.ndarray] = {}
    for name, path in _adjacency_files(root):
        if path.suffix != ".npz":
            continue
        with np.load(path, allow_pickle=True) as data:
            if "channels" in data.files:
                lists[name] = np.asarray(data["channels"]).ravel()
    if not lists:
        return nodes
    out = nodes[nodes["FileName"].isin(lists)].copy()
    out["Channel"] = [int(lists[f][int(i)]) if int(i) < len(lists[f]) else -1
                      for f, i in zip(out["FileName"], out["activeChannelIndex"])]
    return out


def summary_lines(res: SubnetworkResults) -> list[str]:
    """Log lines: per marker and group, the pooled segregation z."""
    if not res.ran:
        return [f"    sub-networks skipped: {res.reason}"] if res.reason else []
    out = []
    eff = res.effects
    pooled = eff[(eff["Scope"] == "pooled") & (eff["Contrast"] == "vs shuffle")]
    for marker in res.markers:
        n = res.recordings.loc[res.recordings["Marker"] == marker, "FileName"].nunique()
        out.append(f"    {marker}: {n} recordings")
        for _, r in pooled[(pooled["Marker"] == marker)
                           & (pooled["Statistic"] == "segregation")].iterrows():
            out.append(f"      {r['Group']}: {statistic_label(r['Statistic'], marker)} "
                       f"mean z {r['Estimate']:+.2f} (q={r['PValueFDR']:.2g}, "
                       f"{r['NCultures']} cultures)")
    return out
