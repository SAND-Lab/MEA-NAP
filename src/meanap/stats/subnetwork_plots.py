"""Figures for the cell-type sub-network analysis (5H).

Drawn from :class:`meanap.stats.subnetworks.SubnetworkResults` alone, so the
step, the exporter and the viewer all draw the same thing from the CSVs.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from meanap.native.chart import (Chart, ErrorBars, Legend, LegendItem, Line, Panel, Points,
                                 Rule, Text, rgba)
from meanap.native.chart_paint import save_chart
from meanap.pipeline.palette import DEFAULT_SCHEME
from meanap.stats.plots import INK_RGBA, MUTED_RGBA, _group_colors, _stars
from meanap.stats.subnetworks import STATISTICS, statistic_label

__all__ = ["plot_subnetwork_blocks", "plot_subnetwork_by_age", "plot_subnetwork_summary",
           "plot_subnetwork_metric_z", "plot_subnetwork_metric_values"]

#: The statistics 5H2 follows across age: the three versions of "do cells
#: prefer their own type?", corrected for strength, for strength and distance,
#: and not at all.
HEADLINE = ("segregation", "segregation_distadj", "segregation_raw")


def _groups(res) -> list[str]:
    present = set(res.recordings["Grp"]) if "Grp" in res.recordings else set()
    order = [g for g in res.group_order if g in present]
    return order + sorted(present - set(order))


def _group_legend(groups, colours) -> Legend:
    return Legend([LegendItem(str(g), colours[g], kind="marker") for g in groups],
                  loc="upper right", size=7)


def plot_subnetwork_summary(res, out_path: Path, *, scheme=DEFAULT_SCHEME) -> Path | None:
    """5H1: every statistic's pooled mean z per group, one panel per marker."""
    eff = res.effects
    if eff is None or eff.empty:
        return None
    pooled = eff[(eff["Scope"] == "pooled") & (eff["Contrast"] == "vs shuffle")]
    markers = [m for m in res.markers if m in set(pooled["Marker"])] or \
        list(pd.unique(pooled["Marker"]))
    if not markers:
        return None
    groups = _groups(res)
    colours = {g: rgba(c) for g, c in _group_colors(groups, scheme).items()}
    stats = [s for s in STATISTICS if s in set(pooled["Statistic"])]
    offsets = (np.linspace(-0.25, 0.25, len(groups)) if len(groups) > 1
               else np.zeros(1))
    panels = []
    for k, marker in enumerate(markers):
        part = pooled[pooled["Marker"] == marker]
        marks = [Rule(0, axis="x", colour=MUTED_RGBA, width=0.8)]
        for g, off in zip(groups, offsets):
            sub = part[part["Group"] == g].set_index("Statistic").reindex(stats)
            ok = sub["Estimate"].notna().to_numpy()
            if not ok.any():
                continue
            y = np.arange(len(stats), dtype=float)[ok] + off
            est = sub["Estimate"].to_numpy(float)[ok]
            low = sub["CILow"].to_numpy(float)[ok]
            high = sub["CIHigh"].to_numpy(float)[ok]
            q = sub["PValueFDR"].to_numpy(float)[ok]
            n = sub["NCultures"].to_numpy(float)[ok]
            names = [statistic_label(s, marker) for s, o in zip(stats, ok) if o]
            marks.append(ErrorBars(est, y, xerr=np.vstack([est - low, high - est]),
                                   colour=colours[g], width=1.2, key=str(g)))
            marks.append(Points(est, y, fill=colours[g], size=6, key=str(g),
                                hover=[f"{g} · {nm}\nmean z {e:+.2f} "
                                       f"[{lo:+.2f}, {hi:+.2f}]\nFDR q = {qq:.3g}, "
                                       f"{int(c)} cultures"
                                       for nm, e, lo, hi, qq, c in
                                       zip(names, est, low, high, q, n)]))
            for e, hi, yy, qq in zip(est, high, y, q):
                star = _stars(qq)
                if star:
                    marks.append(Text(hi, yy, star, colour=colours[g], size=8, ha="left",
                                      offset=(3, 0)))
        panels.append(Panel(
            cell=(0, k), marks=marks, title=marker, title_size=10,
            # Shared across panels, so the wording can't name one marker.
            yticks=[(i, statistic_label(s, "marker")) for i, s in enumerate(stats)],
            ylabels=k == 0, y_down=True, grid="x",
            xlabel="mean z against label shuffles (95% CI)", label_size=8,
            legend=_group_legend(groups, colours) if k == len(markers) - 1 else None))
    chart = Chart(panels, grid=(1, len(markers)),
                  size=(2.2 + 3.0 * len(markers), 1.2 + 0.32 * len(stats)),
                  title="Do cells prefer their own type?  ·  pooled over age",
                  note="z > 0: higher than when the same labels are shuffled among "
                       "the same cells. Segregation is within-type minus between-type "
                       "weight. Stars: FDR q < 0.05 / 0.01 / 0.001.")
    return save_chart(chart, out_path)


