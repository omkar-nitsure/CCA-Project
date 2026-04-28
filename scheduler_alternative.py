import argparse
import logging
import signal
import subprocess
import sys
import time
from dataclasses import dataclass
from typing import List, Dict

import docker
import psutil

from scheduler_logger import Job, SchedulerLogger

GROW_HI = 65.0
SHRINK_LO = 25.0
SHRINK_HOLD = 3
GROW_HOLD = 2
COOLDOWN_S = 2.0
POLL_INTERVAL = 1.0
MEM_CORES_INIT = 1


@dataclass
class BatchJobSpec:
    name: str
    image: str
    parsec_suite: str
    parsec_bench: str
    threads: int
    logger_job: Job


JOBS: List[BatchJobSpec] = [
    BatchJobSpec(
        "radix", "anakli/cca:splash2x_radix", "splash2x", "radix", 2, Job.RADIX
    ),
    BatchJobSpec(
        "blackscholes",
        "anakli/cca:parsec_blackscholes",
        "parsec",
        "blackscholes",
        4,
        Job.BLACKSCHOLES,
    ),
    BatchJobSpec("vips", "anakli/cca:parsec_vips", "parsec", "vips", 3, Job.VIPS),
    BatchJobSpec(
        "barnes", "anakli/cca:splash2x_barnes", "splash2x", "barnes", 2, Job.BARNES
    ),
    BatchJobSpec(
        "canneal", "anakli/cca:parsec_canneal", "parsec", "canneal", 3, Job.CANNEAL
    ),
    BatchJobSpec(
        "freqmine", "anakli/cca:parsec_freqmine", "parsec", "freqmine", 3, Job.FREQMINE
    ),
    BatchJobSpec(
        "streamcluster",
        "anakli/cca:parsec_streamcluster",
        "parsec",
        "streamcluster",
        3,
        Job.STREAMCLUSTER,
    ),
]


def cores_for(mem_n: int):
    return list(range(mem_n)), list(range(mem_n, 4))


def cpuset_str(cores: List[int]) -> str:
    return ",".join(str(c) for c in cores)


def sh(cmd: str, check: bool = True) -> subprocess.CompletedProcess:
    logging.debug("$ %s", cmd)
    return subprocess.run(cmd, shell=True, check=check, capture_output=True, text=True)


def get_memcached_pid() -> int:
    out = subprocess.run(
        "pgrep -x memcached", shell=True, check=False, capture_output=True, text=True
    ).stdout.strip()
    if not out:
        raise RuntimeError(
            "memcached not running — start with: sudo systemctl start memcached"
        )
    return int(out.splitlines()[0])


def pin_memcached(cores: List[int]):
    pid = get_memcached_pid()
    subprocess.run(
        f"sudo taskset -a -cp {cpuset_str(cores)} {pid}",
        shell=True,
        check=False,
        capture_output=True,
    )


class CoreLoadSampler:
    def __init__(self):
        self._prev = psutil.cpu_times(percpu=True)

    def sample(self, cores: List[int]) -> float:
        curr = psutil.cpu_times(percpu=True)
        busies = []
        for c in cores:
            a, b = self._prev[c], curr[c]
            dt = sum(b) - sum(a)
            idle_delta = (b.idle + b.iowait) - (a.idle + a.iowait)
            busies.append(0.0 if dt <= 0 else 100.0 * (1.0 - idle_delta / dt))
        self._prev = curr
        return sum(busies) / len(busies) if busies else 0.0


@dataclass
class RunningJob:
    spec: BatchJobSpec
    container: object
    paused: bool = False


