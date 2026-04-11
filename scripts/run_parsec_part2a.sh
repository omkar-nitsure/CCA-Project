#!/bin/bash

BENCHMARKS=(blackscholes canneal streamcluster freqmine barnes radix vips)
OUTPUT_DIR="../outputs/part2a/no-interference"
mkdir -p "$OUTPUT_DIR"

for BENCH in "${BENCHMARKS[@]}"; do
    echo "Starting benchmark: $BENCH"
    kubectl create -f "../parsec-benchmarks/part2a/parsec-${BENCH}.yaml"

    echo "Waiting for job parsec-${BENCH} to complete..."
    kubectl wait --for=condition=complete "job/parsec-${BENCH}" --timeout=600s

    echo "Fetching logs for $BENCH..."
    kubectl logs $(kubectl get pods --selector="job-name=parsec-${BENCH}" \
        --output=jsonpath='{.items[*].metadata.name}') > "${OUTPUT_DIR}/${BENCH}.txt"
    echo "Logs saved to ${OUTPUT_DIR}/${BENCH}.txt"

    kubectl delete job "parsec-${BENCH}"
    echo "Job parsec-${BENCH} deleted."
    echo "---"
done

echo "All benchmarks complete."
