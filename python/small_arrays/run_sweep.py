"""Which step-4 network metrics survive a 16-electrode recording?

A population of simulated cultures (MEA-Sim), each recorded on an 8x8 grid
(200 um pitch, 64 electrodes). The edges are STTC + the circular-shift null
(step 3's default), computed once on all 64 electrodes: the null is per pair,
so an electrode subset of that matrix is what a smaller array over the same
sites would have measured. Step-4 metrics are then computed on:

  full        all 64 electrodes (the "60-electrode" reference)
  quad0..3    the four disjoint 4x4 quadrants (a small well's field of view)
  rand16_a/b  two disjoint random sets of 16
  randN_a/b   two disjoint random sets of N, N in 8, 12, 24, 32 (48 single)
  planted     the planted graph itself, all 64 nodes (ground truth)

Culture specs are drawn at random, so the conclusions are not tied to one
network type or activity regime.
"""

from __future__ import annotations

import os
os.environ.setdefault("OMP_NUM_THREADS", "1")
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
os.environ.setdefault("MKL_NUM_THREADS", "1")
os.environ.setdefault("NUMBA_NUM_THREADS", "1")

import sys
import warnings
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

import numpy as np
import pandas as pd

# Results go outside the repo: they are regenerated, not versioned.
OUT = Path(__file__).resolve().parents[2] / "local" / "small_network_suitability"
OUT.mkdir(parents=True, exist_ok=True)
N_SIDE = 8
N_ALL = N_SIDE * N_SIDE


def draw_spec(i: int):
    from meanap.sim.model import SimSpec

    r = np.random.default_rng([20261217, i])
    bursty = r.random() < 0.5
    return SimSpec(
        n_nodes=N_ALL,
        graph=str(r.choice(["random", "modular", "hub", "spatial"])),
        density=float(r.uniform(0.05, 0.35)),
        n_modules=int(r.integers(2, 6)),
        within_module=float(r.uniform(0.6, 0.95)),
        n_hubs=int(r.integers(2, 7)),
        spatial_scale_um=float(r.uniform(150, 500)),
        coupling=float(r.uniform(0.05, 0.3)),
        duration_s=300.0,
        rate_hz=float(np.exp(r.uniform(np.log(0.5), np.log(5.0)))),
        rate_spread=float(r.uniform(0.3, 1.0)),
        burst_rate_hz=float(r.uniform(0.02, 0.2)) if bursty else 0.0,
        burst_participation=float(r.uniform(0.3, 0.9)),
        state_amplitude=float(r.uniform(0.2, 0.8)) if r.random() < 0.3 else 0.0,
        seed=1000 + i,
    )


def subsets(seed: int) -> dict[str, np.ndarray]:
    rng = np.random.default_rng([seed, 0x5B5])
    grid = np.arange(N_ALL).reshape(N_SIDE, N_SIDE)
    out = {"full": np.arange(N_ALL)}
    h = N_SIDE // 2
    for q, (r0, c0) in enumerate([(0, 0), (0, h), (h, 0), (h, h)]):
        out[f"quad{q}"] = np.sort(grid[r0:r0 + h, c0:c0 + h].ravel())
    for n in (8, 12, 16, 24, 32):
        perm = rng.permutation(N_ALL)
        out[f"rand{n}_a"] = np.sort(perm[:n])
        out[f"rand{n}_b"] = np.sort(perm[n:2 * n])
    out["rand48_a"] = np.sort(rng.permutation(N_ALL)[:48])
    return out


NODE_KEYS = ("ND", "NS", "MEW", "CC_raw", "Eloc", "BC", "NE", "PC", "PC_raw", "Z",
             "aveControl", "modalControl", "Ci", "NdCartDiv")
METHODS = ("circular", "jitter")


