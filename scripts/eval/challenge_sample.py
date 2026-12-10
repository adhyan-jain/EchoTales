"""Stratified challenge annotation sheet from the cue catalogue (R056, Phase N).

Chapter references only: no passage text is read or written. Each row names a novel, chapter, category and the
catalogue cue offsets, so an annotator opens the chapter in the Studio. Easy controls are chapters with a single
weak cue in a saturated category; negative controls are chapters with NO cue at all in the category. Both are
included so a labeller cannot assume every row is a hard case. Cues are narrative risk only (cue precision is
unmeasured), so the sheet is infrastructure, not gold.

    python scripts/eval/challenge_sample.py [--n 320] [--seed 7]
"""

from __future__ import annotations

import argparse
import csv
import json
import random
from collections import defaultdict
from pathlib import Path

CAT = Path("data/eval/replan/challenge_catalogue.json")
OUT = Path("data/eval/replan/challenge_annotation_sheet.csv")
FIELDS = ["item_id", "stratum", "novel", "chapter", "category", "cue_count", "cue_rules", "first_offset",
          "layer", "annotation", "annotator_note"]
#: Which of the six adapter layers a category primarily exercises; the annotator may add others.
LAYER = {
    "identity_designation_change": "challenge_designations",
    "aliases_titles_offices_pseudonyms": "challenge_designations",
    "unknown_entities": "challenge_designations",
    "transmigration_reincarnation_body_continuity": "challenge_designations",
    "avatars_copies_multiple_manifestations": "challenge_participants",
    "timeline_world_line_branching": "challenge_temporal_state",
    "memories_dreams_visions_predictions": "challenge_frames",
    "documents_diaries_records_nested_stories": "challenge_frames",
    "unreliable_deceptive_claims": "challenge_claim_sources",
    "observer_specific_knowledge_and_secrets": "challenge_observer_knowledge",
    "event_recurrence_long_distance_references": "challenge_participants",
    "object_type_versus_instance": "challenge_participants",
    "ownership_control_transfer": "challenge_temporal_state",
    "fictional_world_rules": "challenge_temporal_state",
    "relational_nominals": "challenge_designations",
    "dialogue_speaker_addressee": "challenge_participants",
    "long_range_dependency_delayed_revelation": "challenge_observer_knowledge",
}


def build(n: int, seed: int) -> list[dict]:
    cat = json.loads(CAT.read_text())
    rng = random.Random(seed)
    by_cat: dict[str, list[dict]] = defaultdict(list)
    cued: dict[tuple[str, str], set[float]] = defaultdict(set)
    for e in cat["entries"]:
        by_cat[e["category"]].append(e)
        cued[(e["novel"], e["category"])].add(e["chapter"])
    cats = cat["categories"]
    # 80% hard (cue-bearing, most cues first within a random draw), 12% easy, 8% negative.
    n_hard, n_easy = int(n * 0.80), int(n * 0.12)
    n_neg = n - n_hard - n_easy
    rows: list[dict] = []

    def row(stratum: str, novel: str, ch: float, c: str, e: dict | None) -> dict:
        rules = sorted({o[2] for o in e["offsets"]}) if e else []
        return {
            "stratum": stratum, "novel": novel, "chapter": int(ch), "category": c,
            "cue_count": e["cue_count"] if e else 0, "cue_rules": "|".join(rules),
            "first_offset": e["offsets"][0][0] if e and e["offsets"] else "",
            "layer": LAYER[c], "annotation": "", "annotator_note": "",
        }

    per = {c: n_hard // len(cats) + (1 if i < n_hard % len(cats) else 0) for i, c in enumerate(cats)}
    per_easy = {c: n_easy // len(cats) + (1 if i < n_easy % len(cats) else 0) for i, c in enumerate(cats)}
    for c in cats:
        pool = sorted(by_cat[c], key=lambda e: (e["novel"], e["chapter"]))
        multi = [e for e in pool if e["cue_count"] >= 2] or pool
        single = [e for e in pool if e["cue_count"] == 1] or pool
        for e in rng.sample(multi, min(per[c], len(multi))):
            rows.append(row("hard", e["novel"], e["chapter"], c, e))
        for e in rng.sample(single, min(per_easy[c], len(single))):
            rows.append(row("easy", e["novel"], e["chapter"], c, e))
    # negatives: a chapter inside the scanned range with no cue for the category
    negs = 0
    novels = cat["novels"]
    cats_cycle = list(cats)
    attempts = 0
    while negs < n_neg and attempts < 10000:
        attempts += 1
        c = cats_cycle[negs % len(cats_cycle)]
        nv = rng.choice(sorted(novels))
        ch = rng.randint(int(novels[nv]["first_chapter"]), int(novels[nv]["last_chapter"]))
        if float(ch) in cued[(nv, c)]:
            continue
        rows.append(row("negative", nv, ch, c, None))
        negs += 1
    rng.shuffle(rows)
    for i, r in enumerate(rows):
        r["item_id"] = f"CH{i + 1:04d}"
    return rows


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=320)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--out", default=str(OUT))
    a = ap.parse_args()
    if not 250 <= a.n <= 400:
        raise SystemExit("R056 caps the sheet at 250-400 items")
    rows = build(a.n, a.seed)
    with open(a.out, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)
    from collections import Counter

    print(len(rows), dict(Counter(r["stratum"] for r in rows)), len({r["category"] for r in rows}), "categories")


if __name__ == "__main__":
    main()
