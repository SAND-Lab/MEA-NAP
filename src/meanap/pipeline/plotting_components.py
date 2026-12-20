"""The components figure shared by PCA and NMF (``PCA_components`` / ``nNMF``).

One figure per recording: the binned activity the decomposition was fitted
to, how much variance each number of components explains, and for the leading
components where each one sits on the array (its loading per unit) beside
when it is active (its time course).

MATLAB's ``plotNMF.m`` draws each NMF component as its rank-one
reconstruction, a time-by-electrode image the size of the original. Drawing
the two factors separately shows the same thing and puts the electrode
weights on the array, where they can be compared with the network plots.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from meanap.pipeline.figure_output import savefig

_INK, _MUTED, _DATA, _NULL = "#222222", "#8a8a8a", "#3b6ea8", "#9a9a9a"


@dataclass
class ComponentSet:
    """What :func:`plot_activity_components` draws for one decomposition."""

    #: "PCA" or "NMF": names the figure's axes.
    method: str
    #: ``(k, n_units)`` weight of every unit on each component; NaN = not fitted.
    loadings: np.ndarray
    #: ``(n_bins, k)`` time course of each component.
    time_courses: np.ndarray
    #: One title per component, e.g. "PC1: 43% of variance".
    titles: list[str]
    #: Loadings can be negative (PCA): drawn on a diverging scale about zero.
    signed: bool = True
    #: The curve panel: y against component number, and what to call it.
    curve: np.ndarray = field(default_factory=lambda: np.zeros(0))
    curve_label: str = "Variance explained"
    #: The surrogate's curve on the same axes, when there is one.
    null_curve: np.ndarray | None = None
    null_label: str = "Time-shifted surrogate"
    #: Dashed vertical marker on the curve panel: ``(component number, text)``.
    marker: tuple[float, str] | None = None
    #: Dashed horizontal marker, e.g. the 95% line of a cumulative curve.
    level: tuple[float, str] | None = None
    #: Lines of text under the curve panel's title.
    notes: list[str] = field(default_factory=list)


def _marker_area(xy: np.ndarray, ax_side_in: float) -> float:
    """Scatter marker area (pt²) that fills the array without overlapping."""
    from scipy.spatial import cKDTree

    pts = np.unique(xy[np.all(np.isfinite(xy), axis=1)], axis=0)
    if len(pts) < 2:
        return 120.0
    d, _ = cKDTree(pts).query(pts, k=2)
    extent = max(float(np.ptp(pts[:, 0])), float(np.ptp(pts[:, 1])), 1e-9)
    # Nearest-neighbour spacing as a share of the panel, in points.
    diameter = 0.8 * float(np.median(d[:, 1])) / (extent * 1.15) * ax_side_in * 72
    return float(np.clip(diameter ** 2, 3.0, 220.0))


def _draw_map(fig, ax, coords: np.ndarray | None, loading: np.ndarray,
              signed: bool, noun: str, vmax: float) -> None:
    """One component's loadings at each unit's position."""
    if coords is None or len(coords) != len(loading):
        # No positions: the loadings in unit order are still worth reading.
        ok = np.isfinite(loading)
        ax.bar(np.nonzero(ok)[0] + 1, loading[ok], color=_DATA, width=0.9)
        ax.axhline(0, color=_MUTED, lw=0.6)
        ax.set_xlabel(noun.capitalize(), fontsize=8, color=_INK)
        ax.set_ylabel("Loading", fontsize=8, color=_INK)
        return
    xy = np.asarray(coords, dtype=float)
    ok = np.isfinite(loading) & np.all(np.isfinite(xy), axis=1)
    box = ax.get_position()
    # The array is drawn square in the smaller side of its panel, beside the
    # colour bar.
    area = _marker_area(xy, min(0.8 * box.width * fig.get_figwidth(),
                                box.height * fig.get_figheight()))
    if np.any(~ok):
        ax.scatter(xy[~ok, 0], xy[~ok, 1], s=area, color="#e3e3e3", edgecolor="none")
    cmap, lo = ("RdBu_r", -vmax) if signed else ("viridis", 0.0)
    sc = ax.scatter(xy[ok, 0], xy[ok, 1], c=loading[ok], s=area, cmap=cmap,
                    vmin=lo, vmax=vmax, edgecolor="none")
    cb = fig.colorbar(sc, ax=ax, fraction=0.046, pad=0.04, location="left")
    cb.set_label("Loading", fontsize=7)
    cb.ax.tick_params(labelsize=6)
    ax.set_aspect("equal", adjustable="datalim")
    ax.set_xticks([])
    ax.set_yticks([])
    for side in ax.spines.values():
        side.set_visible(False)


def plot_activity_components(
    activity: np.ndarray,
    bin_s: float,
    comp: ComponentSet,
    out_path: Path,
    *,
    coords: np.ndarray | None = None,
    title: str = "",
    noun: str = "electrode",
    activity_label: str = "Spikes per bin",
) -> bool:
    """Draw one decomposition of ``activity``, shape ``(n_bins, n_units)``.

    ``coords`` is ``(n_units, 2)``, in the same unit order as the columns of
    ``activity`` and of ``comp.loadings``; without it the loadings are drawn
    as bars in unit order. Returns ``False``, drawing nothing, when there are
    no components.
    """
    activity = np.asarray(activity, dtype=float)
    k = int(min(len(comp.loadings), np.asarray(comp.time_courses).shape[1]))
    if k == 0 or activity.size == 0:
        return False
    n_bins, n_units = activity.shape
    t_end = n_bins * bin_s

    fig = plt.figure(figsize=(13, 2.9 + 2.25 * k))
    gs = fig.add_gridspec(1 + k, 2, width_ratios=[1, 2.9],
                          height_ratios=[1.25] + [1] * k, hspace=0.55, wspace=0.16,
                          top=1 - 0.75 / (2.9 + 2.25 * k))

    # Top right: the matrix the components were fitted to.
    ax_act = fig.add_subplot(gs[0, 1])
    positive = activity[activity > 0]
    vmax = float(np.percentile(positive, 99)) if positive.size else 1.0
    im = ax_act.imshow(activity.T, aspect="auto", origin="lower", cmap="gray_r",
                       vmin=0, vmax=vmax or 1.0, interpolation="antialiased",
                       extent=(0, t_end, 0.5, n_units + 0.5), rasterized=True)
    cb = fig.colorbar(im, ax=ax_act, fraction=0.025, pad=0.01)
    cb.set_label(activity_label, fontsize=7)
    cb.ax.tick_params(labelsize=6)
    ax_act.set_ylabel(noun.capitalize(), fontsize=8, color=_INK)
    ax_act.set_title("Activity", fontsize=9, color=_INK)
    ax_act.tick_params(labelbottom=False)

    # Top left: how much each number of components explains.
    ax_c = fig.add_subplot(gs[0, 0])
    curve = np.asarray(comp.curve, dtype=float)
    shown = len(curve)
    if comp.marker is not None and comp.null_curve is not None:
        # A scree curve is all in its first few components.
        shown = int(min(len(curve), max(10, 2 * comp.marker[0] + 4)))
    x = np.arange(1, shown + 1)
    ax_c.plot(x, curve[:shown], "-o", color=_DATA, ms=3, lw=1.4, label="Recording")
    if comp.null_curve is not None and len(comp.null_curve):
        ax_c.plot(x, np.asarray(comp.null_curve, dtype=float)[:shown], "-", color=_NULL,
                  lw=1.2, label=comp.null_label)
    if comp.level is not None:
        ax_c.axhline(comp.level[0], color=_MUTED, lw=0.8, ls="--")
        ax_c.text(shown, comp.level[0], comp.level[1] + " ", fontsize=6.5, color=_MUTED,
                  ha="right", va="bottom")
    if comp.marker is not None and comp.marker[0] >= 1:
        ax_c.axvline(comp.marker[0] + 0.5 if comp.null_curve is not None else comp.marker[0],
                     color=_MUTED, lw=0.8, ls="--")
    ax_c.set_xlim(0.5, max(shown, 1) + 0.5)
    ax_c.set_ylim(bottom=0)
    ax_c.set_xlabel(f"{comp.method} component", fontsize=8, color=_INK)
    ax_c.set_ylabel(comp.curve_label, fontsize=8, color=_INK)
    if comp.null_curve is not None:
        ax_c.legend(fontsize=6.5, frameon=False, loc="upper right")
    ax_c.set_title("\n".join(comp.notes) if comp.notes else comp.curve_label,
                   fontsize=8, color=_INK)

    # One row per component: where it is, then when.
    loadings = np.asarray(comp.loadings, dtype=float)[:k]
    finite = loadings[np.isfinite(loadings)]
    load_max = float(np.max(np.abs(finite))) if finite.size else 1.0
    t = (np.arange(n_bins) + 0.5) * bin_s
    last_ax = None
    for i in range(k):
        ax_m = fig.add_subplot(gs[1 + i, 0])
        _draw_map(fig, ax_m, coords, loadings[i], comp.signed, noun, load_max or 1.0)
        ax_m.set_title(comp.titles[i] if i < len(comp.titles) else f"Component {i + 1}",
                       fontsize=9, color=_INK)

        ax_t = fig.add_subplot(gs[1 + i, 1], sharex=ax_act)
        ax_t.plot(t, np.asarray(comp.time_courses)[:, i], color=_DATA, lw=0.6)
        if comp.signed:
            ax_t.axhline(0, color=_MUTED, lw=0.5)
        ax_t.set_ylabel("Score" if comp.signed else "Activation", fontsize=8, color=_INK)
        ax_t.tick_params(labelbottom=(i == k - 1))
        last_ax = ax_t
    last_ax.set_xlabel("Time (s)", fontsize=8, color=_INK)
    ax_act.set_xlim(0, t_end)

    for ax in fig.axes:
        ax.tick_params(labelsize=7, colors=_INK)
        for side in ("top", "right"):
            ax.spines[side].set_visible(False)
    if title:
        fig.suptitle(title, fontsize=10, color=_INK, y=1 - 0.12 / (2.9 + 2.25 * k))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    savefig(fig, out_path, default_dpi=150, bbox_inches="tight")
    plt.close(fig)
    return True


def pca_component_set(activity: np.ndarray, metrics: dict, method: str,
                      n_components: int = 3) -> ComponentSet:
    """The PCA of ``activity`` (already restricted to nothing: every unit),
    laid out for the figure. ``metrics`` supplies the surrogate curve and the
    counts ``cal_pca`` found; the decomposition itself is recomputed, which is
    exact — PCA has no random start."""
    from meanap.pipeline.pca import pca_decompose

    d = pca_decompose(activity, method=method, n_components=n_components)
    var = np.asarray(d["var_explained"], dtype=float)
    n_sig = metrics.get("num_pca_components")
    notes = []
    if n_sig is not None and np.isfinite(n_sig):
        notes.append(f"{int(n_sig)} component{'' if int(n_sig) == 1 else 's'} above chance")
    n95, pr = metrics.get("num_pca_components_var95"), metrics.get("pcaParticipationRatio")
    extra = []
    if n95 is not None and np.isfinite(n95):
        extra.append(f"{int(n95)} for 95% of variance")
    if pr is not None and np.isfinite(pr):
        extra.append(f"participation ratio {float(pr):.1f}")
    if extra:
        notes.append(", ".join(extra))
    null = metrics.get("pcaRandVarExplained")
    return ComponentSet(
        method="PCA", loadings=d["loadings"], time_courses=d["scores"],
        titles=[f"PC{i + 1}: {100 * var[i]:.1f}% of variance" for i in range(len(d["loadings"]))],
        signed=True, curve=var, curve_label="Variance explained",
        null_curve=None if null is None else np.asarray(null, dtype=float),
        marker=None if n_sig is None or not np.isfinite(n_sig) else (int(n_sig), ""),
        # The count's threshold: the surrogates' largest eigenvalue.
        level=None if null is None or not len(null) else (float(np.asarray(null)[0]), "chance"),
        notes=notes,
    )


def nmf_component_set(activity: np.ndarray, active: np.ndarray, metrics: dict,
                      seed: int, n_components: int = 3) -> ComponentSet | None:
    """NMF components of ``activity`` laid out for the figure, or ``None``.

    Fitted here, on the active units, at rank ``n_components`` (or
    ``num_nnmf_components`` when that is smaller). Not at the rank the search
    chose: NMF components are not nested, so the first three of a rank-40 fit
    are three arbitrary pieces of it — often single electrodes — while a
    rank-3 fit is the best three-component account of the recording, which is
    what the PCA figure beside it shows. NMF starts from a random matrix:
    these are *a* solution at that rank, seeded by ``seed``. They are ordered
    by how much of the reconstruction each carries.
    """
    from meanap.pipeline.nmf import _fit_all

    active = np.asarray(active, dtype=bool)
    n_comp = metrics.get("num_nnmf_components")
    if n_comp is None or not np.isfinite(n_comp) or not active.any():
        return None
    x = np.asarray(activity, dtype=float)[:, active]
    rank = int(np.clip(min(int(n_comp), n_components), 1, min(x.shape)))
    w, h, _ = _fit_all([(x, rank, int(seed))], 1)[0]
    energy = np.sum(w ** 2, axis=0) * np.sum(h ** 2, axis=1)
    if not np.any(energy > 0):
        return None
    order = np.argsort(energy)[::-1][:n_components]
    # Scale each pair so the loading is unit length, as a PCA loading is, and
    # the time course carries the size.
    norm = np.linalg.norm(h[order], axis=1)
    norm[norm == 0] = 1.0
    loadings = np.full((len(order), active.size), np.nan)
    loadings[:, active] = h[order] / norm[:, None]
    share = energy[order] / energy.sum()
    curve = np.asarray(metrics.get("nnmf_var_explained", []), dtype=float)
    notes = [f"{int(n_comp)} component{'' if int(n_comp) == 1 else 's'} beat the shuffled recording",
             f"rank-{rank} fit shown"]
    return ComponentSet(
        method="NMF", loadings=loadings, time_courses=w[:, order] * norm[None, :],
        titles=[f"NMF component {i + 1}: {100 * share[i]:.0f}% of the fit"
                for i in range(len(order))],
        signed=False, curve=curve, curve_label="Variance explained (cumulative)",
        marker=(int(n_comp), ""), level=(0.95, "95%"), notes=notes,
    )
