#!/bin/bash

set -euo pipefail

YAML_DIR="../parsec-benchmarks/part3.2"
RESULTS_DIR="../outputs/part3.2"
CHECK_INTERVAL=5
RUN_NUM="${1:-1}"

log() { echo "[$(date '+%Y-%m-%d %H:%M:%S')] $*"; }

job_succeeded() {
    local s
    s=$(kubectl get job "$1" -o jsonpath='{.status.succeeded}' 2>/dev/null || echo "")
    [[ "$s" == "1" ]]
}

job_failed() {
    local f
    f=$(kubectl get job "$1" -o jsonpath='{.status.failed}' 2>/dev/null || echo "")
    [[ -n "$f" && "$f" -gt 0 ]]
}

wait_for_job() {
    local job="$1"
    log "  Waiting for $job..."
    while true; do
        if job_failed "$job";    then log "ERROR: $job FAILED!"; exit 1; fi
        if job_succeeded "$job"; then log "  $job completed."; return 0; fi
        sleep "$CHECK_INTERVAL"
    done
}

wait_for_all() {
    local jobs=("$@")
    while true; do
        local all_done=true
        for j in "${jobs[@]}"; do
            if job_failed "$j";      then log "ERROR: $j FAILED!"; exit 1; fi
            if ! job_succeeded "$j"; then all_done=false; fi
        done
        [[ "$all_done" == true ]] && return 0
        sleep "$CHECK_INTERVAL"
    done
}

mkdir -p "$RESULTS_DIR"

# ── Deploy memcached ──────────────────────────────────────────────────────────
kubectl create -f "$YAML_DIR/memcached.yaml"
kubectl expose pod some-memcached --name some-memcached-11211 \
    --type LoadBalancer --port 11211 --protocol TCP
sleep 60

MEMCACHED_IP=$(kubectl get pod some-memcached -o jsonpath='{.status.podIP}')
log "Memcached Pod IP: $MEMCACHED_IP"
kubectl get nodes -o wide

read -rp "Start mcperf clients, then press ENTER to begin batch jobs..."

START_TIME=$(date +%s)
log "Starting batch jobs (evolved schedule)..."

ALL_JOBS=(
    "parsec-freqmine"
    "parsec-canneal"
    "parsec-streamcluster"
    "parsec-blackscholes"
    "parsec-vips"
    "parsec-barnes"
    "parsec-radix"
)

# ── PHASE 1: Launch all immediate jobs at t=0 ─────────────────────────────────
# node-b: freqmine alone (4T, 131s)
kubectl create -f "$YAML_DIR/parsec-freqmine.yaml"
log "Launched parsec-freqmine (node-b, 4T)"

# node-a unpinned: canneal + streamcluster share cores 2-7 via OS (3T+3T=6T)
kubectl create -f "$YAML_DIR/parsec-canneal.yaml"
log "Launched parsec-canneal (node-a unpinned, 3T)"

kubectl create -f "$YAML_DIR/parsec-streamcluster.yaml"
log "Launched parsec-streamcluster (node-a unpinned, 3T)"

# node-a pinned [5,6,7]: blackscholes first
kubectl create -f "$YAML_DIR/parsec-blackscholes.yaml"
log "Launched parsec-blackscholes (node-a pinned [5,6,7], 3T)"

# ── PHASE 2: Chain on node-a [5,6,7]: vips after blackscholes ─────────────────
(
    wait_for_job "parsec-blackscholes"
    kubectl create -f "$YAML_DIR/parsec-vips.yaml"
    log "Launched parsec-vips (node-a pinned [5,6,7], 3T)"
) &

# ── PHASE 3: Chain on node-a [5,6,7]: barnes after vips ──────────────────────
(
    wait_for_job "parsec-blackscholes"
    wait_for_job "parsec-vips"
    kubectl create -f "$YAML_DIR/parsec-barnes.yaml"
    log "Launched parsec-barnes (node-a pinned [5,6,7], 2T)"
) &

# ── PHASE 4: node-b: radix after freqmine ─────────────────────────────────────
(
    wait_for_job "parsec-freqmine"
    kubectl create -f "$YAML_DIR/parsec-radix.yaml"
    log "Launched parsec-radix (node-b, 4T)"
) &

log "All launchers running. Waiting for all 7 jobs to complete..."
wait_for_all "${ALL_JOBS[@]}"

END_TIME=$(date +%s)
MAKESPAN=$((END_TIME - START_TIME))
log "ALL 7 BATCH JOBS COMPLETED"
log "Total makespan: ${MAKESPAN} seconds"

kubectl get pods -o json > "$RESULTS_DIR/pods_${RUN_NUM}.json"
python3 get_time.py "$RESULTS_DIR/pods_${RUN_NUM}.json"