# Cluster layout:
#   node-a-8core (e2-standard-8): cores 0-1 reserved for memcached, cores 2-7 available
#   node-b-4core (n2d-highcpu-4): cores 0-3 available, 4 GB RAM, jobs run sequentially per slot
#
# Hard rules (violations score -10000):
#   1. Every job in {barnes, blackscholes, canneal, freqmine, radix, streamcluster, vips} exactly once.
#   2. node-a cores must be in [2,3,4,5,6,7]. node-b cores must be in [0,1,2,3].
#   3. No two slots on the same node may share a core.
#   4. threads <= len(cores) for every job.

#
# Approximate runtimes (native dataset, seconds):
#   Job             1T    2T    4T    8T
#   streamcluster  432   238   142   105
#   canneal        219   148    93    71
#   freqmine       334   168    96    66
#   barnes         121    73    54    39
#   blackscholes    64    38    25    21
#   vips            60    32    16    14
#   radix           33    17     9     5

# ── EVOLVE-BLOCK-START ────────────────────────────────────────────────────────

SCHEDULE = {
    "node_a_slots": [
        {
            "cores": [2, 3, 4],
            "jobs": [
                {"name": "canneal", "threads": 3},
                {"name": "radix",   "threads": 2},
            ],
        },
        {
            "cores": [5, 6, 7],
            "jobs": [
                {"name": "barnes",       "threads": 3},
                {"name": "blackscholes", "threads": 3},
                {"name": "vips",         "threads": 3},
            ],
        },
    ],
    "node_b_slots": [
        {
            "cores": [0, 1, 2, 3],
            "jobs": [
                {"name": "streamcluster", "threads": 4},
                {"name": "freqmine",      "threads": 4},
            ],
        },
    ],
}

# ── EVOLVE-BLOCK-END ──────────────────────────────────────────────────────────

def get_schedule() -> dict:
    return SCHEDULE
