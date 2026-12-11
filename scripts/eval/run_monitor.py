"""Run one pipeline command and record its resource use.

Why: the 2026-11-22 e2e run took VRAM peaks from nvidia-smi by hand and the
pipeline's own RunReport/StageTiming only print to the console, so the
2026-12-11 end-to-end baseline (docs/results/E2E_BASELINE_2026-12.md) had no
saved time / VRAM / RAM / swap record per stage. This wraps a command, samples
the whole machine every few seconds (GPU memory is device-wide, which is what
matters on an 8 GB card shared with ollama), and writes one JSONL of samples
plus a summary JSON. It never changes what the command does.

Usage:
  python scripts/eval/run_monitor.py --label ri_run_ch1-3 --out data/eval/e2e_baseline_20261211/RI \
      -- echotales --db X run --novel reverend-insanity --chapters 1-3 --ner hybrid
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path


def _gpu() -> dict:
    try:
        out = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=memory.used,memory.total,utilization.gpu",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=10,
        ).stdout.strip()
        used, total, util = (int(x.strip()) for x in out.splitlines()[0].split(","))
        return {"vram_used_mib": used, "vram_total_mib": total, "gpu_util": util}
    except Exception:  # noqa: BLE001 - a missing GPU must not kill the run being measured
        return {}


def _mem() -> dict:
    info = {}
    for line in Path("/proc/meminfo").read_text().splitlines():
        key, val = line.split(":", 1)
        info[key] = int(val.split()[0])  # kB
    return {
        "ram_available_mib": info["MemAvailable"] // 1024,
        "ram_used_mib": (info["MemTotal"] - info["MemAvailable"]) // 1024,
        "swap_used_mib": (info["SwapTotal"] - info["SwapFree"]) // 1024,
    }


def _tree_rss_mib(pid: int) -> int:
    """RSS of the command and all its descendants (python + ollama runners it spawned are separate daemons)."""
    total = 0
    todo = [pid]
    seen = set()
    while todo:
        p = todo.pop()
        if p in seen:
            continue
        seen.add(p)
        try:
            for line in Path(f"/proc/{p}/status").read_text().splitlines():
                if line.startswith("VmRSS:"):
                    total += int(line.split()[1])
            children = Path(f"/proc/{p}/task/{p}/children").read_text().split()
            todo.extend(int(c) for c in children)
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            continue
    return total // 1024


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--label", required=True)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--interval", type=float, default=5.0)
    ap.add_argument("cmd", nargs=argparse.REMAINDER)
    args = ap.parse_args()
    cmd = args.cmd[1:] if args.cmd and args.cmd[0] == "--" else args.cmd
    if not cmd:
        ap.error("no command given")
    args.out.mkdir(parents=True, exist_ok=True)
    samples_path = args.out / f"{args.label}.monitor.jsonl"
    log_path = args.out / f"{args.label}.log"

    started = time.time()
    start_iso = datetime.now(timezone.utc).isoformat()
    peak = {"vram_used_mib": 0, "ram_used_mib": 0, "swap_used_mib": 0, "tree_rss_mib": 0}
    min_avail = None
    n = 0
    with open(log_path, "w") as log, open(samples_path, "w") as sf:
        proc = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT)
        while True:
            rc = proc.poll()
            s = {"t": round(time.time() - started, 1), **_gpu(), **_mem(), "tree_rss_mib": _tree_rss_mib(proc.pid)}
            sf.write(json.dumps(s) + "\n")
            sf.flush()
            n += 1
            for k in peak:
                if k in s:
                    peak[k] = max(peak[k], s[k])
            avail = s.get("ram_available_mib")
            if avail is not None:
                min_avail = avail if min_avail is None else min(min_avail, avail)
            if rc is not None:
                break
            time.sleep(args.interval)
    wall = time.time() - started
    summary = {
        "label": args.label,
        "cmd": cmd,
        "started_utc": start_iso,
        "wall_s": round(wall, 1),
        "returncode": rc,
        "oom_suspected": rc in (-9, 137),
        "samples": n,
        "interval_s": args.interval,
        "peak": peak,
        "min_ram_available_mib": min_avail,
        "note": "vram is device-wide (includes ollama runners); tree_rss excludes the ollama daemon",
    }
    (args.out / f"{args.label}.summary.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary))
    return rc or 0


if __name__ == "__main__":
    sys.exit(main())
