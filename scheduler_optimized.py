#!/usr/bin/env python3
"""

Strategy:
  1. Run the 3 HEAVY jobs (freqmine, streamcluster, canneal) SEQUENTIALLY
     to avoid memory-bandwidth contention.
  2. Run the 4 LIGHT jobs (barnes, blackscholes, vips, radix) IN PARALLEL
     with whichever heavy job is running -- when batch has >= 2 cores.
  3. Avoid thrashing: keep the proven thresholds (GROW=75, SHRINK=35, HOLD=5).
  4. Asymmetric cores: if a heavy + light job overlap, give the heavy job more
     cores than the light job (via separate cpusets).
"""

import argparse
import logging
import signal
import subprocess
import sys
import time
from dataclasses import dataclass
from typing import List, Dict, Optional

import docker
import psutil

from scheduler_logger import Job, SchedulerLogger

# Tunables 

POLL_INTERVAL = 1.0
GROW_HI       = 75.0       # eager grow
SHRINK_LO     = 35.0       # patient shrink
SHRINK_HOLD   = 5
GROW_HOLD     = 1
COOLDOWN_S    = 2.0
MEM_INIT      = 2          # safe starting point


# Job definitions


@dataclass
class JobSpec:
    name: str
    image: str
    suite: str
    bench: str
    threads: int            # used when job runs ALONE on >=2 batch cores
    threads_solo_1c: int    # used when job runs alone on 1 core
    threads_paired: int     # used when running in parallel (gets fewer cores)
    logger_job: Job
    is_heavy: bool          # heavy = avoid pairing with another heavy


# Heavy jobs prefer >= 2 cores. Light jobs are fine on 1.
JOBS: Dict[str, JobSpec] = {
    "freqmine":      JobSpec("freqmine",      "anakli/cca:parsec_freqmine",      "parsec",   "freqmine",      3, 1, 2, Job.FREQMINE,      True),
    "streamcluster": JobSpec("streamcluster", "anakli/cca:parsec_streamcluster", "parsec",   "streamcluster", 3, 1, 2, Job.STREAMCLUSTER, True),
    "canneal":       JobSpec("canneal",       "anakli/cca:parsec_canneal",       "parsec",   "canneal",       3, 1, 2, Job.CANNEAL,       True),
    "barnes":        JobSpec("barnes",        "anakli/cca:splash2x_barnes",      "splash2x", "barnes",        2, 1, 1, Job.BARNES,        False),
    "blackscholes":  JobSpec("blackscholes",  "anakli/cca:parsec_blackscholes",  "parsec",   "blackscholes",  2, 1, 1, Job.BLACKSCHOLES,  False),
    "vips":          JobSpec("vips",          "anakli/cca:parsec_vips",          "parsec",   "vips",          2, 1, 1, Job.VIPS,          False),
    "radix":         JobSpec("radix",         "anakli/cca:splash2x_radix",       "splash2x", "radix",         2, 1, 1, Job.RADIX,         False),
}

HEAVY_ORDER = ["streamcluster", "freqmine", "canneal"]

LIGHT_ORDER = ["barnes", "blackscholes", "vips", "radix"]




def cores_for(mem_n: int):
    return list(range(mem_n)), list(range(mem_n, 4))

def cpuset_str(cores: List[int]) -> str:
    return ",".join(str(c) for c in cores)

def sh(cmd: str, check: bool = True, log: bool = True):
    if log:
        logging.debug("$ %s", cmd)
    return subprocess.run(cmd, shell=True, check=check, capture_output=True, text=True)

def get_memcached_pid() -> int:
    out = sh("pgrep -x memcached", check=False, log=False).stdout.strip()
    if not out:
        raise RuntimeError("memcached not running")
    return int(out.splitlines()[0])

def pin_memcached(cores: List[int]):
    pid = get_memcached_pid()
    sh(f"sudo taskset -a -cp {cpuset_str(cores)} {pid}", log=False)


class CoreLoadSampler:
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


@dataclass
class RunningJob:
    spec: JobSpec
    container: object
    paused: bool = False
    cores: List[int] = None         # current cpuset


# Scheduler


