# ── EVOLVE-BLOCK-START ────────────────────────────────────────────────────────

SCHEDULE = {
    "node_a_slots": [
        {
            "cores": [1, 2, 3, 4],
            "jobs": [
                {"name": "barnes",       "threads": 4},
                {"name": "freqmine",      "threads": 4},
                {"name": "blackscholes", "threads": 4},
            ],
        },
        {
            "cores": [5, 6, 7],
            "jobs": [
                {"name": "canneal", "threads": 3},
                {"name": "radix",   "threads": 2},
            ],
        },
    ],
    "node_b_slots": [
        {
            "cores": [0, 1, 2, 3],
            "jobs": [
                {"name": "streamcluster", "threads": 4},
                {"name": "vips",         "threads": 4},
            ],
        },
    ],
}

# ── EVOLVE-BLOCK-END ──────────────────────────────────────────────────────────

def get_schedule() -> dict:
    return SCHEDULE

# Helper function to calculate makespan
def calculate_makespan(schedule):
    node_a_time = 0
    node_b_time = 0
    
    # Approximate wall-clock runtimes (native dataset, seconds)
    job_runtimes = {
        "barnes": {1: 108, 2: 55, 4: 29, 6: 22, 8: 22},
        "blackscholes": {1: 64, 2: 37, 4: 24, 8: 21},
        "canneal": {1: 219, 2: 148, 4: 93, 8: 71},
        "freqmine": {1: 333, 2: 168, 4: 95, 6: 80, 8: 65},
        "radix": {1: 33, 2: 16, 4: 8, 8: 5},
        "streamcluster": {1: 432, 2: 237, 4: 142, 8: 105},
        "vips": {1: 59, 2: 32, 4: 16, 8: 13},
    }
    
    for slot in schedule["node_a_slots"]:
        slot_time = 0
        for job in slot["jobs"]:
            job_name = job["name"]
            threads = job["threads"]
            job_runtime = job_runtimes[job_name].get(threads, float('inf'))
            slot_time += job_runtime
        node_a_time = max(node_a_time, slot_time)
    
    for slot in schedule["node_b_slots"]:
        slot_time = 0
        for job in slot["jobs"]:
            job_name = job["name"]
            threads = job["threads"]
            job_runtime = job_runtimes[job_name].get(threads, float('inf'))
            slot_time += job_runtime
        node_b_time = max(node_b_time, slot_time)
    
    return max(node_a_time, node_b_time)

# Test the schedule
schedule = get_schedule()
makespan = calculate_makespan(schedule)
print("Makespan:", makespan)