"""Figures for the CAT-NAP cell-type subnetwork analysis.

Two families, matching the two questions the analysis answers:

*Graphs* — where the subnetworks sit in the field of view.
  - :func:`plot_subnetwork_spatial` — the whole network, nodes coloured by cell
    type and edges coloured by whether they stay within a type or cross between
    types.
  - :func:`plot_subnetwork_panels` — the same coordinates repeated per group,
    each panel showing only that group's induced subgraph.

*Comparisons* — how the subnetworks differ.
  - :func:`plot_node_metrics_by_group` — half-violin distributions of
    whole-network node metrics, split by cell type.
  - :func:`plot_subnetwork_metric_bars` — recording-level metrics recomputed on
    each induced subgraph.
  - :func:`plot_edge_mix_matrix` — group × group density / mean-weight heatmaps.

Node coordinates are suite2p cell centroids (``res.coords``), so these render
in imaging space; the ``y`` axis is inverted to match the image convention used
by the other CAT-NAP figures.
"""

from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from meanap.pipeline.figure_output import savefig
import pandas as pd

from meanap.catnap.subnetwork import CellTypeGroups, WHOLE_NETWORK
from meanap.pipeline.metric_limits import metric_limits
from meanap.pipeline.plotting_step4 import _half_violin

# Qualitative palette for cell-type groups — distinguishable in print and for
# the common forms of colour-vision deficiency (Okabe–Ito, reordered so the
# first two entries read as a clear pair for an excitatory/inhibitory split).
# Okabe–Ito's yellow is meant for filled areas; as the hairline strokes these
# graphs are made of it washes out on white, so it sits last and is darkened.
_TYPE_COLORS = [
    (0.000, 0.447, 0.698),   # blue
    (0.835, 0.369, 0.000),   # vermillion
    (0.000, 0.620, 0.451),   # bluish green
    (0.800, 0.475, 0.655),   # reddish purple
    (0.337, 0.706, 0.913),   # sky blue
    (0.902, 0.624, 0.000),   # orange
    (0.690, 0.640, 0.090),   # darkened yellow
]
_UNASSIGNED_COLOR = (0.65, 0.65, 0.65)
_WHOLE_COLOR = (0.35, 0.35, 0.35)


def group_colors(names: list[str]) -> dict[str, tuple]:
    """Stable colour per group name, with fixed colours for the two
    pseudo-groups (:data:`WHOLE_NETWORK`, ``"Unassigned"``)."""
    colors: dict[str, tuple] = {}
    i = 0
    for name in names:
        if name == WHOLE_NETWORK:
            colors[name] = _WHOLE_COLOR
        elif name == "Unassigned":
            colors[name] = _UNASSIGNED_COLOR
        else:
            colors[name] = _TYPE_COLORS[i % len(_TYPE_COLORS)]
            i += 1
    return colors


# Above this many drawn edges a spatial plot is an unreadable hairball, so only
# the strongest EDGE_DISPLAY_LIMIT are rendered — always annotated on the
# figure, never silently. Metrics are computed on the full graph regardless.
# Calcium imaging peak/STTC networks routinely exceed 80% density, so this bites often.
EDGE_DISPLAY_LIMIT = 3000


def _edge_segments(
    adj: np.ndarray,
    coords: np.ndarray,
    keep: np.ndarray | None = None,
    limit: int | None = EDGE_DISPLAY_LIMIT,
) -> tuple[list, np.ndarray, int]:
    """Line segments + weights for above-zero upper-triangle edges.

    ``keep`` is an optional ``(n, n)`` boolean mask selecting which edges to
    include (e.g. only within-group ones). ``limit`` keeps only the strongest
    that many edges.

    Returns ``(segments, weights, n_total)`` — ``n_total`` being the edge count
    *before* the limit, so callers can report what was dropped.
    """
    iu = np.triu_indices(adj.shape[0], k=1)
    weights = adj[iu]
    sel = weights > 0
    if keep is not None:
        sel &= keep[iu]
    rows, cols, weights = iu[0][sel], iu[1][sel], weights[sel]
    n_total = int(weights.size)

    if limit is not None and n_total > limit:
        strongest = np.argpartition(weights, n_total - limit)[n_total - limit:]
        rows, cols, weights = rows[strongest], cols[strongest], weights[strongest]

    segments = [
        [(coords[r, 0], coords[r, 1]), (coords[c, 0], coords[c, 1])]
        for r, c in zip(rows, cols)
    ]
    return segments, weights, n_total


def _draw_edges(ax, segments, weights, color, w_max: float, alpha=1.0, zorder=1,
                crowding_n: int | None = None):
    """Draw edges as a single LineCollection, width scaled by weight.

    One collection rather than per-edge ``plot`` calls: a dense calcium imaging network has
    tens of thousands of edges, and the per-artist overhead dominates otherwise.
    Line width and opacity both taper as the collection grows, so a dense graph
    reads as a texture instead of a solid block.

    ``crowding_n`` overrides the edge count that tapering is derived from. Pass
    the figure's *total* edge count when several groups share one axes,
    otherwise a small group is drawn bold against a faded large one and reads
    as the dominant structure when it is the opposite.
    """
    from matplotlib.collections import LineCollection

    if not segments:
        return
    n = crowding_n if crowding_n is not None else len(segments)
    max_width = 2.5 if n < 500 else (1.2 if n < 2000 else 0.6)
    crowding = min(1.0, 400 / max(n, 1)) ** 0.35
    widths = 0.15 + max_width * (np.asarray(weights) / max(w_max, 1e-12))
    ax.add_collection(LineCollection(
        segments, linewidths=widths, colors=[color],
        alpha=alpha * max(crowding, 0.12), zorder=zorder,
    ))