def _metrics(adj, counts, duration_s, rng):
    from meanap.params import Params
    from meanap.pipeline.step4 import compute_network_metrics

    full = compute_network_metrics(adj, counts, duration_s, 0.0, 3, params=Params(), rng=rng)
    scal = {k: float(v) for k, v in full.items()
            if np.isscalar(v) and isinstance(v, (int, float, np.integer, np.floating))}
    return scal, full


def _node_rows(full, idx, key):
    act = np.asarray(full.get("activeChannelIndex", []), int)
    out = []
    for j, local in enumerate(act):
        r = {**key, "node": int(idx[local])}
        for k in NODE_KEYS:
            v = full.get(k)
            if v is not None and np.ndim(v) == 1 and len(v) == len(act):
                r[k] = float(v[j])
        out.append(r)
    return out


def one_culture(i: int):
    warnings.filterwarnings("ignore")
    from meanap.sim.model import simulate
    from meanap.sim.measure import EdgeSettings, edge_matrix, signed_sttc

    spec = draw_spec(i)
    sim = simulate(spec)
    counts = sim.spike_counts()
    s = signed_sttc(sim, 10.0)
    raw = np.nan_to_num(np.where(s < 0, 0.0, s))
    np.fill_diagonal(raw, 0.0)
    base = {"culture": i, **{f"spec_{k}": v for k, v in spec.to_dict().items()},
            "obs_rate_hz": float(counts.mean() / sim.duration_s),
            "obs_meanSTTC": float(raw[np.triu_indices(N_ALL, 1)].mean())}
    rows, nodes = [], []
    # planted graph (truth), all 64 nodes
    adj_p = sim.excitatory.astype(float) * max(spec.coupling, 1e-6)
    scal, full = _metrics(adj_p, np.maximum(counts, 1.0), sim.duration_s, np.random.default_rng([i, 0x7AB1E]))
    rows.append({**base, "method": "planted", "subset": "planted", "n": N_ALL, "kind": "planted", **scal})
    key = {"culture": i, "method": "planted", "subset": "planted"}
    nodes += [{**r, "true_module": int(sim.modules[r["node"]]), "true_hub": bool(sim.hubs[r["node"]])}
              for r in _node_rows(full, np.arange(N_ALL), key)]
    for method in METHODS:
        rng = np.random.default_rng([i, 0xC0DE, METHODS.index(method)])
        adj = edge_matrix(sim, method, EdgeSettings(), rng, raw=raw)
        dens = float((adj[np.triu_indices(N_ALL, 1)] > 0).mean())
        for name, idx in subsets(spec.seed).items():
            sub = adj[np.ix_(idx, idx)]
            scal, full = _metrics(sub, counts[idx], sim.duration_s,
                                  np.random.default_rng([i, len(idx), 7, METHODS.index(method)]))
            rows.append({**base, "method": method, "obs_density_full": dens, "subset": name, "n": len(idx),
                         "kind": "quad" if name.startswith("quad") else ("full" if name == "full" else "rand"),
                         **scal})
            nodes += _node_rows(full, idx, {"culture": i, "method": method, "subset": name})
    return rows, nodes


def main(n_cultures: int, workers: int):
    rows, nodes = [], []
    with ProcessPoolExecutor(workers) as ex:
        futs = {ex.submit(one_culture, i): i for i in range(n_cultures)}
        for k, f in enumerate(as_completed(futs), 1):
            try:
                r, nd = f.result()
                rows.extend(r)
                nodes.extend(nd)
            except Exception as e:  # keep going; report at the end
                print(f"culture {futs[f]} failed: {e!r}", flush=True)
            if k % 20 == 0:
                print(f"{k}/{n_cultures}", flush=True)
    pd.DataFrame(rows).to_csv(OUT / "sweep2.csv.gz", index=False)
    pd.DataFrame(nodes).to_csv(OUT / "nodes2.csv.gz", index=False)
    print("wrote", len(rows), "rows,", len(nodes), "node rows")


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 480,
         int(sys.argv[2]) if len(sys.argv) > 2 else 30)
