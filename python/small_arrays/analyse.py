"""Score every step-4 metric for use on small arrays, from sweep.csv.gz."""

from __future__ import annotations

import itertools
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import rankdata, spearmanr

# Results go outside the repo: they are regenerated, not versioned.
OUT = Path(__file__).resolve().parents[2] / "local" / "small_network_suitability"
OUT.mkdir(parents=True, exist_ok=True)
METRICS = [
    "Dens", "NDmean", "NDtop25", "NSmean", "sigEdgesMean", "sigEdgesTop10",
    "CC_rawMean", "PL_raw", "Eglob", "ElocMean", "CC", "PL", "SW", "SWw",
    "Q", "nMod", "PCmean", "PCmeanTop10", "PCmeanBottom10",
    "percentZscoreGreaterThanZero", "percentZscoreLessThanZero",
    "NCpn1", "NCpn2", "NCpn3", "NCpn4", "NCpn5", "NCpn6", "Hub3", "Hub4",
    "aveControlMean", "aveControlTop25", "modalControlMean",
    "modalControlPrctLessThanThreshold",
]
SIZES = (8, 12, 16, 24, 32)


def rho(a, b) -> float:
    ok = np.isfinite(a) & np.isfinite(b)
    if ok.sum() < 10 or np.ptp(a[ok]) == 0 or np.ptp(b[ok]) == 0:
        return np.nan
    return float(spearmanr(a[ok], b[ok])[0])


def resid(y: np.ndarray, X: np.ndarray) -> np.ndarray:
    """Rank-residual of y on the columns of X (NaN where anything is missing)."""
    out = np.full(len(y), np.nan)
    ok = np.isfinite(y) & np.all(np.isfinite(X), axis=1)
    if ok.sum() < 10:
        return out
    yr = rankdata(y[ok])
    Xr = np.column_stack([np.ones(ok.sum())] + [rankdata(c) for c in X[ok].T])
    beta, *_ = np.linalg.lstsq(Xr, yr, rcond=None)
    out[ok] = yr - Xr @ beta
    return out


def wide(df: pd.DataFrame, metric: str) -> pd.DataFrame:
    return df.pivot(index="culture", columns="subset", values=metric)


def score(df: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for m in METRICS:
        W = wide(df, m)
        D = wide(df, "Dens")
        S = wide(df, "NSmean")
        full = W["full"].to_numpy(float)
        planted = W["planted"].to_numpy(float)
        iqr = np.subtract(*np.nanpercentile(full, [75, 25]))
        sd = np.nanstd(full)
        spread = iqr if iqr > 0 else sd
        base = {"metric": m,
                "rho_full_vs_planted": rho(full, planted),
                "full_defined": float(np.isfinite(full).mean())}
        designs = [(f"rand{n}", n, [(f"rand{n}_a", f"rand{n}_b")]) for n in SIZES]
        designs.append(("quad16", 16, list(itertools.combinations([f"quad{q}" for q in range(4)], 2))))
        designs.append(("rand48", 48, []))
        for name, n, pairs in designs:
            cols = [c for p in pairs for c in p] or [f"{name}_a"]
            cols = list(dict.fromkeys(cols))
            vals = W[cols].to_numpy(float)
            split = [rho(W[a].to_numpy(float), W[b].to_numpy(float)) for a, b in pairs]
            split_resid = [rho(resid(W[a].to_numpy(float), np.column_stack([D[a], S[a]])),
                               resid(W[b].to_numpy(float), np.column_stack([D[b], S[b]])))
                           for a, b in pairs] if m not in ("Dens", "NSmean") else [np.nan]
            agree = [rho(W[c].to_numpy(float), full) for c in cols]
            valid = [rho(W[c].to_numpy(float), planted) for c in cols]
            bias = np.nanmedian(vals - full[:, None]) / spread if spread and np.isfinite(spread) else np.nan
            n_distinct = np.nanmedian([len(np.unique(v[np.isfinite(v)])) for v in vals.T])
            rows.append({**base, "design": name, "n": n,
                         "defined": float(np.isfinite(vals).mean()),
                         "split_rho": np.nanmean(split) if split else np.nan,
                         "split_rho_beyond_dens": np.nanmean(split_resid) if split else np.nan,
                         "rho_vs_full": np.nanmean(agree),
                         "rho_vs_planted": np.nanmean(valid),
                         "bias_iqr": bias,
                         "n_distinct": n_distinct})
        # full-array reference: how reliable is the metric's beyond-density part at 64?
        # (No split possible on the full array; use rand32 as the largest disjoint pair.)
    return pd.DataFrame(rows)


def verdict(r) -> str:
    if r.defined < 0.8 or not np.isfinite(r.split_rho) or r.split_rho < 0.4:
        return "red"
    if r.split_rho < 0.7 or abs(r.bias_iqr) > 0.5 or (np.isfinite(r.split_rho_beyond_dens) and r.split_rho_beyond_dens < 0.3):
        return "amber"
    return "green"


def main():
    df = pd.read_csv(OUT / "sweep2.csv.gz")
    out = []
    for method in ("circular", "jitter"):
        dm = df[df.method.isin([method, "planted"])]
        dens = dm[dm.subset == "full"].set_index("culture").obs_density_full
        strata = {"all": dens.index,
                  "sparse (<0.95)": dens.index[dens < 0.95],
                  "saturated (>=0.95)": dens.index[dens >= 0.95]}
        for name, ids in strata.items():
            if len(ids) < 10:
                continue
            s = score(dm[dm.culture.isin(ids)])
            s.insert(0, "method", method)
            s.insert(1, "stratum", name)
            s.insert(2, "n_cultures", len(ids))
            out.append(s)
    res = pd.concat(out, ignore_index=True)
    res["verdict"] = res.apply(verdict, axis=1)
    res.to_csv(OUT / "scores.csv", index=False)
    pd.set_option("display.width", 250, "display.max_rows", 500)
    for (method, st), q in res[res.design == "quad16"].groupby(["method", "stratum"], sort=False):
        print(f"\n=== {method} null, {st}, 4x4 block of 16 ({q.n_cultures.iloc[0]} cultures) ===")
        print(q[["metric", "defined", "split_rho", "split_rho_beyond_dens", "rho_vs_full",
                 "rho_vs_planted", "rho_full_vs_planted", "bias_iqr", "n_distinct", "verdict"]]
              .round(2).to_string(index=False))


if __name__ == "__main__":
    main()
