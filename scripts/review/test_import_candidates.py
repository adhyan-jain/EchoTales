"""Candidate importer: separate file, evidence verification, nothing dropped silently."""

from __future__ import annotations

import json
from pathlib import Path

from echotales.pipeline.eval.annotation_records import (
    STATUS_MACHINE,
    read_candidates,
    workspace_v2_path,
)

from scripts.review.annotation_studio.import_candidates import import_rows

STORY = "Fang Yuan looked at his uncle."


def _lookup(ch: float) -> str | None:
    return STORY if ch == 1.0 else None


def _gold(offset: int, surface: str) -> str:
    return json.dumps({
        "novel_id": "n", "chapter": 1.0, "offset": offset, "surface": surface, "identity": "Fang Yuan",
        "kind": "character", "alias_type": "RIGID_NAME", "provenance": "model", "drafted_by": "claude-opus-5",
        "confirmed": False,
    })


def test_gold_mention_drafts_import_as_machine_candidates(tmp_path: Path) -> None:
    lines = [_gold(0, "Fang Yuan"), _gold(3, "Fang Yuan"), "{not json", json.dumps({"layer": "bogus"})]
    rep = import_rows(lines, "n", tmp_path, _lookup, run_id="r1")
    assert rep["imported"] == 2 and rep["malformed"] == 2 and rep["lines"] == 4
    assert rep["evidence_ok_true"] == 1 and rep["evidence_ok_false"] == 1
    recs = read_candidates(tmp_path, "n")
    assert {r["status"] for r in recs} == {STATUS_MACHINE}
    assert recs[0]["machine_provenance"] == {"model_id": "claude-opus-5", "prompt_hash": "", "run_id": "r1"}
    assert not workspace_v2_path(tmp_path, "n").exists()  # never touches the human workspace


def test_reimport_is_idempotent_and_studio_rows_need_evidence(tmp_path: Path) -> None:
    claim = json.dumps({
        "layer": "claims", "chapter": 1.0, "subject": "Fang Yuan", "key": "k", "value": "v",
        "evidence_quote": "his uncle", "evidence_start": 20, "evidence_end": 29, "model_id": "m", "prompt_hash": "h",
    })
    no_ev = json.dumps({"layer": "claims", "chapter": 1.0, "subject": "x", "key": "k", "value": "v"})
    first = import_rows([claim, no_ev], "n", tmp_path, _lookup)
    assert first["evidence_ok_true"] == 1 and first["evidence_ok_false"] == 1
    again = import_rows([claim, no_ev], "n", tmp_path, _lookup)
    assert again["imported"] == 0 and again["already_present"] == 2


def test_no_source_text_marks_unverifiable(tmp_path: Path) -> None:
    rep = import_rows([_gold(0, "Fang Yuan")], "n", tmp_path, None)
    assert rep["evidence_unverifiable"] == 1
