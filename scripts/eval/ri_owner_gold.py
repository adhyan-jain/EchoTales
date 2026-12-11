"""Inventory and read-only validation of the owner-supplied RI cumulative gold zip (2026-12-11).

The zip holds `<novel>-contextual.jsonl` Studio candidate rows (one JSON object per line, a `layer` key) and no
workspace JSON. Every row is `machine_candidate` (model gpt-6.2), so `to_goldset` would exclude all of them: the
owner's "brief review" is recorded in PROVENANCE.md only, never as a per-record status. This adapter reads the rows
without changing them, exposes them as a studio_adapter `Workspace` (statuses preserved, so the existing
machine-exclusion still bites), and emits a counts-only report. No novel text is written out.

    python scripts/eval/ri_owner_gold.py --db data/scratch/ri_owner_gold_db_copy.db --out data/eval/ri_owner_gold/inventory.json
"""

from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from collections.abc import Callable
from pathlib import Path
from typing import Any

from echotales.pipeline.eval.annotation_records import LAYERS, STATUS_MACHINE

RAW = Path("data/gold/ri_owner_20261211/raw/data/reverend-insanity-contextual.jsonl")
OLD = Path("data/gold/ri_studio/reverend-insanity-candidates.jsonl")
NOVEL = "reverend-insanity"
_CHAPTER_KEYS = ("chapter", "story_chapter", "query_chapter", "as_of_chapter")


def read_rows(path: Path) -> list[dict[str, Any]]:
    return [json.loads(x) for x in Path(path).read_text(encoding="utf-8").splitlines() if x.strip()]


def chapter_of(r: dict[str, Any]) -> int | None:
    # Layers name the chapter differently (events: story_chapter, probes: query_chapter).
    for k in _CHAPTER_KEYS:
        if r.get(k) not in (None, "", "None"):
            return int(float(r[k]))
    return None


def to_workspace(rows: list[dict[str, Any]], novel_id: str = NOVEL):
    """In-memory studio_adapter Workspace; ids are synthesised from draft_id, statuses kept verbatim."""
    from echotales.pipeline.eval.studio_adapter import Workspace, _mention

    by: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        by[r["layer"]].append(r)
    mentions = [_mention({**r, "id": r.get("draft_id") or f"own_{i}"}, i) for i, r in enumerate(by["mentions"])]
    return Workspace(
        novel_id=novel_id, schema_version=2, annotator="", mentions=mentions,
        characters=by["characters"], cannot_link=by["cannot_link"], offices=by["offices"],
        events=by["events"], claims=by["claims"], probes=by["probes"], source="owner_contextual_jsonl",
        warnings=["owner_brief_review: all rows machine_candidate in file"],
    )


def evidence_mismatches(rows: list[dict[str, Any]], story: Callable[[int], str | None]) -> dict[str, Any]:
    """Quote-at-offset check for every row (the repo validator only checks human rows, so run it on all)."""
    bad: Counter = Counter()
    unchecked = checked = 0
    per_ch: Counter = Counter()
    for r in rows:
        ch = r.get("evidence_chapter") or chapter_of(r)
        quote, s, e = r.get("evidence_quote"), r.get("evidence_start"), r.get("evidence_end")
        if not quote or s in (None, "None") or e in (None, "None") or ch in (None, "None"):
            unchecked += 1
            continue
        text = story(int(float(ch)))
        if text is None:
            unchecked += 1
            continue
        checked += 1
        # evidence_quote may be truncated at 60 chars by the exporter; compare the prefix of the slice.
        if text[int(s):int(e)] != quote:
            bad[r["layer"]] += 1
            per_ch[int(float(ch))] += 1
        if r["layer"] == "mentions" and r.get("surface") and r.get("offset") not in (None, "None"):
            o = int(r["offset"])
            if text[o:o + len(r["surface"])] != r["surface"]:
                bad["mentions_surface_at_offset"] += 1
    return {"checked": checked, "unchecked": unchecked, "mismatch_by_layer": dict(bad),
            "mismatch_chapters": dict(sorted(per_ch.items()))}


