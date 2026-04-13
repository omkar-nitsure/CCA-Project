import importlib.util
import traceback
from openevolve.evaluation_result import EvaluationResult

RUNTIMES_NODE_A = {
    "barnes":         {1: 420, 2: 100, 4: 78, 8: 60},
    "blackscholes":   {1: 240, 2: 130, 3: 65, 4: 55, 5: 48, 6: 42},
    "canneal":        {1: 450, 2: 260, 3: 160, 4: 140, 5: 130, 6: 120},
    "freqmine":       {1: 480, 2: 280, 3: 200, 4: 155, 5: 130, 6: 115},
    "radix":          {1: 55,  2: 30,  4: 15,  8: 10},
    "streamcluster":  {1: 520, 2: 280, 3: 200, 4: 160, 5: 140, 6: 125},
    "vips":           {1: 150, 2: 80,  3: 45, 4: 35, 5: 30, 6: 25},
}

RUNTIMES_NODE_B = {
    "barnes":         {1: 430, 2: 130, 4: 82},
    "blackscholes":   {1: 250, 2: 135, 3: 90,  4: 70},
    "canneal":        {1: 470, 2: 270, 3: 190, 4: 160},
    "freqmine":       {1: 500, 2: 290, 3: 210, 4: 131},
    "radix":          {1: 60,  2: 35,  4: 22},
    "streamcluster":  {1: 540, 2: 290, 3: 210, 4: 166},
    "vips":           {1: 160, 2: 85,  3: 58,  4: 46},
}

REQUIRED_JOBS = {"barnes", "blackscholes", "canneal", "freqmine", "radix", "streamcluster", "vips"}
SPLASH2X_JOBS = {"barnes", "radix"}
VALID_POWER_OF_2 = {1, 2, 4, 8}

NODE_CORES = {
    "node-a-8core": [2, 3, 4, 5, 6, 7],
    "node-b-4core": [0, 1, 2, 3],
}


def interpolate_runtime(job_name, node, num_threads):
    table = RUNTIMES_NODE_A if node == "node-a-8core" else RUNTIMES_NODE_B
    job_runtimes = table.get(job_name, {})
    if not job_runtimes:
        return 600

    if num_threads in job_runtimes:
        return job_runtimes[num_threads]

    known = sorted(job_runtimes.keys())
    if num_threads < known[0]:
        return job_runtimes[known[0]] * 1.1
    if num_threads > known[-1]:
        return job_runtimes[known[-1]] * 0.95

    for i in range(len(known) - 1):
        if known[i] <= num_threads <= known[i + 1]:
            t1, t2 = known[i], known[i + 1]
            r1, r2 = job_runtimes[t1], job_runtimes[t2]
            frac = (num_threads - t1) / (t2 - t1)
            return r1 + frac * (r2 - r1)
    return 600


def simulate_contention(schedule):
    job_map = {j["name"]: j for j in schedule}
    num_cores = {"node-a-8core": 6, "node-b-4core": 4}

    completed = {}
    active = {}
    waiting = list(schedule)
    timeline = []

    pinned_core_free_at = {}
    for node, cores in NODE_CORES.items():
        for c in cores:
            pinned_core_free_at[(node, c)] = 0.0

    t = 0.0
    dt = 1.0
    max_time = 2000

    while (active or waiting) and t < max_time:
        newly_started = []
        for job in list(waiting):
            name = job["name"]
            deps = job.get("start_after", [])
            cores = job.get("cores", [])

            if not all(d in completed for d in deps):
                continue

            if cores:
                earliest_core = max(pinned_core_free_at.get((job["node"], c), 0.0) for c in cores)
                if earliest_core > t:
                    continue

            base_runtime = interpolate_runtime(name, job["node"], job["threads"])
            active[name] = {
                "node": job["node"],
                "threads": job["threads"],
                "remaining": base_runtime,
                "start_time": t,
                "cores": cores,
            }
            waiting.remove(job)
            newly_started.append(name)

        node_threads = {"node-a-8core": 0, "node-b-4core": 0}
        for name, info in active.items():
            node_threads[info["node"]] += info["threads"]

        finished_this_step = []
        for name, info in list(active.items()):
            node = info["node"]
            total_threads = node_threads[node]
            avail = num_cores[node]

            if total_threads <= avail:
                progress_rate = 1.0
            else:
                progress_rate = avail / total_threads

            info["remaining"] -= dt * progress_rate

            if info["remaining"] <= 0:
                end_time = t + dt
                completed[name] = end_time
                timeline.append((name, info["start_time"], end_time, node))

                if info["cores"]:
                    for c in info["cores"]:
                        pinned_core_free_at[(node, c)] = end_time

                finished_this_step.append(name)

        for name in finished_this_step:
            del active[name]

        t += dt

    for job in waiting:
        timeline.append((job["name"], t, t + 600, job["node"]))

    if not timeline:
        return 0.0, []

    first_start = min(e[1] for e in timeline)
    last_end = max(e[2] for e in timeline)
    makespan = last_end - first_start
    return makespan, timeline


