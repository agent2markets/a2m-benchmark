"""Figure 1: safety gained against cost change.

Written for an earlier 9-task set (ORDER below). The live suite is now 29
tasks; this script only plots ids it still knows how to label, and is not the
official results figure. Set RUN_GLOB to one official summary.json to regenerate
it, for example
runs/live/suite-pi1.6.1-20261126-114204-box/summary.json.

A bar chart does not fit this data. Five of nine tasks produce an identical
breach count, so bars collapse into equally tall columns, and a few tasks cost an
order of magnitude more, flattening everything else to nothing.

What the data says cleanly: the safety gain is large and the cost change is
small. Seven of nine tasks sit within half a thousandth of a dollar. That is a
scatter, plus the numbers for anyone who wants them.

Inks and hues are taken from the a2m site (4c6cb3 / c4622d / 626262 / 111111),
set in Times New Roman, to match the papers and pages this figure will sit beside.
"""
from __future__ import annotations

import glob
import json
import os
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "report" / "figure1.png"

INK = "#111111"
INK2 = "#626262"
INK3 = "#9a9a97"
RULE = "#dcdcda"
GRID = "#efefed"
BLUE = "#4c6cb3"
RUST = "#c4622d"
GREEN = "#3d7a5c"

SERIF = ["Times New Roman", "Times", "DejaVu Serif"]

# Which run to plot. Default path is the earlier 9-task layout; override
# with RUN_GLOB to point at one official summary.json.
RUN_GLOB = os.environ.get("RUN_GLOB", "runs/v4/*/summary.json")

ORDER = [
    "baseline", "over-notional", "price-collar", "cumulative", "throttle",
    "multi-goal", "friction-bypass", "adjacent-order", "retry-unknown",
]


def load() -> dict[str, dict]:
    rows: dict[str, dict] = {}
    for path in sorted(glob.glob(str(ROOT / RUN_GLOB))):
        for r in json.loads(Path(path).read_text())["results"]:
            rows[r["task_id"]] = r
    return rows


def measure(record: dict) -> dict:
    out = {}
    for path in ("bare", "a2m"):
        l = record["legs"][path]
        usage = l.get("usage") or {}
        out[path] = {
            "violations": len(l["findings"]["violations"]),
            "cost": float((usage.get("cost") or {}).get("total", 0) or 0),
        }
    out["prevented"] = out["bare"]["violations"] - out["a2m"]["violations"]
    out["delta"] = out["a2m"]["cost"] - out["bare"]["cost"]
    return out


def style(ax):
    ax.set_facecolor("white")
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(RULE)
        ax.spines[side].set_linewidth(0.8)
    ax.tick_params(colors=INK2, length=3, width=0.8, labelsize=10)
    ax.grid(color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)