def _edge_caption(n_drawn: int, n_total: int) -> str:
    """Edge-count text, stating the display cap whenever it applied."""
    if n_drawn < n_total:
        return f"{n_total} edges (strongest {n_drawn} drawn)"
    return f"{n_total} edges"


def _style_spatial_axes(ax, coords: np.ndarray) -> None:
    pad = 0.05 * max(np.ptp(coords[:, 0]), np.ptp(coords[:, 1]), 1e-9)
    ax.set_xlim(coords[:, 0].min() - pad, coords[:, 0].max() + pad)
    ax.set_ylim(coords[:, 1].max() + pad, coords[:, 1].min() - pad)  # image convention
    ax.set_aspect("equal")
    ax.axis("off")


def plot_subnetwork_spatial(
    adj_m: np.ndarray,
    coords: np.ndarray,
    groups: CellTypeGroups,
    out_path: Path,
    title: str = "",
    node_size: float = 22.0,
) -> None:
    """Whole network with nodes coloured by cell type and edges by mixing.

    Between-group edges are drawn first in pale grey so the within-group
    structure — the thing the subnetwork analysis is about — sits on top.
    Nodes belonging to more than one group get a second, smaller ring in the
    other group's colour (the same convention MATLAB's
    ``StandardisedNetworkPlot.m`` uses for cell types).
    """
    adj = np.asarray(adj_m, dtype=float).copy()
    np.fill_diagonal(adj, 0.0)
    coords = np.asarray(coords, dtype=float)
    colors = group_colors(groups.names)
    w_max = float(adj.max()) if adj.size else 1.0

    fig, ax = plt.subplots(figsize=(9, 9))
    fig.patch.set_facecolor("white")

    within_any = np.zeros(adj.shape, dtype=bool)
    for i in range(groups.n_groups):
        m = groups.masks[:, i]
        within_any |= np.outer(m, m)

    # Collect every group's edges before drawing any, so all collections can
    # share one crowding scale (see _draw_edges).
    layers = [((0.75, 0.75, 0.75), 0.45, 1,
               "between-type", _edge_segments(adj, coords, keep=~within_any))]
    for i, name in enumerate(groups.names):
        m = groups.masks[:, i]
        layers.append((colors[name], 0.85, 2, name,
                       _edge_segments(adj, coords, keep=np.outer(m, m))))
    total_drawn = sum(len(segs) for *_, (segs, _, _) in layers)

    captions = []
    for color, alpha, zorder, label, (segs, wts, n_edges) in layers:
        _draw_edges(ax, segs, wts, color, w_max, alpha=alpha, zorder=zorder,
                    crowding_n=total_drawn)
        captions.append(f"{label}: {_edge_caption(len(segs), n_edges)}")

    assigned = groups.masks.any(axis=1) if groups.n_groups else np.zeros(len(coords), bool)
    ax.scatter(coords[~assigned, 0], coords[~assigned, 1], s=node_size * 0.5,
               c=[_UNASSIGNED_COLOR], edgecolors="none", zorder=3)

    # Concentric rings (large first) let a node in several groups show all of
    # them — MATLAB's StandardisedNetworkPlot.m convention. When memberships
    # are disjoint no rings are needed, and shrinking later groups would just
    # make them read as less important, so keep every node the same size.
    overlapping = groups.n_groups > 1 and bool((groups.masks.sum(axis=1) > 1).any())
    sizes = (np.linspace(1.0, 0.45, groups.n_groups) * node_size if overlapping
             else np.full(max(groups.n_groups, 1), node_size))
    for i, name in enumerate(groups.names):
        m = groups.masks[:, i]
        ax.scatter(coords[m, 0], coords[m, 1], s=sizes[i], c=[colors[name]],
                   edgecolors="white", linewidths=0.3, zorder=4 + i)

    handles = [plt.Line2D([], [], marker="o", linestyle="", color=colors[n],
                          markersize=7, label=f"{n} (n={int(groups.masks[:, i].sum())})")
               for i, n in enumerate(groups.names)]
    if (~assigned).any():
        handles.append(plt.Line2D([], [], marker="o", linestyle="", color=_UNASSIGNED_COLOR,
                                  markersize=5, label=f"Unassigned (n={int((~assigned).sum())})"))
    handles.append(plt.Line2D([], [], color=(0.75, 0.75, 0.75), lw=1.5, label="between-type edge"))
    ax.legend(handles=handles, loc="upper right", fontsize=8, frameon=False)

    _style_spatial_axes(ax, coords)
    ax.set_title("\n".join([title] + ["  ·  ".join(captions)]) if title
                 else "  ·  ".join(captions), fontsize=10)
    fig.tight_layout()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    savefig(fig, out_path, default_dpi=150)
    plt.close(fig)