def plot_subnetwork_by_age(res, out_path: Path, *, scheme=DEFAULT_SCHEME) -> Path | None:
    """5H2: per-recording z across age for the headline statistics."""
    rec = res.recordings
    if rec is None or rec.empty:
        return None
    markers = [m for m in res.markers if m in set(rec["Marker"])] or \
        list(pd.unique(rec["Marker"]))
    stats = [s for s in HEADLINE if s in set(rec["Statistic"])]
    if not markers or not stats:
        return None
    groups = _groups(res)
    colours = {g: rgba(c) for g, c in _group_colors(groups, scheme).items()}
    ages = sorted(rec["DIV"].dropna().unique())
    xpos = {a: i for i, a in enumerate(ages)}
    offsets = dict(zip(groups, np.linspace(-0.18, 0.18, len(groups))
                       if len(groups) > 1 else [0.0]))
    rng = np.random.default_rng(0)
    panels = []
    for r, marker in enumerate(markers):
        for c, stat in enumerate(stats):
            part = rec[(rec["Marker"] == marker) & (rec["Statistic"] == stat)].dropna(
                subset=["Z"])
            marks = [Rule(0, colour=MUTED_RGBA, width=0.8)]
            for g in groups:
                sub = part[part["Grp"] == g]
                if sub.empty:
                    continue
                x = sub["DIV"].map(xpos).to_numpy(float) + offsets[g]
                marks.append(Points(x + rng.uniform(-0.06, 0.06, len(sub)),
                                    sub["Z"].to_numpy(float), fill=rgba(colours[g], 0.45),
                                    size=4, key=str(g),
                                    hover=[f"{f}\nz = {z:+.2f}" for f, z in
                                           zip(sub["FileName"], sub["Z"])]))
                means = sub.groupby("DIV")["Z"].agg(["mean", "sem", "size"]).reindex(ages)
                ok = means["size"].fillna(0).to_numpy() >= 2
                if ok.any():
                    mx = np.arange(len(ages), dtype=float)[ok] + offsets[g]
                    m = means["mean"].to_numpy(float)[ok]
                    ci = 1.96 * means["sem"].to_numpy(float)[ok]
                    marks.append(ErrorBars(mx, m, yerr=ci, colour=colours[g], width=1.3,
                                           key=str(g), z=3))
                    marks.append(Line(mx, m, colours[g], width=1.3, marker="o",
                                      marker_size=4, key=str(g), z=3))
            panels.append(Panel(
                cell=(r, c), marks=marks, title_size=8,
                title=f"{marker}: {statistic_label(stat, marker)}",
                xticks=[(i, f"{a:g}") for i, a in enumerate(ages)],
                xlabel="DIV" if r == len(markers) - 1 else "",
                ylabel="z vs shuffles" if c == 0 else "", label_size=8,
                legend=(_group_legend(groups, colours)
                        if r == 0 and c == len(stats) - 1 else None)))
    chart = Chart(panels, grid=(len(markers), len(stats)),
                  size=(3.0 * len(stats), 2.6 * len(markers)),
                  title="Segregation across age  ·  one dot per recording; "
                        "line: group mean ± 95% CI")
    return save_chart(chart, out_path)


