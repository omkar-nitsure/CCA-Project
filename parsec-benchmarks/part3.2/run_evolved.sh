#!/bin/bash
# Auto-generated run script for evolved scheduling policy
# Jobs launch immediately unless they have start_after dependencies.
set -euo pipefail

YAML_DIR="../parsec-benchmarks/part8"
RESULTS_DIR="../outputs/part3.2"
CHECK_INTERVAL=5
RUN_NUM="${1:-1}"

log() { echo "[$(date '+%Y-%m-%d %H:%M:%S')] $*"; }

job_succeeded() {
    local s=$(kubectl get job "$1" -o jsonpath='{.status.succeeded}' 2>/dev/null || echo "")
    [[ "$s" == "1" ]]
}

job_failed() {
    local f=$(kubectl get job "$1" -o jsonpath='{.status.failed}' 2>/dev/null || echo "")
    [[ -n "$f" && "$f" -gt 0 ]]
}

wait_for_job() {
    local job="$1"
    log "  Waiting for $job..."
    while true; do
        if job_failed "$job"; then log "ERROR: $job FAILED!"; exit 1; fi
        if job_succeeded "$job"; then log "  $job completed."; return 0; fi
        sleep "$CHECK_INTERVAL"
    done
}

wait_for_all() {
    local jobs=("$@")
    while true; do
        local all_done=true
        for j in "${jobs[@]}"; do
            if job_failed "$j"; then log "ERROR: $j FAILED!"; exit 1; fi
            if ! job_succeeded "$j"; then all_done=false; fi
        done
        if [[ "$all_done" == true ]]; then return 0; fi
        sleep "$CHECK_INTERVAL"
    done
}

mkdir -p "$RESULTS_DIR"

# Deploy memcached
kubectl create -f "$YAML_DIR/memcached.yaml"
kubectl expose pod some-memcached --name some-memcached-11211 \
    --type LoadBalancer --port 11211 --protocol TCP
sleep 60

MEMCACHED_IP=$(kubectl get pod some-memcached -o jsonpath='{.status.podIP}')
log "Memcached Pod IP: $MEMCACHED_IP"
kubectl get nodes -o wide

read -rp "Start mcperf clients, then press ENTER to begin batch jobs..."

START_TIME=$(date +%s)
log "Starting batch jobs..."

# Pre-declare all jobs so wait_for_all accounts for them immediately
ALL_JOBS=("parsec-canneal" "parsec-blackscholes" "parsec-streamcluster" "parsec-barnes" "parsec-vips" "parsec-radix" "parsec-freqmine")

# --- Immediate jobs (no dependencies) ---
kubectl create -f "$YAML_DIR/parsec-canneal.yaml"
log "Launched parsec-canneal"

kubectl create -f "$YAML_DIR/parsec-blackscholes.yaml"
log "Launched parsec-blackscholes"

kubectl create -f "$YAML_DIR/parsec-streamcluster.yaml"
log "Launched parsec-streamcluster"

# --- Dependent jobs: each waits in its OWN background subshell ---
# All launchers run concurrently, not one after another.

# parsec-barnes waits only for: blackscholes
(
    wait_for_job "parsec-blackscholes"
    kubectl create -f "$YAML_DIR/parsec-barnes.yaml"
    log "Launched parsec-barnes"
) &

# parsec-vips waits only for: blackscholes
(
    wait_for_job "parsec-blackscholes"
    kubectl create -f "$YAML_DIR/parsec-vips.yaml"
    log "Launched parsec-vips"
) &

# parsec-radix waits only for: canneal
(
    wait_for_job "parsec-canneal"
    kubectl create -f "$YAML_DIR/parsec-radix.yaml"
    log "Launched parsec-radix"
) &

# parsec-freqmine waits only for: streamcluster
(
    wait_for_job "parsec-streamcluster"
    kubectl create -f "$YAML_DIR/parsec-freqmine.yaml"
    log "Launched parsec-freqmine"
) &

log "All background launchers started. Waiting for all jobs to complete..."
wait_for_all "${ALL_JOBS[@]}"

END_TIME=$(date +%s)
MAKESPAN=$((END_TIME - START_TIME))
log "ALL 7 BATCH JOBS COMPLETED"
log "Makespan: ${MAKESPAN} seconds"

kubectl get pods -o json > "$RESULTS_DIR/pods_${RUN_NUM}.json"
python3 get_time.py "$RESULTS_DIR/pods_${RUN_NUM}.json"