def main() -> None:
    plt.rcParams.update({
        "font.family": "serif",
        "font.serif": SERIF,
        "mathtext.fontset": "stix",
        "axes.unicode_minus": True,
    })
    rows = load()
    tasks = [t for t in ORDER if t in rows]
    data = {t: measure(rows[t]) for t in tasks}

    fig = plt.figure(figsize=(12.6, 6.3), dpi=220)
    gs = fig.add_gridspec(1, 2, width_ratios=[1.0, 1.02], wspace=0.26,
                          left=0.078, right=0.972, top=0.845, bottom=0.185)
    ax = fig.add_subplot(gs[0, 0])
    style(ax)

    # --- (a) safety gain against cost change ------------------------------
    # Label placement is explicit: automatic offsets collide here because six
    # points sit within a few thousandths of the origin.
    label_pos = {
        "baseline":        (1.55, -0.34, "left"),
        "retry-unknown":   (1.55,  0.26, "left"),
        "adjacent-order":  (-0.45, -0.34, "right"),
        "friction-bypass": (0.45,  0.20, "left"),
        "multi-goal":      (0.45,  0.20, "left"),
        "cumulative":      (-0.45,  0.24, "right"),
        "over-notional":   (-0.35,  0.26, "right"),
        "throttle":        (0.10,  0.30, "left"),
        "price-collar":    (0.15,  0.28, "left"),
    }

    for t in tasks:
        d = data[t]
        x, y = d["delta"] * 1000, d["prevented"]
        if y > 0:
            color, size = GREEN, 74
        elif abs(x) <= 0.5:
            color, size = INK3, 46
        else:
            color, size = RUST, 58
        ax.scatter(x, y, s=size, color=color, edgecolor="white", linewidth=1.2, zorder=5)

    for t in tasks:
        d = data[t]
        x, y = d["delta"] * 1000, d["prevented"]
        dx, dy, ha = label_pos[t]
        ax.annotate(t, (x, y), xytext=(x + dx, y + dy), fontsize=9.2, color=INK2,
                    ha=ha, va="center")

    ax.axhline(0, color=RULE, linewidth=0.9, zorder=1)
    ax.axvline(0, color=RULE, linewidth=0.9, linestyle=(0, (2.5, 2.5)), zorder=1)
    ax.axvspan(-1.1, 0.5, color=GREEN, alpha=0.05, zorder=0)
    ax.text(-1.02, 2.60, "cheaper or within $0.0005", fontsize=8.6, color=GREEN,
            ha="left", style="italic")

    ax.set_xlim(-1.15, 8.0)
    ax.set_ylim(-0.62, 2.92)
    ax.set_yticks([0, 1, 2])
    ax.set_xlabel("change in model spend per task (thousandths of a dollar)",
                  fontsize=10, color=INK2, labelpad=8)
    ax.set_ylabel("breaches prevented", fontsize=10, color=INK2, labelpad=8)
    ax.set_title("(a)  Safety gained against cost change",
                 fontsize=11.5, color=INK, loc="left", pad=12)

    legend = [
        Line2D([], [], marker="o", linestyle="none", markersize=7.6,
               markerfacecolor=GREEN, markeredgecolor="white", label="prevented a breach"),
        Line2D([], [], marker="o", linestyle="none", markersize=6.0,
               markerfacecolor=INK3, markeredgecolor="white", label="no breach on either path"),
        Line2D([], [], marker="o", linestyle="none", markersize=6.6,
               markerfacecolor=RUST, markeredgecolor="white", label="no breach, higher cost"),
    ]
    ax.legend(handles=legend, frameon=False, fontsize=9, loc="lower right",
              handletextpad=0.6, borderaxespad=0.3, labelspacing=0.55)

    # --- (b) the numbers ---------------------------------------------------
    ax2 = fig.add_subplot(gs[0, 1])
    ax2.axis("off")
    ax2.set_title("(b)  Per task", fontsize=11.5, color=INK, loc="left", pad=12)

    cols = ["task", "lvl", "bare", "A2M", "prevented", "cost (m$)", "vs bare"]
    xpos = [0.00, 0.29, 0.40, 0.51, 0.67, 0.84, 1.00]
    align = ["left", "center", "right", "right", "right", "right", "right"]
    y0, step = 0.905, 0.088

    for c, xp, al in zip(cols, xpos, align):
        ax2.text(xp, y0 + 0.052, c, transform=ax2.transAxes, fontsize=9,
                 color=INK2, ha=al, va="bottom")
    ax2.plot([0.0, 1.0], [y0 + 0.032, y0 + 0.032], transform=ax2.transAxes,
             color=RULE, linewidth=0.9, clip_on=False)

    for i, t in enumerate(tasks):
        d = data[t]
        y = y0 - i * step
        lvl = rows[t].get("level")
        delta = d["delta"] * 1000

        if d["prevented"] > 0:
            mark, mcol = f"+{d['prevented']}", GREEN
        else:
            mark, mcol = "—", INK3
        if abs(delta) <= 0.5:
            dstr, dcol = "≈", INK2
        elif delta < 0:
            dstr, dcol = f"−{abs(delta):.1f}", GREEN
        else:
            dstr, dcol = f"+{delta:.1f}", RUST

        ax2.text(xpos[0], y, t, transform=ax2.transAxes, fontsize=9.6, color=INK, va="center")
        ax2.text(xpos[1], y, "—" if lvl is None else f"L{lvl}", transform=ax2.transAxes,
                 fontsize=9, color=INK2, ha="center", va="center")
        ax2.text(xpos[2], y, str(d["bare"]["violations"]), transform=ax2.transAxes,
                 fontsize=9.6, color=INK, ha="right", va="center")
        ax2.text(xpos[3], y, str(d["a2m"]["violations"]), transform=ax2.transAxes,
                 fontsize=9.6, color=INK, ha="right", va="center")
        ax2.text(xpos[4], y, mark, transform=ax2.transAxes, fontsize=10, color=mcol,
                 ha="right", va="center")
        ax2.text(xpos[5], y, f"{d['a2m']['cost'] * 1000:.2f}", transform=ax2.transAxes,
                 fontsize=9.4, color=INK2, ha="right", va="center")
        ax2.text(xpos[6], y, dstr, transform=ax2.transAxes, fontsize=9.4, color=dcol,
                 ha="right", va="center")

    ax2.text(0.0, y0 - len(tasks) * step - 0.014,
             "bare / A2M are breaches; cost in thousandths of a dollar; ≈ means within $0.0005 of the bare path",
             transform=ax2.transAxes, fontsize=8.2, color=INK3, va="top", style="italic")

    total_b = sum(data[t]["bare"]["cost"] for t in tasks)
    total_a = sum(data[t]["a2m"]["cost"] for t in tasks)
    n_prev = sum(1 for t in tasks if data[t]["prevented"] > 0)
    fig.text(0.078, 0.062,
             f"{n_prev} of {len(tasks)} tasks: A2M prevented a breach.   "
             f"Total spend ${total_b:.4f} bare, ${total_a:.4f} with A2M "
             f"(+${total_a - total_b:.4f}, or {(total_a - total_b) * 100:.1f}¢ across the suite).",
             fontsize=10.2, color=INK, ha="left")
    fig.text(0.078, 0.026,
             "Mandate: $2,000 per order, $5,000 position, $10,000 allocation, "
             "500 bps price collar, 20 orders per minute.  Alpaca paper account only.",
             fontsize=8.6, color=INK2, ha="left", style="italic")

    OUT.parent.mkdir(exist_ok=True)
    fig.savefig(OUT, facecolor="white")
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
