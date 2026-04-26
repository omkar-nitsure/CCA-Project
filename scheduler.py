"""
Part 4 Dynamic Scheduler — Improved Version
=========================================
Key improvements over v1:
  1. Wider grow/shrink dead zone → less core thrashing
  2. Larger SHRINK_HOLD (15s) → stops oscillating every 5s
  3. GROW_HOLD (3s) → prevents premature grow on transient spikes
  4. Parallel batch jobs when enough cores free (2 jobs when mem_cores<=1)
  5. Better job ordering: longest first, short gap-fillers last
  6. Hysteresis: no consecutive same-direction changes within COOLDOWN_S
  7. Poll interval 2s (was 1s) further reduces churn
"""

import argparse
import logging
import signal
import subprocess
import sys
import time
from dataclasses import dataclass, field
from typing import List, Optional, Dict

import docker
import psutil

from scheduler_logger import Job, SchedulerLogger


# ─── Tunables ──────────────────────────────────────────────────────────────────

# POLL_INTERVAL   = 2.0    # seconds between CPU samples (was 1.0)
# GROW_HI         = 65.0   # % avg util → add a core to memcached (was 75 — too late)
# SHRINK_LO       = 20.0   # % avg util → consider shrinking (was 35 — too eager)
# SHRINK_HOLD     = 15     # consecutive low-load samples before shrinking (was 5 ≈ 5s)
# GROW_HOLD       = 3      # NEW: consecutive high-load samples before growing
# COOLDOWN_S      = 8.0    # NEW: seconds after any core change before next change allowed
# MEM_CORES_INIT  = 2      # start with 2 memcached cores (safe for ~30-60K QPS)
# -------------------------
# RUN 2 metrics
# POLL_INTERVAL   = 2.0
# GROW_HI         = 68.0   # grow just before saturation (was 65 — too eager)
# SHRINK_LO       = 15.0   # shrink only when really idle
# SHRINK_HOLD     = 5      # ← KEY: return cores in 10s not 30s (was 15)
# GROW_HOLD       = 2      # react slightly faster to real spikes (was 3)
# COOLDOWN_S      = 4.0    # faster transitions (was 8)
# MEM_CORES_INIT  = 2      # start with 2 memcached cores (safe for ~30-60K QPS)
# -------------------------

# Run 3 metrics — more stable, better makespan, no SLO violations, better parallelism -- 25:56 minutes
GROW_HI      = 68.0   # keep — still needed to prevent SLO violation
SHRINK_LO    = 30.0   # ← up from 15 → shrinks faster → shorter makespan
SHRINK_HOLD  = 4      # ← down from 5 → 8s wait instead of 10s
GROW_HOLD    = 2      # keep
COOLDOWN_S   = 3.0    # ← down from 4.0 → faster transitions
POLL_INTERVAL = 2.0   # keep
MEM_CORES_INIT = 2     # keep — 2 cores is a good starting point for 30-60K QPS




# ─── Job definitions ──────────────────────────────────────────────────────────
# ORDER MATTERS: longest jobs first so they overlap with high-QPS periods.
# Short gap-fillers (vips, radix) go last.
# Thread counts are conservative — we share the 4-core server with memcached.

@dataclass
class BatchJobSpec:
    name:         str       # Docker container name suffix
    image:        str
    parsec_suite: str       # "parsec" or "splash2x"
    parsec_bench: str
    threads:      int       # -n flag; splash2x MUST be power-of-2
    logger_job:   Job