def plot_subnetwork_blocks(res, out_path: Path, *, scheme=DEFAULT_SCHEME) -> Path | None:
    """5H3: mean weight within and between types across age, in raw units."""
    rec = res.recordings
    if rec is None or rec.empty:
        return None
    blocks = ("within_pos", "within_neg", "between")
    part = rec[rec["Statistic"].isin(blocks)]
    if part.empty:
        return None
    markers = [m for m in res.markers if m in set(part["Marker"])] or \
        list(pd.unique(part["Marker"]))
    groups = _groups(res)
    styles = {"within_pos": ("-", "o"), "within_neg": ("--", "o"), "between": (":", "o")}
    shades = {"within_pos": 1.0, "within_neg": 0.7, "between": 0.45}
    ages = sorted(part["DIV"].dropna().unique())
    panels = []
    cells = [(m, g) for m in markers for g in groups
             if not part[(part["Marker"] == m) & (part["Grp"] == g)].empty]
    if not cells:
        return None
    n_cols = min(3, len(cells))
    n_rows = int(np.ceil(len(cells) / n_cols))
    base = {g: rgba(c) for g, c in _group_colors(groups, scheme).items()}
    for k, (marker, g) in enumerate(cells):
        sub = part[(part["Marker"] == marker) & (part["Grp"] == g)]
        marks = []
        for b in blocks:
            s = sub[sub["Statistic"] == b].groupby("DIV")["Observed"].agg(
                ["mean", "sem", "size"]).reindex(ages)
            ok = s["size"].fillna(0).to_numpy() >= 1
            x = np.arange(len(ages), dtype=float)[ok]
            m = s["mean"].to_numpy(float)[ok]
            ci = 1.96 * np.nan_to_num(s["sem"].to_numpy(float)[ok])
            colour = rgba(base[g], shades[b])
            label = statistic_label(b, marker)
            marks.append(ErrorBars(x, m, yerr=ci, colour=colour, width=1.1, key=b))
            marks.append(Line(x, m, colour, width=1.4, dash=styles[b][0], marker="o",
                              marker_size=4, key=b, label=label,
                              hover=[f"{label}, DIV {ages[int(i)]:g}: {v:.3f}"
                                     for i, v in zip(x, m)]))
        r, c = divmod(k, n_cols)
        panels.append(Panel(
            cell=(r, c), marks=marks, title=f"{marker} · {g}", title_size=9,
            xticks=[(i, f"{a:g}") for i, a in enumerate(ages)],
            xlabel="DIV" if r == n_rows - 1 else "",
            ylabel="mean connection weight" if c == 0 else "", label_size=8,
            legend=Legend([LegendItem(statistic_label(b, marker), rgba(base[g], shades[b]),
                                      dash=styles[b][0], marker=True) for b in blocks],
                          loc="lower right", size=6.5)))
    chart = Chart(panels, grid=(n_rows, n_cols), size=(3.2 * n_cols, 2.7 * n_rows),
                  title="Connection weight within and between cell types  ·  "
                        "mean ± 95% CI over recordings",
                  note="Weights include absent connections as zero, so they fall with "
                       "density as well as strength.")
    return save_chart(chart, out_path)


# ── 5H4/5H5: the step-4 metrics on each type's network ──────────────────────

def _informative(table: pd.DataFrame, marker: str) -> list[str]:
    """The metrics that vary under the shuffles for *marker*, in catalogue order.

    In a network where every pair is connected, the binary-graph metrics
    (density, normalised clustering, small-worldness) are the same for every
    cell set; their z is undefined. A metric undefined in four recordings of
    five would be near-blank rows.
    """
    from meanap.stats.subnetwork_suite import SUITE_METRICS

    part = table[(table["Marker"] == marker) & (table["CellType"] == "+ minus -")]
    # Small-worldness, say, varies in sparse young networks and is constant
    # once a type's network is fully connected: keep it if a fifth vary.
    ok = part.groupby("Metric")["Z"].apply(lambda z: z.notna().mean() >= 0.2)
    return [m for m in SUITE_METRICS if bool(ok.get(m, False))]


def _uninformative_note(res, marker: str | None = None) -> str:
    from meanap.stats.subnetwork_suite import SUITE_METRICS, metric_label

    table = res.suite if marker is None else res.suite[res.suite["Marker"] == marker]
    keep = set()
    for m in pd.unique(table["Marker"]):
        keep |= set(_informative(table, m))
    dropped = [metric_label(m) for m in SUITE_METRICS
               if m in set(table["Metric"]) and m not in keep]
    if not dropped:
        return ""
    return (" Not shown, being the same for every cell set of these sizes: "
            + ", ".join(dropped) + ".")