def plot_subnetwork_panels(
    adj_m: np.ndarray,
    coords: np.ndarray,
    groups: CellTypeGroups,
    out_path: Path,
    title: str = "",
    node_size: float = 20.0,
) -> None:
    """One panel per group showing only that group's induced subgraph.

    Every panel shares the whole recording's axis limits and edge-width scale,
    so the panels are directly comparable to each other and to the leading
    whole-network reference panel. Non-member cells stay visible as faint grey
    dots to keep the spatial context.
    """
    adj = np.asarray(adj_m, dtype=float).copy()
    np.fill_diagonal(adj, 0.0)
    coords = np.asarray(coords, dtype=float)
    colors = group_colors(groups.names)
    w_max = float(adj.max()) if adj.size else 1.0

    panels = [WHOLE_NETWORK] + list(groups.names)
    n_cols = min(3, len(panels))
    n_rows = int(np.ceil(len(panels) / n_cols))
    fig, axes = plt.subplots(n_rows, n_cols, figsize=(5.2 * n_cols, 5.2 * n_rows),
                             squeeze=False)
    fig.patch.set_facecolor("white")

    for ax, name in zip(axes.ravel(), panels):
        if name == WHOLE_NETWORK:
            mask = np.ones(adj.shape[0], dtype=bool)
            color = _WHOLE_COLOR
        else:
            mask = groups.masks[:, groups.names.index(name)]
            color = colors[name]

        ax.scatter(coords[:, 0], coords[:, 1], s=node_size * 0.35,
                   c=[(0.87, 0.87, 0.87)], edgecolors="none", zorder=1)
        segs, wts, n_edges = _edge_segments(adj, coords, keep=np.outer(mask, mask))
        _draw_edges(ax, segs, wts, color, w_max, alpha=0.8, zorder=2)
        ax.scatter(coords[mask, 0], coords[mask, 1], s=node_size, c=[color],
                   edgecolors="white", linewidths=0.3, zorder=3)

        n_nodes = int(mask.sum())
        possible = n_nodes * (n_nodes - 1) / 2
        dens = n_edges / possible if possible else np.nan
        ax.set_title(f"{name}\n{n_nodes} cells · {_edge_caption(len(segs), n_edges)}"
                     f" · density {dens:.3f}", fontsize=10)
        _style_spatial_axes(ax, coords)

    for ax in axes.ravel()[len(panels):]:
        ax.axis("off")

    if title:
        fig.suptitle(title, fontsize=12)
    fig.tight_layout()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    savefig(fig, out_path, default_dpi=150)
    plt.close(fig)


def plot_node_metrics_by_group(
    node_df: pd.DataFrame,
    metrics: list[str],
    out_path: Path,
    title: str = "",
    rng: np.random.Generator | None = None,
) -> None:
    """Half-violin distributions of whole-network node metrics, split by group.

    These are metrics of each cell's role in the **whole** network — the
    subnetworks are used only to label the cells, not to rebuild the graph. So
    a higher participation coefficient for inhibitory cells here means they
    connect across more modules of the full network, which is a different (and
    usually more interesting) claim than the induced-subgraph comparison in
    :func:`plot_subnetwork_metric_bars`.

    Uses the same ``HalfViolinPlot.m`` renderer as the rest of the pipeline:
    KDE on the right, jittered points on the left, mean ± SEM in black.
    """
    if node_df.empty:
        return
    metrics = [m for m in metrics if m in node_df.columns]
    if not metrics:
        return

    order = [g for g in node_df["Group"].unique() if g != "Unassigned"]
    order += [g for g in node_df["Group"].unique() if g == "Unassigned"]
    colors = group_colors(order)

    n_cols = min(3, len(metrics))
    n_rows = int(np.ceil(len(metrics) / n_cols))
    fig, axes = plt.subplots(n_rows, n_cols, figsize=(4.0 * n_cols, 3.4 * n_rows),
                             squeeze=False)
    fig.patch.set_facecolor("white")

    for ax, metric in zip(axes.ravel(), metrics):
        for pos, grp in enumerate(order, start=1):
            values = node_df.loc[node_df["Group"] == grp, metric].to_numpy(dtype=float)
            _half_violin(ax, values, pos=pos, colour=colors[grp], width=0.3, rng=rng,
                         limits=metric_limits(metric))
        ax.set_xticks(range(1, len(order) + 1))
        ax.set_xticklabels([f"{g}\n(n={int((node_df['Group'] == g).sum())})" for g in order],
                           fontsize=8)
        ax.set_xlim(0.4, len(order) + 0.8)
        ax.set_ylabel(metric, fontsize=9)
        ax.spines[["top", "right"]].set_visible(False)

    for ax in axes.ravel()[len(metrics):]:
        ax.axis("off")

    if title:
        fig.suptitle(title, fontsize=12)
    fig.tight_layout()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    savefig(fig, out_path, default_dpi=150)
    plt.close(fig)


