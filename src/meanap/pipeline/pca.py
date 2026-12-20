"""Principal component analysis of a recording's population activity.

A second dimensionality measure beside NMF (``nmf.py``) and effective rank,
read off the same matrix NMF uses: each channel's activity in time bins of
``1 / Params.nmf_downsample_freq`` seconds. No MATLAB counterpart.

Where NMF fits one model per rank, PCA is a single eigendecomposition, so the
whole variance-explained curve costs milliseconds. Components are ordered by
variance and are unique up to sign; unlike NMF's they are orthogonal and their
loadings can be negative (a channel that falls silent when the others fire).

The number of components that hold real structure is the number whose
variance is above anything chance produces: the eigenvalues are compared with
the *largest* eigenvalue of surrogate matrices in which every channel is
shifted in time by its own random offset, wrapping around the end. A shift
keeps each channel's rate and autocorrelation and removes only the timing
between channels, which is the same surrogate NMF's search uses
(``randomise_spike_train``). This is the surrogate form of the
Marchenko-Pastur bound used to count cell assemblies (Peyrache et al. 2010;
Lopes-dos-Santos et al. 2013).

Comparing rank by rank instead (Horn's parallel analysis) was tried and
dropped: on a sparse recording, where components 2 to 11 sat within a
hair of the surrogates' at the same rank, the count came out 2 or 11
depending on the seed.
"""

from __future__ import annotations

import numpy as np
from threadpoolctl import threadpool_limits

from meanap.pipeline.nmf import _bin_spike_times

#: Surrogate matrices drawn.
NULL_REPS = 20
#: A component counts when its eigenvalue beats this percentile of the
#: surrogates' largest eigenvalue.
NULL_PERCENTILE = 95.0
#: Cumulative variance at which ``num_pca_components_var95`` is read.
VAR_THRESHOLD = 0.95
#: Components kept by :func:`pca_decompose` for the figure.
N_COMPONENTS_SHOWN = 3

METHODS = ("correlation", "covariance")

#: Arrays in :func:`cal_pca`'s result that are indexed by component, not by
#: node: kept out of the node-level table (see ``step4._NON_NODE_KEYS``).
PCA_NON_NODE_KEYS = frozenset({"pca_var_explained", "pcaRandVarExplained"})


def binned_spike_counts(
    spike_times_list: list[np.ndarray], duration_s: float,
    downsample_freq: float, fs: float,
) -> np.ndarray:
    """Spike counts, ``(n_bins, n_channels)``, in the bins ``cal_nmf`` uses."""
    downsample_freq = min(downsample_freq, fs)
    n_bins = max(int(round(downsample_freq * duration_s)), 1)
    return _bin_spike_times(spike_times_list, duration_s, n_bins)