class DynamicScheduler:

    def __init__(self, logger: SchedulerLogger):
        self.logger = logger
        self.client = docker.from_env()
        self.mem_n = MEM_CORES_INIT
        self.sampler = CoreLoadSampler()
        self.below_count = 0
        self.above_count = 0
        self.last_change = 0.0
        self.slots: Dict[str, RunningJob] = {}

    def _apply_cpuset(self):
        memc, batc = cores_for(self.mem_n)
        pin_memcached(memc)
        self.logger.update_cores(Job.MEMCACHED, memc)
        logging.info("memcached → cores %s", memc)

        for rj in list(self.slots.values()):
            if self.mem_n == 4:
                if not rj.paused:
                    logging.info(
                        "pausing %s (all 4 cores needed by memcached)", rj.spec.name
                    )
                    rj.container.pause()
                    self.logger.job_pause(rj.spec.logger_job)
                    rj.paused = True
            else:
                if rj.paused:
                    logging.info("unpausing %s → cores %s", rj.spec.name, batc)
                    rj.container.unpause()
                    self.logger.job_unpause(rj.spec.logger_job)
                    rj.paused = False
                subprocess.run(
                    f"docker update --cpuset-cpus={cpuset_str(batc)} {rj.container.id}",
                    shell=True,
                    check=False,
                    capture_output=True,
                )
                self.logger.update_cores(rj.spec.logger_job, batc)
                logging.info("%s → cores %s", rj.spec.name, batc)

    def _set_mem_cores(self, n: int):
        n = max(1, min(4, n))
        if n == self.mem_n:
            return
        now = time.monotonic()
        if now - self.last_change < COOLDOWN_S:
            logging.debug("cooldown active — skip %d→%d", self.mem_n, n)
            return
        logging.info(">>> mem_cores %d → %d", self.mem_n, n)
        self.mem_n = n
        self._apply_cpuset()
        self.last_change = now
        self.below_count = 0
        self.above_count = 0

    def _start_job(self, spec: BatchJobSpec):
        _, batc = cores_for(self.mem_n)
        initial_cores = batc if batc else [3]
        start_paused = not batc

        cmd = f"./run -a run -S {spec.parsec_suite} -p {spec.parsec_bench} -i native -n {spec.threads}"
        cname = f"parsec-{spec.name}"

        try:
            self.client.containers.get(cname).remove(force=True)
        except docker.errors.NotFound:
            pass

        logging.info(
            "starting %s on cores %s (threads=%d)",
            spec.name,
            initial_cores,
            spec.threads,
        )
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
        done = []
        for name, rj in list(self.slots.items()):
            rj.container.reload()
            if rj.container.status == "exited":
                done.append(name)
        return done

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

    def run(self):
        memc, _ = cores_for(self.mem_n)
        pin_memcached(memc)
        self.logger.job_start(Job.MEMCACHED, memc, 2)
        logging.info("memcached pinned to %s initially", memc)

        pending = list(JOBS)

        if pending:
            self._start_job(pending.pop(0))

        while pending or self.slots:
            time.sleep(POLL_INTERVAL)

            for done_name in self._check_done():
                self._finish_job(done_name)

            if pending and len(self.slots) == 0:
                self._start_job(pending.pop(0))

            if not self.slots:
                break
            memc, _ = cores_for(self.mem_n)
            load = self.sampler.sample(memc)
            logging.debug("mem load=%.1f%% (cores=%s)", load, memc)

            if load >= GROW_HI:
                self.above_count += 1
                self.below_count = 0
                if self.above_count >= GROW_HOLD and self.mem_n < 4:
                    logging.info(
                        "load %.1f%% ≥ %.0f%% for %d samples → grow memcached",
                        load,
                        GROW_HI,
                        self.above_count,
                    )
                    self._set_mem_cores(self.mem_n + 1)
            elif load < SHRINK_LO:
                self.below_count += 1
                self.above_count = 0
                if self.below_count >= SHRINK_HOLD and self.mem_n > 1:
                    logging.info(
                        "load %.1f%% < %.0f%% for %d samples → shrink memcached",
                        load,
                        SHRINK_LO,
                        self.below_count,
                    )
                    self._set_mem_cores(self.mem_n - 1)
            else:
                self.above_count = 0
                self.below_count = 0

        self.logger.job_end(Job.MEMCACHED)
        logging.info("All batch jobs complete.")


def main():
    global POLL_INTERVAL
    ap = argparse.ArgumentParser(description="Part 4 Dynamic Scheduler")
    ap.add_argument(
        "--poll", type=float, default=POLL_INTERVAL, help="Poll interval (s)"
    )
    args = ap.parse_args()
    POLL_INTERVAL = args.poll

    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s"
    )

    logger = SchedulerLogger()
    logging.info("Writing jobs log → %s", logger.get_file_name())

    sched = DynamicScheduler(logger)

    def _sighandler(signum, frame):
        logging.info("Signal %d — cleaning up…", signum)
        sched.cleanup()
        try:
            logger.job_end(Job.MEMCACHED)
        except Exception:
            pass
        logger.end()
        sys.exit(0)

    signal.signal(signal.SIGINT, _sighandler)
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
