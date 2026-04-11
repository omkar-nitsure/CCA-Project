#!/bin/bash

#   node-a-8core (e2-standard-8, 32GB):
#     memcached = cores 0-1
#     Slot A (cores 2-4): canneal -n 3 (~174s)
#     Slot B (cores 5-7): barnes -n 2 → blackscholes -n 3 → vips -n 3 → radix -n 2 (~190s)
#   node-b-4core (n2d-highcpu-4, 4GB):
#     Slot C (cores 0-3): streamcluster -n 4 (~142s) → freqmine -n 4 (~96s) = ~238s

set -euo pipefail

YAML_DIR="../parsec-benchmarks/part3"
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

wait_for_job() {
    local job_name="$1"
    log "Waiting for $job_name..."
    while true; do
        if job_succeeded "$job_name"; then
            log "$job_name COMPLETED."
            return 0
        fi
        if job_failed "$job_name"; then
            log "ERROR: $job_name FAILED!"
            return 1
        fi
        sleep "$CHECK_INTERVAL"
    done
}

wait_for_any_job() {
    local jobs=("$@")
    while true; do
        for job in "${jobs[@]}"; do
            if job_succeeded "$job"; then
                echo "$job"
                return 0
            fi
            if job_failed "$job"; then
                echo "$job"
                return 1
            fi
        done
        sleep "$CHECK_INTERVAL"
    done
}

mkdir -p "$RESULTS_DIR"

# memchached deployed first
kubectl create -f "$YAML_DIR/memcached.yaml"

# exposing service
kubectl expose pod some-memcached --name some-memcached-11211 \
    --type LoadBalancer --port 11211 --protocol TCP

sleep 60

# extract MEMCACHED_IP
MEMCACHED_IP=$(kubectl get pod some-memcached -o jsonpath='{.status.podIP}')
log "Memcached Pod IP (for mcperf -s): $MEMCACHED_IP"

# node IPs for memcached
kubectl get nodes -o wide

read -rp "ENTER when client ready :)"

WAVE1_START=$(date +%s)

kubectl create -f "$YAML_DIR/parsec-canneal.yaml"
kubectl create -f "$YAML_DIR/parsec-barnes.yaml"
kubectl create -f "$YAML_DIR/parsec-streamcluster.yaml"


SLOT_B_CHAIN=("parsec-barnes" "parsec-blackscholes" "parsec-vips" "parsec-radix")
SLOT_B_YAMLS=("" "parsec-blackscholes.yaml" "parsec-vips.yaml" "parsec-radix.yaml")
SLOT_B_IDX=0

FREQMINE_LAUNCHED=false

while true; do
    if [[ $SLOT_B_IDX -lt ${#SLOT_B_CHAIN[@]} ]]; then
        current_b="${SLOT_B_CHAIN[$SLOT_B_IDX]}"
        if job_succeeded "$current_b"; then
            log "$current_b COMPLETED."
            SLOT_B_IDX=$((SLOT_B_IDX + 1))
            if [[ $SLOT_B_IDX -lt ${#SLOT_B_CHAIN[@]} ]]; then
                kubectl create -f "$YAML_DIR/${SLOT_B_YAMLS[$SLOT_B_IDX]}"
                log "Launched ${SLOT_B_CHAIN[$SLOT_B_IDX]} on Slot B"
            fi
        elif job_failed "$current_b"; then
            log "ERROR: $current_b FAILED!"
            exit 1
        fi
    fi

    if [[ "$FREQMINE_LAUNCHED" == false ]]; then
        if job_succeeded "parsec-streamcluster"; then
            log "parsec-streamcluster COMPLETED."
            kubectl create -f "$YAML_DIR/parsec-freqmine.yaml"
            FREQMINE_LAUNCHED=true
            log "Launched parsec-freqmine on Slot C"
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

    if job_failed "parsec-canneal"; then
        log "ERROR: parsec-canneal FAILED!"
        exit 1
    fi

    ALL_DONE=true
    if ! job_succeeded "parsec-canneal"; then ALL_DONE=false; fi
    if [[ $SLOT_B_IDX -lt ${#SLOT_B_CHAIN[@]} ]]; then ALL_DONE=false; fi
    if [[ "$FREQMINE_LAUNCHED" == false ]] || ! job_succeeded "parsec-freqmine"; then ALL_DONE=false; fi

    if [[ "$ALL_DONE" == true ]]; then
        break
    fi

    sleep "$CHECK_INTERVAL"
done

WAVE_END=$(date +%s)
TOTAL_TIME=$((WAVE_END - WAVE1_START))

log "ALL 7 BATCH JOBS COMPLETED"
log "makespan: ${TOTAL_TIME} seconds"

kubectl get pods -o json > "$RESULTS_DIR/pods_${RUN_NUM}.json"
python3 get_time.py "$RESULTS_DIR/pods_${RUN_NUM}.json"