def bin_activity(activity: np.ndarray, fs: float, downsample_freq: float) -> np.ndarray:
    """A continuous ``(samples, units)`` matrix averaged into the same bins.

    Whole samples per bin, so a frame rate that is not a multiple of
    ``downsample_freq`` gets the nearest bin width that is; samples left over
    at the end are dropped. A frame rate at or below ``downsample_freq`` is
    returned as it is: imaging frames are never interpolated.
    """
    a = np.asarray(activity, dtype=float)
    step = int(round(fs / downsample_freq)) if downsample_freq > 0 else 1
    if step <= 1:
        return a
    n = (a.shape[0] // step) * step
    if n == 0:
        return a
    return a[:n].reshape(n // step, step, a.shape[1]).mean(axis=1)


def _check_method(method: str) -> str:
    m = str(method).lower()
    if m not in METHODS:
        raise ValueError(f"Unknown PCA method {method!r}; expected one of {METHODS}")
    return m


def _prepare(x: np.ndarray, method: str) -> tuple[np.ndarray, np.ndarray]:
    """Centre (and for ``correlation`` scale) the columns that vary.

    Returns the prepared matrix and the boolean mask of the columns kept. A
    column with no variance carries nothing for PCA and cannot be scaled.
    """
    x = np.asarray(x, dtype=float)
    sd = x.std(axis=0, ddof=1) if x.shape[0] > 1 else np.zeros(x.shape[1])
    keep = np.isfinite(sd) & (sd > 0)
    z = x[:, keep] - x[:, keep].mean(axis=0)
    if method == "correlation":
        z = z / sd[keep]
    return z, keep


def _single_blas():
    """BLAS on one thread, as for NMF's fits (``nmf._quiet_single_blas``).

    These matrices are small enough that a threaded BLAS only loses: on a
    32-core machine one 500-unit eigendecomposition took 2.5 s threaded and
    0.04 s on one thread. It also keeps the result independent of core count.
    """
    return threadpool_limits(limits=1, user_api="blas")


def _eigenvalues(z: np.ndarray) -> np.ndarray:
    """Eigenvalues of ``z``'s covariance, largest first, never negative."""
    n = z.shape[0]
    if z.shape[1] == 0 or n < 2:
        return np.zeros(0)
    # The smaller Gram matrix has the same non-zero eigenvalues.
    gram = (z.T @ z) if z.shape[1] <= n else (z @ z.T)
    ev = np.linalg.eigvalsh(gram / (n - 1))[::-1]
    return np.maximum(ev, 0.0)[: min(z.shape)]


def _shift_columns(z: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """Every column rolled by its own random offset, wrapping at the end."""
    n, c = z.shape
    shifts = rng.integers(0, n, size=c)
    rows = (np.arange(n)[:, None] - shifts[None, :]) % n
    return z[rows, np.arange(c)[None, :]]


def pca_decompose(
    x: np.ndarray, method: str = "correlation", n_components: int = N_COMPONENTS_SHOWN,
) -> dict:
    """The leading principal components of ``x``, shape ``(n_bins, n_units)``.

    Returns ``loadings`` ``(k, n_units)`` — unit-length, NaN at units with no
    variance — ``scores`` ``(n_bins, k)``, the projection of the prepared
    matrix on each, and ``var_explained``, the fraction of variance of
    *every* component. Each component's sign is set so that its loadings sum
    to a positive number, which makes a population-wide component read as
    positive and the result repeatable.
    """
    method = _check_method(method)
    z, keep = _prepare(x, method)
    n_units = np.asarray(x).shape[1]
    if z.shape[1] == 0 or z.shape[0] < 2:
        return {"loadings": np.full((0, n_units), np.nan),
                "scores": np.zeros((z.shape[0], 0)), "var_explained": np.zeros(0)}
    with _single_blas():
        if z.shape[1] <= z.shape[0]:
            # Eigenvectors of the units' Gram matrix: far cheaper than an SVD
            # of the whole matrix when there are many more bins than units.
            ev, vec = np.linalg.eigh(z.T @ z)
            ev, vt = np.maximum(ev[::-1], 0.0), vec[:, ::-1].T
        else:
            _, sv, vt = np.linalg.svd(z, full_matrices=False)
            ev = sv ** 2
        k = min(int(n_components), len(ev))
        sign = np.where(vt[:k].sum(axis=1) < 0, -1.0, 1.0)
        components = vt[:k] * sign[:, None]
        scores = z @ components.T
    loadings = np.full((k, n_units), np.nan)
    loadings[:, keep] = components
    total = float(ev.sum())
    return {
        "loadings": loadings,
        "scores": scores,
        "var_explained": (ev / total) if total > 0 else np.zeros(len(ev)),
    }


def cal_pca_from_matrix(
    x: np.ndarray,
    active: np.ndarray | None = None,
    method: str = "correlation",
    rng: np.random.Generator | None = None,
    n_reps: int = NULL_REPS,
) -> dict:
    """PCA dimensionality metrics for an ``(n_bins, n_units)`` activity matrix.

    ``active`` restricts the analysis to those units (default: all); units with
    no variance are dropped as well. Returns

    - ``num_pca_components``: components whose eigenvalue beats the
      ``NULL_PERCENTILE``-th percentile of the largest eigenvalue of
      ``n_reps`` time-shifted surrogates;
    - ``pcaComponentsRelNS``: that number over the number of active units;
    - ``num_pca_components_var95``: components needed to pass 95% of variance;
    - ``pcaVarExplainedPC1``: fraction of variance on the first component;
    - ``pcaParticipationRatio``: ``(Σλ)² / Σλ²`` (Gao et al. 2017), between 1
      (one component holds everything) and the number of units;
    - ``pca_var_explained`` and ``pcaRandVarExplained``: the fraction of
      variance per component, and the surrogates' percentile at each rank on
      the same scale. The first surrogate value is the threshold above.

    With fewer than two varying units there is nothing to decompose: the
    counts are 0 and the fractions NaN.
    """
    method = _check_method(method)
    if rng is None:
        rng = np.random.default_rng()
    x = np.asarray(x, dtype=float)
    if active is not None:
        x = x[:, np.asarray(active, dtype=bool)]
    network_size = x.shape[1]
    z, _ = _prepare(x, method)
    with _single_blas():
        ev = _eigenvalues(z)
    total = float(ev.sum())

    if z.shape[1] < 2 or total <= 0:
        return {
            "num_pca_components": 0,
            "pcaComponentsRelNS": float("nan") if network_size == 0 else 0.0,
            "num_pca_components_var95": 0,
            "pcaVarExplainedPC1": float("nan"),
            "pcaParticipationRatio": float("nan"),
            "pca_var_explained": np.zeros(0),
            "pcaRandVarExplained": np.zeros(0),
        }

    null = np.empty((max(int(n_reps), 1), len(ev)))
    with _single_blas():
        for i in range(null.shape[0]):
            null[i] = _eigenvalues(_shift_columns(z, rng))
    null_ev = np.percentile(null, NULL_PERCENTILE, axis=0)

    num_sig = int(np.count_nonzero(ev > null_ev[0]))
    frac = ev / total
    return {
        "num_pca_components": num_sig,
        "pcaComponentsRelNS": num_sig / network_size,
        "num_pca_components_var95": int(
            np.searchsorted(np.cumsum(frac), VAR_THRESHOLD - 1e-12) + 1),
        "pcaVarExplainedPC1": float(frac[0]),
        "pcaParticipationRatio": float(total ** 2 / np.sum(ev ** 2)),
        "pca_var_explained": frac,
        # Shifting a column leaves its variance alone, so the surrogates share
        # the data's total and the same division puts both on one scale.
        "pcaRandVarExplained": null_ev / total,
    }


def cal_pca(
    spike_times_list: list[np.ndarray],
    spike_counts: np.ndarray,
    duration_s: float,
    downsample_freq: float,
    fs: float,
    min_spike_count: int = 1,
    method: str = "correlation",
    rng: np.random.Generator | None = None,
) -> dict:
    """:func:`cal_pca_from_matrix` on a recording's binned spike counts.

    The matrix and the active set (``spike_counts > min_spike_count``) are the
    ones ``cal_nmf``'s per-rank sweep uses, so the two methods describe the
    same data. Lag-independent: call once per recording.
    """
    x = binned_spike_counts(spike_times_list, duration_s, downsample_freq, fs)
    return cal_pca_from_matrix(
        x, np.asarray(spike_counts) > min_spike_count, method=method, rng=rng)
