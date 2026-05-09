# ── EVOLVE-BLOCK-START ────────────────────────────────────────────────────────

SCHEDULE = {
    "node_a_slots": [
        {
            "cores": [1, 2, 3, 4],
            "jobs": [
                {"name": "barnes",       "threads": 4},
                {"name": "freqmine",      "threads": 4},
            ],
        },
        {
            "cores": [5, 6, 7],
            "jobs": [
                {"name": "canneal", "threads": 3},
                {"name": "radix",   "threads": 2},
                {"name": "blackscholes", "threads": 3},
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

# Function to calculate the estimated makespan
def calculate_makespan(schedule: dict) -> float:
    node_a_makespan = 0
    node_b_makespan = 0
    
    # Calculate makespan for node-a
    for slot in schedule["node_a_slots"]:
        slot_makespan = 0
        for job in slot["jobs"]:
            job_name = job["name"]
            threads = job["threads"]
            # Approximate wall-clock runtimes (native dataset, seconds)
            job_runtimes = {
                "barnes": {1: 108, 2: 55, 4: 29, 8: 22},
                "blackscholes": {1: 64, 2: 37, 4: 24, 8: 21},
                "canneal": {1: 219, 2: 148, 4: 93, 8: 71},
                "freqmine": {1: 333, 2: 168, 4: 95, 8: 65},
                "radix": {1: 33, 2: 16, 4: 8, 8: 5},
                "streamcluster": {1: 432, 2: 237, 4: 142, 8: 105},
                "vips": {1: 59, 2: 32, 4: 16, 8: 13},
            }
            job_runtime = job_runtimes[job_name].get(threads, float('inf'))
            slot_makespan += job_runtime
        node_a_makespan = max(node_a_makespan, slot_makespan)
    
    # Calculate makespan for node-b
    for slot in schedule["node_b_slots"]:
        slot_makespan = 0
        for job in slot["jobs"]:
            job_name = job["name"]
            threads = job["threads"]
            # Approximate wall-clock runtimes (native dataset, seconds)
            job_runtimes = {
                "barnes": {1: 108, 2: 55, 4: 29, 8: 22},
                "blackscholes": {1: 64, 2: 37, 4: 24, 8: 21},
                "canneal": {1: 219, 2: 148, 4: 93, 8: 71},
                "freqmine": {1: 333, 2: 168, 4: 95, 8: 65},
                "radix": {1: 33, 2: 16, 4: 8, 8: 5},
                "streamcluster": {1: 432, 2: 237, 4: 142, 8: 105},
                "vips": {1: 59, 2: 32, 4: 16, 8: 13},
            }
            job_runtime = job_runtimes[job_name].get(threads, float('inf'))
            slot_makespan += job_runtime
        node_b_makespan = max(node_b_makespan, slot_makespan)
    
    return max(node_a_makespan, node_b_makespan)

# Test the schedule
schedule = get_schedule()
makespan = calculate_makespan(schedule)
print(f"Estimated makespan: {makespan} seconds")