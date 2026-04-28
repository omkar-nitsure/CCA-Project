import importlib.util
import json
import os
import subprocess
import time
from datetime import datetime

from openevolve.evaluation_result import EvaluationResult

YAML_TMP_DIR = os.environ.get("YAML_TMP_DIR", "/tmp/oe_yamls")
os.makedirs(YAML_TMP_DIR, exist_ok=True)

JOBS_META = {
    "barnes": {"image": "anakli/cca:splash2x_barnes", "suite": "splash2x"},
    "blackscholes": {"image": "anakli/cca:parsec_blackscholes", "suite": "parsec"},
    "canneal": {"image": "anakli/cca:parsec_canneal", "suite": "parsec"},
    "freqmine": {"image": "anakli/cca:parsec_freqmine", "suite": "parsec"},
    "radix": {"image": "anakli/cca:splash2x_radix", "suite": "splash2x"},
    "streamcluster": {"image": "anakli/cca:parsec_streamcluster", "suite": "parsec"},
    "vips": {"image": "anakli/cca:parsec_vips", "suite": "parsec"},
}
ALL_JOBS = set(JOBS_META.keys())


def _gen_yaml(job_name, threads, cores, node_type):
    meta = JOBS_META[job_name]
    cores_str = ",".join(str(c) for c in cores)
    return f"""apiVersion: batch/v1
kind: Job
metadata:
  name: parsec-{job_name}
  labels:
    name: parsec-{job_name}
spec:
  template:
    spec:
      containers:
      - image: {meta['image']}
        name: parsec-{job_name}
        imagePullPolicy: Always
        command: ["/bin/sh"]
        args: ["-c", "taskset -c {cores_str} ./run -a run -S {meta['suite']} -p {job_name} -i native -n {threads}"]
      restartPolicy: Never
      nodeSelector:
        cca-project-nodetype: "{node_type}"
"""


def _apply_job(job_name, threads, cores, node_type):
    yaml_path = os.path.join(YAML_TMP_DIR, f"job_{job_name}.yaml")
    with open(yaml_path, "w") as fh:
        fh.write(_gen_yaml(job_name, threads, cores, node_type))
    subprocess.run(
        f"kubectl delete job parsec-{job_name} --ignore-not-found=true",
        shell=True,
        capture_output=True,
    )
    time.sleep(2)
    r = subprocess.run(
        f"kubectl create -f {yaml_path}", shell=True, capture_output=True
    )
    return r.returncode == 0


def _job_succeeded(job_name):
    r = subprocess.run(
        f"kubectl get job parsec-{job_name} -o jsonpath='{{.status.succeeded}}'",
        shell=True,
        capture_output=True,
        text=True,
    )
    return r.returncode == 0 and r.stdout.strip() == "1"


def _job_failed(job_name):
    r = subprocess.run(
        f"kubectl get job parsec-{job_name} "
        f"-o jsonpath='{{.status.conditions[?(@.type==\"Failed\")].status}}'",
        shell=True,
        capture_output=True,
        text=True,
    )
    return r.returncode == 0 and r.stdout.strip() == "True"


def _cleanup_jobs():
    for job in JOBS_META:
        subprocess.run(
            f"kubectl delete job parsec-{job} --ignore-not-found=true",
            shell=True,
            capture_output=True,
        )
    time.sleep(60)


def _makespan_from_kubectl():
    r = subprocess.run(
        "kubectl get pods -o json", shell=True, capture_output=True, text=True
    )
    try:
        fmt = "%Y-%m-%dT%H:%M:%SZ"
        data = json.loads(r.stdout)
        starts, ends = [], []
        for item in data.get("items", []):
            try:
                cname = item["status"]["containerStatuses"][0]["name"]
                if not cname.startswith("parsec-"):
                    continue
                state = item["status"]["containerStatuses"][0]["state"].get(
                    "terminated", {}
                )
                if state:
                    starts.append(datetime.strptime(state["startedAt"], fmt))
                    ends.append(datetime.strptime(state["finishedAt"], fmt))
            except (KeyError, IndexError, ValueError):
                continue
        if len(starts) == 7:
            return (max(ends) - min(starts)).total_seconds()
    except (json.JSONDecodeError, KeyError):
        pass
    return -1.0


