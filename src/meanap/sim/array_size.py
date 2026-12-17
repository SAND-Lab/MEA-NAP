"""Which network metrics can a small array measure, for cultures like mine?

A 16-electrode well and a 60-electrode array over the same culture do not
measure the same network. Some step-4 metrics survive the cut; others become
noise or are not defined at all (see the docs page *Small arrays*). Which ones
survive depends partly on the culture: how fast it fires, whether it bursts,
how dense its network is. This module answers the question for a user's own
recordings:

1. **Fit each recording.** :func:`meanap.sim.fit.fit_to_trains` sets the
   simulator's activity dials (rates, bursts, slow state, coupling) to match
   the recording. The recording's own network density, under the edge null
   the user picked, is measured as well.
2. **Simulate the culture at a reference size.** Each fitted recording seeds
   several cultures on a ``ref_side`` × ``ref_side`` grid (8 × 8 = 64
   electrodes, standing in for a ~60-electrode array). Spikes cannot say where
   the connections are, so each culture draws its wiring (random, modules,
   hubs or spatial, at a random density) and the ones whose small-array
   subsets reproduce the recording's density and mean STTC are kept.
3. **Record each culture with the small array.** The array is laid on the
   grid at several non-overlapping places. Edges come from the same STTC and
   null on all 64 electrodes; the null tests each pair on its own, so a subset
   of that matrix is what the small array over those sites would have found.
4. **Score each metric.** The main score is *split reliability*: two
   non-overlapping placements on the same culture should rank the cultures
   alike, because they recorded the same culture. A metric whose placements
   disagree cannot tell cultures apart at that array size, however many
   recordings a study has. Alongside it: reliability once density and mean
   strength are accounted for, agreement with the full array, and the shift
   from the full-array value.

The kept cultures stand for the user's study: their spread in activity comes
from the recordings, and their spread in wiring from what the recordings
cannot rule out.
"""

from __future__ import annotations

import itertools
import warnings
import zlib
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

from meanap.sim.model import SimSpec

__all__ = [
    "ArrayLayout", "ARRAY_PRESETS", "ArraySizeSettings", "ArraySizeResult", "SCORED_METRICS",
    "NODE_METRICS", "VERDICT_LABELS", "placements", "curve_sizes", "run_array_size",
    "score_metrics", "score_nodes",
]

#: Recording-level step-4 metrics scored, with what they are called on screen.
SCORED_METRICS = {
    "Dens": "Density",
    "NDmean": "Mean node degree",
    "NDtop25": "Node degree, top 25%",
    "NSmean": "Mean node strength",
    "sigEdgesMean": "Mean edge weight",
    "sigEdgesTop10": "Edge weight, top 10%",
    "CC_rawMean": "Clustering (raw)",
    "PL_raw": "Path length (raw)",
    "Eglob": "Global efficiency",
    "ElocMean": "Mean local efficiency",
    "CC": "Clustering (normalised)",
    "PL": "Path length (normalised)",
    "SW": "Small-worldness (σ)",
    "SWw": "Small-worldness (ω)",
    "Q": "Modularity (Q)",
    "nMod": "Number of modules",
    "PCmean": "Mean participation coefficient",
    "PCmeanTop10": "Participation, top 10%",
    "PCmeanBottom10": "Participation, bottom 10%",
    "percentZscoreGreaterThanZero": "% nodes within-module z > 0",
    "percentZscoreLessThanZero": "% nodes within-module z < 0",
    "NCpn1": "Cartography: peripheral nodes",
    "NCpn2": "Cartography: non-hub connectors",
    "NCpn3": "Cartography: non-hub kinless",
    "NCpn4": "Cartography: provincial hubs",
    "NCpn5": "Cartography: connector hubs",
    "NCpn6": "Cartography: kinless hubs",
    "Hub3": "Hubs (3 of 4 criteria)",
    "Hub4": "Hubs (4 of 4 criteria)",
    "aveControlMean": "Mean average controllability",
    "aveControlTop25": "Average controllability, top 25%",
    "modalControlMean": "Mean modal controllability",
    "modalControlPrctLessThanThreshold": "% nodes modal control < 0.975",
}

