"""Validate a Studio workspace: evidence offsets, cross-chapter consistency, missed spans, unreviewed AI.

Usage:
    python3 scripts/review/annotation_studio/validate_workspace.py --novel reverend-insanity \
        [--db data/db/<novel>.db] [--out-dir data/gold/ri_studio] [--proposals spans.jsonl] [--window 3]

`--proposals` takes JSONL {"chapter": 1, "start": 0, "end": 9, "text": "Fang Yuan"} from f-coref, BookNLP
or an NER pass; any proposal span no human annotation overlaps is listed as a possible miss. Output is
JSON on stdout and a short summary on stderr. Exit 1 when an error-level issue exists.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

from echotales.pipeline.eval.annotation_records import (
    LAYERS,
    PENDING_STATUSES,
    is_human,
    load_workspace_data,
    read_candidates,
)

#: Attributes that should not change between chapters; a change is a probable annotation slip. Time-varying
#: facts (office, location, allegiance) are deliberately absent.
STABLE_KEYS = frozenset({"gender", "sex", "species", "race", "birthplace"})


def _chapter(rec: dict[str, Any]) -> float | None:
    for k in ("chapter", "story_chapter", "query_chapter"):
        if rec.get(k) not in (None, ""):
            return float(rec[k])
    return None


def check_evidence(ws: dict[str, Any], story: Any | None) -> tuple[list[dict[str, Any]], int]:
    """Quote/offset mismatches in human records; second value = records with nothing checkable."""
    issues: list[dict[str, Any]] = []
    unchecked = 0
    for layer in LAYERS:
        for r in ws.get(layer) or []:
            ch = r.get("evidence_chapter", _chapter(r))
            if layer == "mentions":
                quote, start = r.get("surface"), r.get("offset")
                end = None if start is None or quote is None else int(start) + len(quote)
            else:
                quote, start, end = r.get("evidence_quote"), r.get("evidence_start"), r.get("evidence_end")
            if not quote or start is None or end is None or ch is None or story is None:
                unchecked += 1
                continue
            text = story(float(ch))
            if text is None:
                unchecked += 1
            elif text[int(start) : int(end)] != quote:
                issues.append({"check": "evidence_mismatch", "severity": "error", "layer": layer,
                               "id": r.get("id"), "chapter": ch, "start": start, "end": end,
                               "quote": str(quote)[:60]})
    return issues, unchecked


def check_consistency(ws: dict[str, Any], window: float = 3) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    by_surface: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for m in ws.get("mentions") or []:
        if m.get("identity") and not m.get("is_unresolved"):
            by_surface[str(m["surface"]).casefold()].append(m)
    for surf, ms in by_surface.items():
        ms.sort(key=lambda m: (float(m["chapter"]), int(m["offset"])))
        for a, b in zip(ms, ms[1:], strict=False):
            if a["identity"] != b["identity"] and float(b["chapter"]) - float(a["chapter"]) <= window:
                issues.append({"check": "surface_rebound", "severity": "warning", "surface": surf,
                               "a": [a["id"], a["chapter"], a["identity"]], "b": [b["id"], b["chapter"], b["identity"]]})
    attrs: dict[tuple[str, str], dict[str, float]] = defaultdict(dict)
    for c in ws.get("claims") or []:
        key = str(c.get("key", "")).casefold()
        if key in STABLE_KEYS and c.get("subject"):
            attrs[(str(c["subject"]).casefold(), key)].setdefault(str(c.get("value", "")).casefold(), _chapter(c) or 0.0)
    for ch in ws.get("characters") or []:
        for key in STABLE_KEYS & {k.casefold() for k in ch}:
            attrs[(str(ch.get("name", "")).casefold(), key)].setdefault(str(ch[key]).casefold(), 0.0)
    for (subj, key), vals in attrs.items():
        if len(vals) > 1:
            issues.append({"check": "attribute_contradiction", "severity": "error", "subject": subj, "key": key,
                           "values": vals})
    return issues


def missing_annotations(ws: dict[str, Any], proposals: list[dict[str, Any]]) -> list[dict[str, Any]]:
    spans: dict[float, list[tuple[int, int]]] = defaultdict(list)
    for m in ws.get("mentions") or []:
        if is_human(m):
            spans[float(m["chapter"])].append((int(m["offset"]), int(m["offset"]) + len(m["surface"])))
    out = []
    for p in proposals:
        s, e = int(p["start"]), int(p["end"])
        if not any(s < b and a < e for a, b in spans.get(float(p["chapter"]), [])):
            out.append({"chapter": p["chapter"], "start": s, "end": e, "text": p.get("text", "")})
    return out


def validate_workspace(
    out_dir: Path,
    novel_id: str,
    story: Any | None = None,
    proposals: list[dict[str, Any]] | None = None,
    window: float = 3,
) -> dict[str, Any]:
    """`story(chapter) -> story_text | None`; None disables offset checks."""
    ws = load_workspace_data(out_dir, novel_id) or {}
    human = {k: [r for r in ws.get(k) or [] if is_human(r)] for k in LAYERS}
    ev_issues, unchecked = check_evidence(human, story)
    cands = read_candidates(out_dir, novel_id)
    pending = [c for c in cands if c.get("status") in PENDING_STATUSES]
    report: dict[str, Any] = {
        "novel_id": novel_id,
        "evidence": {"mismatches": ev_issues, "unchecked": unchecked},
        "consistency": check_consistency(human, window),
        "missing": None,
        "unreviewed_machine": {
            "count": len(pending),
            "by_layer": {k: sum(1 for c in pending if c["layer"] == k) for k in sorted({c["layer"] for c in pending})},
            "bad_evidence": sum(1 for c in pending if c.get("evidence_ok") is False),
        },
    }
    if proposals is not None:
        miss = missing_annotations(human, proposals)
        report["missing"] = {"proposals": len(proposals), "uncovered": len(miss), "spans": miss[:200]}
    report["errors"] = len(ev_issues) + sum(1 for i in report["consistency"] if i["severity"] == "error")
    return report


def summary_text(rep: dict[str, Any]) -> str:
    lines = [
        f"{rep['novel_id']}: {rep['errors']} error(s)",
        f"  evidence: {len(rep['evidence']['mismatches'])} mismatch, {rep['evidence']['unchecked']} unchecked",
        f"  consistency: {len(rep['consistency'])} flag(s)",
    ]
    if rep["missing"] is not None:
        lines.append(f"  missing: {rep['missing']['uncovered']}/{rep['missing']['proposals']} proposals uncovered")
    u = rep["unreviewed_machine"]
    lines.append(f"  unreviewed AI: {u['count']} ({u['bad_evidence']} with non-matching evidence)")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--novel", required=True)
    ap.add_argument("--db", type=Path, default=None)
    ap.add_argument("--out-dir", type=Path, default=Path("data/gold/ri_studio"))
    ap.add_argument("--proposals", type=Path, default=None)
    ap.add_argument("--window", type=float, default=3)
    a = ap.parse_args(argv)
    db = a.db or Path("data/db") / f"{a.novel}.db"
    store, story = None, None
    if db.exists():
        from echotales.core.store import Store

        store = Store(db)

        def story(ch: float) -> str | None:
            c = store.get_chapter(a.novel, ch)
            return c.story_text if c else None

    props = None
    if a.proposals:
        props = [json.loads(x) for x in a.proposals.read_text(encoding="utf-8").splitlines() if x.strip()]
    try:
        rep = validate_workspace(a.out_dir, a.novel, story, props, a.window)
    finally:
        if store is not None:
            store.close()
    print(json.dumps(rep, indent=2, ensure_ascii=False))
    print(summary_text(rep), file=sys.stderr)
    return 1 if rep["errors"] else 0


if __name__ == "__main__":
    sys.exit(main())
