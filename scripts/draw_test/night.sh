#!/bin/bash
set -Eeuo pipefail

dry_run=false
usage() { echo "usage: $0 LOG_FOLDER [--dry-run]" >&2; exit 2; }
[[ ${1:-} == --dry-run ]] && { dry_run=true; shift; }
[[ $# -ge 1 && $1 != -* ]] || usage
logs=$1
[[ $logs == /* ]] || logs=$PWD/$logs
shift
[[ ${1:-} == --dry-run ]] && { dry_run=true; shift; }
[[ $# -eq 0 ]] || usage

cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.."
export PYTHONPATH=$PWD/packages/core/src:$PWD/packages/pipeline/src PYTHONUNBUFFERED=1
main_checkout=$(python3 scripts/checkout_paths.py)
python=$main_checkout/.venv/bin/python
service=(systemctl --user show -p ActiveState --value echotales-sketches)
draw=(setsid systemd-run --user --scope -q -p MemorySwapMax=0 "$python" scripts/draw_test/draw.py)
sheet=("$python" scripts/draw_test/sheet.py)
memory=(nvidia-smi --query-gpu=memory.used --format=csv,noheader,nounits)
apps=(nvidia-smi --query-compute-apps=pid --format=csv,noheader)

if $dry_run; then
    printf '%s\n' "${service[*]}" "${memory[*]}" "${apps[*]}"
    printf '%s\n' "${draw[*]} --way all --scene ri1 --shot 9" "${draw[*]} --way all --scene orv1 --shot 8"
    for way in words people all; do printf '%s\n' "${draw[*]} --way $way"; done
    printf '%s\n' "${sheet[*]}"
    exit 0
fi

mkdir -p -- "$logs"
say() {
    local event="$*"
    printf '%s %s\n' "$(date +%FT%T)" "${event//$'\n'/ }" | tee -a "$logs/events.txt"
}
fail() { say "STOP: $*"; exit 1; }
trap 'fail "line $LINENO: $BASH_COMMAND"' ERR

wait_service() {
    local state
    say "waiting for echotales-sketches to finish"
    while true; do
        state=$("${service[@]}" 2>&1) || fail "checking echotales-sketches: $state"
        case $state in
            inactive|failed) say "echotales-sketches is $state"; return ;;
            active|activating|deactivating|reloading|refreshing) sleep 30 ;;
            *) fail "unexpected echotales-sketches state: $state" ;;
        esac
    done
}

wait_free() {
    local used ok=0
    say "waiting for four free-card checks"
    while (( ok < 4 )); do
        used=$("${memory[@]}" 2>&1) || fail "reading GPU memory: $used"
        [[ $used =~ ^[[:blank:]]*([0-9]+)[[:blank:]]*$ ]] || fail "unexpected GPU memory reading: $used"
        if (( 10#${BASH_REMATCH[1]} < 500 )); then (( ok += 1 )); else ok=0; fi
        if (( ok < 4 )); then sleep 30; fi
    done
    say "card free"
}

job=
stop_job() {
    [[ -n $job ]] || return 0
    # setsid gives this segment its own group, including the scoped draw and its workers.
    if kill -TERM -- "-$job" 2>/dev/null; then
        for (( i=0; i<5; i++ )); do
            kill -0 -- "-$job" 2>/dev/null || break
            sleep 1
        done
        if kill -0 -- "-$job" 2>/dev/null; then kill -KILL -- "-$job" 2>/dev/null || true; fi
    fi
    wait "$job" 2>/dev/null || true
    job=
}
trap stop_job EXIT

segment() {
    local name=$1 log pids pid pgid other guard rc
    shift
    while true; do
        wait_free
        log=$(mktemp "$logs/$name.XXXXXX.log")
        say "starting $name (log: $log)"
        "${draw[@]}" "$@" > "$log" 2>&1 &
        job=$!
        other=
        while kill -0 "$job" 2>/dev/null; do
            if ! kill -0 -- "-$job" 2>/dev/null; then sleep 1; continue; fi
            pids=$("${apps[@]}" 2>&1) || fail "checking GPU programs: $pids"
            for pid in $pids; do
                [[ $pid =~ ^[0-9]+$ ]] || fail "unexpected GPU process listing: $pids"
                pgid=$(ps -o pgid= -p "$pid") || continue
                if [[ ${pgid// /} != "$job" ]]; then other=$pid; break; fi
            done
            guard=$(grep -aE 'waiting for the GPU|GPU admission stopped' "$log" | tail -1) || true
            if [[ $guard == *'GPU admission stopped'* && $guard != *'GPU memory limit exceeded'* ]]; then
                fail "$name: $guard (log: $log)"
            fi
            if ! kill -0 "$job" 2>/dev/null; then other=; break; fi
            if [[ -n $other ]]; then
                say "$name interrupted by GPU process $other (log: $log)"
                stop_job
                break
            fi
            if [[ -n $guard ]]; then fail "$name: $guard; no other GPU program found (log: $log)"; fi
            sleep 3
        done
        [[ -n $other ]] && continue
        rc=0
        wait "$job" || rc=$?
        (( rc == 0 )) || fail "$name exited $rc: $(tail -n 3 "$log" | tr '\r\n' '  ') (log: $log)"
        job=
        say "$name finished (log: $log)"
        return
    done
}

wait_service
segment probe_ri1_9 --way all --scene ri1 --shot 9
segment probe_orv1_8 --way all --scene orv1 --shot 8
for way in words people all; do segment "$way" --way "$way"; done
log=$(mktemp "$logs/sheet.XXXXXX.log")
say "starting sheet (log: $log)"
"${sheet[@]}" > "$log" 2>&1 || fail "sheet exited $?: $(tail -n 3 "$log" | tr '\r\n' '  ') (log: $log)"
say "sheet finished (log: $log)"
say "ALL DONE"
