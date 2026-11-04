#!/bin/bash

set -euo pipefail

BENCHMARKS=(blackscholes canneal streamcluster freqmine barnes radix vips)
THREADS=(1 2 4 8)
YAML_DIR="../parsec-benchmarks/part2b"
OUTPUT_BASE="../outputs/part2b"

for BENCH in "${BENCHMARKS[@]}"; do
    for N in "${THREADS[@]}"; do
        echo "=============================="
        echo "Benchmark: $BENCH | Threads: $N"
        echo "=============================="

        OUTPUT_DIR="${OUTPUT_BASE}/${BENCH}/${N}"
        mkdir -p "$OUTPUT_DIR"

        # Patch the -n parameter in a temp YAML and apply it
        TMPFILE=$(mktemp /tmp/parsec-XXXXXX.yaml)
        sed -E "s/-n [0-9]+/-n ${N}/g" "${YAML_DIR}/parsec-${BENCH}.yaml" > "$TMPFILE"

        kubectl create -f "$TMPFILE"
        rm -f "$TMPFILE"

        echo "Waiting for job parsec-${BENCH} to complete..."
        kubectl wait --for=condition=complete "job/parsec-${BENCH}" --timeout=1200s

        POD=$(kubectl get pods --selector="job-name=parsec-${BENCH}" \
            --output=jsonpath='{.items[0].metadata.name}')
        kubectl logs "$POD" > "${OUTPUT_DIR}/output.txt"
        echo "Logs saved to ${OUTPUT_DIR}/output.txt"

        kubectl delete job "parsec-${BENCH}"
        echo "Job parsec-${BENCH} deleted."
        echo ""
    done
done

echo "All Part 2b experiments complete."
