#!/usr/bin/env bash
set -Eeuo pipefail

# Usage: ./ploopy_benchmark.sh [duration_in_seconds]
DURATION="${1:-45}"

if [[ ! "$DURATION" =~ ^[1-9][0-9]*$ ]]; then
    echo "Duration must be a positive integer." >&2
    exit 1
fi

# Keep output consistent across machines/locales.
export LC_ALL=C

REQUIRED_COMMANDS=(pidstat mpstat xrandr ps lscpu)
for cmd in "${REQUIRED_COMMANDS[@]}"; do
    if ! command -v "$cmd" >/dev/null 2>&1; then
        echo "Missing command: $cmd" >&2
        if [[ "$cmd" == pidstat || "$cmd" == mpstat ]]; then
            echo "Install the sysstat package for pidstat and mpstat." >&2
        fi
        exit 1
    fi
done

if [[ ! -t 0 ]]; then
    echo "Run this script in an interactive terminal." >&2
    exit 1
fi

PID_FILE="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/ploopy.pid"
if [[ ! -r "$PID_FILE" ]]; then
    echo "Cannot read Ploopy PID file: $PID_FILE" >&2
    exit 1
fi
# check ✓

PLOOPY_PID="$(<"$PID_FILE")"
if [[ ! "$PLOOPY_PID" =~ ^[1-9][0-9]*$ ]] ||
    ! kill -0 "$PLOOPY_PID" 2>/dev/null; then
    echo "Ploopy process is not running (PID file contains: $PLOOPY_PID)." >&2
    exit 1
fi

# /proc/PID/stat field 22 is the process start time. Checking it as well as
# the PID protects against accidentally following a recycled PID.
proc_start_time() {
    local stat
    [[ -r "/proc/$1/stat" ]] || return 1
    IFS= read -r stat <"/proc/$1/stat"
    # Remove pid and parenthesized comm; the remainder starts at field 3.
    stat="${stat##*) }"
    awk '{print $20}' <<<"$stat"
}

PLOOPY_START_TIME="$(proc_start_time "$PLOOPY_PID")"
if [[ -z "$PLOOPY_START_TIME" ]]; then
    echo "Could not identify the Ploopy process." >&2
    exit 1
fi

OUTPUT_DIR="ploopy-benchmark-$(date +%Y%m%d-%H%M%S)"
if ! mkdir "$OUTPUT_DIR"; then
    echo "Could not create output directory: $OUTPUT_DIR" >&2
    exit 1
fi
REPORT="$OUTPUT_DIR/report.txt"

TESTS=(
    off_idle
    off_moving
    off_bypass
    on_idle
    on_moving
    on_bypass
)

PIDSTAT_PID=""
MPSTAT_PID=""

cleanup() {
    local status=$?
    trap - EXIT INT TERM

    for sampler_pid in "$PIDSTAT_PID" "$MPSTAT_PID"; do
        if [[ -n "$sampler_pid" ]] && kill -0 "$sampler_pid" 2>/dev/null; then
            kill "$sampler_pid" 2>/dev/null || true
        fi
    done

    for sampler_pid in "$PIDSTAT_PID" "$MPSTAT_PID"; do
        if [[ -n "$sampler_pid" ]]; then
            wait "$sampler_pid" 2>/dev/null || true
        fi
    done

    if ((status != 0)); then
        echo
        echo "Benchmark interrupted or failed. Partial results are in: $OUTPUT_DIR"
    fi
    exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

check_ploopy_process() {
    local current_start_time
    if ! kill -0 "$PLOOPY_PID" 2>/dev/null; then
        echo "Ploopy process $PLOOPY_PID is no longer running." >&2
        return 1
    fi

    current_start_time="$(proc_start_time "$PLOOPY_PID")" || {
        echo "Cannot read the Ploopy process information." >&2
        return 1
    }

    if [[ "$current_start_time" != "$PLOOPY_START_TIME" ]]; then
        echo "Ploopy PID changed identity; refusing to continue the benchmark." >&2
        return 1
    fi
}

instructions() {
    case "$1" in
    off_idle)
        cat <<'EOF'
MONITOR: SECONDARY OUTPUT DISABLED
PLOOPY: STATIONARY

Use your Qtile toggle_other_displays() shortcut to disable the
secondary display. Do not change displays with xrandr manually.

Do not move the Ploopy during the measurement.
EOF
        ;;
    off_moving)
        cat <<'EOF'
MONITOR: SECONDARY OUTPUT DISABLED
PLOOPY: MOVING - POINTER MODE

Keep the secondary display disabled.

Move the Ploopy at a steady, repeatable pace. Confirm that the
cursor moves normally. This exercises the transformed pointer path.
EOF
        ;;
    off_bypass)
        cat <<'EOF'
MONITOR: SECONDARY OUTPUT DISABLED
PLOOPY: MOVING - BYPASS MODE

Keep the secondary display disabled.

Move the Ploopy at a steady, repeatable pace. Confirm that the
cursor does NOT move and that movement produces scrolling. This
exercises the raw high-resolution scroll path, bypassing the
pointer acceleration calculation.
EOF
        ;;
    on_idle)
        cat <<'EOF'
MONITOR: SECONDARY OUTPUT ENABLED
PLOOPY: STATIONARY

Use your Qtile toggle_other_displays() shortcut to enable the
secondary display. Do not change displays with xrandr manually.

