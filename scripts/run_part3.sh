#!/bin/bash

#   node-a-8core (e2-standard-8, 32GB):
#     memcached = cores 0-1
#     Slot A (cores 2-4): canneal -n 3 (~180s) → radix -n 3 (~30s) after canneal
#     Slot B (cores 5-7): barnes -n 3 → blackscholes -n 3 → vips -n 3
#   node-b-4core (n2d-highcpu-4, 4GB):
#     Slot C (cores 0-3): streamcluster -n 4 (~143s) → freqmine -n 4 (~128s)

set -euo pipefail

YAML_DIR="../parsec-benchmarks/part3.1"
RESULTS_DIR="../outputs/part3.1"
CHECK_INTERVAL=5
RUN_NUM="${1:-1}"

log() {
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] $*"
}

job_succeeded() {
    local job_name="$1"
    local succeeded
    succeeded=$(kubectl get job "$job_name" -o jsonpath='{.status.succeeded}' 2>/dev/null || echo "")
    [[ "$succeeded" == "1" ]]
}

job_failed() {
    local job_name="$1"
    local failed
    failed=$(kubectl get job "$job_name" -o jsonpath='{.status.failed}' 2>/dev/null || echo "")
    [[ -n "$failed" && "$failed" -gt 0 ]]
}

mkdir -p "$RESULTS_DIR"

# Deploy memcached first
kubectl create -f "$YAML_DIR/memcached.yaml"

# Expose memcached service
kubectl expose pod some-memcached --name some-memcached-11211 \
    --type LoadBalancer --port 11211 --protocol TCP

sleep 60

# Extract memcached pod IP
MEMCACHED_IP=$(kubectl get pod some-memcached -o jsonpath='{.status.podIP}')
log "Memcached Pod IP (for mcperf -s): $MEMCACHED_IP"

kubectl get nodes -o wide

read -rp "Start mcperf on client VMs, then press ENTER when ready: "

WAVE1_START=$(date +%s)

# Launch Wave 1: one job per slot simultaneously
kubectl create -f "$YAML_DIR/parsec-canneal.yaml"       # Slot A: cores 2,3,4
kubectl create -f "$YAML_DIR/parsec-barnes.yaml"        # Slot B: cores 5,6,7
kubectl create -f "$YAML_DIR/parsec-streamcluster.yaml" # Slot C: cores 0,1,2,3 on node-b

# Slot B chain: barnes → blackscholes → vips (radix removed, now runs on Slot A after canneal)
SLOT_B_CHAIN=("parsec-barnes" "parsec-blackscholes" "parsec-vips")
SLOT_B_YAMLS=("" "parsec-blackscholes.yaml" "parsec-vips.yaml")
SLOT_B_IDX=0

FREQMINE_LAUNCHED=false
RADIX_LAUNCHED=false

while true; do
    # --- Slot B: sequential chain barnes → blackscholes → vips ---
    if [[ $SLOT_B_IDX -lt ${#SLOT_B_CHAIN[@]} ]]; then
        current_b="${SLOT_B_CHAIN[$SLOT_B_IDX]}"
        if job_succeeded "$current_b"; then
            log "$current_b COMPLETED."
            SLOT_B_IDX=$((SLOT_B_IDX + 1))
            if [[ $SLOT_B_IDX -lt ${#SLOT_B_CHAIN[@]} ]]; then
                kubectl create -f "$YAML_DIR/${SLOT_B_YAMLS[$SLOT_B_IDX]}"
                log "Launched ${SLOT_B_CHAIN[$SLOT_B_IDX]} on Slot B (cores 5,6,7)"
            fi
        elif job_failed "$current_b"; then
            log "ERROR: $current_b FAILED!"
            exit 1
        fi
    fi

    # --- Slot C: streamcluster → freqmine ---
    if [[ "$FREQMINE_LAUNCHED" == false ]]; then
        if job_succeeded "parsec-streamcluster"; then
            log "parsec-streamcluster COMPLETED."
            kubectl create -f "$YAML_DIR/parsec-freqmine.yaml"
            FREQMINE_LAUNCHED=true
            log "Launched parsec-freqmine on Slot C (cores 0,1,2,3 on node-b)"
        elif job_failed "parsec-streamcluster"; then
            log "ERROR: parsec-streamcluster FAILED!"
            exit 1
        fi
    else
        if job_failed "parsec-freqmine"; then
            log "ERROR: parsec-freqmine FAILED!"
            exit 1
        fi
    fi

    # --- Slot A: canneal → radix (after canneal frees cores 2,3,4) ---
    if [[ "$RADIX_LAUNCHED" == false ]]; then
        if job_succeeded "parsec-canneal"; then
            log "parsec-canneal COMPLETED."
            kubectl create -f "$YAML_DIR/parsec-radix.yaml"
            RADIX_LAUNCHED=true
            log "Launched parsec-radix on Slot A (cores 2,3,4 now free)"
        elif job_failed "parsec-canneal"; then
            log "ERROR: parsec-canneal FAILED!"
            exit 1
        fi
    else
        if job_failed "parsec-radix"; then
            log "ERROR: parsec-radix FAILED!"
            exit 1
        fi
    fi

    # --- Check if ALL 7 jobs are done ---
    ALL_DONE=true
    if [[ $SLOT_B_IDX -lt ${#SLOT_B_CHAIN[@]} ]]; then ALL_DONE=false; fi
    if [[ "$FREQMINE_LAUNCHED" == false ]] || ! job_succeeded "parsec-freqmine"; then ALL_DONE=false; fi
    if [[ "$RADIX_LAUNCHED" == false ]] || ! job_succeeded "parsec-radix"; then ALL_DONE=false; fi

    if [[ "$ALL_DONE" == true ]]; then
        break
    fi

    sleep "$CHECK_INTERVAL"
done

WAVE_END=$(date +%s)
TOTAL_TIME=$((WAVE_END - WAVE1_START))

log "ALL 7 BATCH JOBS COMPLETED"
log "Makespan: ${TOTAL_TIME} seconds"

kubectl get pods -o json > "$RESULTS_DIR/pods_${RUN_NUM}.json"
python3 get_time.py "$RESULTS_DIR/pods_${RUN_NUM}.json"