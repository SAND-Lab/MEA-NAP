"""Draw the example figures on docs/python/pca.md, from simulated spikes.

    uv run python python/plot_pca_docs_figure.py

An Axion64 array with three planted assemblies (left columns, right columns,
top rows of the middle) over independent background firing.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

REPO_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(REPO_ROOT / "src"))
sys.path.insert(0, str(REPO_ROOT / "python"))

from meanap.pipeline.nmf import cal_nmf  # noqa: E402
from meanap.pipeline.pca import binned_spike_counts, cal_pca  # noqa: E402
from meanap.pipeline.plotting_components import (  # noqa: E402
    nmf_component_set, pca_component_set, plot_activity_components,
)
from test_pipeline_pca import _assembly_recording, _layout_groups  # noqa: E402


def main() -> None:
    out = REPO_ROOT / "docs" / "python" / "imgs"
    xy, groups = _layout_groups()
    st, sc, dur = _assembly_recording(np.random.default_rng(0), groups)
    x = binned_spike_counts(st, dur, 10.0, 12500.0)
    m = cal_pca(st, sc, dur, 10.0, 12500.0, rng=np.random.default_rng(1))
    m.update(cal_nmf(st, sc, dur, 10.0, 12500.0, rng=np.random.default_rng(1),
                     plateau_gain=0.005))
    plot_activity_components(x, 0.1, pca_component_set(x, m, "correlation"),
                             out / "pca_components.png", coords=xy,
                             title="Simulated recording — PCA components")
    plot_activity_components(x, 0.1, nmf_component_set(x, sc > 1, m, seed=3),
                             out / "nmf_components.png", coords=xy,
                             title="Simulated recording — NMF components")
    print({k: v for k, v in m.items() if np.ndim(v) == 0})


if __name__ == "__main__":
    main()
