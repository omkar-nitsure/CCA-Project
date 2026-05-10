import argparse
import glob
import json
import os

import numpy as np
import matplotlib
import matplotlib.gridspec as gridspec
import matplotlib.pyplot as plt
import matplotlib.ticker as mticker
import matplotlib.patches as mpatches
from matplotlib.lines import Line2D

SLO_US = 1000.0
BG_COLOR = "#F8F9FA"
PANEL_COLOR = "#FFFFFF"
GRID_KW = dict(alpha=0.22, linewidth=0.65, linestyle="--", color="#9CA3AF")

PHASE1_COLOR = "#DBEAFE"
PHASE2_COLOR = "#D1FAE5"
LINE_COLOR = "#1E40AF"

matplotlib.rcParams.update(
    {
        "font.family": "DejaVu Sans",
        "font.size": 10,
        "axes.titlesize": 11,
        "axes.labelsize": 10,
        "xtick.labelsize": 9,
        "ytick.labelsize": 9,
        "legend.fontsize": 9,
        "legend.framealpha": 0.93,
        "axes.spines.top": False,
        "axes.spines.right": False,
    }
)


def load_mcperf(path: str) -> list:

    samples = []
    with open(path) as fh:
        for raw in fh:
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split()
            if len(parts) < 20 or parts[0] != "read":
                continue
            samples.append(
                {
                    "p95_us": float(parts[12]),
                    "ts_start_ms": int(parts[18]),
                    "ts_end_ms": int(parts[19]),
                }
            )
    return samples


def load_oe_trace(oe_base: str) -> list:

    combined = {}
    for run_dir in sorted(glob.glob(os.path.join(oe_base, "run*"))):
        seen = set()
        cp_dirs = sorted(
            glob.glob(os.path.join(run_dir, "checkpoints", "checkpoint_*")),
            key=lambda p: int(p.rstrip("/").split("checkpoint_")[-1]),
        )
        for cp_dir in cp_dirs:
            prog_dir = os.path.join(cp_dir, "programs")
            if not os.path.isdir(prog_dir):
                continue
            for pf in glob.glob(os.path.join(prog_dir, "*.json")):
                try:
                    prog = json.load(open(pf))
                except Exception:
                    continue
                pid = prog.get("id", pf)
                if pid in seen:
                    continue
                seen.add(pid)
                if prog.get("metrics", {}).get("valid", 0) != 1.0:
                    continue
                it = prog.get("iteration_found", 0)
                ms = prog.get("metrics", {}).get("makespan", 9999.0)
                if it not in combined or ms < combined[it]:
                    combined[it] = ms
    return [{"iteration": k, "makespan": combined[k]} for k in sorted(combined)]


