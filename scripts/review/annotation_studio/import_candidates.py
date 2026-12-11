"""Import machine-drafted annotations as `machine_candidate` records in a candidates file.

The candidates file (`<novel>-candidates.jsonl`) sits beside the human workspace but is never merged
into it: a record only enters the workspace through the Studio's approve/correct action, which stamps
the reviewer. Nothing is dropped silently; every input line is counted in the printed report.

Accepted input lines (JSONL):
  * Studio layer rows: {"layer": "mentions"|"claims"|..., <the layer's workspace fields>,
    "evidence_quote", "evidence_start", "evidence_end", "chapter" (or story_chapter/query_chapter),
    optional "model_id"/"prompt_hash"/"run_id"}
  * GoldMention rows (the existing `data/gold/*.jsonl` drafts): surface+offset are the evidence.

Usage:
    python3 scripts/review/annotation_studio/import_candidates.py --novel reverend-insanity \
        --candidates drafts.jsonl [--db data/db/reverend-insanity.db] [--out-dir data/scratch/...]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

from echotales.pipeline.eval.annotation_records import (
    LAYERS,
    STATUS_MACHINE,
    is_human,
    load_workspace_data,
    machine_provenance,
    read_candidates,
    supersedes_path,
    write_candidates,
)

_CHAPTER_KEYS = ("chapter", "story_chapter", "query_chapter")


def _chapter(row: dict[str, Any]) -> float | None:
    for k in _CHAPTER_KEYS:
        if row.get(k) not in (None, ""):
            return float(row[k])
    return None


def _from_gold_mention(row: dict[str, Any], line_no: int, run_id: str) -> dict[str, Any]:
    surface = str(row["surface"])
    off = int(row["offset"])
    note = str(row.get("note", ""))
    return {
        "layer": "mentions",
        "chapter": float(row["chapter"]),
        "offset": off,
        "surface": surface,
        "kind": row.get("kind", "character"),
        "alias_type": row.get("alias_type", "RIGID_NAME"),
        "identity": row.get("identity", ""),
        "mention_category": row.get("mention_category", ""),
        "note": note,
        "evidence_quote": surface,
        "evidence_start": off,
        "evidence_end": off + len(surface),
        "_model_id": str(row.get("drafted_by") or "unknown"),
        "_run_id": run_id,
    }


def _cand_id(rec: dict[str, Any]) -> str:
    """Content hash so re-importing the same draft is idempotent and keeps its review state."""
    key = {k: v for k, v in rec.items() if k not in ("cand_id", "status", "machine_provenance", "evidence_ok", "review")}
    return "cand-" + hashlib.sha1(json.dumps(key, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:12]


def check_evidence(rec: dict[str, Any], story: dict[float, str] | None) -> bool | None:
    """True/False when checkable, None when no source text is available to compare against."""
    quote, start, end = rec.get("evidence_quote"), rec.get("evidence_start"), rec.get("evidence_end")
    ch = rec.get("evidence_chapter", _chapter(rec))
    if not quote or start is None or end is None or ch is None:
        return False
    if story is None or float(ch) not in story:
        return None
    return story[float(ch)][int(start) : int(end)] == quote


def import_rows(
    lines: list[str],
    novel_id: str,
    out_dir: Path,
    story_lookup: Any | None = None,
    run_id: str = "import",
    candidate_set: str = "",
    extra_provenance: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Append new candidates; `story_lookup(chapter) -> story_text|None`. Returns the report.

    `candidate_set` routes the rows to `<novel>-candidates.<set>.jsonl` (the base file stays untouched);
    `extra_provenance` (e.g. the source zip sha256) is stamped into every row's machine_provenance.
    A mention the owner already human-verified at the same (chapter, offset, surface) is skipped, so a
    re-import can never put a second, machine copy next to a reviewed human record.
    """
    existing = read_candidates(out_dir, novel_id)
    seen = {r["cand_id"] for r in existing}
    ws = load_workspace_data(out_dir, novel_id) or {}
    human_mentions = {
        (float(m["chapter"]), int(m["offset"]), m.get("surface")) for m in ws.get("mentions") or [] if is_human(m)
    }
    parsed: list[dict[str, Any]] = []
    cache: dict[float, str | None] = {}
    report: Counter[str] = Counter()
    by_layer: Counter[str] = Counter()
    problems: list[str] = []
    new: list[dict[str, Any]] = []
    for n, line in enumerate(lines, 1):
        if not line.strip():
            continue
        report["lines"] += 1
        try:
            row = json.loads(line)
            if "layer" not in row and "surface" in row and "offset" in row:
                row = _from_gold_mention(row, n, run_id)
            layer = row.get("layer")
            if layer not in LAYERS:
                raise ValueError(f"unknown or missing layer {layer!r}")
        except (ValueError, KeyError, TypeError) as exc:
            report["malformed"] += 1
            problems.append(f"line {n}: {exc}")
            continue
        parsed.append(row)
    # Same chapter+offset appearing twice trips the adapter's duplicate_key error; flag, never delete.
    dup_count = Counter(
        (float(r["chapter"]), int(r["offset"])) for r in parsed if r["layer"] == "mentions"
    )
    for row in parsed:
        layer = row["layer"]
        if layer == "mentions":
            key = (float(row["chapter"]), int(row["offset"]))
            if (*key, row.get("surface")) in human_mentions:
                report["already_human"] += 1
                continue
            if dup_count[key] > 1:
                row["duplicate_key"] = f"{key[0]:g}:{key[1]}"
                row["duplicate_count"] = dup_count[key]
                report["duplicate_flagged"] += 1
        if candidate_set:
            row["candidate_set"] = candidate_set
        if isinstance(row.get("chapter"), int):
            row["chapter"] = float(row["chapter"])
        model_id = row.pop("_model_id", "") or row.pop("model_id", "")
        row.pop("model_id", None)
        prompt_hash = str(row.pop("prompt_hash", ""))
        run = row.pop("_run_id", "") or row.pop("run_id", "")
        row.pop("run_id", None)
        mp = row.pop("machine_provenance", None) or machine_provenance(
            str(model_id or "unknown"), prompt_hash, str(run or run_id),
            **({"import_run_id": run_id, **extra_provenance} if extra_provenance else {}),
        )
        row["machine_provenance"] = mp
        row["status"] = STATUS_MACHINE
        story = None
        ch = row.get("evidence_chapter", _chapter(row))
        if story_lookup is not None and ch is not None:
            fch = float(ch)
            if fch not in cache:
                cache[fch] = story_lookup(fch)
            story = {fch: cache[fch]} if cache[fch] is not None else None
        row["evidence_ok"] = check_evidence(row, story)
        row["cand_id"] = _cand_id(row)
        row.setdefault("id", row["cand_id"])
        if row["cand_id"] in seen:
            report["already_present"] += 1
            continue
        seen.add(row["cand_id"])
        new.append(row)
        by_layer[layer] += 1
        report[f"evidence_{row['evidence_ok']}"] += 1
    if new:
        write_candidates(out_dir, novel_id, existing + new)
    return {
        "imported": len(new),
        "by_layer": dict(by_layer),
        "lines": report["lines"],
        "malformed": report["malformed"],
        "already_present": report["already_present"],
        "already_human_skipped": report["already_human"],
        "duplicate_flagged": report["duplicate_flagged"],
        "evidence_ok_true": report["evidence_True"],
        "evidence_ok_false": report["evidence_False"],
        "evidence_unverifiable": report["evidence_None"],
        "problems": problems[:20],
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--novel", required=True)
    ap.add_argument("--candidates", required=True, type=Path)
    ap.add_argument("--db", type=Path, default=None, help="Store DB for evidence checks (default data/db/<novel>.db)")
    ap.add_argument("--out-dir", type=Path, default=Path("data/gold/ri_studio"))
    ap.add_argument("--run-id", default="")
    ap.add_argument("--candidate-set", default="", help="write to <novel>-candidates.<set>.jsonl, leaving the base file alone")
    ap.add_argument("--source-sha256", default="", help="sha256 of the source archive, stamped into provenance")
    ap.add_argument("--supersede-chapters", default="", help="LO-HI: hide base-file candidates in this chapter range")
    args = ap.parse_args(argv)

    db = args.db or Path("data/db") / f"{args.novel}.db"
    store = None
    lookup = None
    if db.exists():
        from echotales.core.store import Store

        store = Store(db)

        def lookup(ch: float) -> str | None:
            c = store.get_chapter(args.novel, ch)
            return c.story_text if c else None

    try:
        rep = import_rows(
            args.candidates.read_text(encoding="utf-8").splitlines(),
            args.novel, args.out_dir, lookup, args.run_id or args.candidates.stem,
            candidate_set=args.candidate_set,
            extra_provenance={"source_zip_sha256": args.source_sha256} if args.source_sha256 else None,
        )
        if args.supersede_chapters:
            lo, hi = (float(x) for x in args.supersede_chapters.split("-"))
            sp = supersedes_path(args.out_dir, args.novel)
            cur = json.loads(sp.read_text()) if sp.exists() else []
            entry = {"set": args.candidate_set, "chapter_min": lo, "chapter_max": hi}
            if entry not in cur:
                sp.write_text(json.dumps([*cur, entry], indent=1) + "\n", encoding="utf-8")
    finally:
        if store is not None:
            store.close()
    if lookup is None:
        rep["note"] = f"no Store DB at {db}: evidence not verified"
    print(json.dumps(rep, indent=2, ensure_ascii=False))
    return 0 if not rep["malformed"] else 1


if __name__ == "__main__":
    sys.exit(main())
