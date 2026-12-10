"""R034: RAM / VRAM / wallclock of the iteration-1/2 stages on P&P dev ch 1-20 (CPU).

`python scripts/eval/resources_new_stages.py` runs every stage in its own process with its peak RSS read from wait4 rusage (the figure `/usr/bin/time -v` reports; that binary is not installed here)
(peak RSS includes interpreter and imports, which is what a user pays) while polling `nvidia-smi` for GPU memory
owned by that pid; `... stage <name>` is the worker. Each worker runs on a scratch copy of the frozen dev DB
(data/scratch/replan/), never data/db/.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/eval"))
SRC = ROOT / "data/scratch/final/dev.db"
SCR = ROOT / "data/scratch/replan"
OUT = ROOT / "data/eval/replan/resources_new_stages.json"
NOVEL = "pride-and-prejudice"
STAGES = ["frame_segmentation", "event_extraction", "designation_typing", "continuity_proposer", "proposal_checker", "revelation_repair"]


def _copy(stage: str) -> Path:
    SCR.mkdir(parents=True, exist_ok=True)
    p = SCR / f"res_{stage}.db"
    for suf in ("", "-wal", "-shm"):
        Path(str(p) + suf).unlink(missing_ok=True)
    shutil.copy(SRC, p)
    return p


def worker(stage: str) -> None:
    from echotales.core.store import Store

    info: dict = {}
    if stage == "frame_segmentation":
        from echotales.pipeline.segment.detect import segment_chapter
        from echotales.pipeline.segment.frames import apply_frames

        st = Store(str(_copy(stage)))
        n = runs = 0
        for c in range(1, 21):
            ch = st.get_chapter(NOVEL, float(c))
            if ch:
                segs = apply_frames(ch, segment_chapter(ch))
                n += 1
                runs += sum(1 for s in segs if s.frame_type.value != "PRIMARY")
        info = {"chapters": n, "non_primary_segments": runs}
    elif stage == "event_extraction":
        from echotales.pipeline.knowledge.events import extract_events

        st = Store(str(_copy(stage)))
        rep = extract_events(NOVEL, st)
        info = {"events_written": rep.events}
    elif stage == "designation_typing":
        from echotales.pipeline.resolve.designations import fill_designation_types

        st = Store(str(_copy(stage)))
        rep = fill_designation_types(st, NOVEL)
        info = {"report": repr(rep)[:200]}
    elif stage == "continuity_proposer":
        from echotales.pipeline.resolve.continuity import propose_continuity

        st = Store(str(_copy(stage)))
        rep = propose_continuity(NOVEL, st, max_chapter=20)
        info = {"report": repr(rep)[:200]}
    elif stage == "proposal_checker":
        import hybrid_lib as hl
        from echotales.pipeline.anaphora import proposal_checker as pc

        st = Store(str(_copy(stage)))
        cache = hl.load_json(ROOT / "data/scratch/final/fcoref_dev_clusters.json")
        props, n_pron = pc.build_proposals(st, NOVEL, hl.fcoref_clusters_by_chapter(cache), chapters=[float(i) for i in range(1, 21)])
        info = {"proposals": len(props), "pronouns": n_pron, "note": "cached f-coref clusters; f-coref inference itself is timed in data/scratch/final/fcoref_dev_clusters.json"}
    elif stage == "revelation_repair":
        import repair_blackbox as rb

        cases = json.loads(rb.CASES.read_text())
        rows = [rb.run_case(c) for c in cases]
        info = {"cases": len(rows), "note": "60 in-memory black-box cases; dev DB holds no hypotheses, so no DB-scale repair exists to time"}
    print("WORKER_INFO " + json.dumps(info))


def _gpu_mb(pid: int) -> int:
    try:
        out = subprocess.run(["nvidia-smi", "--query-compute-apps=pid,used_memory", "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=10).stdout
    except Exception:
        return -1
    return max([int(b) for a, b in (ln.split(",") for ln in out.strip().splitlines() if "," in ln) if int(a) == pid] or [0])


def main() -> None:
    res: dict = {"split": "P&P dev ch1-20, CPU, ECHOTALES_LLM_MODE=stub", "host": "16 GB RAM laptop, RTX 4060 8 GB (not used)", "stages": {}}
    for stage in STAGES:
        peak_gpu = [0]
        import os
        import tempfile

        fo, fe = tempfile.TemporaryFile("w+"), tempfile.TemporaryFile("w+")
        t0 = time.perf_counter()
        proc = subprocess.Popen([sys.executable, __file__, "stage", stage], stdout=fo, stderr=fe, text=True,
                                env={**__import__("os").environ, "ECHOTALES_LLM_MODE": "stub", "CUDA_VISIBLE_DEVICES": ""})
        stop = threading.Event()

        def poll(p=proc, peak=peak_gpu, stop=stop):
            while not stop.is_set():
                peak[0] = max(peak[0], _gpu_mb(p.pid))
                time.sleep(0.5)

        th = threading.Thread(target=poll, daemon=True)
        th.start()
        _, status, ru = os.wait4(proc.pid, 0)  # per-child rusage: same ru_maxrss that GNU time -v reports (not installed here)
        proc.returncode = os.waitstatus_to_exitcode(status)
        secs = round(time.perf_counter() - t0, 1)
        stop.set()
        fo.seek(0)
        fe.seek(0)
        out, err = fo.read(), fe.read()
        rss = ru.ru_maxrss
        info = json.loads(out.split("WORKER_INFO ", 1)[1]) if "WORKER_INFO " in out else {}
        res["stages"][stage] = {"returncode": proc.returncode, "wallclock_s": secs, "peak_rss_mb": round(rss / 1024),
                                "peak_vram_mb_own_pid": peak_gpu[0], **info, **({"stderr_tail": err[-300:]} if proc.returncode else {})}
        print(stage, res["stages"][stage], flush=True)
    OUT.write_text(json.dumps(res, indent=1))


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "stage":
        worker(sys.argv[2])
    else:
        main()