#: Per-node step-4 outputs scored (rank agreement with the full array).
NODE_METRICS = {
    "ND": "Node degree", "NS": "Node strength", "MEW": "Mean edge weight",
    "CC_raw": "Clustering (raw)", "Eloc": "Local efficiency", "BC": "Betweenness",
    "NE": "Nodal efficiency", "PC": "Participation (normalised)", "PC_raw": "Participation (raw)",
    "Z": "Within-module degree z", "aveControl": "Average controllability",
    "modalControl": "Modal controllability",
}

#: Verdict key → what the window calls it.
VERDICT_LABELS = {"suitable": "Suitable", "care": "Use with care", "unsuitable": "Not suitable",
                  "n/a": "Not defined"}

#: Density, strength and their rescalings: "beyond density" means nothing for them.
DENSITY_LIKE = ("Dens", "NDmean", "NSmean")

#: Split reliability above which a metric is suitable, and below which it is not.
GOOD, BAD = 0.7, 0.4
#: Fewer cultures than this and a rank correlation across them means little.
MIN_CULTURES = 10


@dataclass(frozen=True)
class ArrayLayout:
    """The small array, as a block of the reference grid.

    ``stride`` 2 takes every other electrode, so the spacing doubles: on the
    200 µm reference grid that is 400 µm, close to the 350 µm of Axion's
    16-electrode wells.
    """

    rows: int = 4
    cols: int = 4
    stride: int = 1
    ref_side: int = 8
    pitch_um: float = 200.0

    @property
    def n(self) -> int:
        return self.rows * self.cols

    @property
    def n_ref(self) -> int:
        return self.ref_side ** 2

    def describe(self) -> str:
        return (f"{self.rows}×{self.cols} = {self.n} electrodes at {self.stride * self.pitch_um:g} µm, "
                f"against {self.ref_side}×{self.ref_side} = {self.n_ref} at {self.pitch_um:g} µm")


ARRAY_PRESETS = {
    "4×4 block (16 electrodes, 200 µm)": ArrayLayout(4, 4, 1),
    "4×4, every other electrode (16 at 400 µm, like Axion 16-electrode wells)": ArrayLayout(4, 4, 2),
    "3×4 block (12 electrodes)": ArrayLayout(3, 4, 1),
    "3×3 block (9 electrodes)": ArrayLayout(3, 3, 1),
}


def placements(layout: ArrayLayout, max_n: int = 6) -> list[np.ndarray]:
    """Non-overlapping places to lay the small array on the reference grid.

    Electrode indices run row by row, as :func:`meanap.sim.model.grid_coords`
    lays them out. Placements are taken greedily in raster order.
    """
    side, s = layout.ref_side, layout.stride
    h, w = (layout.rows - 1) * s + 1, (layout.cols - 1) * s + 1
    if h > side or w > side:
        raise ValueError(f"A {layout.rows}×{layout.cols} array at stride {s} does not fit on "
                         f"a {side}×{side} grid.")
    grid = np.arange(side * side).reshape(side, side)
    used = np.zeros(side * side, bool)
    out = []
    for r0 in range(side - h + 1):
        for c0 in range(side - w + 1):
            idx = np.sort(grid[r0:r0 + h:s, c0:c0 + w:s].ravel())
            if not used[idx].any():
                used[idx] = True
                out.append(idx)
                if len(out) == max_n:
                    return out
    return out