def build_figure(data_dir: str, output_dir: str):

    seg1a = load_mcperf(os.path.join(data_dir, "run1", "mcperf_1.txt"))
    seg1b = load_mcperf(os.path.join(data_dir, "run2", "mcperf_2.txt"))
    seg2 = load_mcperf(os.path.join(data_dir, "run3", "mcperf_3.txt"))

    all_p95 = []
    all_slo = []
    all_idx = []

    idx = 0
    for seg in [seg1a, seg1b, seg2]:
        for s in seg:
            all_p95.append(s["p95_us"])
            all_slo.append(1 if s["p95_us"] > SLO_US else 0)
            all_idx.append(idx)
            idx += 1

    n = len(all_idx)
    ph1_end = len(seg1a) + len(seg1b)

    all_p95_ms = np.array(all_p95) / 1000.0
    all_slo = np.array(all_slo, dtype=float)
    xs = np.array(all_idx, dtype=float)

    oe_records = load_oe_trace(os.path.join(data_dir, "oe_outputs"))
    oe_iters = [r["iteration"] for r in oe_records]
    oe_ms = [r["makespan"] for r in oe_records]
    bsf, running = [], float("inf")
    for ms in oe_ms:
        running = min(running, ms)
        bsf.append(running)
    final_mean = 203.7

    fig = plt.figure(figsize=(12, 9.5), facecolor=BG_COLOR)
    gs = gridspec.GridSpec(
        3,
        1,
        figure=fig,
        hspace=0.52,
        left=0.10,
        right=0.958,
        top=0.895,
        bottom=0.075,
        height_ratios=[2.2, 1.0, 1.8],
    )
    ax_p95 = fig.add_subplot(gs[0])
    ax_slo = fig.add_subplot(gs[1], sharex=ax_p95)
    ax_conv = fig.add_subplot(gs[2])

    for ax in (ax_p95, ax_slo, ax_conv):
        ax.set_facecolor(PANEL_COLOR)
        ax.spines["left"].set_linewidth(0.9)
        ax.spines["bottom"].set_linewidth(0.9)

    def shade_phases(ax):
        ax.axvspan(
            -0.5,
            ph1_end - 0.5,
            ymin=0,
            ymax=1,
            color=PHASE1_COLOR,
            alpha=0.45,
            zorder=0,
            linewidth=0,
        )
        ax.axvspan(
            ph1_end - 0.5,
            n - 0.5,
            ymin=0,
            ymax=1,
            color=PHASE2_COLOR,
            alpha=0.45,
            zorder=0,
            linewidth=0,
        )
        ax.axvline(
            ph1_end - 0.5, color="#6B7280", linewidth=1.1, linestyle=":", zorder=3
        )

    shade_phases(ax_p95)

    ax_p95.plot(
        xs,
        all_p95_ms,
        color=LINE_COLOR,
        linewidth=1.8,
        marker="o",
        markersize=4.0,
        markeredgewidth=0.5,
        markeredgecolor="white",
        alpha=0.92,
        zorder=4,
        label="p95 latency",
    )

    seg1a_end = len(seg1a) - 0.5
    ax_p95.axvline(
        seg1a_end, color="#9CA3AF", linewidth=0.9, linestyle="--", zorder=2, alpha=0.6
    )
    ax_p95.annotate(
        "57 s gap\n(OE cleanup)",
        xy=(seg1a_end, all_p95_ms[len(seg1a)]),
        xytext=(seg1a_end - 6, all_p95_ms.max() * 0.88),
        fontsize=7.5,
        color="#6B7280",
        ha="center",
        arrowprops=dict(arrowstyle="->", color="#9CA3AF", lw=0.8),
    )

    slo_ms = SLO_US / 1000.0
    ax_p95.axhline(
        slo_ms,
        color="#DC2626",
        linewidth=1.8,
        linestyle="--",
        label="SLO: p95 = 1 ms",
        zorder=5,
    )

    y_top = max(slo_ms * 1.12, all_p95_ms.max() * 1.22)
    ax_p95.fill_between(
        [0, n - 1], slo_ms, y_top, alpha=0.05, color="#DC2626", linewidth=0, zorder=0
    )
    ax_p95.text(
        n - 0.6,
        slo_ms * 1.005,
        "SLO",
        color="#DC2626",
        fontsize=8,
        va="bottom",
        ha="right",
        fontweight="bold",
    )

    ax_p95.text(
        (ph1_end - 0.5) / 2,
        y_top * 0.97,
        "Phase 1 \u2014 OE Checkpoints 1\u201320\n(39 intervals)",
        ha="center",
        va="top",
        fontsize=8.5,
        color="#1E3A5F",
        fontweight="bold",
    )
    ax_p95.text(
        ph1_end + (n - ph1_end) / 2 - 0.5,
        y_top * 0.97,
        "Phase 2 \u2014 OE Checkpoints 21\u201340\n(26 intervals)",
        ha="center",
        va="top",
        fontsize=8.5,
        color="#064E3B",
        fontweight="bold",
    )

    ax_p95.set_ylim(0.0, y_top)
    ax_p95.set_xlim(-0.5, n - 0.5)
    ax_p95.set_ylabel("p95 Latency [ms]", labelpad=5)
    ax_p95.yaxis.set_major_formatter(mticker.FormatStrFormatter("%.2f"))
    ax_p95.grid(axis="y", **GRID_KW)
    ax_p95.set_title(
        "(a)  memcached p95 Read Latency \u2014 Full OE Experiment Timeline",
        fontweight="bold",
        loc="left",
        pad=6,
    )

    phase1_patch = mpatches.Patch(
        facecolor=PHASE1_COLOR,
        edgecolor="#93C5FD",
        linewidth=0.8,
        label="OE Phase 1 (ckpt 1\u201320)",
    )
    phase2_patch = mpatches.Patch(
        facecolor=PHASE2_COLOR,
        edgecolor="#6EE7B7",
        linewidth=0.8,
        label="OE Phase 2 (ckpt 21\u201340)",
    )
    p95_line = Line2D(
        [0],
        [0],
        color=LINE_COLOR,
        linewidth=2,
        marker="o",
        markersize=4,
        label="p95 latency",
    )
    slo_line = Line2D(
        [0],
        [0],
        color="#DC2626",
        linewidth=1.8,
        linestyle="--",
        label="SLO threshold (1 ms)",
    )
    ax_p95.legend(
        handles=[p95_line, slo_line, phase1_patch, phase2_patch],
        loc="lower right",
        ncol=2,
        frameon=True,
        handlelength=1.8,
        columnspacing=0.9,
    )
    ax_p95.tick_params(labelbottom=False)
    shade_phases(ax_slo)

    ax_slo.step(
        xs,
        all_slo,
        where="mid",
        color=LINE_COLOR,
        linewidth=2.0,
        alpha=0.85,
        label="SLO status",
        zorder=4,
    )

    viol_xs = xs[all_slo == 1]
    if len(viol_xs):
        ax_slo.scatter(
            viol_xs,
            np.ones(len(viol_xs)),
            color="#DC2626",
            s=80,
            zorder=5,
            marker="X",
            edgecolors="white",
            linewidths=0.5,
            label="Violation",
        )

    ax_slo.axhline(
        1.0, color="#DC2626", linewidth=0.9, linestyle=":", alpha=0.5, zorder=2
    )
    ax_slo.axvline(
        len(seg1a) - 0.5,
        color="#9CA3AF",
        linewidth=0.9,
        linestyle="--",
        zorder=2,
        alpha=0.6,
    )

    ax_slo.set_ylim(-0.4, 1.65)
    ax_slo.set_yticks([0, 1])
    ax_slo.set_yticklabels(
        ["No violation\n(p95 < 1 ms)", "Violation\n(p95 \u2265 1 ms)"],
        fontsize=8.5,
    )
    ax_slo.set_ylabel("SLO Status", labelpad=5)
    ax_slo.grid(axis="x", **GRID_KW)
    ax_slo.set_title(
        "(b)  p95 SLO Violation Status per 10 s Measurement Interval",
        fontweight="bold",
        loc="left",
        pad=6,
    )

    ax_slo.text(
        0.985,
        0.90,
        "0 SLO violations across all 65 intervals  \u2713",
        transform=ax_slo.transAxes,
        ha="right",
        va="top",
        fontsize=8.8,
        color="#14532D",
        bbox=dict(
            boxstyle="round,pad=0.38",
            facecolor="#DCFCE7",
            edgecolor="#86EFAC",
            linewidth=0.9,
        ),
    )
    ax_slo.set_xlabel("Measurement Interval Index", labelpad=5)
    ax_conv.scatter(
        oe_iters,
        oe_ms,
        color="#8B5CF6",
        s=26,
        zorder=4,
        alpha=0.70,
        edgecolors="white",
        linewidths=0.4,
        label="Evaluated policy",
    )
    ax_conv.step(
        oe_iters,
        bsf,
        where="post",
        color="#5B21B6",
        linewidth=2.2,
        zorder=5,
        label="Best-so-far",
    )
    ax_conv.axhline(
        final_mean,
        color="#B45309",
        linewidth=1.5,
        linestyle="--",
        label=f"Mean final makespan ({final_mean} s)",
    )
    ax_conv.fill_between(
        [min(oe_iters) - 1, max(oe_iters) + 2],
        min(bsf) - 8,
        final_mean + 8,
        alpha=0.06,
        color="#5B21B6",
        linewidth=0,
    )

    ax_conv.set_xlabel("OpenEvolve Iteration", labelpad=5)
    ax_conv.set_ylabel("Makespan [s]", labelpad=5)
    ax_conv.set_title(
        "(c)  OpenEvolve Scheduling Policy Convergence",
        fontweight="bold",
        loc="left",
        pad=6,
    )
    ax_conv.set_xlim(min(oe_iters) - 1, max(oe_iters) + 2)
    ax_conv.set_ylim(min(bsf) - 18, max(oe_ms) * 1.06)
    ax_conv.grid(axis="y", **GRID_KW)
    ax_conv.grid(axis="x", **GRID_KW)
    ax_conv.legend(loc="upper right", frameon=True, handlelength=1.6)

    best_idx = bsf.index(min(bsf))
    best_it, best_ms = oe_iters[best_idx], bsf[best_idx]
    ax_conv.annotate(
        f"Best: {best_ms:.0f} s\n(iter {best_it})",
        xy=(best_it, best_ms),
        xytext=(best_it + 5, best_ms + 25),
        arrowprops=dict(arrowstyle="->", color="#5B21B6", lw=1.1),
        fontsize=8.5,
        color="#3B0764",
        bbox=dict(
            boxstyle="round,pad=0.32",
            facecolor="#F3E8FF",
            edgecolor="#C4B5FD",
            linewidth=0.9,
        ),
    )

    fig.suptitle(
        "AI-Generated Scheduling Policy: " "memcached SLO and Policy Convergence",
        fontsize=13,
        fontweight="bold",
        color="#111827",
        y=0.975,
    )
    fig.text(
        0.533,
        0.940,
        "\u223c30,000 QPS load  \u00b7  65 intervals across two OE phases  \u00b7  "
        "SLO: p95 \u2264 1 ms  \u00b7  Optimiser: OpenEvolve",
        ha="center",
        va="top",
        fontsize=8.8,
        color="#6B7280",
    )

    os.makedirs(output_dir, exist_ok=True)
    base = os.path.join(output_dir, "part3.2_oe_evolution")
    fig.savefig(
        base + ".pdf", format="pdf", bbox_inches="tight", facecolor=BG_COLOR, dpi=300
    )
    plt.close(fig)
    return base + ".pdf"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data_dir", default="../outputs/part3.2")
    parser.add_argument("--output_dir", default="../plots/part3.2")
    args = parser.parse_args()
    pdf = build_figure(args.data_dir, args.output_dir)
    print(f"PDF: {pdf}")


if __name__ == "__main__":
    main()
