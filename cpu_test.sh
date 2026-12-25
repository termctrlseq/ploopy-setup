#!/usr/bin/env bash

set -euo pipefail

DURATION=${1:-45}
PLOOPY_PID=${2:?Usage: $0 [duration] PLOOPY_PID}
LABEL=${3:-test}

TIMESTAMP=$(date +%Y%m%d_%H%M%S)
LOG="cpu_${TIMESTAMP}_${LABEL}.log"

{
    echo "=== SYSTEM INFORMATION ==="
    date
    uname -r
    lscpu | grep -E 'Model name|CPU\(s\)|MHz'
    echo

    echo "=== INITIAL STATE ==="
    uptime
    free -h
    echo

    echo "=== PROCESS SNAPSHOT ==="
    ps -p "$PLOOPY_PID" -o pid,comm,%cpu,%mem,etime
    echo

    echo "=== PER-PROCESS CPU AND MEMORY ==="
    pidstat -u -r -p "$PLOOPY_PID" 1 "$DURATION"
    echo

    echo "=== PER-CORE CPU UTILIZATION ==="
    mpstat -P ALL 1 "$DURATION"
    echo

    echo "=== FINAL STATE ==="
    uptime
    free -h

} 2>&1 | tee "$LOG"

echo "Results saved to: $LOG"

