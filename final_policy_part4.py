#!/usr/bin/env python3

import argparse
import csv
import logging
import signal
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from typing import List, Dict, Optional

import docker
import psutil

from scheduler_logger import Job, SchedulerLogger


POLL_INTERVAL = 1.0
GROW_HI       = 80.0       
SHRINK_LO     = 40.0       
SHRINK_HOLD   = 4          
GROW_HOLD     = 1
COOLDOWN_S    = 2.0
MEM_INIT      = 2          
MEM_CAP       = 3          
MCPERF_DURATION_S = 1200   


@dataclass
class JobSpec:
    name: str
    image: str
    suite: str
    bench: str
    threads: int           
    threads_solo_1c: int   
    threads_paired: int    
    logger_job: Job
    is_heavy: bool

JOBS: Dict[str, JobSpec] = {
    "freqmine":JobSpec("freqmine","anakli/cca:parsec_freqmine","parsec","freqmine", 3, 1, 2, Job.FREQMINE, True),
    "streamcluster":JobSpec("streamcluster", "anakli/cca:parsec_streamcluster", "parsec","streamcluster", 3, 1, 2, Job.STREAMCLUSTER, True),
    "vips":JobSpec("vips", "anakli/cca:parsec_vips","parsec","vips",3, 1, 2, Job.VIPS,True),    
    "canneal":JobSpec("canneal","anakli/cca:parsec_canneal","parsec","canneal",2, 1, 1, Job.CANNEAL, False),  
    "barnes":JobSpec("barnes", "anakli/cca:splash2x_barnes", "splash2x", "barnes", 3, 1, 1, Job.BARNES,False),  
    "blackscholes":JobSpec("blackscholes", "anakli/cca:parsec_blackscholes",  "parsec",   "blackscholes",  2, 1, 1, Job.BLACKSCHOLES,False),
    "radix":JobSpec("radix","anakli/cca:splash2x_radix", "splash2x", "radix", 2, 1, 1, Job.RADIX,False),
}

HEAVY_ORDER = ["streamcluster", "vips", "freqmine"]
LIGHT_ORDER = ["canneal", "barnes", "blackscholes", "radix"]

def cores_for(mem_n: int):
    mem_n = min(mem_n, MEM_CAP)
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
        self._num_cores = len(self._prev)

    def sample_all(self) -> List[float]:
        curr = psutil.cpu_times(percpu=True)
        utils = []
        for c in range(self._num_cores):
            a, b = self._prev[c], curr[c]
            dt = sum(b) - sum(a)
            di = (b.idle + b.iowait) - (a.idle + a.iowait)
            utils.append(0.0 if dt <= 0 else 100.0 * (1.0 - di / dt))
        self._prev = curr
        return utils

