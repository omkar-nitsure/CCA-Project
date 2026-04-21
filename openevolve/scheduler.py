# EVOLVE-BLOCK-START
def get_schedule():
    """
    Optimized seed — simulated makespan ~257s, combined_score ~0.82.

    Key idea: canneal(3T) + freqmine(4T) run in parallel on node-a sharing
    6 cores via OS scheduler. Both finish ~242s — much better than the
    serial node-b chain (166+131=297s).

    node-a:
      Unpinned:       canneal(3T) + freqmine(4T) from t=0, done ~t=242s
      Pinned [5,6,7]: blackscholes(65s) -> vips(45s) -> barnes(100s), done t=210s
      After both:     radix(4T=15s), done t=257s

    node-b: streamcluster alone (4T=166s) — non-critical path

    LLM hint: move freqmine to node-b alone (131s) + run streamcluster on
    node-a alongside canneal (3T+3T=6T, zero contention) -> makespan ~215s.
    """
    schedule = [
        # node-b: streamcluster alone, full 4 cores
        {"name": "streamcluster", "node": "node-b-4core", "cores": [0, 1, 2, 3],
         "threads": 4, "suite": "parsec"},

        # node-a unpinned: canneal + freqmine share all 6 batch cores via OS
        {"name": "canneal",  "node": "node-a-8core", "threads": 3, "suite": "parsec"},
        {"name": "freqmine", "node": "node-a-8core", "threads": 4, "suite": "parsec"},

        # node-a Slot B [5,6,7]: zero contention with unpinned jobs above
        {"name": "blackscholes", "node": "node-a-8core", "cores": [5, 6, 7],
         "threads": 3, "suite": "parsec"},
        {"name": "vips", "node": "node-a-8core", "cores": [5, 6, 7],
         "threads": 3, "suite": "parsec",
         "start_after": ["blackscholes"]},
        {"name": "barnes", "node": "node-a-8core", "cores": [5, 6, 7],
         "threads": 2, "suite": "splash2x",
         "start_after": ["vips"]},

        # radix: only 15s, runs after canneal+freqmine free their cores
        {"name": "radix", "node": "node-a-8core", "threads": 4, "suite": "splash2x",
         "start_after": ["canneal", "freqmine"]},
    ]
    return schedule
# EVOLVE-BLOCK-END


REQUIRED_JOBS = {"barnes", "blackscholes", "canneal", "freqmine", "radix", "streamcluster", "vips"}
SPLASH2X_JOBS = {"barnes", "radix"}
VALID_POWER_OF_2 = {1, 2, 4, 8}

IMAGE_MAP = {
    "barnes":         "anakli/cca:splash2x_barnes",
    "blackscholes":   "anakli/cca:parsec_blackscholes",
    "canneal":        "anakli/cca:parsec_canneal",
    "freqmine":       "anakli/cca:parsec_freqmine",
    "radix":          "anakli/cca:splash2x_radix",
    "streamcluster":  "anakli/cca:parsec_streamcluster",
    "vips":           "anakli/cca:parsec_vips",
}

SUITE_MAP = {
    "barnes":         "splash2x",
    "blackscholes":   "parsec",
    "canneal":        "parsec",
    "freqmine":       "parsec",
    "radix":          "splash2x",
    "streamcluster":  "parsec",
    "vips":           "parsec",
}

NODE_CORES = {
    "node-a-8core": [2, 3, 4, 5, 6, 7],
    "node-b-4core": [0, 1, 2, 3],
}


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
            errors.append(f"{name}: invalid node {node!r}")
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

        expected_suite = SUITE_MAP.get(name, "parsec")
        if suite != expected_suite:
            errors.append(f"{name}: suite should be {expected_suite!r}, got {suite!r}")

        if start_after:
            for dep in start_after:
                if dep not in REQUIRED_JOBS:
                    errors.append(f"{name}: start_after references unknown job {dep!r}")
                if dep == name:
                    errors.append(f"{name}: start_after references itself")

    missing = REQUIRED_JOBS - seen_jobs
    if missing:
        errors.append(f"Missing jobs: {missing}")

    return errors


if __name__ == "__main__":
    schedule = get_schedule()
    errors = validate_schedule(schedule)
    if errors:
        print("ERRORS:")
        for e in errors:
            print(f"  {e}")
    else:
        print("Schedule is valid!")
        for i, job in enumerate(schedule):
            deps = job.get("start_after", [])
            cores = job.get("cores", [])
            dep_str = f" (after: {deps})" if deps else " (immediate)"
            core_str = f" cores={cores}" if cores else " (OS-scheduled)"
            name_ = job['name']; node_ = job['node']; t_ = job['threads']
            print(f"  {i}: {name_:20s} {node_:15s} {t_}T{core_str}{dep_str}")