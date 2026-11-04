#!/bin/bash

RESULTS_DIR="results_$(date +%Y%m%d_%H%M%S)"
mkdir -p "$RESULTS_DIR"
echo "Saving results to: $RESULTS_DIR"

for i in 1 2 3; do
    echo "Running experiment $i of 3..."
    ./mcperf -s 100.96.3.2 -a 10.0.16.3 --noload -T 8 -C 8 -D 4 -Q 1000 -c 8 -t 5 -w 2 --scan 5000:80000:5000 \
        > "$RESULTS_DIR/run_${i}.txt" 2>&1
    echo "Run $i complete. Output saved to $RESULTS_DIR/run_${i}.txt"
    if [ "$i" -lt 3 ]; then
        echo "Sleeping 60 seconds before next run..."
        sleep 60
    fi
done

echo "All experiments done."
