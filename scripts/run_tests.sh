#!/usr/bin/env bash
# Launches AgentPilot in test mode: boots normally, auto-triggers
# Main.run_tests() after the event loop is up, then exits with the
# accumulated failure count from the controller test scaffolds.
#
# Usage:
#   ./run_tests.sh                  # run the full suite, tee output to run_tests.log
#   ./run_tests.sh chat models      # run only the listed pages (others skipped)
#   ./run_tests.sh fields main_test # run only the listed suites
#   ./run_tests.sh master_test      # run only the generic tests of master_test.py
#   ./run_tests.sh --tail           # tail the existing logfile
#   ./run_tests.sh --kill           # kill any running instance started by this script
#   AP_GDB=1 ./run_tests.sh         # also log native stacks if the app crashes
#
# A suite is a module type with a scaffold (e.g. pages, fields, widgets),
# media_previews or main_test. Any other name is a page, matched
# case-insensitively against page module filenames, else a generic test,
# matched against the stems of files under tests/ and test names (without
# the `test_` prefix).

set -u
set -o pipefail

cd "$(dirname "$0")/.."

LOG_FILE="run_tests.log"
PID_FILE="run_tests.pid"

case "${1:-}" in
    --tail)
        exec tail -n 200 -f "$LOG_FILE"
        ;;
    --kill)
        if [[ -f "$PID_FILE" ]]; then
            pid="$(cat "$PID_FILE")"
            if kill -0 "$pid" 2>/dev/null; then
                kill "$pid" && echo "killed $pid"
            else
                echo "no live process for pid $pid"
            fi
            rm -f "$PID_FILE"
        else
            echo "no $PID_FILE"
        fi
        exit 0
        ;;
esac

export PYTHONUNBUFFERED=1
export PYTHONPATH="$PWD/src${PYTHONPATH:+:$PYTHONPATH}"
export AP_RUN_TESTS=1

# Any positional args are suite or page names to restrict the run to. They're
# forwarded to the app as `--only ...`; when set, nothing else is tested.
PAGE_ARGS=()
if [[ $# -gt 0 ]]; then
    PAGE_ARGS=(--only "$@")
    echo "Restricting tests to: $*"
fi

: > "$LOG_FILE"

# A backgrounded app does not receive the terminal's Ctrl+C/Ctrl+Z, and Qt
# ignores SIGINT. Trapping these signals lets us tear the app down instead of
# leaving it orphaned (Ctrl+C) or suspended-but-visible (Ctrl+Z).
cleanup() {
    trap - INT TERM TSTP HUP EXIT
    if [[ -n "${APP_PID:-}" ]] && kill -0 "$APP_PID" 2>/dev/null; then
        # SIGCONT first: a Ctrl+Z-suspended process ignores SIGTERM until resumed.
        kill -CONT "$APP_PID" 2>/dev/null
        kill -TERM "$APP_PID" 2>/dev/null
        for _ in $(seq 1 15); do
            kill -0 "$APP_PID" 2>/dev/null || break
            sleep 0.2
        done
        kill -0 "$APP_PID" 2>/dev/null && kill -KILL "$APP_PID" 2>/dev/null
    fi
    rm -f "$PID_FILE"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
trap 'exit 148' TSTP
trap 'exit 129' HUP

# AP_GDB=1 runs the app under gdb, which logs the native stack of every
# thread when it crashes, before Python's own crash dump.
LAUNCH=(python)
if [[ -n "${AP_GDB:-}" ]]; then
    LAUNCH=(
        gdb -q -batch -return-child-result
        -ex "handle SIGPIPE nostop noprint pass" -ex run
        -ex "python gdb.selected_inferior().pid and (gdb.execute('thread apply all bt'), gdb.execute('continue'))"
        --args python
    )
fi

# Process substitution (not a pipe) so $! is the python PID, not tee's.
poetry run "${LAUNCH[@]}" src/__main__.py "${PAGE_ARGS[@]}" > >(tee "$LOG_FILE") 2>&1 &
APP_PID=$!
echo $APP_PID > "$PID_FILE"
wait "$APP_PID"
EXIT_CODE=$?
exit $EXIT_CODE
