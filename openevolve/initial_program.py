# ── EVOLVE-BLOCK-START ────────────────────────────────────────────────────────

SCHEDULE = {
    "node_a_slots": [
        {
            "cores": [1, 2, 3, 4],
            "jobs": [
                {"name": "barnes",       "threads": 6},
                {"name": "freqmine",      "threads": 6},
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
