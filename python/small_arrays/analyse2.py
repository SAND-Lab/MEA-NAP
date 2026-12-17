"""Per-node scoring and activity-stratified scoring, from sweep2/nodes2.

Usage: analyse2.py [prefix]   (prefix "" for the real run, "smoke_" for the test)
"""

from __future__ import annotations

import sys
import warnings
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import spearmanr
from sklearn.metrics import adjusted_rand_score, roc_auc_score

from analyse import METRICS, score, verdict

warnings.filterwarnings("ignore")
# Results go outside the repo: they are regenerated, not versioned.
OUT = Path(__file__).resolve().parents[2] / "local" / "small_network_suitability"
OUT.mkdir(parents=True, exist_ok=True)
NODE_METRICS = ["ND", "NS", "MEW", "CC_raw", "Eloc", "BC", "NE", "PC", "PC_raw", "Z",
                "aveControl", "modalControl"]
SUB16 = ["quad0", "quad1", "quad2", "quad3"]
CURVE = {8: ["rand8_a", "rand8_b"], 12: ["rand12_a", "rand12_b"], 16: ["rand16_a", "rand16_b"],
         24: ["rand24_a", "rand24_b"], 32: ["rand32_a", "rand32_b"], 48: ["rand48_a"]}


def _rho(a, b):
    ok = np.isfinite(a) & np.isfinite(b)
    if ok.sum() < 5 or np.ptp(a[ok]) == 0 or np.ptp(b[ok]) == 0:
        return np.nan
    return spearmanr(a[ok], b[ok])[0]


def activity_strata(sweep: pd.DataFrame) -> pd.DataFrame:
    """One row per culture: its activity type and level."""
    c = sweep[sweep.subset == "full"].drop_duplicates("culture").set_index("culture")
    med = c.obs_rate_hz.median()
    out = pd.DataFrame(index=c.index)
    out["bursting"] = np.where(c.spec_burst_rate_hz > 0, "bursting", "no bursts")
    out["rate"] = np.where(c.obs_rate_hz >= med, f"rate >= {med:.1f} Hz", f"rate < {med:.1f} Hz")
    out["slow_state"] = np.where(c.spec_state_amplitude > 0, "slow state", "no slow state")
    out["graph"] = c.spec_graph
    return out


def node_scores(nodes: pd.DataFrame, method: str, subsets: list[str]) -> pd.DataFrame:
    """Per metric: within-culture rank agreement of a node's value in the subset
    with its value in the full network and in the planted graph; hub AUC."""
    nm = nodes[nodes.method == method].set_index(["culture", "node"])
    full = nm[nm.subset == "full"]
    planted = nodes[nodes.method == "planted"].set_index(["culture", "node"])
    rows = []
    for metric in NODE_METRICS:
        r_full, r_pl, auc_sub, auc_full = [], [], [], []
        for s in subsets:
            sub = nm[nm.subset == s]
            j = sub[[metric]].join(full[[metric]], rsuffix="_full").join(
                planted[[metric, "true_hub", "graph"]] if "graph" in planted else planted[[metric, "true_hub"]],
                rsuffix="_pl")
            for cul, g in j.groupby(level=0):
                r_full.append(_rho(g[metric].to_numpy(), g[f"{metric}_full"].to_numpy()))
                r_pl.append(_rho(g[metric].to_numpy(), g[f"{metric}_pl"].to_numpy()))
                h = g.true_hub.to_numpy(bool)
                v = g[metric].to_numpy(float)
                if HUB_CULTURES is not None and cul in HUB_CULTURES and 0 < h.sum() < len(h) and np.isfinite(v).all():
                    auc_sub.append(roc_auc_score(h, v))
        # reference: hub AUC on the full network
        jf = full[[metric]].join(planted[["true_hub"]])
        for cul, g in jf.groupby(level=0):
            h = g.true_hub.to_numpy(bool)
            v = g[metric].to_numpy(float)
            if HUB_CULTURES is not None and cul in HUB_CULTURES and 0 < h.sum() < len(h) and np.isfinite(v).all():
                auc_full.append(roc_auc_score(h, v))
        # reference: full network vs planted
        jp = full[[metric]].join(planted[[metric]], rsuffix="_pl")
        r_fp = [_rho(g[metric].to_numpy(), g[f"{metric}_pl"].to_numpy()) for _, g in jp.groupby(level=0)]
        rows.append({"metric": metric,
                     "node_rho_vs_full": np.nanmedian(r_full),
                     "node_rho_vs_planted": np.nanmedian(r_pl),
                     "full_rho_vs_planted": np.nanmedian(r_fp),
                     "hub_auc": np.nanmean(auc_sub) if auc_sub else np.nan,
                     "hub_auc_full": np.nanmean(auc_full) if auc_full else np.nan,
                     "frac_undefined": float(np.mean(~np.isfinite(r_full)))})
    return pd.DataFrame(rows)


def partition_scores(nodes: pd.DataFrame, method: str, subsets: list[str]) -> dict:
    nm = nodes[nodes.method == method].set_index(["culture", "node"])
    full = nm[nm.subset == "full"]
    planted = nodes[nodes.method == "planted"].set_index(["culture", "node"])
    ari_full, ari_true, role_agree = [], [], []
    for s in subsets:
        j = nm[nm.subset == s][["Ci", "NdCartDiv"]].join(full[["Ci", "NdCartDiv"]], rsuffix="_full") \
            .join(planted[["true_module"]])
        for cul, g in j.groupby(level=0):
            g = g.dropna(subset=["Ci", "Ci_full"])
            if len(g) < 4:
                continue
            ari_full.append(adjusted_rand_score(g.Ci_full, g.Ci))
            # planted nodes with no edges are not in the planted network's active set
            gt = g.dropna(subset=["true_module"])
            if MOD_CULTURES is not None and cul in MOD_CULTURES and gt.true_module.nunique() > 1:
                ari_true.append(adjusted_rand_score(gt.true_module, gt.Ci))
            role_agree.append(float((g.NdCartDiv == g.NdCartDiv_full).mean()))
    return {"ari_vs_full": np.nanmean(ari_full) if ari_full else np.nan,
            "ari_vs_planted_modules": np.nanmean(ari_true) if ari_true else np.nan,
            "role_agreement": np.nanmean(role_agree) if role_agree else np.nan}


