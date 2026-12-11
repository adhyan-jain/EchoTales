"""Turn a whole-chapter harness render into a Storyboard the packaged webtoon composer can letter.

Why: `run_autonomous_suite --chapter` draws its own panels (planned per block window), while the lettering, panel shapes
and layers live in the packaged director's Storyboard. This maps every storyboard panel onto the harness panel whose beat
covers its first source block, so each letter appears exactly once, then `echotales pages --storyboard <out> --images <dir>`
composes the pages. Text-only cards keep their own slot. No new rendering and no choice about what is drawn.

    python -m scripts.ceiling.chapter_pages --report <suite report> --chapter 1 --breakdowns-dir <w*.json dir> \
        --storyboard <chN.json> --images-out <panel version dir> --out-storyboard <derived.json>
"""

from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path
from typing import Any


def _beat_range(bd: dict[str, Any], beat_index: int) -> tuple[int, int]:
    beats = [b for b in bd.get("beats", []) if isinstance(b.get("block_from"), int) and isinstance(b.get("block_to"), int)]
    for b in beats:
        if int(b.get("beat_index", -1)) == beat_index:
            return b["block_from"], b["block_to"]
    # the planner may name a beat the window does not have: fall back to the whole window rather than drop the panel
    return min(b["block_from"] for b in beats), max(b["block_to"] for b in beats)


def _first_block(p: dict[str, Any], default: int = 0) -> int:
    return min(p["source_blocks"]) if p.get("source_blocks") else default


def _distance(block: int, rng: tuple[int, int]) -> int:
    return 0 if rng[0] <= block <= rng[1] else min(abs(block - rng[0]), abs(block - rng[1]))


def build_derived_storyboard(
    storyboard: dict[str, Any],
    harness_panels: list[dict[str, Any]],
    breakdowns: dict[str, dict[str, Any]],
    *,
    id_prefix: str,
) -> tuple[dict[str, Any], dict[str, str]]:
    """Return (derived storyboard dict, {derived panel_id: harness image path}); harness_panels are in render order."""
    sb_panels = storyboard["panels"]
    text_only = [p for p in sb_panels if p.get("shape") == "text_only"]
    art = [p for p in sb_panels if p.get("shape") != "text_only"]
    ranges = [_beat_range(breakdowns[h["scene_id"]], int(h.get("beat_index", 0))) for h in harness_panels]

    groups: dict[tuple[int, ...], list[dict[str, Any]]] = {}
    for p in art:
        blk = _first_block(p, 0)
        dist = [_distance(blk, r) for r in ranges]
        best = min(dist)
        cands = tuple(i for i, d in enumerate(dist) if d == best)
        groups.setdefault(cands, []).append(p)

    assigned: dict[int, list[dict[str, Any]]] = {i: [] for i in range(len(harness_panels))}
    for cands, plist in groups.items():
        plist.sort(key=lambda q: _first_block(q))
        for k, p in enumerate(plist):
            assigned[cands[min(len(cands) - 1, k * len(cands) // len(plist))]].append(p)

    derived: list[tuple[int, int, dict[str, Any]]] = []
    images: dict[str, str] = {}
    for i, h in enumerate(harness_panels):
        mine = assigned[i]
        # a harness panel no storyboard panel maps to still gets drawn; it borrows the nearest panel's layout, with no letters
        base = mine[0] if mine else min(art, key=lambda q: _distance(_first_block(q), ranges[i]))
        pid = f"{id_prefix}:h{i + 1:03d}"
        letters = [lt for q in mine for lt in q.get("letters", [])]
        blocks = sorted({b for q in mine for b in q.get("source_blocks", [])})
        d = {
            **base,
            "panel_id": pid,
            "letters": letters,
            "source_blocks": blocks,
            "visual": h.get("caption_summary") or base.get("visual", ""),
            "duration_s": round(sum(q.get("duration_s", 0.0) for q in mine), 3),
        }
        derived.append((blocks[0] if blocks else ranges[i][0], 1, d))
        images[pid] = h["path"]
    for p in text_only:
        derived.append((_first_block(p), 0, p))
    derived.sort(key=lambda t: (t[0], t[1]))
    return {**storyboard, "panels": [d for _, _, d in derived]}, images


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--report", required=True, help="autonomous_suite_report.json from run_autonomous_suite --chapter")
    ap.add_argument("--breakdowns-dir", required=True)
    ap.add_argument("--storyboard", required=True)
    ap.add_argument("--chapter", type=int, required=True)
    ap.add_argument("--images-out", required=True, help="panel version folder: gets <derived panel_id>.png and manifest.json")
    ap.add_argument("--out-storyboard", required=True)
    args = ap.parse_args(argv)

    job = json.loads(Path(args.report).read_text(encoding="utf-8"))[0]
    sb = json.loads(Path(args.storyboard).read_text(encoding="utf-8"))
    bds = {}
    for p in sorted(Path(args.breakdowns_dir).glob("w*.json")):
        bd = json.loads(p.read_text(encoding="utf-8"))
        bds[str(bd.get("scene_id"))] = bd
    derived, images = build_derived_storyboard(sb, job["panels"], bds, id_prefix=f"{sb['novel_id']}:{args.chapter}")
    out = Path(args.images_out)
    out.mkdir(parents=True, exist_ok=True)
    for pid, src in images.items():
        shutil.copyfile(src, out / f"{pid}.png")
    (out / "manifest.json").write_text(json.dumps(images, indent=1), encoding="utf-8")
    Path(args.out_storyboard).write_text(json.dumps(derived, indent=1, ensure_ascii=False), encoding="utf-8")
    n_letters_in = sum(len(p.get("letters", [])) for p in sb["panels"])
    n_letters_out = sum(len(p.get("letters", [])) for p in derived["panels"])
    print(f"harness panels {len(images)}, derived panels {len(derived['panels'])}, letters {n_letters_in} -> {n_letters_out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