def plot_subnetwork_metric_bars(
    summary: pd.DataFrame,
    metrics: list[str],
    out_path: Path,
    title: str = "",
) -> None:
    """Recording-level metrics recomputed on each group's induced subgraph.

    Unlike :func:`plot_node_metrics_by_group`, these describe the subnetwork as
    a graph in its own right (its density, global efficiency, small-worldness,
    …). The :data:`WHOLE_NETWORK` bar is the whole-network reference.

    Density-like metrics are strongly size-dependent, so each bar is annotated
    with the number of active nodes the metric was computed over — a
    difference between two groups of very different size should be read with
    that in mind.
    """
    if summary.empty:
        return
    metrics = [m for m in metrics if m in summary.columns
               and summary[m].notna().any()]
    if not metrics:
        return

    order = list(summary["Group"])
    colors = group_colors(order)
    n_cols = min(3, len(metrics))
    n_rows = int(np.ceil(len(metrics) / n_cols))
    fig, axes = plt.subplots(n_rows, n_cols, figsize=(4.0 * n_cols, 3.4 * n_rows),
                             squeeze=False)
    fig.patch.set_facecolor("white")

    for ax, metric in zip(axes.ravel(), metrics):
        values = summary[metric].to_numpy(dtype=float)
        bars = ax.bar(range(len(order)), values,
                      color=[colors[g] for g in order], width=0.65)
        finite = values[np.isfinite(values)]
        span = (max(finite.max(), 0.0) - min(finite.min(), 0.0)) if finite.size else 1.0
        offset = 0.02 * max(span, 1e-9)
        for bar, value, a_n in zip(bars, values, summary["aN"]):
            if not np.isfinite(value):
                continue
            # Sit outside the bar on whichever side it grows — an all-negative
            # metric (SWw is routinely negative) would otherwise print the
            # label inside the bar, in low-contrast grey on the bar colour.
            above = value >= 0
            ax.text(bar.get_x() + bar.get_width() / 2,
                    value + (offset if above else -offset), f"n={int(a_n)}",
                    ha="center", va="bottom" if above else "top",
                    fontsize=7, color="0.3")
        ax.margins(y=0.12)
        ax.set_xticks(range(len(order)))
        ax.set_xticklabels(order, fontsize=8, rotation=20, ha="right")
        ax.set_ylabel(metric, fontsize=9)
        ax.spines[["top", "right"]].set_visible(False)

    for ax in axes.ravel()[len(metrics):]:
        ax.axis("off")

    if title:
        fig.suptitle(title, fontsize=12)
    fig.tight_layout()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    savefig(fig, out_path, default_dpi=150)
    plt.close(fig)


def plot_edge_mix_matrix(
    edge_mix: pd.DataFrame,
    groups: CellTypeGroups,
    out_path: Path,
    title: str = "",
) -> None:
    """Group × group heatmaps of edge density and mean edge weight.

    The diagonal is within-type connectivity, the off-diagonal between-type.
    A diagonal that dominates means cell types wire preferentially among
    themselves — assortative mixing by type.
    """
    if edge_mix.empty or groups.n_groups == 0:
        return

    names = groups.names
    n = len(names)
    fields = [("Density", "edge density"), ("MeanWeightNonzero", "mean weight (edges present)")]

    fig, axes = plt.subplots(1, len(fields), figsize=(5.6 * len(fields), 5.0), squeeze=False)
    fig.patch.set_facecolor("white")

    for ax, (field, label) in zip(axes.ravel(), fields):
        mat = np.full((n, n), np.nan)
        for _, row in edge_mix.iterrows():
            if row["GroupA"] not in names or row["GroupB"] not in names:
                continue
            i, j = names.index(row["GroupA"]), names.index(row["GroupB"])
            mat[i, j] = mat[j, i] = row[field]

        im = ax.imshow(mat, cmap="viridis")
        ax.set_xticks(range(n), names, fontsize=9, rotation=25, ha="right")
        ax.set_yticks(range(n), names, fontsize=9)
        for i in range(n):
            for j in range(n):
                if not np.isfinite(mat[i, j]):
                    continue
                # Contrast against the cell's actual colour, not against the
                # data mean — viridis is dark at the low end and bright at the
                # high end regardless of what the numbers happen to be.
                dark_cell = float(im.norm(mat[i, j])) < 0.6
                ax.text(j, i, f"{mat[i, j]:.3g}", ha="center", va="center", fontsize=9,
                        color="white" if dark_cell else "black")
        ax.set_title(label, fontsize=10)
        fig.colorbar(im, ax=ax, fraction=0.046)

    if title:
        fig.suptitle(title, fontsize=12)
    fig.tight_layout()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    savefig(fig, out_path, default_dpi=150)
    plt.close(fig)


# ── One marker's two sub-networks, for the 5H analysis ───────────────────────

#: Share of a recording's connections drawn in :func:`plot_marker_subnetworks`.
#: Calcium networks run at 0.85-0.97 density, where drawing every edge (or the
#: strongest few thousand, which is nearly every edge) shows no structure.
MARKER_EDGE_SHARE = 0.05

_POS_COLOR = (0.835, 0.369, 0.000)    # vermillion
_NEG_COLOR = (0.000, 0.447, 0.698)    # blue
_BETWEEN_COLOR = (0.45, 0.45, 0.45)


def _top_share(values: np.ndarray, share: float) -> float:
    """The weight above which *share* of the (upper-triangle) pairs lie."""
    positive = values[values > 0]
    if positive.size == 0:
        return np.inf
    return float(np.quantile(values, 1 - share)) if np.mean(values > 0) > share \
        else float(positive.min())


