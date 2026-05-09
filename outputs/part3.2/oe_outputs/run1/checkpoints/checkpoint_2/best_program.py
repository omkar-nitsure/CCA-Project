# ── EVOLVE-BLOCK-START ────────────────────────────────────────────────────────

SCHEDULE = {
    "node_a_slots": [
        {
            "cores": [1, 2, 3, 4, 5],
            "jobs": [
                {"name": "barnes",       "threads": 5},
                {"name": "freqmine",      "threads": 5},
            ],
        },
        {
            "cores": [6, 7],
            "jobs": [
                {"name": "canneal", "threads": 2},
                {"name": "radix",   "threads": 2},
                {"name": "blackscholes", "threads": 2},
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
    
    for slot in schedule["node_a_slots"]:
        slot_time = 0
        for job in slot["jobs"]:
            if job["name"] == "barnes":
                slot_time += 29  # barnes(5T, ~29s)
            elif job["name"] == "freqmine":
                slot_time += 95  # freqmine(5T, ~95s)
            elif job["name"] == "canneal":
                slot_time += 93  # canneal(2T, ~93s)
            elif job["name"] == "radix":
                slot_time += 8  # radix(2T, ~8s)
            elif job["name"] == "blackscholes":
                slot_time += 24  # blackscholes(2T, ~24s)
        node_a_time = max(node_a_time, slot_time)
    
    for slot in schedule["node_b_slots"]:
        slot_time = 0
        for job in slot["jobs"]:
            if job["name"] == "streamcluster":
                slot_time += 149  # streamcluster(4T, ~149s)
            elif job["name"] == "vips":
                slot_time += 16  # vips(4T, ~16s)
        node_b_time = max(node_b_time, slot_time)
    
    return max(node_a_time, node_b_time)

# Test the schedule
schedule = get_schedule()
makespan = calculate_makespan(schedule)
print("Makespan:", makespan)