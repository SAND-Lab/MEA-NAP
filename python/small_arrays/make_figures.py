"""Figures for docs/python/small-arrays.md, in light and dark versions.

Reads the CSVs that analyse.py and analyse2.py write to
local/small_network_suitability/ and saves PNGs to
docs/python/imgs/small_arrays/.
"""

from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from matplotlib.colors import LinearSegmentedColormap  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "local" / "small_network_suitability"
OUT = ROOT / "docs" / "python" / "imgs" / "small_arrays"

#: The dataviz reference palette: categorical slots 1-4 and the blue
#: sequential ramp (100 -> 700), with their dark-mode steps.
THEMES = {
    "light": dict(surface="#fcfcfb", text="#0b0b0b", muted="#52514e", grid="#e4e3df",
                  series=["#2a78d6", "#eb6834", "#1baf7a", "#eda100"],
                  ramp=["#cce3fd", "#9dc8f7", "#6aabf1", "#338ced", "#2370cd", "#1757ac", "#0e3d7e"]),
    "dark": dict(surface="#1a1a19", text="#f0efec", muted="#c3c2b7", grid="#3a3936",
                 series=["#3987e5", "#d95926", "#199e70", "#c98500"],
                 ramp=["#0e3d7e", "#1757ac", "#2370cd", "#338ced", "#6aabf1", "#9dc8f7", "#cce3fd"]),
}
SIZES = [8, 12, 16, 24, 32]
#: One metric from each behaviour the page describes.
EXAMPLES = [("Eglob", "Global efficiency (Eglob)"), ("PCmean", "Participation (PCmean)"),
            ("SW", "Small-worldness (SW)"), ("Q", "Modularity (Q)")]


def _style(ax, theme):
    ax.set_facecolor(theme["surface"])
    ax.tick_params(colors=theme["muted"], labelsize=9)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(theme["grid"])


def _save(fig, name, mode, theme):
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / f"{name}-{mode}.png"
    fig.savefig(path, facecolor=theme["surface"], bbox_inches="tight", pad_inches=0.15)
    plt.close(fig)
    return path


def reliability_lines(scores: pd.DataFrame, mode: str) -> Path:
    theme = THEMES[mode]
    s = scores[(scores.method == "circular") & (scores.stratum == "all")
               & scores.design.isin([f"rand{n}" for n in SIZES])]
    fig, ax = plt.subplots(figsize=(7.5, 4.2), dpi=150)
    fig.patch.set_facecolor(theme["surface"])
    _style(ax, theme)
    for y, label in ((0.7, "suitable above 0.7"), (0.4, "not suitable below 0.4")):
        ax.axhline(y, color=theme["muted"], linestyle=(0, (4, 3)), linewidth=1.0)
        ax.text(8.2, y + 0.015, label, color=theme["muted"], fontsize=8.5, va="bottom")
    ax.axvline(16, color=theme["grid"], linewidth=6, zorder=0)
    ax.text(16, 1.02, "16 electrodes", color=theme["muted"], fontsize=8.5, ha="center", va="bottom")
    ends = []
    for k, (metric, label) in enumerate(EXAMPLES):
        d = s[s.metric == metric].sort_values("n")
        ax.plot(d.n, d.split_rho, color=theme["series"][k], linewidth=2,
                marker="o", markersize=5, markeredgecolor=theme["surface"], markeredgewidth=1.5)
        ends.append([d.split_rho.iloc[-1], label, k])
    # Direct labels at the right end, nudged apart so they do not collide.
    ends.sort(key=lambda e: e[0])
    for i in range(1, len(ends)):
        ends[i][0] = max(ends[i][0], ends[i - 1][0] + 0.07)
    for y, label, k in ends:
        ax.text(33, y, label, color=theme["text"], fontsize=9, va="center")
        ax.plot([32.3, 32.9], [s[(s.metric == EXAMPLES[k][0]) & (s.n == 32)].split_rho.iloc[0], y],
                color=theme["series"][k], linewidth=1)
    ax.set_xticks(SIZES)
    ax.set_xlim(7, 42)
    ax.set_ylim(-0.1, 1.05)
    ax.set_xlabel("Electrodes in the network", color=theme["muted"], fontsize=10)
    ax.set_ylabel("Split reliability (Spearman ρ)", color=theme["muted"], fontsize=10)
    ax.grid(axis="y", color=theme["grid"], linewidth=0.8)
    ax.set_axisbelow(True)
    ax.set_title("Do two separate views of the same culture agree?", loc="left",
                 color=theme["text"], fontsize=12, fontweight="bold", pad=18)
    fig.tight_layout()
    return _save(fig, "reliability-vs-n", mode, theme)