#: Label shuffles behind the "against chance" panels of
#: :func:`plot_marker_subnetworks`. Matrix products, so a second or less.
MARKER_SHUFFLES = 1000


def _pair_cartoon(ax, left, right, line, name: str) -> None:
    """A column header: two cells joined by a connection, and what it is called."""
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.axis("off")
    ax.plot([0.36, 0.64], [0.66, 0.66], color=line, lw=5, solid_capstyle="round",
            zorder=1)
    ax.scatter([0.36, 0.64], [0.66, 0.66], s=520, c=[left, right],
               edgecolors="white", linewidths=1.5, zorder=2)
    ax.text(0.5, 0.12, name, ha="center", va="center", fontsize=15, fontweight="bold")


def _cells_cartoon(ax, entries, name: str) -> None:
    """The first column's header: the kinds of cell, each a dot with its count."""
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.axis("off")
    xs = np.linspace(0.17, 0.83, len(entries))
    for x, (colour, label, size) in zip(xs, entries):
        ax.scatter([x], [0.74], s=size, c=[colour], edgecolors="white",
                   linewidths=1.5, zorder=2)
        ax.text(x, 0.44, label, ha="center", va="center", fontsize=10.5)
    ax.text(0.5, 0.12, name, ha="center", va="center", fontsize=15, fontweight="bold")


def _chance_panel(ax, observed: float, null: np.ndarray, *, what: str) -> None:
    """Where the recording's segregation falls among label shuffles."""
    from meanap.stats.subnetworks import null_summary

    values = null[np.isfinite(null)]
    summary = null_summary(observed, null)
    z, p = summary["Z"], summary["P"]
    shuffle_colour, observed_colour = (0.72, 0.72, 0.72), (0.10, 0.10, 0.10)
    if values.size:
        lo, hi = np.percentile(values, [2.5, 97.5])
        ax.axvspan(lo, hi, color=(0.93, 0.93, 0.93), zorder=0, lw=0)
        ax.hist(values, bins=30, color=shuffle_colour, edgecolor="white",
                linewidth=0.4, zorder=1)
    ax.axvline(observed, color=observed_colour, lw=2.5, zorder=3)
    top = ax.get_ylim()[1]
    ax.set_ylim(0, top * 1.28)
    # The label sits on the side of the line with more room.
    span = ax.get_xlim()
    right = observed < (span[0] + span[1]) / 2
    ax.text(observed, top * 1.24, ("  " if right else "") + "this recording"
            + ("" if right else "  "), ha="left" if right else "right", va="top",
            fontsize=10, fontweight="bold", color=observed_colour)
    if values.size:
        ax.text(float(np.median(values)), top * 1.04, "shuffled labels",
                ha="center", va="bottom", fontsize=9.5, color=(0.40, 0.40, 0.40))
    if not np.isfinite(z):
        verdict = "Cannot be compared with chance"
    elif p < 0.05:
        verdict = ("More segregated than chance" if z > 0
                   else "More mixed than chance")
    else:
        verdict = "No different from chance"
    p_text = f"p = {p:.3f}" if p >= 0.001 else "p < 0.001"
    ax.set_title(f"{verdict}\n"
                 + (f"z = {z:+.2f},  {p_text}" if np.isfinite(z) else ""),
                 fontsize=11.5, fontweight="bold")
    ax.set_xlabel(f"within-type minus between-type {what}\n"
                  "(right: same-type cells connect more)", fontsize=9.5)
    ax.set_ylabel("shuffles", fontsize=9.5)
    ax.tick_params(labelsize=8.5)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)


