# ── EVOLVE-BLOCK-START ────────────────────────────────────────────────────────

SCHEDULE = {
    "node_a_slots": [
        {
            "cores": [1, 2, 3, 4, 5],
            "jobs": [
                {"name": "barnes",       "threads": 5},
                {"name": "freqmine",      "threads": 5},
                {"name": "blackscholes", "threads": 4},
            ],
        },
        {
            "cores": [6, 7],
            "jobs": [
                {"name": "canneal", "threads": 2},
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

# Function to calculate the estimated makespan
def calculate_makespan(schedule):
    node_a_makespan = 0
    node_b_makespan = 0
    
    # Calculate makespan for node-a
    for slot in schedule["node_a_slots"]:
        slot_makespan = 0
        for job in slot["jobs"]:
            if job["name"] == "barnes":
                slot_makespan += 29
            elif job["name"] == "freqmine":
                slot_makespan += 95
            elif job["name"] == "blackscholes":
                slot_makespan += 24
            elif job["name"] == "canneal":
                slot_makespan += 93
            elif job["name"] == "radix":
                slot_makespan += 8
        node_a_makespan = max(node_a_makespan, slot_makespan)
    
    # Calculate makespan for node-b
    for slot in schedule["node_b_slots"]:
        slot_makespan = 0
        for job in slot["jobs"]:
            if job["name"] == "streamcluster":
                slot_makespan += 142
            elif job["name"] == "vips":
                slot_makespan += 16
        node_b_makespan = max(node_b_makespan, slot_makespan)
    
    # Return the maximum makespan
    return max(node_a_makespan, node_b_makespan)

# Calculate and print the estimated makespan
estimated_makespan = calculate_makespan(SCHEDULE)
print(f"Estimated makespan: {estimated_makespan} seconds")