Do not move the Ploopy during the measurement.
EOF
        ;;
    on_moving)
        cat <<'EOF'
MONITOR: SECONDARY OUTPUT ENABLED
PLOOPY: MOVING - POINTER MODE

Keep the secondary display enabled.

Move the Ploopy at a steady, repeatable pace. Confirm that the
cursor moves normally. This exercises the transformed pointer path.
EOF
        ;;
    on_bypass)
        cat <<'EOF'
MONITOR: SECONDARY OUTPUT ENABLED
PLOOPY: MOVING - BYPASS MODE

Keep the secondary display enabled.

Move the Ploopy at a steady, repeatable pace. Confirm that the
cursor does NOT move and that movement produces scrolling. This
exercises the raw high-resolution scroll path.
EOF
        ;;
    esac
}

run_test() {
    local name="$1"
    local test_dir="$OUTPUT_DIR/$name"
    local pidstat_file="$test_dir/pidstat.txt"
    local mpstat_file="$test_dir/mpstat.txt"
    local start_time end_time

    mkdir -p "$test_dir"

    echo
    echo "=================================================="
    echo "TEST: $name"
    echo "=================================================="
    instructions "$name"
    echo
    echo "Controlled desktop environment:"
    echo "  Keep Qtile, Xorg, picom, the Ploopy service, Wacom service,"
    echo "  Kitty/tmux and MPD/rmpc in the same state for every test."
    echo "  Keep EasyEffects running in the same idle state (no audio)."
    echo "  Close Firefox, GIMP, Evolution and other unrelated applications."
    echo "  Avoid unrelated input and desktop activity during sampling."
    echo
    echo "Current X11 display configuration:"
    xrandr --query | tee "$test_dir/xrandr.txt"
    echo
    read -r -n 1 -s -p \
        "Prepare the conditions above, then press any key to start..."
    echo

    check_ploopy_process

    {
        echo "Test: $name"
        echo "Preparation completed: $(date --iso-8601=seconds)"
        echo "Ploopy PID: $PLOOPY_PID"
        echo "Ploopy command: $(ps -p "$PLOOPY_PID" -o args=)"
        echo
    } >"$test_dir/metadata.txt"

    echo
    echo "Sampling for ${DURATION} seconds."
    echo "Begin the required Ploopy movement when sampling starts,"
    echo "and keep it consistent until sampling finishes."
    echo

    start_time="$(date --iso-8601=seconds)"
    printf 'Sampling started: %s\n' "$start_time" >>"$test_dir/metadata.txt"

    # Start both measurements concurrently.
    pidstat -u -r -p "$PLOOPY_PID" 1 "$DURATION" \
        >"$pidstat_file" 2>&1 &
    PIDSTAT_PID=$!

    mpstat -P ALL 1 "$DURATION" \
        >"$mpstat_file" 2>&1 &
    MPSTAT_PID=$!

    wait "$PIDSTAT_PID"
    PIDSTAT_PID=""
    wait "$MPSTAT_PID"
    MPSTAT_PID=""

    end_time="$(date --iso-8601=seconds)"
    printf 'Sampling finished: %s\n' "$end_time" >>"$test_dir/metadata.txt"

    check_ploopy_process

    {
        echo
        echo "=================================================="
        echo "TEST: $name"
        echo "=================================================="
        echo
        cat "$test_dir/metadata.txt"
        echo
        echo "--- X11 display configuration ---"
        cat "$test_dir/xrandr.txt"
        echo
        echo "--- Ploopy process (pidstat) ---"
        cat "$pidstat_file"
        echo
        echo "--- System CPU, all CPUs (mpstat) ---"
        cat "$mpstat_file"
        echo
    } >>"$REPORT"

    echo "Finished: $name"
    echo "Results saved in: $test_dir"
}

{
    echo "Ploopy CPU benchmark"
    echo "Date: $(date --iso-8601=seconds)"
    echo "Duration per test: ${DURATION}s"
    echo "Ploopy PID: $PLOOPY_PID"
    echo "Ploopy command: $(ps -p "$PLOOPY_PID" -o args=)"
    echo "Ploopy process start-time ticks: $PLOOPY_START_TIME"
    echo
    echo "System:"
    uname -a
    echo
    lscpu
    echo
    echo "Test matrix:"
    printf '  %s\n' "${TESTS[@]}"
    echo
    echo "Notes:"
    echo "  'off' and 'on' refer to secondary-monitor state, not Ploopy state."
    echo "  Ploopy stays running with the same PID throughout the sequence."
    echo "  Each test compares an idle, transformed-pointer, or bypass path."
    echo
} >"$REPORT"

echo "Ploopy benchmark"
echo "Duration: ${DURATION}s per test"
echo "Ploopy PID: $PLOOPY_PID"
echo "Output: $OUTPUT_DIR"
echo
echo "Six tests: secondary monitor off/on x idle/pointer/bypass."
echo "Keep the Ploopy service running; do not restart it."
echo "Keep the desktop/application environment consistent."
echo

read -r -n 1 -s -p "Press any key to begin the test sequence..."
echo

for test in "${TESTS[@]}"; do
    run_test "$test"
done

echo
echo "=================================================="
echo "ALL TESTS COMPLETED"
echo "=================================================="
echo "Report: $REPORT"
echo "Individual measurements: $OUTPUT_DIR/"