def plot_marker_subnetworks(
    adj_m: np.ndarray,
    coords: np.ndarray,
    positive: np.ndarray,
    labelled: np.ndarray,
    out_path: Path,
    *,
    marker: str,
    title: str = "",
    share: float = MARKER_EDGE_SHARE,
    background: tuple | None = None,
    node_size: float = 18.0,
    n_shuffles: int = MARKER_SHUFFLES,
) -> Path | None:
    """A recording's ``marker+`` and ``marker-`` sub-networks, and whether they
    are segregated.

    *adj_m* and *coords* cover the network's cells; *labelled* marks those
    with a ``+``/``-`` call for *marker* and *positive* their state (ignored
    where unlabelled). Two rows share one layout:

    * **Strongest connections**: the top *share* of the labelled cells'
      pairs by weight, one cutoff for every panel.
    * **Stronger than expected**: the top *share* by weight minus each pair's
      expected weight given its two cells' strengths and their distance
      (:func:`meanap.stats.subnetworks.expected_weights`). A type that is
      merely more connected, or a pair that is merely close, does not stand
      out here.

    Columns, each headed by a drawing of what it shows: every labelled cell
    with edges coloured by pair type, then the ``+`` sub-network, the ``-``
    sub-network and the edges between them. Each of those three says what
    share of its pairs made the cut: were type irrelevant, every kind of pair
    would have the same share, *share* itself.

    The last column answers whether the recording is segregated: the row's
    segregation score (within-type minus between-type mean, of the weights in
    the first row and of the weights beyond expectation in the second) against
    the same score under *n_shuffles* shuffles of the labels.
    """
    from scipy.spatial.distance import pdist, squareform

    from meanap.stats.subnetworks import expected_weights, shuffle_null

    adj = np.nan_to_num(np.asarray(adj_m, dtype=float))
    adj[adj < 0] = 0
    np.fill_diagonal(adj, 0)
    coords = np.asarray(coords, dtype=float)
    labelled = np.asarray(labelled, dtype=bool)
    pos = labelled & np.asarray(positive, dtype=bool)
    neg = labelled & ~np.asarray(positive, dtype=bool)
    if pos.sum() < 2 or neg.sum() < 2:
        return None

    idx = np.flatnonzero(labelled)
    sub = adj[np.ix_(idx, idx)]
    resid_sub = sub - expected_weights(sub, squareform(pdist(coords[idx])))
    resid = np.zeros_like(adj)
    resid[np.ix_(idx, idx)] = resid_sub
    observed, null = shuffle_null(sub, pos[idx], coords[idx],
                                  n_permutations=n_shuffles,
                                  rng=np.random.default_rng(0))

    iu = np.triu_indices(len(adj), 1)
    in_pool = labelled[iu[0]] & labelled[iu[1]]
    blocks = {
        "pos": pos[iu[0]] & pos[iu[1]],
        "neg": neg[iu[0]] & neg[iu[1]],
        "between": (pos[iu[0]] & neg[iu[1]]) | (neg[iu[0]] & pos[iu[1]]),
    }
    colours = {"pos": _POS_COLOR, "neg": _NEG_COLOR, "between": _BETWEEN_COLOR}
    names = {"pos": f"{marker}+ to {marker}+", "neg": f"{marker}- to {marker}-",
             "between": f"{marker}+ to {marker}-"}

    # (heading, what it ranks pairs by, values, segregation statistic, its unit)
    corrected = "segregation_distadj" if "segregation_distadj" in observed else "segregation"
    rows = [
        ("Strongest connections",
         f"the top {share:.0%} of labelled pairs by weight", adj[iu],
         "segregation_raw", "weight"),
        ("Stronger than expected",
         f"the top {share:.0%} of labelled pairs by weight beyond what the two "
         "cells' overall strength and their distance predict", resid[iu],
         corrected, "weight beyond expected"),
    ]
    fig = plt.figure(figsize=(23, 11.6))
    fig.patch.set_facecolor("white")
    # Rows: the headers, then each row of networks under a strip that holds
    # its heading and the panels' titles.
    grid = fig.add_gridspec(
        5, 5, height_ratios=[0.2, 0.27, 1, 0.19, 1],
        width_ratios=[1, 1, 1, 1, 0.92],
        left=0.012, right=0.985, top=0.94 if title else 0.98, bottom=0.015,
        hspace=0, wspace=0.05)

    # ── the column headers: what each colour and each column is ──────────────
    _cells_cartoon(fig.add_subplot(grid[0, 0]), [
        (_POS_COLOR, f"{marker}+  (n={int(pos.sum())})", 300),
        (_NEG_COLOR, f"{marker}-  (n={int(neg.sum())})", 300),
        (_UNASSIGNED_COLOR, f"unlabelled  (n={int((~labelled).sum())})", 150),
    ], "All labelled cells")
    _pair_cartoon(fig.add_subplot(grid[0, 1]), _POS_COLOR, _POS_COLOR, _POS_COLOR,
                  names["pos"])
    _pair_cartoon(fig.add_subplot(grid[0, 2]), _NEG_COLOR, _NEG_COLOR, _NEG_COLOR,
                  names["neg"])
    _pair_cartoon(fig.add_subplot(grid[0, 3]), _POS_COLOR, _NEG_COLOR, _BETWEEN_COLOR,
                  names["between"])
    head = fig.add_subplot(grid[0, 4])
    head.axis("off")
    head.text(0.5, 0.12, "Against chance", ha="center", va="center", fontsize=15,
              fontweight="bold", transform=head.transAxes)
    head.text(0.5, 0.62, "Do same-type cells connect more\nthan a random labelling would?",
              ha="center", va="center", fontsize=10.5, transform=head.transAxes)

    for r, (row_title, row_detail, values, statistic, unit) in enumerate(rows):
        cut = _top_share(values[in_pool], share)
        chosen = in_pool & (values >= cut) & (values > 0)
        w_max = float(values[chosen].max()) if chosen.any() else 1.0
        overall = chosen.sum() / in_pool.sum() if in_pool.any() else np.nan
        for c, which in enumerate(("all", "pos", "neg", "between")):
            ax = fig.add_subplot(grid[2 + 2 * r, c])
            if background is not None:
                img, extent = background
                img = np.asarray(img, dtype=float)
                finite = img[np.isfinite(img)]
                if finite.size:
                    lo, hi = np.percentile(finite, [1, 99])
                    ax.imshow(img, cmap="gray", origin="lower", extent=extent,
                              vmin=lo, vmax=hi if hi > lo else lo + 1, alpha=0.6,
                              zorder=0, interpolation="bilinear", aspect="equal")
            ax.scatter(coords[~labelled, 0], coords[~labelled, 1], s=node_size * 0.4,
                       c=[_UNASSIGNED_COLOR], edgecolors="none", zorder=1)
            keys = ("between", "neg", "pos") if which == "all" else (which,)
            n_drawn = sum(int((chosen & blocks[k]).sum()) for k in keys)
            for k in keys:
                sel = chosen & blocks[k]
                segs = [[tuple(coords[a]), tuple(coords[b])]
                        for a, b in zip(iu[0][sel], iu[1][sel])]
                _draw_edges(ax, segs, values[sel], colours[k], w_max,
                            alpha=0.55 if k == "between" else 0.85,
                            zorder=2 if k == "between" else 3, crowding_n=n_drawn)
            show_pos = which in ("all", "pos", "between")
            show_neg = which in ("all", "neg", "between")
            faint = (0.80, 0.80, 0.80)
            ax.scatter(coords[pos, 0], coords[pos, 1], s=node_size,
                       c=[_POS_COLOR if show_pos else faint], edgecolors="white",
                       linewidths=0.3, zorder=5)
            ax.scatter(coords[neg, 0], coords[neg, 1], s=node_size,
                       c=[_NEG_COLOR if show_neg else faint], edgecolors="white",
                       linewidths=0.3, zorder=5)
            if which == "all":
                ax.set_title(f"{n_drawn} connections drawn", fontsize=10.5)
                # The row's heading, over the row from its left edge.
                ax.annotate(
                    row_title, (0, 1), xytext=(0, 44), xycoords="axes fraction",
                    textcoords="offset points", ha="left", va="bottom",
                    fontsize=13.5, fontweight="bold", annotation_clip=False)
                ax.annotate(
                    row_detail, (0, 1), xytext=(8 + 8.6 * len(row_title), 45),
                    xycoords="axes fraction", textcoords="offset points",
                    ha="left", va="bottom", fontsize=11, color=(0.30, 0.30, 0.30),
                    annotation_clip=False)
            else:
                n_block = int(blocks[which].sum())
                n_in = int((chosen & blocks[which]).sum())
                frac = n_in / n_block if n_block else np.nan
                ratio = frac / overall if overall and np.isfinite(frac) else np.nan
                ax.set_title(
                    f"{frac:.1%} of these pairs drawn ({n_in} of {n_block})\n"
                    + (f"{ratio:.1f}× the {overall:.1%} of all pairs drawn"
                       if np.isfinite(ratio) else ""), fontsize=10.5)
            _style_spatial_axes(ax, coords)

        # inset: the histogram needs room for its axis labels
        cell = grid[2 + 2 * r, 4].subgridspec(3, 3, height_ratios=[0.02, 1, 0.24],
                                      width_ratios=[0.20, 1, 0.04])
        _chance_panel(fig.add_subplot(cell[1, 1]), observed[statistic],
                      null[statistic], what=unit)

    if title:
        fig.suptitle(title, fontsize=12.5, y=0.985)
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    savefig(fig, out_path, default_dpi=150)
    plt.close(fig)
    return out_path


