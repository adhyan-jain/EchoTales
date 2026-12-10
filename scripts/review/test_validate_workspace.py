"""Workspace validators: evidence offsets, consistency, missing spans, unreviewed machine records."""

from __future__ import annotations

import json
from pathlib import Path

from echotales.pipeline.eval.annotation_records import (
    STATUS_MACHINE,
    workspace_v2_path,
    write_candidates,
)

from scripts.review.annotation_studio.validate_workspace import summary_text, validate_workspace

STORY = {1.0: "Fang Yuan looked at his uncle.", 3.0: "Fang Yuan nodded.", 9.0: "Fang Yuan left."}


def _m(i, ch, off, surf, ident):
    return {"id": i, "chapter": ch, "offset": off, "surface": surf, "identity": ident, "status": "human_independent"}


def test_all_four_validators(tmp_path: Path) -> None:
    ws = {
        "schema_version": 2, "novel_id": "n", "annotator": "a",
        "mentions": [
            _m("ok", 1.0, 0, "Fang Yuan", "Fang Yuan"),
            _m("bad", 1.0, 5, "Fang Yuan", "Other"),      # wrong offset and rebound within 3 chapters
            _m("far", 9.0, 0, "Fang Yuan", "Third"),      # same surface, 6 chapters away: not flagged
        ],
        "claims": [
            {"id": "c1", "chapter": 1, "subject": "Fang Yuan", "key": "gender", "value": "male", "status": "human_independent"},
            {"id": "c2", "chapter": 3, "subject": "Fang Yuan", "key": "gender", "value": "female", "status": "human_independent"},
        ],
    }
    workspace_v2_path(tmp_path, "n").write_text(json.dumps(ws))
    write_candidates(tmp_path, "n", [{"cand_id": "x", "layer": "mentions", "status": STATUS_MACHINE, "evidence_ok": False}])
    props = [{"chapter": 1, "start": 0, "end": 9, "text": "Fang Yuan"}, {"chapter": 3, "start": 0, "end": 9, "text": "Fang Yuan"}]
    rep = validate_workspace(tmp_path, "n", STORY.get, props, window=3)
    assert [i["id"] for i in rep["evidence"]["mismatches"]] == ["bad"]
    kinds = sorted(i["check"] for i in rep["consistency"])
    assert kinds == ["attribute_contradiction", "surface_rebound"]
    assert rep["missing"]["uncovered"] == 1 and rep["missing"]["spans"][0]["chapter"] == 3
    assert rep["unreviewed_machine"] == {"count": 1, "by_layer": {"mentions": 1}, "bad_evidence": 1}
    assert rep["errors"] == 2 and "unreviewed AI: 1" in summary_text(rep)


def test_machine_records_do_not_cover_proposals(tmp_path: Path) -> None:
    ws = {"schema_version": 2, "mentions": [{**_m("m", 1.0, 0, "Fang Yuan", "x"), "status": STATUS_MACHINE}]}
    workspace_v2_path(tmp_path, "n").write_text(json.dumps(ws))
    rep = validate_workspace(tmp_path, "n", STORY.get, [{"chapter": 1, "start": 0, "end": 9}])
    assert rep["missing"]["uncovered"] == 1