def curve_sizes(layout: ArrayLayout, typical_active: int | None = None) -> list[int]:
    """Network sizes for the reliability-vs-size curve: two disjoint random
    sets of each must fit on the reference grid."""
    sizes = {8, 12, 16, 24, 32, layout.n}
    if typical_active:
        sizes.add(int(typical_active))
    return sorted(n for n in sizes if 4 <= n <= layout.n_ref // 2)


@dataclass
class ArraySizeSettings:
    layout: ArrayLayout = field(default_factory=ArrayLayout)
    #: ``"circular"`` (step 3's default) or ``"jitter"``.
    null: str = "circular"
    lag_ms: float = 10.0
    rep_num: int = 100
    #: Cultures simulated per recording, and how many of the closest are kept.
    candidates: int = 8
    keep: int = 4
    #: Also compute every metric on the whole reference grid (agreement and
    #: shift; per-node scores). The slowest part.
    compare_full: bool = True
    method: str | None = None
    min_rate_hz: float = 0.1
    max_duration_s: float = 600.0
    fit_rounds: int = 12
    seed: int = 1
    max_workers: int | None = None

    def to_dict(self) -> dict:
        d = asdict(self)
        d["layout"] = asdict(self.layout)
        return d


@dataclass
class ArraySizeResult:
    settings: ArraySizeSettings
    #: One row per recording: what was fitted and how close the kept cultures came.
    recordings: pd.DataFrame
    #: One row per metric: scores at the user's array and the verdict.
    scores: pd.DataFrame
    #: Split reliability per metric and network size.
    curve: pd.DataFrame
    #: One row per node metric (empty unless ``compare_full``).
    nodes: pd.DataFrame
    #: Every metric on every placement of every kept culture (long format).
    values: pd.DataFrame
    notes: list[str] = field(default_factory=list)


# ── workers (module level, so worker processes can import them) ─────────────


def _fit_job(job: dict) -> dict:
    """Fit one recording, and measure its own thresholded density."""
    warnings.filterwarnings("ignore")
    from meanap.pipeline.probabilistic_threshold import adjm_thr
    from meanap.sim.fit import fit_to_trains, load_trains

    s = job["settings"]
    trains, T, label, notes = load_trains(job["path"], s["method"], min_rate_hz=s["min_rate_hz"],
                                          max_nodes=500, max_duration_s=s["max_duration_s"])
    if len(trains) < 3:
        return {"path": job["path"], "label": label, "error":
                f"only {len(trains)} active electrodes — too few for a network"}
    fit = fit_to_trains(trains, T, SimSpec.from_dict(job["base"]), lag_ms=s["lag_ms"],
                        rounds=s["fit_rounds"], source=label, notes=notes)
    d = {i: t for i, t in enumerate(trains)}
    rng = np.random.default_rng([s["seed"], job["index"], 0xF17])
    _, thr = adjm_thr(d, len(trains), s["lag_ms"], 0.05, 25000.0, T, int(s["rep_num"]), rng=rng,
                      null=s["null"], jitter_ms=5 * s["lag_ms"])
    iu = np.triu_indices(len(trains), 1)
    return {"path": job["path"], "label": label, "spec": fit.spec.to_dict(),
            "n_active": len(trains), "duration_s": T,
            "data": asdict(fit.data), "sim": asdict(fit.sim), "notes": fit.notes,
            "obs_density": float((np.nan_to_num(thr[iu]) > 0).mean())}


def _candidate_job(job: dict) -> dict:
    """Simulate one candidate culture on the reference grid and find its edges."""
    warnings.filterwarnings("ignore")
    from meanap.sim.measure import EdgeSettings, edge_matrix, signed_sttc
    from meanap.sim.model import simulate

    spec = SimSpec.from_dict(job["spec"])
    sim = simulate(spec)
    s = job["settings"]
    signed = signed_sttc(sim, s["lag_ms"])
    raw = np.nan_to_num(np.where(signed < 0, 0.0, signed))
    np.fill_diagonal(raw, 0.0)
    rng = np.random.default_rng([spec.seed, 0xED6E])
    adj = edge_matrix(sim, s["null"], EdgeSettings(lag_ms=s["lag_ms"], rep_num=s["rep_num"]),
                      rng, raw=raw)
    dens, sttc = [], []
    for idx in job["placements"]:
        idx = np.asarray(idx)
        iu = np.triu_indices(len(idx), 1)
        dens.append(float((adj[np.ix_(idx, idx)][iu] > 0).mean()))
        sttc.append(float(raw[np.ix_(idx, idx)][iu].mean()))
    return {"key": job["key"], "recording": job["recording"], "adj": adj.astype(np.float32),
            "counts": sim.spike_counts(), "duration_s": sim.duration_s, "spec": job["spec"],
            "sub_density": float(np.mean(dens)), "sub_sttc": float(np.mean(sttc))}


def _metrics(adj, counts, duration_s, rng):
    from meanap.params import Params
    from meanap.pipeline.step4 import compute_network_metrics

    full = compute_network_metrics(adj, counts, duration_s, 0.0, 3, params=Params(), rng=rng)
    scal = {k: float(full[k]) for k in SCORED_METRICS if k in full and np.isscalar(full[k])}
    return scal, full


def _measure_job(job: dict) -> dict:
    """Step-4 metrics on every placement, the curve's subsets and (optionally) the full grid."""
    warnings.filterwarnings("ignore")
    adj = np.asarray(job["adj"], float)
    counts, T, key = np.asarray(job["counts"], float), job["duration_s"], job["key"]
    rows, node_rows = [], []
    subsets = dict(job["subsets"])
    if job["compare_full"]:
        subsets["full"] = list(range(len(adj)))
    for name, idx in subsets.items():
        idx = np.asarray(idx)
        rng = np.random.default_rng([job["seed"], len(idx), zlib.crc32(name.encode())])
        scal, full = _metrics(adj[np.ix_(idx, idx)], counts[idx], T, rng)
        rows.append({"culture": key, "recording": job["recording"], "subset": name,
                     "n": len(idx), **scal})
        if job["compare_full"] and (name.startswith("place") or name == "full"):
            act = np.asarray(full.get("activeChannelIndex", []), int)
            for j, local in enumerate(act):
                r = {"culture": key, "subset": name, "node": int(idx[local])}
                for k in NODE_METRICS:
                    v = full.get(k)
                    if v is not None and np.ndim(v) == 1 and len(v) == len(act):
                        r[k] = float(v[j])
                node_rows.append(r)
    return {"rows": rows, "nodes": node_rows}


# ── scoring ──────────────────────────────────────────────────────────────────


def _rho(a, b) -> float:
    from scipy.stats import spearmanr

    a, b = np.asarray(a, float), np.asarray(b, float)
    ok = np.isfinite(a) & np.isfinite(b)
    if ok.sum() < MIN_CULTURES or np.ptp(a[ok]) == 0 or np.ptp(b[ok]) == 0:
        return np.nan
    return float(spearmanr(a[ok], b[ok])[0])


def _resid(y, X) -> np.ndarray:
    """Rank residual of y on the columns of X."""
    from scipy.stats import rankdata

    y = np.asarray(y, float)
    out = np.full(len(y), np.nan)
    ok = np.isfinite(y) & np.all(np.isfinite(X), axis=1)
    if ok.sum() < MIN_CULTURES:
        return out
    Xr = np.column_stack([np.ones(ok.sum())] + [rankdata(c) for c in X[ok].T])
    yr = rankdata(y[ok])
    beta, *_ = np.linalg.lstsq(Xr, yr, rcond=None)
    out[ok] = yr - Xr @ beta
    return out


def verdict(split: float, defined: float, beyond: float, low: float = np.nan,
            high: float = np.nan, vs_full: float = np.nan) -> str:
    """Suitable needs reliability ≥ GOOD with its interval clear of BAD; not
    suitable needs reliability < BAD with its interval clear of GOOD. A wide
    interval (few cultures) lands in between. A metric that is reliable but
    ranks cultures unlike the full array (``vs_full`` < BAD) measures something
    else at this size, so it is also "care"."""
    if not np.isfinite(split) or defined < 0.8:
        return "n/a"
    if split < BAD:
        return "care" if np.isfinite(high) and high >= GOOD else "unsuitable"
    if split < GOOD or (np.isfinite(beyond) and beyond < 0.3):
        return "care"
    if np.isfinite(low) and low < BAD:
        return "care"
    if np.isfinite(vs_full) and vs_full < BAD:
        return "care"
    return "suitable"


def _ranks(x: np.ndarray) -> np.ndarray:
    from scipy.stats import rankdata

    out = np.full(len(x), np.nan)
    ok = np.isfinite(x)
    out[ok] = rankdata(x[ok])
    return out


def _boot_split(W: pd.DataFrame, names: list[str], n_boot: int = 300, seed: int = 0
                ) -> tuple[float, float]:
    """90% bootstrap interval (over cultures) of the mean split reliability.

    Pearson correlation of the ranks, ranked once: close to Spearman and
    fast enough to resample.
    """
    cols = [n for n in names if n in W]
    if len(cols) < 2:
        return np.nan, np.nan
    R = np.column_stack([_ranks(W[c].to_numpy(float)) for c in cols])
    R = R[np.all(np.isfinite(R), axis=1)]
    if len(R) < MIN_CULTURES:
        return np.nan, np.nan
    pairs = list(itertools.combinations(range(len(cols)), 2))
    rng = np.random.default_rng(seed)
    vals = []
    for _ in range(n_boot):
        X = R[rng.integers(0, len(R), len(R))]
        X = X - X.mean(0)
        sd = np.sqrt((X ** 2).sum(0))
        if np.any(sd == 0):
            continue
        C = (X.T @ X) / np.outer(sd, sd)
        vals.append(np.mean([C[a, b] for a, b in pairs]))
    if len(vals) < n_boot // 2:
        return np.nan, np.nan
    lo, hi = np.percentile(vals, [5, 95])
    return float(lo), float(hi)


def _split(W: pd.DataFrame, names: list[str]) -> tuple[float, list[float]]:
    pairs = list(itertools.combinations(names, 2))
    vals = [_rho(W[a], W[b]) for a, b in pairs if a in W and b in W]
    vals = [v for v in vals if np.isfinite(v)]
    return (float(np.mean(vals)) if vals else np.nan), vals


def score_metrics(values: pd.DataFrame, place_names: list[str]) -> pd.DataFrame:
    """One row per metric: reliability at the user's array and the verdict."""
    def wide(m):
        return values.pivot(index="culture", columns="subset", values=m)

    D, S = wide("Dens"), wide("NSmean")
    rows = []
    for m, label in SCORED_METRICS.items():
        if m not in values:
            continue
        W = wide(m)
        split, _ = _split(W, place_names)
        if m in DENSITY_LIKE:
            beyond = np.nan
        else:
            res = {p: _resid(W[p], np.column_stack([D[p], S[p]])) for p in place_names if p in W}
            vals = [_rho(res[a], res[b]) for a, b in itertools.combinations(res, 2)]
            vals = [v for v in vals if np.isfinite(v)]
            beyond = float(np.mean(vals)) if vals else np.nan
        P = W[[p for p in place_names if p in W]].to_numpy(float)
        defined = float(np.isfinite(P).mean()) if P.size else 0.0
        n_distinct = float(np.median([len(np.unique(c[np.isfinite(c)])) for c in P.T])) if P.size else 0
        vs_full = bias = np.nan
        if "full" in W:
            full = W["full"].to_numpy(float)
            rf = [_rho(W[p], full) for p in place_names if p in W]
            rf = [v for v in rf if np.isfinite(v)]
            vs_full = float(np.mean(rf)) if rf else np.nan
            q75, q25 = np.nanpercentile(full, [75, 25]) if np.isfinite(full).any() else (np.nan, np.nan)
            spread = (q75 - q25) if q75 > q25 else np.nanstd(full)
            if spread and np.isfinite(spread):
                bias = float(np.nanmedian(P - full[:, None]) / spread)
        if not np.isfinite(split):
            beyond = np.nan          # nothing reliable to look beyond
        low, high = _boot_split(W, place_names)
        v = verdict(split, defined, beyond, low, high, vs_full)
        if n_distinct <= 2 and defined >= 0.8:
            v = "n/a"            # constant or nearly so: nothing to rank
        rows.append({"metric": m, "label": label, "split_rho": split, "split_rho_low": low,
                     "split_rho_high": high, "beyond_density": beyond,
                     "rho_vs_full": vs_full, "shift_spreads": bias, "defined": defined,
                     "n_distinct": n_distinct, "verdict": v})
    return pd.DataFrame(rows)


def score_curve(values: pd.DataFrame, sizes: list[int]) -> pd.DataFrame:
    rows = []
    for m in SCORED_METRICS:
        if m not in values:
            continue
        W = values.pivot(index="culture", columns="subset", values=m)
        for n in sizes:
            a, b = f"rand{n}_a", f"rand{n}_b"
            if a in W and b in W:
                rows.append({"metric": m, "n": n, "split_rho": _rho(W[a], W[b])})
    return pd.DataFrame(rows)


def score_nodes(nodes: pd.DataFrame, place_names: list[str]) -> pd.DataFrame:
    """Per node metric: within each culture, does a node rank the same on the
    small array as on the full grid? Median over cultures and placements."""
    from scipy.stats import spearmanr

    if nodes.empty:
        return pd.DataFrame()
    full = nodes[nodes.subset == "full"].set_index(["culture", "node"])
    rows = []
    for m, label in NODE_METRICS.items():
        if m not in nodes:
            continue
        rhos = []
        for p in place_names:
            sub = nodes[nodes.subset == p].set_index(["culture", "node"])[[m]]
            j = sub.join(full[[m]], rsuffix="_full")
            for _, g in j.groupby(level=0):
                a, b = g[m].to_numpy(float), g[f"{m}_full"].to_numpy(float)
                ok = np.isfinite(a) & np.isfinite(b)
                if ok.sum() >= 5 and np.ptp(a[ok]) > 0 and np.ptp(b[ok]) > 0:
                    rhos.append(spearmanr(a[ok], b[ok])[0])
                else:
                    rhos.append(np.nan)
        r = np.asarray(rhos, float)
        med = float(np.nanmedian(r)) if np.isfinite(r).any() else np.nan
        undefined = float(np.mean(~np.isfinite(r))) if r.size else 1.0
        v = ("n/a" if undefined > 0.2 or not np.isfinite(med) else
             "suitable" if med >= GOOD else "care" if med >= BAD else "unsuitable")
        rows.append({"metric": m, "label": label, "node_rho_vs_full": med,
                     "undefined": undefined, "verdict": v})
    return pd.DataFrame(rows)


# ── the run ──────────────────────────────────────────────────────────────────


def _draw_wiring(base: dict, rng: np.random.Generator, n_ref: int) -> dict:
    """A random wiring for a fitted culture. Coupling is rescaled so that, to
    first order, mean STTC stays where the fit put it."""
    density = float(rng.uniform(0.05, 0.35))
    old = max(float(base.get("density", 0.15)), 0.01)
    return {**base, "n_nodes": n_ref,
            "graph": str(rng.choice(["random", "modular", "hub", "spatial"])),
            "density": density,
            "n_modules": int(rng.integers(2, 6)),
            "within_module": float(rng.uniform(0.6, 0.95)),
            "n_hubs": int(rng.integers(2, 7)),
            "spatial_scale_um": float(rng.uniform(150, 500)),
            "coupling": float(np.clip(base.get("coupling", 0.1) * old / density, 0.01, 0.9))}


def _mismatch(c: dict, fit: dict) -> float:
    return (abs(np.log((c["sub_density"] + 0.02) / (fit["obs_density"] + 0.02)))
            + abs(np.log((c["sub_sttc"] + 0.005) / (fit["data"]["mean_sttc"] + 0.005))))


def run_array_size(paths: list[str], settings: ArraySizeSettings | None = None,
                   base: SimSpec | None = None, progress=None, cancelled=None) -> ArraySizeResult:
    """The whole analysis for the recordings at *paths*; see the module docstring."""
    from meanap.pipeline.parallel import map_recordings

    s = settings or ArraySizeSettings()
    base = base or SimSpec()
    sd = s.to_dict()
    lay = s.layout
    places = placements(lay)
    if len(places) < 2:
        raise ValueError(f"The {lay.rows}×{lay.cols} array fits only once on the "
                         f"{lay.ref_side}×{lay.ref_side} grid: no second placement to compare.")
    notes: list[str] = []
    paths = [str(p) for p in paths]
    n_rec = len(paths)
    if n_rec == 0:
        raise ValueError("Add at least one recording.")
    keep = max(s.keep, int(np.ceil(MIN_CULTURES * 1.5 / n_rec)))
    cands = max(s.candidates, 2 * keep)
    total = n_rec + n_rec * cands + n_rec * keep
    done = [0]

    def tick(_=None):
        done[0] += 1
        if progress is not None:
            progress(done[0], total)

    def stop():
        return cancelled is not None and cancelled()

    if progress is not None:
        progress(0, total)
    # 1 · fit every recording
    fits = map_recordings(_fit_job, [{"path": p, "index": i, "settings": sd,
                                      "base": base.to_dict()} for i, p in enumerate(paths)],
                          mem_per_task_gb=0.3, max_workers=s.max_workers, on_result=tick,
                          cancel_check=cancelled)
    bad = [f for f in fits if f and "error" in f]
    fits = [f for f in fits if f and "error" not in f]
    for f in bad:
        notes.append(f"Left out {f['label']}: {f['error']}.")
    if not fits:
        raise ValueError("No recording could be fitted. " + " ".join(notes))
    typical = int(np.median([f["n_active"] for f in fits]))
    sizes = curve_sizes(lay, typical)
    # 2 · candidate cultures on the reference grid
    jobs = []
    for i, f in enumerate(fits):
        rng = np.random.default_rng([s.seed, i, 0xCA4D])
        for k in range(cands):
            spec = _draw_wiring(f["spec"], rng, lay.n_ref)
            spec["seed"] = int(s.seed * 100003 + i * 1009 + k)
            jobs.append({"key": f"r{i}c{k}", "recording": i, "spec": spec, "settings": sd,
                         "placements": [p.tolist() for p in places]})
    cand = [] if stop() else map_recordings(
        _candidate_job, jobs, mem_per_task_gb=0.3, max_workers=s.max_workers, on_result=tick,
        cancel_check=cancelled)
    cand = [c for c in cand if c]
    # keep each recording's closest cultures
    kept, rec_rows = [], []
    for i, f in enumerate(fits):
        mine = sorted((c for c in cand if c["recording"] == i), key=lambda c: _mismatch(c, f))
        chosen = mine[:keep]
        kept += chosen
        rec_rows.append({
            "recording": f["label"], "active electrodes": f["n_active"],
            "length (s)": f["duration_s"], "rate (Hz)": f["data"]["mean_rate"],
            "bursts (/min)": f["data"]["burst_rate"],
            "density (recording)": f["obs_density"],
            "density (kept cultures)": float(np.mean([c["sub_density"] for c in chosen]))
            if chosen else np.nan,
            "mean STTC (recording)": f["data"]["mean_sttc"],
            "mean STTC (kept cultures)": float(np.mean([c["sub_sttc"] for c in chosen]))
            if chosen else np.nan,
            "cultures kept": len(chosen),
        })
    recordings = pd.DataFrame(rec_rows)
    # 3 · metrics on the kept cultures
    rng = np.random.default_rng([s.seed, 0x5B5])
    subsets = {f"place{j}": p.tolist() for j, p in enumerate(places)}
    for n in sizes:
        perm = rng.permutation(lay.n_ref)
        subsets[f"rand{n}_a"] = np.sort(perm[:n]).tolist()
        subsets[f"rand{n}_b"] = np.sort(perm[n:2 * n]).tolist()
    mjobs = [{"key": c["key"], "recording": c["recording"], "adj": c["adj"],
              "counts": c["counts"], "duration_s": c["duration_s"], "subsets": subsets,
              "compare_full": s.compare_full, "seed": s.seed} for c in kept]
    total = done[0] + len(mjobs)       # candidates may have stopped early
    measured = [] if stop() else map_recordings(
        _measure_job, mjobs, mem_per_task_gb=0.4, max_workers=s.max_workers, on_result=tick,
        cancel_check=cancelled)
    values = pd.DataFrame([r for m in measured if m for r in m["rows"]])
    node_vals = pd.DataFrame([r for m in measured if m for r in m["nodes"]])
    place_names = [f"place{j}" for j in range(len(places))]
    n_cult = values["culture"].nunique() if not values.empty else 0
    if n_cult < MIN_CULTURES:
        notes.append(f"Only {n_cult} cultures finished; at least {MIN_CULTURES} are needed to "
                     "rank them, so the scores are blank.")
    scores = score_metrics(values, place_names) if not values.empty else pd.DataFrame()
    curve = score_curve(values, sizes) if not values.empty else pd.DataFrame()
    nodes = score_nodes(node_vals, place_names) if s.compare_full and not node_vals.empty \
        else pd.DataFrame()
    notes.insert(0, f"{len(fits)} recording(s) fitted; {n_cult} simulated cultures kept "
                    f"({keep} per recording, the closest of {cands}). {lay.describe()}; "
                    f"{len(places)} non-overlapping placements per culture.")
    if typical < lay.n:
        notes.append(f"Your recordings have a median of {typical} active electrodes, not "
                     f"{lay.n}: step 4 only uses active ones, so see the curve at {typical}.")
    if n_rec < 5:
        notes.append("With fewer than 5 recordings the cultures differ mostly in the wiring "
                     "drawn for them, not in activity; add recordings for a verdict that "
                     "reflects your study's spread.")
    return ArraySizeResult(settings=s, recordings=recordings, scores=scores, curve=curve,
                           nodes=nodes, values=values, notes=notes)