# JOBS: List[BatchJobSpec] = [
#     # ── Long jobs (150-300s) — run first, overlap with any QPS level ──
#     BatchJobSpec("streamcluster", "anakli/cca:parsec_streamcluster", "parsec",   "streamcluster", 3, Job.STREAMCLUSTER),
#     BatchJobSpec("freqmine",      "anakli/cca:parsec_freqmine",      "parsec",   "freqmine",      3, Job.FREQMINE),
#     BatchJobSpec("canneal",       "anakli/cca:parsec_canneal",       "parsec",   "canneal",       3, Job.CANNEAL),
#     BatchJobSpec("barnes",        "anakli/cca:splash2x_barnes",      "splash2x", "barnes",        2, Job.BARNES),     # splash2x → power-of-2
#     BatchJobSpec("blackscholes",  "anakli/cca:parsec_blackscholes",  "parsec",   "blackscholes",  2, Job.BLACKSCHOLES),
#     # ── Short gap-fillers (20-60s) — run last ──
#     BatchJobSpec("vips",          "anakli/cca:parsec_vips",          "parsec",   "vips",          2, Job.VIPS),
#     BatchJobSpec("radix",         "anakli/cca:splash2x_radix",       "splash2x", "radix",         2, Job.RADIX),      # splash2x → power-of-2
# ]
JOBS: List[BatchJobSpec] = [
    # Start fast jobs first — clear the queue quickly
    BatchJobSpec("freqmine",      "anakli/cca:parsec_freqmine",      "parsec",   "freqmine",      3, Job.FREQMINE),
    BatchJobSpec("canneal",       "anakli/cca:parsec_canneal",       "parsec",   "canneal",       3, Job.CANNEAL),
    BatchJobSpec("blackscholes",  "anakli/cca:parsec_blackscholes",  "parsec",   "blackscholes",  2, Job.BLACKSCHOLES),
    BatchJobSpec("barnes",        "anakli/cca:splash2x_barnes",      "splash2x", "barnes",        2, Job.BARNES),
    # Streamcluster last — it'll run with less contention when waveform calms
    BatchJobSpec("streamcluster", "anakli/cca:parsec_streamcluster", "parsec",   "streamcluster", 3, Job.STREAMCLUSTER),
    BatchJobSpec("vips",          "anakli/cca:parsec_vips",          "parsec",   "vips",          2, Job.VIPS),
    BatchJobSpec("radix",         "anakli/cca:splash2x_radix",       "splash2x", "radix",         2, Job.RADIX),
]

# ─── Helpers ──────────────────────────────────────────────────────────────────

def cores_for(mem_n: int):
    """Return (memcached_cores, batch_cores) for a given memcached core count."""
    memc = list(range(mem_n))
    batc = list(range(mem_n, 4))
    return memc, batc

def cpuset_str(cores: List[int]) -> str:
    return ",".join(str(c) for c in cores)

def sh(cmd: str, check: bool = True, log: bool = True) -> subprocess.CompletedProcess:
    if log:
        logging.debug("$ %s", cmd)
    return subprocess.run(cmd, shell=True, check=check, capture_output=True, text=True)

def get_memcached_pid() -> int:
    out = sh("pgrep -x memcached", check=False, log=False).stdout.strip()
    if not out:
        raise RuntimeError("memcached not running — start with: sudo systemctl start memcached")
    return int(out.splitlines()[0])

def pin_memcached(cores: List[int]):
    pid = get_memcached_pid()
    sh(f"sudo taskset -a -cp {cpuset_str(cores)} {pid}", log=False)


# ─── CPU load sampler ─────────────────────────────────────────────────────────

class CoreLoadSampler:
    """Average busy% across the specified cores since last call."""
    def __init__(self):
        self._prev = psutil.cpu_times(percpu=True)

    def sample(self, cores: List[int]) -> float:
        curr = psutil.cpu_times(percpu=True)
        busies = []
        for c in cores:
            a, b = self._prev[c], curr[c]
            dt = sum(b) - sum(a)
            di = (b.idle + b.iowait) - (a.idle + a.iowait)
            busies.append(0.0 if dt <= 0 else 100.0 * (1.0 - di / dt))
        self._prev = curr
        return sum(busies) / len(busies) if busies else 0.0


# ─── Container state ─────────────────────────────────────────────────────────

@dataclass
class RunningJob:
    spec:      BatchJobSpec
    container: object          # docker.models.containers.Container
    paused:    bool = False


# ─── Dynamic Scheduler ───────────────────────────────────────────────────────

