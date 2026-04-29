#!/bin/bash
# run_part3_alternative.sh — Part 3.1 ALTERNATIVE policy
#
# node-a-8core:
#   memcached         → core 0 only (1 thread)
#   Slot A (1-7):     freqmine -n 7  →  streamcluster -n 7  →  barnes -n 7  →  radix -n 7  (SERIAL)
#
# node-b-4core:
#   Slot B (0-3):     blackscholes -n 4  →  canneal -n 4  →  vips -n 4  (SERIAL)
#
# Both slots run IN PARALLEL with each other.

set -euo pipefail

YAML_DIR="${YAML_DIR:-../parsec-benchmarks/part3.1_alternative}"
RESULTS_DIR="${RESULTS_DIR:-../outputs/part3.1_alternative}"
CHECK_INTERVAL=5
RUN_NUM="${1:-1}"

log() { echo "[$(date '+%Y-%m-%d %H:%M:%S')] $*"; }

job_succeeded() {
    [[ "$(kubectl get job "$1" -o jsonpath='{.status.succeeded}' 2>/dev/null)" == "1" ]]
}

job_failed() {
    local f
    f=$(kubectl get job "$1" -o jsonpath='{.status.failed}' 2>/dev/null || echo "")
    [[ -n "$f" && "$f" -gt 0 ]]
}

mkdir -p "$RESULTS_DIR"

# ── Deploy memcached ──────────────────────────────────────────────────────────
kubectl create -f "$YAML_DIR/memcached.yaml"
kubectl expose pod some-memcached --name some-memcached-11211 \
    --type LoadBalancer --port 11211 --protocol TCP
sleep 60
MEMCACHED_IP=$(kubectl get pod some-memcached -o jsonpath='{.status.podIP}')
log "Memcached IP: $MEMCACHED_IP"
kubectl get nodes -o wide

read -rp "Start mcperf on client VMs, then press ENTER when ready: "

# ── Launch Wave 1: one job per slot simultaneously ────────────────────────────
START_TIME=$(date +%s)
log "Wave 1: freqmine (Slot A node-a cores 1-7) | blackscholes (Slot B node-b cores 0-3)"

kubectl create -f "$YAML_DIR/parsec-freqmine.yaml"      # Slot A first
kubectl create -f "$YAML_DIR/parsec-blackscholes.yaml"  # Slot B first

# Slot A serial chain: freqmine → streamcluster → barnes → radix
SLOT_A_CHAIN=("parsec-freqmine" "parsec-streamcluster" "parsec-barnes" "parsec-radix")
SLOT_A_YAMLS=("" "parsec-streamcluster.yaml" "parsec-barnes.yaml" "parsec-radix.yaml")
SLOT_A_IDX=0

# Slot B serial chain: blackscholes → canneal → vips
SLOT_B_CHAIN=("parsec-blackscholes" "parsec-canneal" "parsec-vips")
SLOT_B_YAMLS=("" "parsec-canneal.yaml" "parsec-vips.yaml")
SLOT_B_IDX=0

# ── Polling loop ──────────────────────────────────────────────────────────────
while true; do

    # Slot A advancement
    if [[ $SLOT_A_IDX -lt $((${#SLOT_A_CHAIN[@]} - 1)) ]]; then
        cur="${SLOT_A_CHAIN[$SLOT_A_IDX]}"
        if job_succeeded "$cur"; then
            log "$cur DONE → Slot A free"
            SLOT_A_IDX=$((SLOT_A_IDX + 1))
            kubectl create -f "$YAML_DIR/${SLOT_A_YAMLS[$SLOT_A_IDX]}"
            log "Launched ${SLOT_A_CHAIN[$SLOT_A_IDX]} on Slot A (cores 1-7 node-a)"
        elif job_failed "$cur"; then
            log "ERROR: $cur FAILED!"; exit 1
        fi
    fi

    # Slot B advancement
    if [[ $SLOT_B_IDX -lt $((${#SLOT_B_CHAIN[@]} - 1)) ]]; then
        cur="${SLOT_B_CHAIN[$SLOT_B_IDX]}"
        if job_succeeded "$cur"; then
            log "$cur DONE → Slot B free"
            SLOT_B_IDX=$((SLOT_B_IDX + 1))
            kubectl create -f "$YAML_DIR/${SLOT_B_YAMLS[$SLOT_B_IDX]}"
            log "Launched ${SLOT_B_CHAIN[$SLOT_B_IDX]} on Slot B (cores 0-3 node-b)"
        elif job_failed "$cur"; then
            log "ERROR: $cur FAILED!"; exit 1
        fi
    fi

    # Check all 7 done
    ALL_DONE=true
    [[ $SLOT_A_IDX -lt $((${#SLOT_A_CHAIN[@]} - 1)) ]] && ALL_DONE=false
    [[ $SLOT_B_IDX -lt $((${#SLOT_B_CHAIN[@]} - 1)) ]] && ALL_DONE=false
    ! job_succeeded "${SLOT_A_CHAIN[-1]}" && ALL_DONE=false
    ! job_succeeded "${SLOT_B_CHAIN[-1]}" && ALL_DONE=false

    [[ "$ALL_DONE" == true ]] && break

    sleep "$CHECK_INTERVAL"
done

END_TIME=$(date +%s)
MAKESPAN=$((END_TIME - START_TIME))
log "ALL 7 JOBS DONE — Makespan: ${MAKESPAN}s"

kubectl get pods -o json > "$RESULTS_DIR/pods_${RUN_NUM}.json"
log "Saved → $RESULTS_DIR/pods_${RUN_NUM}.json"
python3 get_time.py "$RESULTS_DIR/pods_${RUN_NUM}.json"