@dataclass
class RunningJob:
    spec: JobSpec
    container: object
    paused: bool = False
    cores: List[int] = None         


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
        self.cpu_history: List[tuple] = []
        self._run_start: float = 0.0
        self._run_start_wall: float = 0.0
        self._run_start_iso: str = ""

    def _record_cpu_sample(self) -> List[float]:
        all_utils = self.sampler.sample_all()
        elapsed = time.monotonic() - self._run_start
        ts_iso = datetime.fromtimestamp(self._run_start_wall + elapsed).isoformat()
        utils = [round(u, 2) for u in all_utils]
        self.cpu_history.append((round(elapsed, 2), ts_iso, utils))
        return utils

    def _split_batch_cores(self) -> tuple:
        _, batc = cores_for(self.mem_n)
        if not batc:
            return [], []
        if self.heavy_running and self.light_running and len(batc) >= 2:
            return batc[:-1], [batc[-1]]
        if self.heavy_running and self.light_running:
            return batc, []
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

        h_cores, l_cores = self._split_batch_cores()
        for rj, target_cores in [(self.heavy_running, h_cores), (self.light_running, l_cores)]:
            if rj is None or rj == "placeholder":
                continue
            if not target_cores:
                if not rj.paused:
                    rj.container.pause()
                    self.logger.job_pause(rj.spec.logger_job)
                    rj.paused = True
                    logging.info("paused %s (no cores in split)", rj.spec.name)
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
        n = max(1, min(MEM_CAP, n))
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


    def _start_job(self, spec: JobSpec, slot: str):
        if slot == "heavy":
            self.heavy_running = "placeholder"
            h_cores, l_cores = self._split_batch_cores()
            cores = h_cores
        else:  
            self.light_running = "placeholder"
            h_cores, l_cores = self._split_batch_cores()
            cores = l_cores

        if not cores:
            _, batc = cores_for(self.mem_n)
            cores = [batc[-1]] if batc else [3]

        other_running = (self.light_running not in (None, "placeholder")) if slot == "heavy" \
                        else (self.heavy_running not in (None, "placeholder"))
        if len(cores) >= 2:
            threads = spec.threads_paired if other_running else spec.threads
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
        if self.heavy_running or self.light_running:
            self._apply_cpuset()

    def _check_done(self):
        for slot, rj in [("heavy", self.heavy_running), ("light", self.light_running)]:
            if rj is None or rj == "placeholder":
                continue
            rj.container.reload()
            if rj.container.status == "exited":
                self._finish(slot)

    def _try_launch(self):
        if self.heavy_running is None and self.heavy_queue:
            spec = JOBS[self.heavy_queue.pop(0)]
            self._start_job(spec, "heavy")
        if self.light_running is None and self.light_queue:
            _, batc = cores_for(self.mem_n)
            if len(batc) >= 2:
                spec = JOBS[self.light_queue.pop(0)]
                self._start_job(spec, "light")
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
        try:
            self._restore_memcached_full()
        except Exception as e:
            logging.warning("restore memcached err: %s", e)
        self._save_cpu_history()


    def run(self):
        self._run_start_wall = time.time()
        self._run_start_iso = datetime.fromtimestamp(self._run_start_wall).isoformat()
        self._run_start = time.monotonic()
        memc, _ = cores_for(self.mem_n)
        pin_memcached(memc)
        self.logger.job_start(Job.MEMCACHED, memc, 2)
        logging.info("memcached pinned to %s initially (cap=%d)", memc, MEM_CAP)

        self._try_launch()

        while self.heavy_queue or self.light_queue or self.heavy_running or self.light_running:
            time.sleep(POLL_INTERVAL)

            self._check_done()
            self._try_launch()

            if not (self.heavy_running or self.light_running):
                break

            all_utils = self._record_cpu_sample()
            memc, _ = cores_for(self.mem_n)
            load = sum(all_utils[c] for c in memc) / len(memc) if memc else 0.0

            if load >= GROW_HI and self.mem_n < MEM_CAP:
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

        self._restore_memcached_full()

        self.logger.job_end(Job.MEMCACHED)
        logging.info("All batch jobs complete.")

        while time.monotonic() - self._run_start < MCPERF_DURATION_S:
            time.sleep(POLL_INTERVAL)
            self._record_cpu_sample()

        self._save_cpu_history()

    def _restore_memcached_full(self):
        all_cores = [0, 1, 2, 3]
        pin_memcached(all_cores)
        self.logger.update_cores(Job.MEMCACHED, all_cores)
        self.mem_n = 4
        logging.info("RESTORED memcached -> cores %s (batch done, mcperf still active)",
                     all_cores)

    def _save_cpu_history(self):
        if not self.cpu_history:
            return
        num_cores = len(self.cpu_history[0][2])
        ts = time.strftime("%Y%m%d_%H%M%S")
        filename = f"cpu_utilization_{ts}.csv"
        with open(filename, "w", newline="") as f:
            f.write(f"# scheduler_start_iso={self._run_start_iso}\n")
            writer = csv.writer(f)
            writer.writerow(
                ["elapsed_s", "timestamp_iso"] + [f"core_{c}_pct" for c in range(num_cores)]
            )
            for elapsed, ts_iso, utils in self.cpu_history:
                writer.writerow([elapsed, ts_iso] + utils)
        logging.info("CPU utilization history saved to %s (%d samples, %d cores, start=%s)",
                     filename, len(self.cpu_history), num_cores, self._run_start_iso)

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