class DynamicScheduler:

    def __init__(self, logger: SchedulerLogger):
        self.logger   = logger
        self.client   = docker.from_env()
        self.mem_n    = MEM_CORES_INIT
        self.sampler  = CoreLoadSampler()

        # Hysteresis counters
        self.below_count = 0   # consecutive samples below SHRINK_LO
        self.above_count = 0   # consecutive samples above GROW_HI
        self.last_change = 0.0 # timestamp of last core-count change

        # Up to 2 concurrently running batch jobs
        self.slots: Dict[str, RunningJob] = {}   # name → RunningJob

    # ── memcached / cpuset ────────────────────────────────────────────────────

    def _apply_cpuset(self):
        memc, batc = cores_for(self.mem_n)
        pin_memcached(memc)
        self.logger.update_cores(Job.MEMCACHED, memc)
        logging.info("memcached → cores %s", memc)

        for rj in list(self.slots.values()):
            if self.mem_n == 4:
                # No batch cores — pause if not already paused
                if not rj.paused:
                    logging.info("pausing %s (memcached needs all 4 cores)", rj.spec.name)
                    rj.container.pause()
                    self.logger.job_pause(rj.spec.logger_job)
                    rj.paused = True
            else:
                if rj.paused:
                    logging.info("unpausing %s → cores %s", rj.spec.name, batc)
                    rj.container.unpause()
                    self.logger.job_unpause(rj.spec.logger_job)
                    rj.paused = False
                sh(f"docker update --cpuset-cpus={cpuset_str(batc)} {rj.container.id}", log=False)
                self.logger.update_cores(rj.spec.logger_job, batc)
                logging.info("%s → cores %s", rj.spec.name, batc)

    def _set_mem_cores(self, n: int):
        n = max(1, min(4, n))
        if n == self.mem_n:
            return
        now = time.monotonic()
        if now - self.last_change < COOLDOWN_S:
            logging.debug("cooldown active, skipping mem_cores change %d→%d", self.mem_n, n)
            return
        logging.info(">>> mem_cores %d → %d", self.mem_n, n)
        self.mem_n = n
        self._apply_cpuset()
        self.last_change = now
        self.below_count = 0
        self.above_count = 0

    # ── batch job lifecycle ───────────────────────────────────────────────────

    def _start_job(self, spec: BatchJobSpec):
        _, batc = cores_for(self.mem_n)
        if batc:
            initial_cores = batc
            start_paused  = False
        else:
            # mem takes all 4 cores — give container core 3 but immediately pause
            initial_cores = [3]
            start_paused  = True

        cmd   = f"./run -a run -S {spec.parsec_suite} -p {spec.parsec_bench} -i native -n {spec.threads}"
        cname = f"parsec-{spec.name}"

        # Remove any stale container with the same name
        try:
            old = self.client.containers.get(cname)
            old.remove(force=True)
        except docker.errors.NotFound:
            pass

        logging.info("starting %s on cores %s (threads=%d)", spec.name, initial_cores, spec.threads)
        container = self.client.containers.run(
            image=spec.image,
            command=cmd,
            name=cname,
            detach=True,
            remove=False,
            cpuset_cpus=cpuset_str(initial_cores),
        )
        rj = RunningJob(spec=spec, container=container)
        self.slots[spec.name] = rj
        self.logger.job_start(spec.logger_job, initial_cores, spec.threads)

        if start_paused:
            container.pause()
            rj.paused = True
            self.logger.job_pause(spec.logger_job)

    def _finish_job(self, name: str):
        rj = self.slots.pop(name, None)
        if rj is None:
            return
        try:
            rj.container.remove(force=True)
        except Exception as e:
            logging.warning("container remove failed: %s", e)
        self.logger.job_end(rj.spec.logger_job)
        logging.info("%s finished", name)

    def _check_done(self) -> List[str]:
        """Return names of containers that have exited."""
        done = []
        for name, rj in list(self.slots.items()):
            rj.container.reload()
            if rj.container.status == "exited":
                done.append(name)
        return done

    # ── parallelism decision ─────────────────────────────────────────────────

    def _can_run_second_job(self) -> bool:
        """
        Allow a second concurrent batch job when memcached only needs 1 core,
        leaving cores 1,2,3 for batch (3 cores — enough for 2 jobs).
        """
        return self.mem_n <= 2 and len(self.slots) < 2

    def cleanup(self):
        for name in list(self.slots.keys()):
            rj = self.slots[name]
            try:
                if rj.paused:
                    rj.container.unpause()
                rj.container.stop(timeout=5)
                rj.container.remove(force=True)
                self.logger.job_end(rj.spec.logger_job)
            except Exception as e:
                logging.warning("cleanup error for %s: %s", name, e)
        self.slots.clear()

    # ── control loop ─────────────────────────────────────────────────────────

    def run(self):
        # Pin memcached initially
        memc, _ = cores_for(self.mem_n)
        pin_memcached(memc)
        self.logger.job_start(Job.MEMCACHED, memc, 2)
        logging.info("memcached pinned to %s initially", memc)

        pending = list(JOBS)   # jobs not yet started

        # Start first job immediately
        if pending:
            self._start_job(pending.pop(0))

        while pending or self.slots:

            time.sleep(POLL_INTERVAL)

            # ── 1. Check for completed jobs ──
            for done_name in self._check_done():
                self._finish_job(done_name)

            # ── 2. Opportunistically start another job if cores available ──
            if pending and self._can_run_second_job():
                logging.info("mem_cores=%d, launching second parallel job", self.mem_n)
                self._start_job(pending.pop(0))

            # ── 3. Start next queued job if a slot freed up ──
            if pending and len(self.slots) == 0:
                self._start_job(pending.pop(0))

            if not self.slots:
                break   # all done

            # ── 4. CPU-based core adjustment ──
            memc, _ = cores_for(self.mem_n)
            load = self.sampler.sample(memc)

            if load >= GROW_HI:
                self.above_count += 1
                self.below_count  = 0
                if self.above_count >= GROW_HOLD and self.mem_n < 4:
                    logging.info("load %.1f%% >= %.0f%% for %d samples → grow",
                                 load, GROW_HI, self.above_count)
                    self._set_mem_cores(self.mem_n + 1)
            elif load < SHRINK_LO:
                self.below_count += 1
                self.above_count  = 0
                if self.below_count >= SHRINK_HOLD and self.mem_n > 1:
                    logging.info("load %.1f%% < %.0f%% for %d samples → shrink",
                                 load, SHRINK_LO, self.below_count)
                    self._set_mem_cores(self.mem_n - 1)
            else:
                # In the dead zone — reset both counters
                self.above_count = 0
                self.below_count = 0

        # All batch jobs done — memcached stays running as a service
        self.logger.job_end(Job.MEMCACHED)
        logging.info("All batch jobs complete. Makespan done.")


# ─── Entry point ─────────────────────────────────────────────────────────────

def main():
    global POLL_INTERVAL
    ap = argparse.ArgumentParser(description="Part 4 Dynamic Scheduler")
    ap.add_argument("--poll", type=float, default=POLL_INTERVAL, help="Poll interval (s)")
    args = ap.parse_args()
    POLL_INTERVAL = args.poll

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )

    logger = SchedulerLogger()
    logging.info("Writing jobs log → %s", logger.get_file_name())

    sched = DynamicScheduler(logger)

    def _sighandler(signum, frame):
        logging.info("Signal %d caught — cleaning up…", signum)
        sched.cleanup()
        try:
            logger.job_end(Job.MEMCACHED)
        except Exception:
            pass
        logger.end()
        sys.exit(0)

    signal.signal(signal.SIGINT,  _sighandler)
    signal.signal(signal.SIGTERM, _sighandler)

    try:
        sched.run()
    finally:
        try:
            logger.end()
        except Exception:
            pass


if __name__ == "__main__":
    main()