def plot_marker_overlay(
    adj_m: np.ndarray,
    coords: np.ndarray,
    positive: np.ndarray,
    labelled: np.ndarray,
    values: np.ndarray,
    out_path: Path,
    *,
    marker: str,
    metric: str,
    metric_label: str,
    title: str = "",
    share: float = MARKER_EDGE_SHARE,
    background: tuple | None = None,
    n_shuffles: int = MARKER_SHUFFLES,
) -> Path | None:
    """One node metric of the whole network, with ``marker+`` and ``marker-``
    cells overlaid.

    *values* is the metric for each of the network's cells, computed on the
    **whole** network, so the two types are measured on the same graph and a
    type with few cells is still drawn. Left: the network, each cell coloured
    by type and sized by its value, over the strongest *share* of connections
    for context. Right: the two types' values as half violins, and the
    difference of their means against the same difference under *n_shuffles*
    shuffles of the labels.
    """
    from meanap.stats.subnetworks import null_summary

    adj = np.nan_to_num(np.asarray(adj_m, dtype=float))
    adj[adj < 0] = 0
    np.fill_diagonal(adj, 0)
    coords = np.asarray(coords, dtype=float)
    values = np.asarray(values, dtype=float)
    labelled = np.asarray(labelled, dtype=bool)
    pos = labelled & np.asarray(positive, dtype=bool)
    neg = labelled & ~np.asarray(positive, dtype=bool)
    finite = np.isfinite(values)
    if (pos & finite).sum() < 2 or (neg & finite).sum() < 2:
        return None

    fig = plt.figure(figsize=(15.5, 9.2))
    fig.patch.set_facecolor("white")
    grid = fig.add_gridspec(
        2, 3, height_ratios=[0.13, 1], width_ratios=[1, 0.16, 0.62],
        left=0.015, right=0.975, top=0.92 if title else 0.97, bottom=0.09,
        hspace=0.04, wspace=0.0)
    _cells_cartoon(fig.add_subplot(grid[0, 0]), [
        (_POS_COLOR, f"{marker}+  (n={int(pos.sum())})", 300),
        (_NEG_COLOR, f"{marker}-  (n={int(neg.sum())})", 300),
        (_UNASSIGNED_COLOR, f"unlabelled  (n={int((~labelled).sum())})", 150),
    ], f"Whole network, cell size: {metric_label}")

    # ── the network ──────────────────────────────────────────────────────────
    ax = fig.add_subplot(grid[1, 0])
    if background is not None:
        img, extent = background
        img = np.asarray(img, dtype=float)
        ok = img[np.isfinite(img)]
        if ok.size:
            lo, hi = np.percentile(ok, [1, 99])
            ax.imshow(img, cmap="gray", origin="lower", extent=extent,
                      vmin=lo, vmax=hi if hi > lo else lo + 1, alpha=0.6,
                      zorder=0, interpolation="bilinear", aspect="equal")
    iu = np.triu_indices(len(adj), 1)
    weights = adj[iu]
    chosen = (weights >= _top_share(weights, share)) & (weights > 0)
    segs = [[tuple(coords[a]), tuple(coords[b])]
            for a, b in zip(iu[0][chosen], iu[1][chosen])]
    _draw_edges(ax, segs, weights[chosen], (0.62, 0.62, 0.62),
                float(weights[chosen].max()) if chosen.any() else 1.0,
                alpha=0.45, zorder=1, crowding_n=int(chosen.sum()))
    lo, hi = float(np.nanmin(values[finite])), float(np.nanmax(values[finite]))
    small, large = 30.0, 300.0

    def area(v):
        if hi <= lo:
            return np.full(np.shape(v), (small + large) / 2)
        return small + (large - small) * (np.asarray(v, dtype=float) - lo) / (hi - lo)

    for mask, colour, z in ((~labelled, _UNASSIGNED_COLOR, 3), (neg, _NEG_COLOR, 4),
                            (pos, _POS_COLOR, 5)):
        show = mask & finite
        ax.scatter(coords[show, 0], coords[show, 1], s=area(values[show]), c=[colour],
                   edgecolors="white", linewidths=0.8, alpha=0.9, zorder=z)
        gone = mask & ~finite
        ax.scatter(coords[gone, 0], coords[gone, 1], s=small, facecolors="none",
                   edgecolors=[colour], linewidths=0.8, zorder=z)
    _style_spatial_axes(ax, coords)
    ticks = [lo, (lo + hi) / 2, hi] if hi > lo else [lo]
    handles = [plt.scatter([], [], s=area(v), c=[(0.55, 0.55, 0.55)], edgecolors="white",
                           label=f"{v:.3g}") for v in ticks]
    ax.legend(handles=handles, title=metric_label, loc="upper left",
              bbox_to_anchor=(1.0, 1.0), frameon=False, fontsize=10,
              title_fontsize=10.5, labelspacing=1.5, borderpad=0.8, handletextpad=1.2)
    ax.text(0.5, -0.02, f"grey lines: the strongest {share:.0%} of connections",
            transform=ax.transAxes, ha="center", va="top", fontsize=9.5,
            color=(0.40, 0.40, 0.40))

    # ── the two distributions ────────────────────────────────────────────────
    box = fig.add_subplot(grid[1, 2])
    rng = np.random.default_rng(0)
    groups = [(f"{marker}+", values[pos & finite], _POS_COLOR),
              (f"{marker}-", values[neg & finite], _NEG_COLOR)]
    for at, (_name, vals, colour) in enumerate(groups, start=1):
        _half_violin(box, vals, pos=at, colour=colour, width=0.3, rng=rng,
                     limits=metric_limits(metric))
    box.set_xticks([1, 2])
    box.set_xticklabels([f"{name}\n(n={len(vals)})" for name, vals, _c in groups],
                        fontsize=11)
    box.set_xlim(0.4, 2.8)
    box.set_ylabel(metric_label, fontsize=11)
    box.tick_params(axis="y", labelsize=9.5)
    box.spines[["top", "right"]].set_visible(False)

    # The difference of means, against shuffles of the labels among the
    # labelled cells: what it would be if type had nothing to do with it.
    pool = values[labelled & finite]
    is_pos = pos[labelled & finite]
    observed = float(pool[is_pos].mean() - pool[~is_pos].mean())
    k = int(is_pos.sum())
    null = np.empty(n_shuffles)
    for i in range(n_shuffles):
        perm = rng.permutation(len(pool))
        null[i] = pool[perm[:k]].mean() - pool[perm[k:]].mean()
    summary = null_summary(observed, null)
    z, p = summary["Z"], summary["P"]
    if not np.isfinite(z):
        verdict = "The two types cannot be told apart here"
    elif p < 0.05:
        verdict = f"{marker}+ cells are {'higher' if observed > 0 else 'lower'} than chance"
    else:
        verdict = "No different from chance"
    p_text = f"p = {p:.3f}" if p >= 0.001 else "p < 0.001"
    box.set_title(
        f"{verdict}\n" + f"mean {marker}+ minus {marker}-: {observed:+.3g}"
        + (f"   (z = {z:+.2f}, {p_text})" if np.isfinite(z) else ""),
        fontsize=11.5, fontweight="bold")
    box.text(0.5, -0.1, f"z and p against {n_shuffles} shuffles of the labels;"
             " black dot: mean ± SEM", transform=box.transAxes, ha="center", va="top",
             fontsize=9.5, color=(0.40, 0.40, 0.40))

    if title:
        fig.suptitle(title, fontsize=12.5, y=0.985)
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    savefig(fig, out_path, default_dpi=150)
    plt.close(fig)
    return out_path