def full_partition_vs_truth(nodes, method):
    nm = nodes[nodes.method == method]
    f = nm[nm.subset == "full"].set_index(["culture", "node"])[["Ci"]].join(
        nodes[nodes.method == "planted"].set_index(["culture", "node"])[["true_module"]])
    a = [adjusted_rand_score(g.true_module, g.Ci) for c, g in f.dropna().groupby(level=0)
         if MOD_CULTURES is not None and c in MOD_CULTURES]
    return np.nanmean(a) if a else np.nan


HUB_CULTURES = None
MOD_CULTURES = None


def main(prefix: str):
    global HUB_CULTURES, MOD_CULTURES
    sweep = pd.read_csv(OUT / f"{prefix}sweep2.csv.gz")
    nodes = pd.read_csv(OUT / f"{prefix}nodes2.csv.gz")
    graph = sweep.drop_duplicates("culture").set_index("culture").spec_graph
    HUB_CULTURES = set(graph.index[graph == "hub"])
    MOD_CULTURES = set(graph.index[graph == "modular"])
    strata = activity_strata(sweep)
    pd.set_option("display.width", 250, "display.max_rows", 500, "display.max_columns", 50)

    # ---------- per-node, N=16 quadrants, by method ----------
    node_tabs = []
    for method in ("circular", "jitter"):
        t = node_scores(nodes, method, SUB16)
        t.insert(0, "method", method)
        node_tabs.append(t)
        print(f"\n=== per-node metrics, {method} null, 4x4 block of 16 ===")
        print(t.round(2).to_string(index=False))
        p = partition_scores(nodes, method, SUB16)
        print(f"module partition Ci: ARI vs full {p['ari_vs_full']:.2f}, "
              f"ARI vs planted modules {p['ari_vs_planted_modules']:.2f} "
              f"(full array vs planted: {full_partition_vs_truth(nodes, method):.2f}); "
              f"cartography role same as full: {p['role_agreement']:.2f}")
    pd.concat(node_tabs).to_csv(OUT / "node_scores16.csv", index=False)

    # ---------- per-node, curve over N (circular + jitter) ----------
    curve = []
    for method in ("circular", "jitter"):
        for n, subs in CURVE.items():
            t = node_scores(nodes, method, subs)
            t["method"], t["n"] = method, n
            p = partition_scores(nodes, method, subs)
            curve.append(t.assign(**p))
    curve = pd.concat(curve)
    curve.to_csv(OUT / "node_scores_curve.csv", index=False)
    for method in ("circular", "jitter"):
        c = curve[curve.method == method]
        print(f"\n=== per-node rank agreement with full network vs N ({method}) ===")
        print(c.pivot(index="metric", columns="n", values="node_rho_vs_full").round(2).to_string())
        print(f"--- hub AUC vs N ({method}; full-array AUC in last col) ---")
        h = c.pivot(index="metric", columns="n", values="hub_auc").round(2)
        h["full"] = c.groupby("metric").hub_auc_full.first().round(2)
        print(h.to_string())
        print("--- partition vs N ---")
        print(c.drop_duplicates("n")[["n", "ari_vs_full", "ari_vs_planted_modules", "role_agreement"]]
              .round(2).to_string(index=False))

    # ---------- scalar metrics by activity stratum and method ----------
    allrows = []
    for method in ("circular", "jitter"):
        sm = sweep[sweep.method.isin([method, "planted"])]
        for col in ("bursting", "rate", "slow_state"):
            for level, ids in strata.groupby(col).groups.items():
                s = score(sm[sm.culture.isin(ids)])
                s = s[s.design == "quad16"].assign(method=method, factor=col, level=level, n_cultures=len(ids))
                allrows.append(s)
        # bursting x rate cells
        for (b, r), ids in strata.groupby(["bursting", "rate"]).groups.items():
            s = score(sm[sm.culture.isin(ids)])
            s = s[s.design == "quad16"].assign(method=method, factor="bursting x rate",
                                               level=f"{b}, {r}", n_cultures=len(ids))
            allrows.append(s)
    act = pd.concat(allrows, ignore_index=True)
    act["verdict"] = act.apply(verdict, axis=1)
    act.to_csv(OUT / "scores_by_activity.csv", index=False)
    dens = sweep[sweep.subset == "full"].groupby(["method", "culture"]).obs_density_full.first().unstack(0)
    print("\n=== observed density of the full network by stratum ===")
    print(dens.join(strata).groupby(["bursting", "rate"])[["circular", "jitter"]].median().round(2).to_string())
    for method in ("circular", "jitter"):
        a = act[(act.method == method) & (act.factor == "bursting x rate")]
        print(f"\n=== split reliability at N=16 (4x4 block), {method} null, by activity ===")
        print(a.pivot(index="metric", columns="level", values="split_rho").round(2).to_string())
        print("n cultures:", a.drop_duplicates("level").set_index("level").n_cultures.to_dict())


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "")