def suite_markers(res, table: str = "suite") -> list[str]:
    """Markers with network-metric results, in the order their figures sort.

    One 5H4 and one 5H5 per marker: the figures are a marker's networks, and
    four markers' worth in one figure was too crowded to read. Sorted as their
    filenames sort, so a folder lists them in catalogue order.
    """
    frame = getattr(res, table, None)
    if frame is None or frame.empty or "Marker" not in frame.columns:
        return []
    return sorted(str(m) for m in pd.unique(frame["Marker"].dropna()))


def plot_subnetwork_metric_z(res, out_path: Path, *, marker: str,
                             scheme=DEFAULT_SCHEME) -> Path | None:
    """5H4, for one marker: each type's network metrics against same-size
    random cell sets, pooled over age."""
    from meanap.stats.subnetwork_suite import SIDES, metric_label

    eff = getattr(res, "suite_effects", None)
    if eff is None or eff.empty:
        return None
    pooled = eff[(eff["Scope"] == "pooled") & (eff["Contrast"] == "vs shuffle")
                 & (eff["Marker"] == marker)]
    metrics = _informative(res.suite, marker)
    if pooled.empty or not metrics:
        return None
    # Colours from every group, so a genotype keeps its colour across markers;
    # the legend and offsets from the groups this marker has (Mecp2 is mixed
    # only in the heterozygous cultures).
    every = _groups(res)
    colours = {g: rgba(c) for g, c in _group_colors(every, scheme).items()}
    groups = [g for g in every if g in set(pooled["Group"])]
    offsets = np.linspace(-0.25, 0.25, len(groups)) if len(groups) > 1 else np.zeros(1)
    titles = {"+": "{m}+ network",
              "-": "{m}- network",
              "+ minus -": "{m}+ minus {m}-"}
    panels = []
    for c, side in enumerate(SIDES):
        part = pooled[pooled["CellType"] == side]
        marks = [Rule(0, axis="x", colour=MUTED_RGBA, width=0.8)]
        for g, off in zip(groups, offsets):
            sub = part[part["Group"] == g].set_index("Metric").reindex(metrics)
            ok = sub["Estimate"].notna().to_numpy()
            if not ok.any():
                continue
            y = np.arange(len(metrics), dtype=float)[ok] + off
            est = sub["Estimate"].to_numpy(float)[ok]
            low = sub["CILow"].to_numpy(float)[ok]
            high = sub["CIHigh"].to_numpy(float)[ok]
            q = sub["PValueFDR"].to_numpy(float)[ok]
            n = sub["NCultures"].to_numpy(float)[ok]
            names = [metric_label(m) for m, o in zip(metrics, ok) if o]
            marks.append(ErrorBars(est, y, xerr=np.vstack([est - low, high - est]),
                                   colour=colours[g], width=1.2, key=str(g)))
            marks.append(Points(est, y, fill=colours[g], size=6, key=str(g),
                                hover=[f"{g} · {nm}\nmean z {e:+.2f} "
                                       f"[{lo:+.2f}, {hi:+.2f}]\nFDR q = {qq:.3g}, "
                                       f"{int(k)} cultures"
                                       for nm, e, lo, hi, qq, k in
                                       zip(names, est, low, high, q, n)]))
            for hi, yy, qq in zip(high, y, q):
                star = _stars(qq)
                if star:
                    marks.append(Text(hi, yy, star, colour=colours[g], size=8,
                                      ha="left", offset=(3, 0)))
        panels.append(Panel(
            cell=(0, c), marks=marks, title=titles[side].format(m=marker),
            title_size=10, yticks=[(i, metric_label(m)) for i, m in enumerate(metrics)],
            ylabels=c == 0, y_down=True, grid="x", label_size=8.5,
            xlabel="mean z vs same-size random cells (95% CI)",
            legend=_group_legend(groups, colours) if c == len(SIDES) - 1 else None))
    chart = Chart(panels, grid=(1, len(SIDES)),
                  size=(13.0, 1.6 + 0.36 * len(metrics)),
                  title=f"{marker}+ and {marker}- networks: MEA-NAP network metrics "
                        "against same-size random cell sets  ·  pooled over age",
                  note="Each recording's metric is a z against the same labels shuffled "
                       "among the same cells, which keeps both group sizes: z > 0 means "
                       "higher than size alone predicts. Mean z per group with a random "
                       "intercept per culture. Stars: FDR q < 0.05 / 0.01 / 0.001."
                       + _uninformative_note(res, marker))
    return save_chart(chart, out_path)


