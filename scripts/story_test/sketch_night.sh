#!/usr/bin/env bash
set -euo pipefail

dry_run=false
if [[ ${1:-} == --dry-run ]]; then dry_run=true; shift; fi
if [[ ${2:-} == --dry-run ]]; then dry_run=true; set -- "$1"; fi
if (( $# != 1 )); then
    echo "Usage: $0 [--dry-run] LOG_FOLDER" >&2
    exit 2
fi
main_checkout=$(python3 "$(dirname -- "${BASH_SOURCE[0]}")/../checkout_paths.py")
command=(env PYTHONPATH=packages/core/src:packages/pipeline/src
    systemd-run --user --scope -q -p MemorySwapMax=0
    "$main_checkout/.venv/bin/python" scripts/story_test/sketch.py)
plans=(ri1.director ri47.director orv3.director lotm3.director lotm5.director)
if $dry_run; then
    printf '%q ' "${command[@]}" --redraws; printf '\n'
    printf '%q ' "${command[@]}" "${plans[@]}"; printf '\n'
    exit 0
fi

mkdir -p -- "$1"
logs=$(cd -- "$1" && pwd)
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.."
log() { printf '%s %s\n' "$(date -Is)" "$*" >> "$logs/events.txt"; }

wait_for_gpu() {
    local streak=0
    log 'Waiting for four consecutive GPU checks below 500 MiB'
    while (( streak < 4 )); do
        if nvidia-smi --query-gpu=memory.used --format=csv,noheader,nounits |
            awk 'NF != 1 || $1 !~ /^[0-9]+$/ || $1 >= 500 {bad=1} END {exit (bad || !NR)}'; then
            streak=$((streak + 1))
        else
            streak=0
        fi
        if (( streak < 4 )); then sleep 30; fi
    done
}

run_step() {
    local step=$1 retries=0 status
    shift
    while :; do
        log "$step attempt $((retries + 1))"
        if "${command[@]}" "$@" >> "$logs/$step.log" 2>&1; then return 0; else status=$?; fi
        log "$step exited $status (see $step.log)"
        if (( retries == 5 )); then return "$status"; fi
        retries=$((retries + 1))
        wait_for_gpu
    done
}

log 'Waiting for echotales-test2'
while [[ $(systemctl --user is-active echotales-test2) =~ ^(active|activating)$ ]]; do sleep 30; done
wait_for_gpu
run_step redraws --redraws
run_step director "${plans[@]}"
log 'ALL DONE'
