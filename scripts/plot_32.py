import argparse
import json
import os
import re
from datetime import datetime, timezone

import matplotlib.pyplot as plt
from matplotlib import transforms
from matplotlib.patches import Patch

TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
JOB_ORDER = [
    "barnes",
    "blackscholes",
    "canneal",
    "freqmine",
    "radix",
    "streamcluster",
    "vips",
]
JOB_COLORS = {
    "barnes": "#AACCCA",
    "blackscholes": "#CCA000",
    "canneal": "#CCCCAA",
    "freqmine": "#0CCA00",
    "radix": "#00CCA0",
    "streamcluster": "#CCACCA",
    "vips": "#CC0A00",
    "memcached": "#4a4a4a",
}
NODE_ORDER = ["node-a", "node-b"]
NODE_CORES = {
    "node-a": list(range(8)),
    "node-b": list(range(4)),
}


def parse_timestamp(value):
    return datetime.strptime(value, TIME_FORMAT).replace(tzinfo=timezone.utc)


def simplify_node_name(node_name):
    match = re.match(r"(node-[ab])", node_name)
    return match.group(1) if match else node_name


def parse_core_list(args_list):
    for entry in args_list:
        match = re.search(r"taskset -c ([0-9,]+)", entry)
        if match:
            return [int(value) for value in match.group(1).split(",")]
    return []


def parse_pods(path):
    with open(path, "r", encoding="utf-8") as handle:
        payload = json.load(handle)

    jobs = {}
    memcached = None

    for item in payload["items"]:
        spec = item.get("spec", {})
        statuses = item.get("status", {}).get("containerStatuses", [])
        containers = spec.get("containers", [])
        if not statuses or not containers:
            continue

        container = containers[0]
        status = statuses[0]
        name = status.get("name", "")
        node_name = simplify_node_name(spec.get("nodeName", "unknown"))
        cores = parse_core_list(container.get("args", []))

        if name == "memcached":
            running_state = status.get("state", {}).get("running")
            if running_state:
                memcached = {
                    "job": "memcached",
                    "node": node_name,
                    "cores": cores,
                    "start": parse_timestamp(running_state["startedAt"]),
                }
            continue

        terminated = status.get("state", {}).get("terminated")
        if not terminated:
            continue

        job_name = name.removeprefix("parsec-")
        jobs[job_name] = {
            "job": job_name,
            "node": node_name,
            "cores": cores,
            "start": parse_timestamp(terminated["startedAt"]),
            "finish": parse_timestamp(terminated["finishedAt"]),
        }

    if sorted(jobs) != sorted(JOB_ORDER):
        raise ValueError(f"unexpected job set in {path}: {sorted(jobs)}")

    return jobs, memcached


def parse_mcperf(path):
    samples = []
    with open(path, "r", encoding="utf-8") as handle:
        for raw_line in handle:
            line = raw_line.strip()
            if (
                not line
                or line.startswith("#")
                or line.startswith("Warning")
                or line.startswith("CPU")
            ):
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

    if not samples:
        raise ValueError(f"no mcperf samples found in {path}")
    return samples


def build_lane_map():
    lane_map = {}
    tick_positions = []
    labels = []
    node_centers = {}
    y = 0
    for node in NODE_ORDER:
        node_start = y
        for core in NODE_CORES[node]:
            lane_map[(node, core)] = y
            tick_positions.append(y)
            labels.append(f"{node} c{core}")
            y += 1
        node_centers[node] = (node_start + (y - 1)) / 2
        y += 1
    return lane_map, tick_positions, labels, node_centers


def annotate_job(ax, job_info, batch_start, lane_map):
    start_seconds = (job_info["start"] - batch_start).total_seconds()
    finish_seconds = (job_info["finish"] - batch_start).total_seconds()
    center = (start_seconds + finish_seconds) / 2
    lanes = [lane_map[(job_info["node"], core)] for core in job_info["cores"]]
    y_center = sum(lanes) / len(lanes)
    ax.text(
        center,
        y_center,
        f"{job_info['job']}\n{job_info['node']}\n{start_seconds:.0f}-{finish_seconds:.0f}s",
        ha="center",
        va="center",
        fontsize=7,
        color="black",
        bbox={
            "boxstyle": "round,pad=0.18",
            "facecolor": "white",
            "edgecolor": "none",
            "alpha": 0.82,
        },
        clip_on=True,
        zorder=5,
    )