#: Metric pairs per row in 5H5: each metric takes two panels (+, -).
_VALUES_PER_ROW = 2


def plot_subnetwork_metric_values(res, out_path: Path, *, marker: str,
                                  scheme=DEFAULT_SCHEME) -> Path | None:
    """5H5, for one marker: the metrics' raw values on each type's network
    across age.

    Each metric gets a pair of panels on one y-axis, the marker+ network then
    the marker- network, so a panel holds one line per group rather than
    two, and the two types still compare by eye.
    """
    from meanap.stats.subnetwork_suite import metric_label

    table = getattr(res, "suite", None)
    if table is None or table.empty:
        return None
    table = table[table["Marker"] == marker]
    metrics = _informative(table, marker)
    if table.empty or not metrics:
        return None
    every = _groups(res)
    colours = {g: rgba(c) for g, c in _group_colors(every, scheme).items()}
    groups = [g for g in every if g in set(table["Grp"])]
    ages = sorted(table["DIV"].dropna().unique())
    offsets = dict(zip(groups, np.linspace(-0.15, 0.15, len(groups))
                       if len(groups) > 1 else [0.0]))
    sides = {"+": f"{marker}+ network", "-": f"{marker}- network"}
    n_rows = int(np.ceil(len(metrics) / _VALUES_PER_ROW))
    n_cols = 2 * _VALUES_PER_ROW
    panels = []
    for i, metric in enumerate(metrics):
        r, pair = divmod(i, _VALUES_PER_ROW)
        part = table[table["Metric"] == metric]
        for j, (side, side_label) in enumerate(sides.items()):
            marks = []
            for g in groups:
                sub = part[(part["Grp"] == g) & (part["CellType"] == side)]
                if sub.empty:
                    continue
                s = sub.groupby("DIV")["Observed"].agg(["mean", "sem", "size"]
                                                       ).reindex(ages)
                ok = s["size"].fillna(0).to_numpy() >= 1
                if not ok.any():
                    continue
                x = np.arange(len(ages), dtype=float)[ok] + offsets[g]
                m = s["mean"].to_numpy(float)[ok]
                ci = 1.96 * np.nan_to_num(s["sem"].to_numpy(float)[ok])
                k = s["size"].to_numpy(float)[ok]
                marks.append(ErrorBars(x, m, yerr=ci, colour=colours[g], width=1.0,
                                       key=str(g)))
                marks.append(Line(x, m, colours[g], width=1.5, marker="o",
                                  marker_size=4, key=str(g),
                                  hover=[f"{g} · {side_label} · DIV "
                                         f"{ages[int(round(xi - offsets[g]))]:g}\n"
                                         f"{metric_label(metric)} {v:.3g} "
                                         f"({int(kk)} recordings)"
                                         for xi, v, kk in zip(x, m, k)]))
            panels.append(Panel(
                cell=(r, 2 * pair + j), marks=marks, title_size=9,
                title=(f"{metric_label(metric)}\n{side_label}" if marks else
                       f"{metric_label(metric)}\n{side_label} (no data)"),
                sharey=metric,
                xticks=[(a, f"{v:g}") for a, v in enumerate(ages)],
                xlabel="DIV" if r == n_rows - 1 else "", label_size=8))
    # Under the panels rather than in one: any corner of a panel holds data in
    # some metric.
    chart = Chart(panels, grid=(n_rows, n_cols),
                  size=(14.0, 2.6 * n_rows + 1.2),
                  legend=Legend([LegendItem(str(g), colours[g], kind="marker")
                                 for g in groups], loc="bottom", size=8),
                  title=f"{marker}+ and {marker}- networks: MEA-NAP network metrics "
                        "across age  ·  mean ± 95% CI over recordings",
                  note="Raw values, so they move with how many cells each type has as "
                       "well as with wiring; 5H4 gives the size-matched comparison. Each "
                       "metric's two panels share a y-axis."
                       + _uninformative_note(res, marker))
    return save_chart(chart, out_path)
