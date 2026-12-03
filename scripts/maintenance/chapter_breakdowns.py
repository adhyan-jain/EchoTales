"""Generate scene breakdowns for a whole chapter, one per block window, for the autonomous panel suite.

Why: the suite's LotM job used a single hand-gold scene (blocks 0-~20), so "the chapter" meant 8 panels of its
opening. Windows of ~12 blocks cover every block; the suite then plans panels per window.

Run with the GPU free (it loads ministral-3:8b through ollama):
    python -m scripts.maintenance.chapter_breakdowns --db data/db/lord-of-the-mysteries.db \
        --novel lord-of-the-mysteries --chapter 1 --out data/scratch/ceiling/chapter_bd/lotm_ch01
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from echotales.pipeline.knowledge.breakdown.context_pack import (
    build_context_pack,
    open_readonly_store,
)
from echotales.pipeline.knowledge.breakdown.generator import (
    LocalBreakdownClient,
    generate_scene_breakdown,
)


def windows(n_blocks: int, size: int) -> list[tuple[int, int]]:
    """Inclusive (from, to) block windows; a tiny tail is merged into the previous window, not stranded."""
    out = [(s, min(n_blocks - 1, s + size - 1)) for s in range(0, n_blocks, size)]
    if len(out) > 1 and out[-1][1] - out[-1][0] + 1 < size // 3:
        out[-2] = (out[-2][0], out[-1][1])
        out.pop()
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", required=True)
    ap.add_argument("--novel", required=True)
    ap.add_argument("--chapter", type=float, required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--window", type=int, default=12)
    ap.add_argument("--model", default="ministral-3:8b")
    args = ap.parse_args()

    store = open_readonly_store(args.db)
    ch = store.get_chapter(args.novel, args.chapter)
    if ch is None:
        raise SystemExit(f"chapter {args.chapter} not found for {args.novel}")
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    client = LocalBreakdownClient(model=args.model)
    summary = ""
    for i, (a, b) in enumerate(windows(len(ch.blocks), args.window), 1):
        path = out / f"w{i:02d}.json"
        if path.exists():
            continue
        pack = build_context_pack(
            store, args.novel, args.chapter, f"w{i:02d}", a, b, previous_scene_summary=summary
        )
        bd, _ = generate_scene_breakdown(pack, client, num_samples=1, adaptive=False)
        path.write_text(json.dumps(bd.model_dump(mode="json"), indent=1, ensure_ascii=False), encoding="utf-8")
        summary = f"Blocks {a}-{b} covered; {len(bd.beats)} beats."
        print(f"[chapter_breakdowns] {path} blocks {a}-{b} beats={len(bd.beats)}", flush=True)


if __name__ == "__main__":
    main()