class OptimizedScheduler:
    def __init__(self, logger: SchedulerLogger):
        self.logger = logger
        self.client = docker.from_env()
        self.mem_n = MEM_INIT
        self.sampler = CoreLoadSampler()

        self.below_count = 0
        self.above_count = 0
        self.last_change = 0.0

        self.heavy_queue = list(HEAVY_ORDER)
        self.light_queue = list(LIGHT_ORDER)
        self.heavy_running: Optional[RunningJob] = None
        self.light_running: Optional[RunningJob] = None

    # ---- core split application ----------------------------------------

    def _split_batch_cores(self) -> tuple:
        """
        Decide how to split the batch cores between heavy and light.
        Returns (heavy_cores, light_cores).
        """
        _, batc = cores_for(self.mem_n)
        if not batc:
            return [], []
        if self.heavy_running and self.light_running and len(batc) >= 2:
            # Heavy gets all but the LAST core, light gets the last core
            return batc[:-1], [batc[-1]]
        if self.heavy_running:
            return batc, []
        if self.light_running:
            return [], batc
        return [], []

    def _apply_cpuset(self):
        memc, batc = cores_for(self.mem_n)
        pin_memcached(memc)
        self.logger.update_cores(Job.MEMCACHED, memc)
        logging.info("memcached -> cores %s", memc)

        if self.mem_n == 4:
            # No batch cores at all - pause both jobs if running
            for rj in (self.heavy_running, self.light_running):
                if rj is None:
                    continue
                if not rj.paused:
                    rj.container.pause()
                    self.logger.job_pause(rj.spec.logger_job)
                    rj.paused = True
                    logging.info("paused %s (memcached needs all 4 cores)", rj.spec.name)
            return

        h_cores, l_cores = self._split_batch_cores()
        for rj, target_cores in [(self.heavy_running, h_cores), (self.light_running, l_cores)]:
            if rj is None:
                continue
            if not target_cores:
                # Job has no cores in the new split (rare); pause it
                if not rj.paused:
                    rj.container.pause()
                    self.logger.job_pause(rj.spec.logger_job)
                    rj.paused = True
                continue
            if rj.paused:
                rj.container.unpause()
                self.logger.job_unpause(rj.spec.logger_job)
                rj.paused = False
                logging.info("unpaused %s -> cores %s", rj.spec.name, target_cores)
            sh(f"docker update --cpuset-cpus={cpuset_str(target_cores)} {rj.container.id}", log=False)
            rj.cores = target_cores
            self.logger.update_cores(rj.spec.logger_job, target_cores)
            logging.info("%s -> cores %s", rj.spec.name, target_cores)

    def _set_mem_cores(self, n: int):
        n = max(1, min(4, n))
        if n == self.mem_n:
            return
        now = time.monotonic()
        if now - self.last_change < COOLDOWN_S:
            return
        logging.info(">>> mem_cores %d -> %d", self.mem_n, n)
        self.mem_n = n
        self._apply_cpuset()
        self.last_change = now
        self.below_count = 0
        self.above_count = 0

    # ---- job lifecycle --------------------------------------------------

    def _start_job(self, spec: JobSpec, slot: str):
        h_cores, l_cores = self._split_batch_cores()
        # Determine target cores BEFORE starting,accounting for the new job
        if slot == "heavy":
            self.heavy_running = "placeholder"  # so _split sees it
            h_cores, l_cores = self._split_batch_cores()
            cores = h_cores
        else:  # light
            self.light_running = "placeholder"
            h_cores, l_cores = self._split_batch_cores()
            cores = l_cores

        if not cores:
            cores = [3]  # fallback for mem_n==4

        # Pick threads based on how many cores we actually have
        if len(cores) >= 2 and not (self.heavy_running != "placeholder" and self.light_running != "placeholder" and slot == "light"):
            threads = spec.threads if not (self.heavy_running and self.light_running) else spec.threads_paired
        elif len(cores) >= 2:
            threads = spec.threads_paired
        else:
            threads = spec.threads_solo_1c

        cmd = f"./run -a run -S {spec.suite} -p {spec.bench} -i native -n {threads}"
        cname = f"parsec-{spec.name}"
        try:
            self.client.containers.get(cname).remove(force=True)
        except docker.errors.NotFound:
            pass

        logging.info("starting %s (slot=%s) on cores %s threads=%d",
                     spec.name, slot, cores, threads)
        container = self.client.containers.run(
            image=spec.image, command=cmd, name=cname,
            detach=True, remove=False, cpuset_cpus=cpuset_str(cores),
        )
        rj = RunningJob(spec=spec, container=container, paused=False, cores=cores)
        if slot == "heavy":
            self.heavy_running = rj
        else:
            self.light_running = rj
        self.logger.job_start(spec.logger_job, cores, threads)

        # If memcached is at 4 cores,pause immediately
        if self.mem_n == 4:
            container.pause()
            rj.paused = True
            self.logger.job_pause(spec.logger_job)

    def _finish(self, slot: str):
        rj = self.heavy_running if slot == "heavy" else self.light_running
        if rj is None or rj == "placeholder":
            return
        try:
            rj.container.remove(force=True)
        except Exception:
            pass
        self.logger.job_end(rj.spec.logger_job)
        logging.info("%s finished (slot=%s)", rj.spec.name, slot)
        if slot == "heavy":
            self.heavy_running = None
        else:
            self.light_running = None

    def _check_done(self):
        for slot, rj in [("heavy", self.heavy_running), ("light", self.light_running)]:
            if rj is None or rj == "placeholder":
                continue
            rj.container.reload()
            if rj.container.status == "exited":
                self._finish(slot)

    def _try_launch(self):
        # Heavy slot: only one heavy at a time, sequentially through the queue
        if self.heavy_running is None and self.heavy_queue:
            spec = JOBS[self.heavy_queue.pop(0)]
            self._start_job(spec, "heavy")
        # Light slot: only when we have enough cores (mem_n <= 2)
        if self.light_running is None and self.light_queue and self.mem_n <= 2:
            spec = JOBS[self.light_queue.pop(0)]
            self._start_job(spec, "light")
        # If no heavy left, run light alone in heavy slot for max cores
        if self.heavy_running is None and not self.heavy_queue and self.light_queue:
            spec = JOBS[self.light_queue.pop(0)]
            self._start_job(spec, "heavy")

    def cleanup(self):
        for slot in ("heavy", "light"):
            rj = self.heavy_running if slot == "heavy" else self.light_running
            if rj is None or rj == "placeholder":
                continue
            try:
                if rj.paused:
                    rj.container.unpause()
                rj.container.stop(timeout=5)
                rj.container.remove(force=True)
                self.logger.job_end(rj.spec.logger_job)
            except Exception as e:
                logging.warning("cleanup err: %s", e)
        self.heavy_running = None
        self.light_running = None

    # ---- control loop --------------------------------------------------

    def run(self):
        memc, _ = cores_for(self.mem_n)
        pin_memcached(memc)
        self.logger.job_start(Job.MEMCACHED, memc, 2)
        logging.info("memcached pinned to %s initially", memc)

        self._try_launch()

        while self.heavy_queue or self.light_queue or self.heavy_running or self.light_running:
            time.sleep(POLL_INTERVAL)

            self._check_done()
            self._try_launch()

            if not (self.heavy_running or self.light_running):
                break

            memc, _ = cores_for(self.mem_n)
            load = self.sampler.sample(memc)

            if load >= GROW_HI and self.mem_n < 4:
                self.above_count += 1
                self.below_count = 0
                if self.above_count >= GROW_HOLD:
                    logging.info("load %.1f%% >= %.0f%% -> grow", load, GROW_HI)
                    self._set_mem_cores(self.mem_n + 1)
            elif load < SHRINK_LO and self.mem_n > 1:
                self.below_count += 1
                self.above_count = 0
                if self.below_count >= SHRINK_HOLD:
                    logging.info("load %.1f%% < %.0f%% for %d samples -> shrink",
                                 load, SHRINK_LO, self.below_count)
                    self._set_mem_cores(self.mem_n - 1)
            else:
                self.above_count = 0
                self.below_count = 0

        self.logger.job_end(Job.MEMCACHED)
        logging.info("All batch jobs complete.")

def main():
    global POLL_INTERVAL
    ap = argparse.ArgumentParser()
    ap.add_argument("--poll", type=float, default=POLL_INTERVAL)
    args = ap.parse_args()
    POLL_INTERVAL = args.poll

    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    logger = SchedulerLogger()
    logging.info("writing jobs log to %s", logger.get_file_name())

    sched = OptimizedScheduler(logger)

    def _sig(signum, frame):
        logging.info("signal %d - cleaning up", signum)
        sched.cleanup()
        try:
            logger.job_end(Job.MEMCACHED)
        except Exception:
            pass
        logger.end()
        sys.exit(0)

    signal.signal(signal.SIGINT,  _sig)
    signal.signal(signal.SIGTERM, _sig)

    try:
        sched.run()
    finally:
        try:
            logger.end()
        except Exception:
            pass


if __name__ == "__main__":
    main()