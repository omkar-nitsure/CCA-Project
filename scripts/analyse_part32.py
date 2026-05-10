import argparse
import json
import math
import os
from collections import defaultdict
from datetime import datetime, timezone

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
RUN_DIR_PREFIX = "run"
P95_SLO_US = 1000.0


def parse_timestamp(value):
    return datetime.strptime(value, TIME_FORMAT).replace(tzinfo=timezone.utc)


def canonical_job_name(container_name):
    return container_name.removeprefix("parsec-")


def parse_pod_file(path):
    with open(path, "r", encoding="utf-8") as handle:
        payload = json.load(handle)

    jobs = {}
    starts = []
    finishes = []

    for item in payload["items"]:
        container_statuses = item.get("status", {}).get("containerStatuses", [])
        if not container_statuses:
            continue

        status = container_statuses[0]
        name = status.get("name", "")
        if name == "memcached":
            continue

        terminated = status.get("state", {}).get("terminated")
        if not terminated:
            raise ValueError(f"container {name} in {path} has no terminated state")

        start = parse_timestamp(terminated["startedAt"])
        finish = parse_timestamp(terminated["finishedAt"])
        runtime = (finish - start).total_seconds()
        job_name = canonical_job_name(name)
        jobs[job_name] = {
            "start": start,
            "finish": finish,
            "runtime_seconds": runtime,
        }
        starts.append(start)
        finishes.append(finish)

    if sorted(jobs) != sorted(JOB_ORDER):
        missing = sorted(set(JOB_ORDER) - set(jobs))
        extra = sorted(set(jobs) - set(JOB_ORDER))
        raise ValueError(
            f"unexpected job set in {path}; missing={missing}, extra={extra}"
        )

    return {
        "jobs": jobs,
        "window_start": min(starts),
        "window_end": max(finishes),
        "makespan_seconds": (max(finishes) - min(starts)).total_seconds(),
    }


def parse_mcperf_file(path):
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
            if len(parts) < 17 or parts[0] != "read":
                continue

            try:
                p95_us = float(parts[12])
                achieved_qps = float(parts[16])
                target_qps = float(parts[17])
                ts_start_ms = int(parts[18])
                ts_end_ms = int(parts[19])
            except (ValueError, IndexError) as exc:
                raise ValueError(
                    f"could not parse mcperf line in {path}: {line}"
                ) from exc

            samples.append(
                {
                    "p95_us": p95_us,
                    "achieved_qps": achieved_qps,
                    "target_qps": target_qps,
                    "ts_start_ms": ts_start_ms,
                    "ts_end_ms": ts_end_ms,
                }
            )

    if not samples:
        raise ValueError(f"no mcperf samples parsed from {path}")
    return samples


def overlaps_window(sample, window_start_ms, window_end_ms):
    return (
        sample["ts_end_ms"] >= window_start_ms
        and sample["ts_start_ms"] <= window_end_ms
    )


def compute_slo_stats(samples, window_start, window_end):
    window_start_ms = int(window_start.timestamp() * 1000)
    window_end_ms = int(window_end.timestamp() * 1000)
    relevant_samples = [
        sample
        for sample in samples
        if overlaps_window(sample, window_start_ms, window_end_ms)
    ]

    if not relevant_samples:
        raise ValueError("no mcperf samples overlap the batch workload window")

    violations = sum(1 for sample in relevant_samples if sample["p95_us"] > P95_SLO_US)
    return {
        "points_in_window": len(relevant_samples),
        "violations": violations,
        "violation_ratio": violations / len(relevant_samples),
        "avg_achieved_qps": sum(sample["achieved_qps"] for sample in relevant_samples)
        / len(relevant_samples),
        "avg_p95_us": sum(sample["p95_us"] for sample in relevant_samples)
        / len(relevant_samples),
    }


def mean(values):
    return sum(values) / len(values)


def population_std(values):
    avg = mean(values)
    return math.sqrt(sum((value - avg) ** 2 for value in values) / len(values))


def discover_runs(data_dir):
    run_names = []
    for entry in sorted(os.listdir(data_dir)):
        if entry.startswith(RUN_DIR_PREFIX) and os.path.isdir(
            os.path.join(data_dir, entry)
        ):
            run_names.append(entry)
    return run_names


def collect_run(run_dir):
    run_name = os.path.basename(run_dir)
    run_num = run_name.removeprefix(RUN_DIR_PREFIX)
    pod_path = os.path.join(run_dir, f"pods_{run_num}.json")
    mcperf_path = os.path.join(run_dir, f"mcperf_{run_num}.txt")

    pod_metrics = parse_pod_file(pod_path)
    mcperf_samples = parse_mcperf_file(mcperf_path)
    slo_stats = compute_slo_stats(
        mcperf_samples, pod_metrics["window_start"], pod_metrics["window_end"]
    )

    return {
        "run_name": run_name,
        "run_number": int(run_num),
        "pod_metrics": pod_metrics,
        "slo": slo_stats,
    }


def build_summary(runs):
    per_job = defaultdict(list)
    makespans = []
    violation_ratios = []

    for run in runs:
        makespans.append(run["pod_metrics"]["makespan_seconds"])
        violation_ratios.append(run["slo"]["violation_ratio"])
        for job_name in JOB_ORDER:
            per_job[job_name].append(
                run["pod_metrics"]["jobs"][job_name]["runtime_seconds"]
            )

    table = []
    for job_name in JOB_ORDER:
        values = per_job[job_name]
        table.append(
            {
                "job": job_name,
                "mean_seconds": mean(values),
                "std_seconds": population_std(values),
                "runs": values,
            }
        )

    return {
        "jobs": table,
        "makespan_mean_seconds": mean(makespans),
        "makespan_std_seconds": population_std(makespans),
        "makespans_seconds": makespans,
        "slo_mean_ratio": mean(violation_ratios),
        "slo_std_ratio": population_std(violation_ratios),
        "slo_ratios": violation_ratios,
    }


def main():
    parser = argparse.ArgumentParser(description="Analyze Part 3.1 outputs")
    parser.add_argument(
        "--data_dir",
        default="../outputs/part3.2",
        help="Directory containing runN folders",
    )
    parser.add_argument(
        "--runs", type=int, nargs="*", default=[1, 2, 3], help="Run numbers to include"
    )
    parser.add_argument(
        "--json",
        default="../plots/part3/summary_runs_1_2_3.json",
        help="JSON summary output path",
    )
    args = parser.parse_args()

    run_names = discover_runs(args.data_dir)
    requested = {f"run{run}" for run in args.runs}
    selected_paths = [
        os.path.join(args.data_dir, name) for name in run_names if name in requested
    ]

    if len(selected_paths) != len(args.runs):
        raise SystemExit(
            f"requested runs not found in {args.data_dir}; found {run_names}"
        )

    runs = [collect_run(path) for path in selected_paths]
    summary = build_summary(runs)

    printable = {
        "selected_runs": args.runs,
        "summary": summary,
        "runs": [
            {
                "run_number": run["run_number"],
                "makespan_seconds": run["pod_metrics"]["makespan_seconds"],
                "slo": run["slo"],
                "jobs": {
                    job_name: run["pod_metrics"]["jobs"][job_name]["runtime_seconds"]
                    for job_name in JOB_ORDER
                },
            }
            for run in runs
        ],
    }

    os.makedirs(os.path.dirname(args.json), exist_ok=True)
    with open(args.json, "w", encoding="utf-8") as handle:
        json.dump(printable, handle, indent=2)


if __name__ == "__main__":
    main()