def estimate_slo_risk(timeline):
    if not timeline:
        return 0.0

    first_start = min(e[1] for e in timeline)
    last_end = max(e[2] for e in timeline)
    if last_end <= first_start:
        return 0.0

    total_samples = 0
    weighted_risk = 0.0

    t = first_start
    while t < last_end:
        active_threads_a = 0
        for name, start, end, node in timeline:
            if node == "node-a-8core" and start <= t < end:
                active_threads_a += 1

        if active_threads_a <= 1:
            risk = 0.0
        elif active_threads_a <= 2:
            risk = 0.05
        elif active_threads_a <= 3:
            risk = 0.15
        elif active_threads_a <= 4:
            risk = 0.25
        else:
            risk = 0.40

        weighted_risk += risk
        total_samples += 1
        t += 1.0

    return weighted_risk / max(total_samples, 1)


def compute_utilization(schedule, timeline):
    if not timeline:
        return 0.0

    job_map = {j["name"]: j for j in schedule}
    first_start = min(e[1] for e in timeline)
    last_end = max(e[2] for e in timeline)
    makespan = last_end - first_start
    if makespan <= 0:
        return 0.0

    total_thread_seconds = 0.0
    for name, start, end, node in timeline:
        threads = job_map.get(name, {}).get("threads", 1)
        total_thread_seconds += threads * (end - start)

    max_core_seconds = 10 * makespan
    return min(1.0, total_thread_seconds / max_core_seconds)


def validate_schedule(schedule):
    errors = []
    seen_jobs = set()

    if not isinstance(schedule, list) or len(schedule) == 0:
        return ["Schedule must be a non-empty list of job dicts"]

    for idx, job in enumerate(schedule):
        if not isinstance(job, dict):
            errors.append(f"Item {idx}: must be a dict")
            continue

        name = job.get("name", "")
        node = job.get("node", "")
        cores = job.get("cores", [])
        threads = job.get("threads", 0)
        suite = job.get("suite", "")
        start_after = job.get("start_after", [])

        if name in seen_jobs:
            errors.append(f"Duplicate job: {name}")
        seen_jobs.add(name)

        if name not in REQUIRED_JOBS:
            errors.append(f"Unknown job: {name}")
            continue

        if node not in NODE_CORES:
            errors.append(f"{name}: invalid node '{node}'")
            continue

        available = set(NODE_CORES[node])
        max_threads = len(NODE_CORES[node])

        if cores:
            for c in cores:
                if c not in available:
                    errors.append(f"{name}: core {c} not available on {node}")
            if threads > len(cores):
                errors.append(f"{name}: threads ({threads}) > pinned cores ({len(cores)})")

        if threads <= 0:
            errors.append(f"{name}: threads must be > 0")

        if threads > max_threads:
            errors.append(f"{name}: threads ({threads}) > available cores on {node} ({max_threads})")

        if name in SPLASH2X_JOBS and threads not in VALID_POWER_OF_2:
            errors.append(f"{name}: splash2x requires power-of-2 threads (1,2,4,8), got {threads}")

        expected_suite = {"barnes": "splash2x", "radix": "splash2x"}.get(name, "parsec")
        if suite != expected_suite:
            errors.append(f"{name}: suite should be '{expected_suite}', got '{suite}'")

        if start_after:
            for dep in start_after:
                if dep not in REQUIRED_JOBS:
                    errors.append(f"{name}: start_after references unknown job '{dep}'")
                if dep == name:
                    errors.append(f"{name}: start_after references itself")

    missing = REQUIRED_JOBS - seen_jobs
    if missing:
        errors.append(f"Missing jobs: {missing}")

    return errors