def build_time_ticks(makespan_seconds):
    if makespan_seconds <= 120:
        step = 20
    elif makespan_seconds <= 240:
        step = 25
    else:
        step = 50

    ticks = list(range(0, int(makespan_seconds), step))
    if not ticks or ticks[-1] != int(makespan_seconds):
        ticks.append(int(makespan_seconds))
    return ticks


def plot_run(run_number, run_dir, output_dir):
    pods_path = os.path.join(run_dir, f"pods_{run_number}.json")
    mcperf_path = os.path.join(run_dir, f"mcperf_{run_number}.txt")
    jobs, memcached = parse_pods(pods_path)
    samples = parse_mcperf(mcperf_path)

    batch_start = min(job["start"] for job in jobs.values())
    batch_end = max(job["finish"] for job in jobs.values())
    makespan_seconds = (batch_end - batch_start).total_seconds()
    batch_start_ms = int(batch_start.timestamp() * 1000)
    batch_end_ms = int(batch_end.timestamp() * 1000)

    clipped_samples = []
    for sample in samples:
        overlap_start_ms = max(sample["ts_start_ms"], batch_start_ms)
        overlap_end_ms = min(sample["ts_end_ms"], batch_end_ms)
        if overlap_end_ms <= overlap_start_ms:
            continue

        clipped_samples.append(
            {
                "left_seconds": (overlap_start_ms - batch_start_ms) / 1000.0,
                "width_seconds": (overlap_end_ms - overlap_start_ms) / 1000.0,
                "p95_ms": sample["p95_us"] / 1000.0,
            }
        )

    lane_map, tick_positions, labels, node_centers = build_lane_map()

    plt.rcParams.update(
        {
            "font.family": "DejaVu Sans",
            "font.size": 11,
            "axes.linewidth": 1.1,
        }
    )

    fig, (ax_top, ax_bottom) = plt.subplots(
        2,
        1,
        figsize=(15, 9),
        sharex=True,
        gridspec_kw={"height_ratios": [1.1, 1.5]},
    )

    fig.patch.set_facecolor("#faf8f2")
    ax_top.set_facecolor("#fffdf8")
    ax_bottom.set_facecolor("#fffdf8")

    ax_top.bar(
        [sample["left_seconds"] for sample in clipped_samples],
        [sample["p95_ms"] for sample in clipped_samples],
        width=[sample["width_seconds"] for sample in clipped_samples],
        align="edge",
        color="#3b6ea8",
        edgecolor="#21476d",
        linewidth=0.6,
        alpha=0.88,
    )
    ax_top.axhline(
        1.0, color="#b94a48", linestyle="--", linewidth=1.2, label="1 ms SLO"
    )
    ax_top.set_ylabel("memcached p95 latency [ms]")
    ax_top.set_title(f"Run {run_number}: memcached p95 latency and batch schedule")
    ax_top.grid(True, axis="y", linestyle="--", alpha=0.35)

    for job_name in JOB_ORDER:
        job = jobs[job_name]
        left_seconds = (job["start"] - batch_start).total_seconds()
        width_seconds = (job["finish"] - job["start"]).total_seconds()
        color = JOB_COLORS[job_name]
        for core in job["cores"]:
            lane = lane_map[(job["node"], core)]
            ax_bottom.broken_barh(
                [(left_seconds, width_seconds)],
                (lane - 0.4, 0.8),
                facecolors=color,
                edgecolors="black",
                linewidth=0.4,
            )
        annotate_job(ax_bottom, job, batch_start, lane_map)

    if memcached:
        left_seconds = 0.0
        width_seconds = makespan_seconds
        for core in memcached["cores"]:
            lane = lane_map[(memcached["node"], core)]
            ax_bottom.broken_barh(
                [(left_seconds, width_seconds)],
                (lane - 0.4, 0.8),
                facecolors=JOB_COLORS["memcached"],
                edgecolors="black",
                linewidth=0.4,
            )
        ax_bottom.text(
            makespan_seconds / 2,
            lane_map[(memcached["node"], memcached["cores"][0])],
            "memcached",
            ha="center",
            va="center",
            fontsize=8,
            color="white",
            clip_on=True,
        )

    ax_bottom.set_yticks(tick_positions)
    ax_bottom.set_yticklabels(labels)
    ax_bottom.invert_yaxis()
    ax_bottom.grid(True, axis="x", linestyle="--", alpha=0.25)
    ax_bottom.set_xlabel("time since first batch container start [s]")
    ax_bottom.set_ylabel("cores")

    first_node_b_lane = min(lane_map[("node-b", core)] for core in NODE_CORES["node-b"])
    boundary = first_node_b_lane - 0.5
    ax_bottom.axhline(boundary, color="#666666", linewidth=1.0)
    yaxis_transform = transforms.blended_transform_factory(
        ax_bottom.transAxes, ax_bottom.transData
    )
    ax_bottom.text(
        -0.035,
        node_centers["node-a"],
        "node-a",
        fontsize=10,
        fontweight="bold",
        ha="right",
        va="center",
        transform=yaxis_transform,
        clip_on=False,
    )
    ax_bottom.text(
        -0.035,
        node_centers["node-b"],
        "node-b",
        fontsize=10,
        fontweight="bold",
        ha="right",
        va="center",
        transform=yaxis_transform,
        clip_on=False,
    )

    legend_handles = [
        Patch(facecolor=JOB_COLORS[name], edgecolor="black", label=name)
        for name in JOB_ORDER
    ]
    legend_handles.append(
        Patch(facecolor=JOB_COLORS["memcached"], edgecolor="black", label="memcached")
    )
    ax_bottom.legend(
        handles=legend_handles, ncol=4, loc="upper right", fontsize=8, framealpha=0.92
    )

    right_padding = max(3.0, makespan_seconds * 0.03)
    x_max = makespan_seconds + right_padding
    time_ticks = build_time_ticks(makespan_seconds)
    ax_top.axvline(makespan_seconds, color="#666666", linestyle=":", linewidth=1.0)
    ax_bottom.axvline(makespan_seconds, color="#666666", linestyle=":", linewidth=1.0)
    ax_top.set_xlim(0, x_max)
    ax_bottom.set_xlim(0, x_max)
    ax_bottom.set_xticks(time_ticks)
    tick_labels = [str(tick) for tick in time_ticks[:-1]] + [f"{time_ticks[-1]}\nend"]
    ax_bottom.set_xticklabels(tick_labels)

    fig.subplots_adjust(left=0.18, right=0.97, top=0.93, bottom=0.1, hspace=0.08)
    fig.tight_layout()

    os.makedirs(output_dir, exist_ok=True)
    output_path = os.path.join(output_dir, f"part3.2_run{run_number}_timeline.pdf")
    plt.savefig(
        output_path, format="pdf", bbox_inches="tight", facecolor=fig.get_facecolor()
    )
    plt.close(fig)
    return output_path


def main():
    parser = argparse.ArgumentParser(
        description="Plot Part 3 latency and core timelines"
    )
    parser.add_argument(
        "--data_dir",
        default="../outputs/part3.2",
        help="Directory containing runN subdirectories",
    )
    parser.add_argument(
        "--runs", type=int, nargs="*", default=[1, 2, 3], help="Run numbers to plot"
    )
    parser.add_argument(
        "--output_dir", default="../plots/part3.2", help="Directory for PDF plots"
    )
    args = parser.parse_args()

    output_paths = []
    for run_number in args.runs:
        run_dir = os.path.join(args.data_dir, f"run{run_number}")
        output_paths.append(plot_run(run_number, run_dir, args.output_dir))

    for output_path in output_paths:
        print(f"Saved {output_path}")


if __name__ == "__main__":
    main()