def inventory(rows: list[dict[str, Any]]) -> dict[str, Any]:
    per: dict[int, Counter] = defaultdict(Counter)
    for r in rows:
        per[chapter_of(r) or 0][r["layer"]] += 1
    ments = [r for r in rows if r["layer"] == "mentions"]
    ents = Counter(r["identity"] for r in ments if r.get("identity"))
    claims = [r for r in rows if r["layer"] == "claims"]
    return {
        "records": len(rows),
        "layers": dict(Counter(r["layer"] for r in rows)),
        "status": dict(Counter(r.get("status") for r in rows)),
        "model_id": dict(Counter(r.get("model_id") for r in rows)),
        "review_required": dict(Counter(str(r.get("review_required")) for r in rows)),
        "per_chapter": {c: {k: per[c][k] for k in LAYERS if per[c][k]} for c in sorted(per)},
        "mentions_unresolved_identity_blank": sum(1 for r in ments if not r.get("identity")),
        "mentions_is_unresolved": sum(1 for r in ments if r.get("is_unresolved")),
        "mentions_with_speaker": sum(1 for r in ments if r.get("speaker")),
        "mentions_address": sum(1 for r in ments if r.get("is_address")),
        "mentions_with_known_by_offset": sum(1 for r in ments if r.get("known_by_offset") not in (None, "None", "")),
        "claims_by_category": dict(Counter(r.get("category") for r in claims)),
        "claims_truth_status": dict(Counter(r.get("truth_status") for r in claims)),
        "claims_with_observer": sum(1 for r in claims if r.get("observer")),
        "claims_with_witnesses": sum(1 for r in claims if r.get("witnesses") not in (None, "[]", [], "")),
        "claims_retracted": sum(1 for r in claims if r.get("retracted_at_chapter") not in (None, "None", "")),
        "entities_named": len(ents),
        "top20_entities_by_mentions": [[k, v] for k, v in ents.most_common(20)],
    }


def overlap_with_old(new: list[dict[str, Any]], old: list[dict[str, Any]]) -> dict[str, Any]:
    key = lambda r: (chapter_of(r), int(r["offset"]), r.get("surface"))  # noqa: E731
    nm = {key(r): r for r in new if r["layer"] == "mentions"}
    om = {key(r): r for r in old if r["layer"] == "mentions"}
    both = nm.keys() & om.keys()
    nch = {k[0] for k in nm}
    in_range = [k for k in om if k[0] in nch]
    same_id = sum(1 for k in both if (nm[k].get("identity") or "") == (om[k].get("identity") or ""))
    return {"new_mentions": len(nm), "old_mentions": len(om), "old_in_new_chapters": len(in_range),
            "shared_key": len(both), "shared_same_identity": same_id,
            "old_only_in_new_chapters": len(in_range) - len(both), "new_only": len(nm) - len(both)}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--raw", type=Path, default=RAW)
    ap.add_argument("--db", type=Path, default=None, help="read-only copy of the novel DB (for offset checks)")
    ap.add_argument("--out", type=Path, default=Path("data/eval/ri_owner_gold/inventory.json"))
    a = ap.parse_args()
    rows = read_rows(a.raw)
    rep: dict[str, Any] = {"source": "EchoTales_cumulative_RI_ch035.zip", "provenance": "owner_brief_review",
                           "inventory": inventory(rows)}
    from echotales.pipeline.eval.gold import GoldSet  # noqa: F401
    from echotales.pipeline.eval.studio_adapter import layer_counts, to_goldset

    ws = to_workspace(rows)
    gs = to_goldset(ws)
    rep["loader"] = {"workspace_layer_counts": layer_counts(ws), "goldset_mentions": len(gs.mentions),
                     "excluded_machine": gs.excluded_machine,
                     "machine_rows_total": sum(1 for r in rows if r.get("status") == STATUS_MACHINE)}
    if a.db and a.db.exists():
        from echotales.core.store import Store

        store = Store(a.db)
        cache: dict[int, str | None] = {}

        def story(ch: int) -> str | None:
            if ch not in cache:
                c = store.get_chapter(NOVEL, ch)
                cache[ch] = c.story_text if c else None
            return cache[ch]

        rep["evidence"] = evidence_mismatches(rows, story)
    if OLD.exists():
        rep["vs_ri_studio_candidates"] = overlap_with_old(rows, read_rows(OLD))
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(rep, indent=1, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({k: v for k, v in rep.items() if k != "inventory"}, indent=1)[:3000])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
