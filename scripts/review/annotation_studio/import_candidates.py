"""Import machine-drafted annotations as `machine_candidate` records in a candidates file.

The candidates file (`<novel>-candidates.jsonl`) sits beside the human workspace but is never merged
into it: a record only enters the workspace through the Studio's approve/correct action, which stamps
the reviewer. Nothing is dropped silently; every input line is counted in the printed report.

Accepted input lines (JSONL):
  * Studio layer rows: {"layer": "mentions"|"claims"|..., <the layer's workspace fields>,
    "evidence_quote", "evidence_start", "evidence_end", "chapter" (or story_chapter/query_chapter),
    optional "model_id"/"prompt_hash"/"run_id"}
  * GoldMention rows (the existing `data/gold/*.jsonl` drafts): surface+offset are the evidence.

  * `--reader-silver`: the Claude-drafted reader silver (`data/gold/reader/<novel>-chNN.json`), converted by
    `reader_silver_rows` into candidate_set `reader_silver` rows (see that function for the layer mapping).

Usage:
    python3 scripts/review/annotation_studio/import_candidates.py --novel reverend-insanity \
        --candidates drafts.jsonl [--db data/db/reverend-insanity.db] [--out-dir data/scratch/...]
    python3 scripts/review/annotation_studio/import_candidates.py --novel reverend-insanity \
        --reader-silver data/gold/reader --candidate-set reader_silver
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
from echotales.pipeline.reader.quotes import QUOTE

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


READER_SILVER_MODEL = "claude-in-session-silver"
_ANON = "_anon"


def reader_silver_rows(
    path: Path,
    story_blocks: Any,
    candidate_set: str = "reader_silver",
) -> tuple[list[dict[str, Any]], list[str]]:
    """Convert one reader-silver chapter file into Studio candidate rows; returns (rows, skipped reasons).

    `story_blocks(chapter) -> [(block_index, text), ...] | None` lists the story-content blocks, whose
    two-newline join is the `story_text` every Studio offset is measured against. Mapping:
      characters -> `characters` (evidence = first occurrence of the name or an alias)
      appearance -> `claims`, category appearance_canon (evidence = the drafted quote, located in the text)
      lines ("block.q:speaker") -> `speakers` over the quote span (speaker "" when unnamed). Never `mentions`:
        a whole quoted sentence filed as a character mention would export as a confirmed GoldMention on approval.
    A row whose evidence cannot be located in the chapter text is skipped and named, never kept unchecked:
    the quote comes from a model's recollection, and a wrong offset would show the reviewer the wrong passage.
    """
    from echotales.pipeline.eval.reader_gold import _expand_line

    raw_bytes = path.read_bytes()
    raw = json.loads(raw_bytes)
    ch = int(raw["chapter"])
    prov = {
        "model_id": READER_SILVER_MODEL, "prompt_hash": "", "run_id": f"reader-silver-{raw.get('drafted_on', '')}",
        "drafted_on": str(raw.get("drafted_on", "")), "source_file_sha256": hashlib.sha256(raw_bytes).hexdigest(),
    }
    skipped: list[str] = []
    blocks = story_blocks(float(ch))
    if blocks is None:
        return [], [f"{path.name}: chapter {ch} not in the Store, nothing checkable"]
    story = "\n\n".join(t for _, t in blocks)
    block_start: dict[int, tuple[int, str]] = {}
    pos = 0
    for idx, text in blocks:
        block_start[idx] = (pos, text)
        pos += len(text) + 2
    chars = {c["id"]: c for c in raw.get("characters", [])}

    def base(layer: str, quote: str, start: int) -> dict[str, Any]:
        return {
            "layer": layer, "chapter": float(ch), "evidence_quote": quote, "evidence_start": start,
            "evidence_end": start + len(quote), "evidence_chapter": ch, "as_of_chapter": ch,
            "review_required": True, "candidate_set": candidate_set, "machine_provenance": dict(prov),
        }

    rows: list[dict[str, Any]] = []
    for c in chars.values():
        names = [c["name"], *c.get("aliases", [])]
        hit = next(((n, story.find(n)) for n in names if n and story.find(n) >= 0), None)
        if hit is None:
            skipped.append(f"{path.name}: character {c['id']}: no name or alias found in the chapter text")
            continue
        rows.append({
            **base("characters", hit[0], hit[1]), "name": c["name"], "kind": "character",
            "aliases": list(c.get("aliases", [])), "note": f"reader silver; gender={c.get('gender', '')}",
        })
    for a in raw.get("appearance", []):
        at = story.find(a["quote"]) if a.get("quote") else -1
        if a["character"] not in chars:
            skipped.append(f"{path.name}: appearance {a['character']}/{a.get('attribute')}: character id not listed")
            continue
        if at < 0:
            skipped.append(f"{path.name}: appearance {a['character']}/{a.get('attribute')}: quote not in text")
            continue
        rows.append({
            **base("claims", a["quote"], at), "category": "appearance_canon", "truth_status": "TRUE",
            "subject": chars[a["character"]]["name"], "key": a["attribute"], "value": a["value"],
            "asserted_by": "NARRATOR", "asserter_name": "", "witnesses": [], "retracted_at_chapter": None,
        })
    for line in (_expand_line(x) for x in raw.get("lines", [])):
        label = f"{path.name}: line {line['block']}.{line['q']}"
        if line["block"] not in block_start:
            skipped.append(f"{label}: block is not story content")
            continue
        speaker_char = chars.get(line["speaker"])
        if line["speaker"] != _ANON and speaker_char is None:
            skipped.append(f"{label}: speaker {line['speaker']!r} is not a listed character")
            continue
        start, text = block_start[line["block"]]
        spans = [m for m in QUOTE.finditer(text)]
        if not 0 <= line["q"] < len(spans):
            skipped.append(f"{label}: quote not found in the block")
            continue
        m = spans[line["q"]]
        quote = m.group(0)
        rows.append({
            **base("speakers", quote, start + m.start()),
            "speaker": speaker_char["name"] if speaker_char else "",
            "span_type": line["type"], "note": "" if speaker_char else "unnamed speaker",
        })
    for r in rows:
        if story[r["evidence_start"] : r["evidence_end"]] != r["evidence_quote"]:  # belt and braces
            raise AssertionError(f"{path.name}: offset arithmetic disagrees with the story text")
    return rows, skipped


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
    ap.add_argument("--candidates", type=Path)
    ap.add_argument("--reader-silver", type=Path, help="dir of data/gold/reader/<novel>-chNN.json (or one file)")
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

        def story_blocks(ch: float) -> list[tuple[int, str]] | None:
            c = store.get_chapter(args.novel, ch)
            return [(b.index, b.text) for b in c.blocks if b.block_type.is_story_content] if c else None

    if args.reader_silver:
        if lookup is None:
            ap.error("--reader-silver needs the Store DB: its evidence is only kept once checked against the text")
        if not args.candidate_set:
            ap.error("--reader-silver needs --candidate-set (use reader_silver)")
        files = (
            [args.reader_silver] if args.reader_silver.is_file()
            else sorted(args.reader_silver.glob(f"{args.novel}-ch*.json"))
        )
        lines, skipped = [], []
        for f in files:
            rows, why = reader_silver_rows(f, story_blocks, args.candidate_set)
            lines += [json.dumps(r, ensure_ascii=False) for r in rows]
            skipped += why
    elif args.candidates:
        lines, skipped = args.candidates.read_text(encoding="utf-8").splitlines(), []
    else:
        ap.error("give --candidates or --reader-silver")
    try:
        rep = import_rows(
            lines,
            args.novel, args.out_dir, lookup, args.run_id or (args.candidates or args.reader_silver).stem,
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
    if skipped:
        rep["skipped_unverifiable"] = len(skipped)
        rep["skipped_reasons"] = skipped
    print(json.dumps(rep, indent=2, ensure_ascii=False))
    return 0 if not rep["malformed"] else 1


if __name__ == "__main__":
    sys.exit(main())