def heatmap(table: pd.DataFrame, name: str, title: str, xlabel: str, mode: str,
            col_groups: list[tuple[str, int]] | None = None) -> Path:
    """Rows = metrics, columns = conditions, cells = reliability 0-1 with the value printed."""
    theme = THEMES[mode]
    cmap = LinearSegmentedColormap.from_list("seq", theme["ramp"])
    vals = table.to_numpy(float)
    h = 0.27 * len(table) + 1.6
    fig, ax = plt.subplots(figsize=(1.0 * table.shape[1] + 3.4, h), dpi=150)
    fig.patch.set_facecolor(theme["surface"])
    ax.set_facecolor(theme["surface"])
    cmap.set_bad(theme["grid"])          # undefined: neutral, not "reliability 0"
    ax.imshow(np.ma.masked_invalid(np.clip(vals, 0, 1)), cmap=cmap, vmin=0, vmax=1, aspect="auto")
    # 2px surface gaps between cells
    for x in np.arange(-0.5, table.shape[1]):
        ax.axvline(x, color=theme["surface"], linewidth=2)
    for y in np.arange(-0.5, len(table)):
        ax.axhline(y, color=theme["surface"], linewidth=2)
    dark_is_high = mode == "light"
    for i in range(vals.shape[0]):
        for j in range(vals.shape[1]):
            v = vals[i, j]
            if not np.isfinite(v):
                txt, colour = "n/a", theme["muted"]
            else:
                high = np.clip(v, 0, 1) > 0.55
                colour = "#ffffff" if high == dark_is_high else "#0b0b0b"
                txt = f"{v:.2f}"
            ax.text(j, i, txt, ha="center", va="center", fontsize=7.5, color=colour)
    ax.set_xticks(range(table.shape[1]), [str(c) for c in table.columns], color=theme["text"], fontsize=8.5)
    ax.set_yticks(range(len(table)), table.index, color=theme["text"], fontsize=8.5)
    ax.tick_params(length=0)
    for sp in ax.spines.values():
        sp.set_visible(False)
    ax.xaxis.tick_top()
    if col_groups:
        start = 0
        for label, width in col_groups:
            ax.text(start + (width - 1) / 2, -2.35, label, ha="center", va="bottom",
                    color=theme["text"], fontsize=9, fontweight="bold")
            start += width
            if start < table.shape[1]:
                ax.axvline(start - 0.5, color=theme["surface"], linewidth=6)
    ax.xaxis.set_label_position("top")
    ax.set_xlabel(xlabel, color=theme["muted"], fontsize=9.5, labelpad=8)
    ax.set_title(title, loc="left", color=theme["text"], fontsize=11.5, fontweight="bold",
                 pad=62 if col_groups else 12)
    fig.tight_layout()
    return _save(fig, name, mode, theme)


def main():
    scores = pd.read_csv(DATA / "scores.csv")
    nodes = pd.read_csv(DATA / "node_scores_curve.csv")
    act = pd.read_csv(DATA / "scores_by_activity.csv")
    paths = []
    for mode in THEMES:
        paths.append(reliability_lines(scores, mode))

        s = scores[(scores.method == "circular") & (scores.stratum == "all")
                   & scores.design.isin([f"rand{n}" for n in SIZES])]
        t = s.pivot(index="metric", columns="n", values="split_rho")
        t = t.loc[t[16].fillna(-1).sort_values(ascending=False).index]
        paths.append(heatmap(t, "recording-metrics-heatmap",
                             "Split reliability of each recording-level metric",
                             "Electrodes in the network (random subsets)", mode))

        n = nodes[nodes.method == "circular"]
        t = n.pivot(index="metric", columns="n", values="node_rho_vs_full")
        t = t.loc[t[16].fillna(-1).sort_values(ascending=False).index]
        paths.append(heatmap(t, "node-metrics-heatmap",
                             "Node ranks on a smaller array vs the full array",
                             "Electrodes in the network (random subsets)", mode))

        a = act[act.factor == "bursting x rate"]
        cols, groups = [], []
        for method in ("circular", "jitter"):
            levels = sorted(a[a.method == method].level.unique())
            groups.append((f"{method} null", len(levels)))
            for lv in levels:
                cols.append((method, lv))
        t = pd.DataFrame({f"{lv.replace(', ', chr(10))}" + ("" if m == "circular" else " "):
                          a[(a.method == m) & (a.level == lv)].set_index("metric").split_rho
                          for m, lv in cols})
        order = scores[(scores.method == "circular") & (scores.stratum == "all") & (scores.design == "quad16")] \
            .set_index("metric").split_rho.sort_values(ascending=False).index
        t = t.loc[[m for m in order if m in t.index]]
        paths.append(heatmap(t, "activity-heatmap",
                             "Split reliability at 16 electrodes, by activity and null",
                             "", mode, col_groups=groups))
    for p in paths:
        print(p.relative_to(ROOT))


if __name__ == "__main__":
    main()
