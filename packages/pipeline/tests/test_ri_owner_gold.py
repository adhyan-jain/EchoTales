"""Stub rows only (no novel text): the owner-gold adapter keeps machine status and counts per layer."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts" / "eval"))
import ri_owner_gold as g
from echotales.pipeline.eval.studio_adapter import to_goldset

STORY = "AAAA Fang Yuan BBBB"


def _rows():
    base = {"status": "machine_candidate", "review_required": True, "model_id": "m", "chapter": "1"}
    return [
        {**base, "layer": "mentions", "draft_id": "a", "offset": 5, "surface": "Fang Yuan", "identity": "Fang Yuan",
         "evidence_quote": "Fang Yuan", "evidence_start": 5, "evidence_end": 14, "evidence_chapter": "1"},
        {**base, "layer": "claims", "draft_id": "b", "category": "fact", "evidence_quote": "XXXX",
         "evidence_start": 0, "evidence_end": 4, "evidence_chapter": "1"},
        {**base, "layer": "events", "draft_id": "c", "story_chapter": "2", "chapter": None},
    ]


def test_inventory_counts_and_chapter_keys():
    inv = g.inventory(_rows())
    assert inv["layers"] == {"mentions": 1, "claims": 1, "events": 1}
    assert inv["per_chapter"][2] == {"events": 1}
    assert inv["top20_entities_by_mentions"] == [["Fang Yuan", 1]]


def test_machine_rows_stay_excluded_from_goldset():
    gs = to_goldset(g.to_workspace(_rows()))
    assert gs.mentions == [] and gs.excluded_machine == 1


def test_evidence_mismatch_detected():
    rep = g.evidence_mismatches(_rows(), lambda ch: STORY)
    assert rep["mismatch_by_layer"] == {"claims": 1}
