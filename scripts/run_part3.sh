#!/bin/bash

set -euo pipefail

YAML_DIR="${YAML_DIR:-../parsec-benchmarks/part3.1}"
RESULTS_DIR="${RESULTS_DIR:-../outputs/part3.1}"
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

kubectl create -f "$YAML_DIR/memcached.yaml"
kubectl expose pod some-memcached --name some-memcached-11211 \
    --type LoadBalancer --port 11211 --protocol TCP
sleep 60
MEMCACHED_IP=$(kubectl get pod some-memcached -o jsonpath='{.status.podIP}')
log "Memcached IP: $MEMCACHED_IP"
kubectl get nodes -o wide

read -rp "Start mcperf on client VMs, then press ENTER when ready: "

START_TIME=$(date +%s)
log "Launching: barnes (Slot A cores 1-4 node-a) | canneal (Slot B cores 5-7 node-a) | streamcluster (Slot C cores 0-3 node-b)"

kubectl create -f "$YAML_DIR/parsec-barnes.yaml"
kubectl create -f "$YAML_DIR/parsec-canneal.yaml"
kubectl create -f "$YAML_DIR/parsec-streamcluster.yaml"

SLOT_A_CHAIN=("parsec-barnes" "parsec-freqmine" "parsec-blackscholes")
SLOT_A_YAMLS=("" "parsec-freqmine.yaml" "parsec-blackscholes.yaml")
SLOT_A_IDX=0

SLOT_B_CHAIN=("parsec-canneal" "parsec-radix")
SLOT_B_YAMLS=("" "parsec-radix.yaml")
SLOT_B_IDX=0

SLOT_C_CHAIN=("parsec-streamcluster" "parsec-vips")
SLOT_C_YAMLS=("" "parsec-vips.yaml")
SLOT_C_IDX=0

while true; do

    if [[ $SLOT_A_IDX -lt $((${#SLOT_A_CHAIN[@]} - 1)) ]]; then
        cur="${SLOT_A_CHAIN[$SLOT_A_IDX]}"
        if job_succeeded "$cur"; then
            log "$cur DONE → Slot A advancing"
            SLOT_A_IDX=$((SLOT_A_IDX + 1))
            kubectl create -f "$YAML_DIR/${SLOT_A_YAMLS[$SLOT_A_IDX]}"
            log "Launched ${SLOT_A_CHAIN[$SLOT_A_IDX]} on Slot A (cores 1-4, node-a)"
        elif job_failed "$cur"; then
            log "ERROR: $cur FAILED!"; exit 1
        fi
    fi

    if [[ $SLOT_B_IDX -lt $((${#SLOT_B_CHAIN[@]} - 1)) ]]; then
        cur="${SLOT_B_CHAIN[$SLOT_B_IDX]}"
        if job_succeeded "$cur"; then
            log "$cur DONE → Slot B advancing"
            SLOT_B_IDX=$((SLOT_B_IDX + 1))
            kubectl create -f "$YAML_DIR/${SLOT_B_YAMLS[$SLOT_B_IDX]}"
            log "Launched ${SLOT_B_CHAIN[$SLOT_B_IDX]} on Slot B (cores 5-7, node-a)"
        elif job_failed "$cur"; then
            log "ERROR: $cur FAILED!"; exit 1
        fi
    fi

    if [[ $SLOT_C_IDX -lt $((${#SLOT_C_CHAIN[@]} - 1)) ]]; then
        cur="${SLOT_C_CHAIN[$SLOT_C_IDX]}"
        if job_succeeded "$cur"; then
            log "$cur DONE → Slot C advancing"
            SLOT_C_IDX=$((SLOT_C_IDX + 1))
            kubectl create -f "$YAML_DIR/${SLOT_C_YAMLS[$SLOT_C_IDX]}"
            log "Launched ${SLOT_C_CHAIN[$SLOT_C_IDX]} on Slot C (cores 0-3, node-b)"
        elif job_failed "$cur"; then
            log "ERROR: $cur FAILED!"; exit 1
        fi
    fi

    SLOT_A_DONE=false
    SLOT_B_DONE=false
    SLOT_C_DONE=false

    [[ $SLOT_A_IDX -eq $((${#SLOT_A_CHAIN[@]} - 1)) ]] && job_succeeded "${SLOT_A_CHAIN[$((${#SLOT_A_CHAIN[@]} - 1))]}" && SLOT_A_DONE=true
    [[ $SLOT_B_IDX -eq $((${#SLOT_B_CHAIN[@]} - 1)) ]] && job_succeeded "${SLOT_B_CHAIN[$((${#SLOT_B_CHAIN[@]} - 1))]}" && SLOT_B_DONE=true
    [[ $SLOT_C_IDX -eq $((${#SLOT_C_CHAIN[@]} - 1)) ]] && job_succeeded "${SLOT_C_CHAIN[$((${#SLOT_C_CHAIN[@]} - 1))]}" && SLOT_C_DONE=true

    if [[ "$SLOT_A_DONE" == true && "$SLOT_B_DONE" == true && "$SLOT_C_DONE" == true ]]; then
        break
    fi

    sleep "$CHECK_INTERVAL"
done

END_TIME=$(date +%s)
TOTAL_TIME=$((END_TIME - START_TIME))

log "ALL 7 BATCH JOBS COMPLETED"
log "Makespan: ${TOTAL_TIME} seconds"

kubectl get pods -o json > "$RESULTS_DIR/pods_${RUN_NUM}.json"
python3 get_time.py "$RESULTS_DIR/pods_${RUN_NUM}.json"