def evaluate(program_path: str) -> EvaluationResult:
    try:
        spec = importlib.util.spec_from_file_location("scheduler", program_path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)

        if not hasattr(module, "get_schedule"):
            return EvaluationResult(
                metrics={"makespan_score": 0.0, "slo_score": 0.0,
                         "utilization_score": 0.0, "validity_score": 0.0,
                         "combined_score": 0.0,
                         "error": "Missing get_schedule function"},
                artifacts={"error_type": "MissingFunction",
                           "error_message": "Program must define get_schedule()"},
            )

        schedule = module.get_schedule()

        errors = validate_schedule(schedule)
        if errors:
            error_str = "; ".join(errors[:5])
            return EvaluationResult(
                metrics={"makespan_score": 0.0, "slo_score": 0.0,
                         "utilization_score": 0.0, "validity_score": 0.0,
                         "combined_score": 0.05, "error": error_str},
                artifacts={"error_type": "ValidationError",
                           "errors": error_str,
                           "num_errors": str(len(errors)),
                           "suggestion": "Fix validation errors."},
            )

        makespan, timeline = simulate_contention(schedule)
        slo_risk = estimate_slo_risk(timeline)
        utilization = compute_utilization(schedule, timeline)

        BEST_MAKESPAN = 150
        WORST_MAKESPAN = 600
        makespan_score = max(0.0, min(1.0,
            (WORST_MAKESPAN - makespan) / (WORST_MAKESPAN - BEST_MAKESPAN)))

        slo_score = 1.0 - slo_risk
        utilization_score = min(1.0, utilization)
        validity_score = 1.0

        combined_score = (
            0.55 * makespan_score
            + 0.25 * slo_score
            + 0.15 * utilization_score
            + 0.05 * validity_score
        )

        tl_str = ""
        for name, start, end, node in sorted(timeline, key=lambda x: x[1]):
            tl_str += f"  {name:20s} {node:15s}  t={start:6.0f}-{end:6.0f}s  (dur={end-start:.0f}s)\n"

        artifacts = {
            "makespan_seconds": f"{makespan:.1f}",
            "slo_risk": f"{slo_risk:.3f}",
            "utilization": f"{utilization:.2%}",
            "timeline": tl_str,
            "scoring_breakdown": (
                f"makespan_score={makespan_score:.3f} (makespan={makespan:.0f}s), "
                f"slo_score={slo_score:.3f}, "
                f"utilization_score={utilization_score:.3f}, "
                f"combined={combined_score:.3f}"
            ),
        }

        return EvaluationResult(
            metrics={
                "makespan_score": round(makespan_score, 4),
                "slo_score": round(slo_score, 4),
                "utilization_score": round(utilization_score, 4),
                "validity_score": validity_score,
                "combined_score": round(combined_score, 4),
            },
            artifacts=artifacts,
        )

    except Exception as e:
        return EvaluationResult(
            metrics={"makespan_score": 0.0, "slo_score": 0.0,
                     "utilization_score": 0.0, "validity_score": 0.0,
                     "combined_score": 0.0, "error": str(e)},
            artifacts={"error_type": type(e).__name__,
                       "error_message": str(e),
                       "full_traceback": traceback.format_exc()},
        )
