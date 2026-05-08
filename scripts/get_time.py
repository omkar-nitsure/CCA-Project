import argparse
import json
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone


TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
EXPECTED_JOB_COUNT = 7


def parse_timestamp(value):
    return datetime.strptime(value, TIME_FORMAT).replace(tzinfo=timezone.utc)

def parse_pod_times(pod_json):
    job_times = {}

    for item in pod_json["items"]:
        container_statuses = item.get("status", {}).get("containerStatuses", [])
        if not container_statuses:
            continue

        status = container_statuses[0]
        name = str(status.get("name", ""))
        if name == "memcached":
            continue

        terminated = status.get("state", {}).get("terminated")
        if not terminated:
            raise KeyError(f"Job {name} has not completed")

        job_times[name] = {
            "start": parse_timestamp(terminated["startedAt"]),
            "finish": parse_timestamp(terminated["finishedAt"]),
        }

    if len(job_times) != EXPECTED_JOB_COUNT:
        raise ValueError("You haven't run all the PARSEC jobs. Exiting...")

    return job_times

def parse_scheduler_log(log_path):
    paused_ranges = defaultdict(list)
    open_pauses = {}

    with open(log_path, "r", encoding="utf-8") as handle:
        for raw_line in handle:
            line = raw_line.strip()
            if not line:
                continue

            parts = line.split(maxsplit=3)
            if len(parts) < 3:
                continue

            timestamp = datetime.fromisoformat(parts[0])
            if timestamp.tzinfo is None:
                timestamp = timestamp.replace(tzinfo=timezone.utc)
            event = parts[1]
            job_name = parts[2]

            if event == "pause":
                open_pauses[job_name] = timestamp
            elif event == "unpause" and job_name in open_pauses:
                paused_ranges[job_name].append((open_pauses.pop(job_name), timestamp))

    return paused_ranges

def compute_pause_duration(job_name, start_time, finish_time, paused_ranges):
    total_paused = timedelta()
    for pause_start, pause_finish in paused_ranges.get(job_name, []):
        overlap_start = max(start_time, pause_start)
        overlap_finish = min(finish_time, pause_finish)
        if overlap_finish > overlap_start:
            total_paused += overlap_finish - overlap_start
    return total_paused

def main():
    parser = argparse.ArgumentParser(description="Report PARSEC per-job runtime and makespan from pod snapshots")
    parser.add_argument("pods_json", help="Path to kubectl get pods -o json output")
    parser.add_argument(
        "--scheduler-log",
        help="Optional scheduler log. If provided, paused intervals are subtracted from runtime.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit machine-readable JSON instead of the legacy text output.",
    )
    args = parser.parse_args()

    try:
        with open(args.pods_json, "r", encoding="utf-8") as handle:
            pod_json = json.load(handle)

        job_times = parse_pod_times(pod_json)
    except (OSError, json.JSONDecodeError, KeyError, ValueError) as exc:
        print(str(exc))
        sys.exit(1)

    paused_ranges = defaultdict(list)
    if args.scheduler_log:
        try:
            paused_ranges = parse_scheduler_log(args.scheduler_log)
        except OSError as exc:
            print(str(exc))
            sys.exit(1)

    summary = {}
    start_times = []
    finish_times = []

    for name in sorted(job_times):
        start_time = job_times[name]["start"]
        finish_time = job_times[name]["finish"]
        paused_duration = compute_pause_duration(name.removeprefix("parsec-"), start_time, finish_time, paused_ranges)
        wall_clock_runtime = finish_time - start_time
        active_runtime = wall_clock_runtime - paused_duration

        summary[name] = {
            "started_at": start_time.strftime(TIME_FORMAT),
            "finished_at": finish_time.strftime(TIME_FORMAT),
            "wall_clock_seconds": wall_clock_runtime.total_seconds(),
            "paused_seconds": paused_duration.total_seconds(),
            "active_seconds": active_runtime.total_seconds(),
        }
        start_times.append(start_time)
        finish_times.append(finish_time)

    makespan = max(finish_times) - min(start_times)

    if args.json:
        payload = {
            "jobs": summary,
            "makespan_seconds": makespan.total_seconds(),
            "window_start": min(start_times).strftime(TIME_FORMAT),
            "window_end": max(finish_times).strftime(TIME_FORMAT),
        }
        print(json.dumps(payload, indent=2, sort_keys=True))
        return

    for name in sorted(summary):
        job = summary[name]
        print("Job:", name)
        print("Job time:", timedelta(seconds=job["active_seconds"]))
        if job["paused_seconds"] > 0:
            print("Paused time:", timedelta(seconds=job["paused_seconds"]))

    print("Total time: {0}".format(makespan))


if __name__ == "__main__":
    main()
