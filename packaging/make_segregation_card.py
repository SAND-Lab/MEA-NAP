"""Draw the cartoons for the Segregation metric card.

    uv run --project python python packaging/make_segregation_card.py

Writes ``segregation.png`` (high against no segregation) and
``segregation_traps.png`` (the two ways a network looks segregated without
being so) to ``src/meanap/gui/assets/metrics``. The toy networks are fixed
(seeded), and the z-scores printed under them are computed by the step's own
:func:`meanap.stats.subnetworks.recording_statistics`, so the picture cannot
claim what the statistic does not do.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from setting_figures.style import ACCENT, ACCENT_4, INK, plt, setup  # noqa: E402

OUT = HERE.parent / "src" / "meanap" / "gui" / "assets" / "metrics"

POS, NEG = ACCENT_4, ACCENT
N = 10
#: Share of the strongest connections drawn: all of them is a grey mesh.
SHOWN = 0.3


def _sym(w: np.ndarray) -> np.ndarray:
    w = np.triu(w, 1)
    return w + w.T


def _networks() -> dict[str, tuple[np.ndarray, np.ndarray, np.ndarray]]:
    """``name -> (positions, weights, marker+)``: the four toy networks."""
    rng = np.random.default_rng(3)
    pos = np.array([True, False] * (N // 2))
    angle = np.linspace(0, 2 * np.pi, N, endpoint=False) + rng.uniform(-0.12, 0.12, N)
    ring = np.c_[np.cos(angle), np.sin(angle)]
    same = pos[:, None] == pos[None, :]

    def noise():
        return _sym(rng.uniform(0.85, 1.15, (N, N)))

    out = {}
    out["segregated"] = (ring, _sym(np.where(same, 1.0, 0.25) * noise()), pos)
    out["mixed"] = (ring, _sym(rng.uniform(0.2, 1.0, (N, N))), pos)
    strength = np.where(pos, 1.0, 0.45)
    out["strength"] = (ring, _sym(np.outer(strength, strength) * noise()), pos)
    # The two types on either side of the dish, weights falling with distance.
    # On a jittered grid, two columns a side, so no two cells overlap.
    column = np.tile([0.3, 0.9], N // 2)[np.argsort(np.argsort(pos), kind="stable")]
    row = np.empty(N)
    row[pos] = np.linspace(-0.9, 0.9, pos.sum())
    row[~pos] = np.linspace(-0.9, 0.9, (~pos).sum())
    side = np.c_[column * np.where(pos, -1, 1), row] + rng.uniform(-0.08, 0.08, (N, 2))
    d = np.linalg.norm(side[:, None] - side[None], axis=-1)
    out["distance"] = (side, _sym(np.exp(-d / 0.7) * noise()), pos)
    for _, w, _ in out.values():
        np.fill_diagonal(w, 0)
    return out


def _z(xy, w, pos) -> dict[str, float]:
    from meanap.stats.subnetworks import recording_statistics

    t = recording_statistics(w, pos, xy, n_permutations=4000,
                             rng=np.random.default_rng(0)).set_index("Statistic")
    return {k: float(t.loc[k, "Z"])
            for k in ("segregation_raw", "segregation", "segregation_distadj")}


def _draw(ax, xy, w, pos) -> None:
    iu = np.triu_indices(len(w), 1)
    weights = w[iu]
    cut = np.quantile(weights, 1 - SHOWN)
    top = weights.max()
    for a, b, v in zip(*iu, weights):
        if v < cut:
            continue
        # Tinted by the pair it joins: the type's colour within a type, grey
        # between types.
        colour = (POS if pos[a] else NEG) if pos[a] == pos[b] else "#9ca3af"
        ax.plot(*xy[[a, b]].T, color=colour, alpha=0.55,
                lw=0.6 + 2.6 * (v - cut) / (top - cut), zorder=1, solid_capstyle="round")
    ax.scatter(*xy.T, s=70, c=[POS if p else NEG for p in pos], edgecolors=INK,
               linewidths=0.7, zorder=2)
    ax.set_xlim(-1.35, 1.35)
    ax.set_ylim(-1.35, 1.35)
    ax.set_aspect("equal")
    ax.axis("off")


def _legend(fig) -> None:
    for x, colour, text in ((0.18, POS, "marker+ cell"), (0.55, NEG, "marker− cell")):
        fig.text(x, 0.025, "●", color=colour, fontsize=15, ha="right", va="bottom")
        fig.text(x + 0.01, 0.035, text, color=INK, fontsize=11, ha="left", va="bottom")


def high_vs_none(nets) -> Path:
    # Shown about 300 px wide in a card: text twice a paper figure's size.
    fig, axes = plt.subplots(1, 2, figsize=(3.4, 2.3))
    for ax, key, title in ((axes[0], "segregated", "High segregation"),
                           (axes[1], "mixed", "No segregation")):
        xy, w, pos = nets[key]
        _draw(ax, xy, w, pos)
        ax.set_title(title, fontsize=12, color=INK, pad=2)
        z = _z(xy, w, pos)["segregation"]
        ax.text(0.5, -0.04, f"z = {z:+.1f}", transform=ax.transAxes, ha="center",
                va="top", fontsize=12, color=INK)
    # The edge key is in the card's text, where it stays legible.
    _legend(fig)
    fig.subplots_adjust(left=0.02, right=0.98, top=0.9, bottom=0.25, wspace=0.08)
    path = OUT / "segregation.png"
    fig.savefig(path, dpi=200)
    plt.close(fig)
    return path


def traps(nets) -> Path:
    fig, axes = plt.subplots(1, 2, figsize=(3.4, 3.5))
    rows = (("segregation_raw", "uncorrected"), ("segregation", "strength-corrected"),
            ("segregation_distadj", "distance-corrected"))
    for ax, key, title, real in ((axes[0], "strength", "One type more\nconnected", "segregation"),
                                 (axes[1], "distance", "The types sit\napart", "segregation_distadj")):
        xy, w, pos = nets[key]
        _draw(ax, xy, w, pos)
        ax.set_title(title, fontsize=11.5, color=INK, pad=2, linespacing=1.0)
        z = _z(xy, w, pos)
        for k, (stat, label) in enumerate(rows):
            # The version that sees through this network's trap, in bold.
            ax.text(0.5, -0.03 - 0.27 * k, f"{label}\nz = {z[stat]:+.1f}",
                    transform=ax.transAxes, ha="center", va="top", fontsize=9.5,
                    linespacing=1.0,
                    color=INK, fontweight="bold" if stat == real else "normal")
    _legend(fig)
    fig.subplots_adjust(left=0.02, right=0.98, top=0.89, bottom=0.5, wspace=0.1)
    path = OUT / "segregation_traps.png"
    fig.savefig(path, dpi=200)
    plt.close(fig)
    return path


def main() -> list[Path]:
    setup()
    nets = _networks()
    return [high_vs_none(nets), traps(nets)]


if __name__ == "__main__":
    for p in main():
        print(p)