def _validate(schedule):
    errors = []
    seen = {}
    for node_key, valid_cores in [
        ("node_a_slots", range(2, 8)),
        ("node_b_slots", range(0, 4)),
    ]:
        used_cores = []
        for slot in schedule.get(node_key, []):
            cores = slot.get("cores", [])
            for c in cores:
                if c not in valid_cores:
                    errors.append(f"{node_key}: core {c} out of valid range")
                if c in used_cores:
                    errors.append(f"{node_key}: core {c} used in multiple slots")
                used_cores.append(c)
            for job in slot.get("jobs", []):
                name = job.get("name", "")
                if name in seen:
                    errors.append(f"Duplicate job: {name}")
                seen[name] = True
                t = job.get("threads", 0)
                if t <= 0 or t > len(cores):
                    errors.append(
                        f"Job {name}: threads={t} invalid for {len(cores)} cores"
                    )
                if name not in ALL_JOBS:
                    errors.append(f"Unknown job: {name}")
    missing = ALL_JOBS - set(seen.keys())
    if missing:
        errors.append(f"Missing jobs: {sorted(missing)}")
    if errors:
        return False, "\n".join(errors)
    return True, "OK"


def _make_result(score, makespan=9999.0, valid=0.0, error=None, schedule=None):
    artifact = {"error": error} if error else {"schedule": str(schedule)}
    return EvaluationResult(
        metrics={
            "combined_score": score,
            "score": score,
            "makespan": makespan,
            "valid": valid,
        },
        artifacts=artifact,
    )


def evaluate(program_path: str) -> EvaluationResult:
    try:
        spec = importlib.util.spec_from_file_location("evolved_policy", program_path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        schedule = mod.get_schedule()

        ok, msg = _validate(schedule)
        if not ok:
            return _make_result(-10000.0, error=f"Invalid schedule:\n{msg}")

        _cleanup_jobs()

        states = []
        for slot in schedule.get("node_a_slots", []):
            states.append(
                {
                    "slot": slot,
                    "node": "node-a-8core",
                    "idx": 0,
                    "started": False,
                    "done": len(slot.get("jobs", [])) == 0,
                }
            )
        for slot in schedule.get("node_b_slots", []):
            states.append(
                {
                    "slot": slot,
                    "node": "node-b-4core",
                    "idx": 0,
                    "started": False,
                    "done": len(slot.get("jobs", [])) == 0,
                }
            )

        eval_start = time.time()
        for st in states:
            if st["done"]:
                continue
            j = st["slot"]["jobs"][0]
            if not _apply_job(j["name"], j["threads"], st["slot"]["cores"], st["node"]):
                return _make_result(
                    -10000.0, error=f"kubectl create failed for {j['name']}"
                )
            st["started"] = True

        deadline = time.time() + 400
        while time.time() < deadline:
            all_done = True
            for st in states:
                if st["done"]:
                    continue
                all_done = False
                jobs = st["slot"]["jobs"]
                cur_name = jobs[st["idx"]]["name"]
                if st["started"]:
                    if _job_succeeded(cur_name):
                        st["idx"] += 1
                        if st["idx"] >= len(jobs):
                            st["done"] = True
                        else:
                            nj = jobs[st["idx"]]
                            st["started"] = _apply_job(
                                nj["name"],
                                nj["threads"],
                                st["slot"]["cores"],
                                st["node"],
                            )
                    elif _job_failed(cur_name):
                        return _make_result(
                            -10000.0, error=f"Job {cur_name} FAILED on cluster"
                        )
            if all_done:
                break
            time.sleep(5)
        else:
            return _make_result(
                -10000.0, error="Timeout: not all jobs finished within limit"
            )

        eval_end = time.time()
        makespan = _makespan_from_kubectl()
        if makespan < 0:
            makespan = eval_end - eval_start

        return _make_result(-makespan, makespan=makespan, valid=1.0, schedule=schedule)

    except Exception as exc:
        return _make_result(-10000.0, error=str(exc))
    finally:
        _cleanup_jobs()
