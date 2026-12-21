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


def test_finish_10_reader_silver_converts_checks_and_is_idempotent(tmp_path: Path) -> None:
    """Reader silver -> characters/claims/speakers rows (never mentions); unlocatable evidence is skipped and named; re-run is a no-op."""
    from scripts.review.annotation_studio.import_candidates import reader_silver_rows

    blocks = [(0, "Fang Yuan wore green robes."), (2, "“Go,” said Fang Yuan. “Now!”")]
    silver = {
        "novel_id": "n", "chapter": 1, "provenance": "model", "confirmed": False, "drafted_on": "2026-10-22",
        "characters": [{"id": "fy", "name": "Fang Yuan", "kind": "person", "aliases": []},
                       {"id": "ghost", "name": "Nobody Here", "kind": "person", "aliases": []}],
        "appearance": [{"character": "fy", "attribute": "attire", "value": "green", "quote": "green robes"},
                       {"character": "fy", "attribute": "hair", "value": "red", "quote": "not in the text"}],
        "lines": ["2.0:fy", "2.1:_anon", "2.5:fy", "9.0:fy"],
    }
    f = tmp_path / "n-ch01.json"
    f.write_text(json.dumps(silver), encoding="utf-8")
    rows, skipped = reader_silver_rows(f, lambda ch: blocks if ch == 1.0 else None)
    assert sorted(r["layer"] for r in rows) == ["characters", "claims", "speakers", "speakers"]
    assert len(skipped) == 4  # ghost character, missing appearance quote, q out of range, non-story block
    assert {r["candidate_set"] for r in rows} == {"reader_silver"}
    assert reader_silver_rows(f, lambda ch: blocks, "other_set")[0][0]["candidate_set"] == "other_set"
    # unknown character id and a missing quote are different problems and must be reported as such
    silver["appearance"].append({"character": "zzz", "attribute": "x", "value": "y", "quote": "green"})
    silver["lines"].append("2.-1:fy")  # a negative q must be skipped, not indexed from the end
    f2 = tmp_path / "n-ch02.json"
    f2.write_text(json.dumps(silver | {"chapter": 1}), encoding="utf-8")
    rows2, skipped2 = reader_silver_rows(f2, lambda ch: blocks)
    assert any("character id not listed" in x for x in skipped2) and any("-1" in x for x in skipped2)
    assert len(rows2) == len(rows)
    story = "\n\n".join(t for _, t in blocks)
    assert all(story[r["evidence_start"]:r["evidence_end"]] == r["evidence_quote"] for r in rows)
    mention = next(r for r in rows if r["layer"] == "speakers" and r["speaker"])
    assert mention["speaker"] == "Fang Yuan" and mention["span_type"] == "speech"
    assert "surface" not in mention and "offset" not in mention and "identity" not in mention
    assert next(r for r in rows if r["layer"] == "speakers" and not r["speaker"])["note"] == "unnamed speaker"
    assert mention["machine_provenance"]["model_id"] == "claude-in-session-silver"
    assert len(mention["machine_provenance"]["source_file_sha256"]) == 64

    lines = [json.dumps(r) for r in rows]
    lookup = lambda ch: story if ch == 1.0 else None  # noqa: E731
    first = import_rows(lines, "n", tmp_path, lookup, candidate_set="reader_silver")
    assert first["imported"] == 4 and first["evidence_ok_true"] == 4 and first["evidence_ok_false"] == 0
    snapshot = (tmp_path / "n-candidates.reader_silver.jsonl").read_text(encoding="utf-8")
    again = import_rows(lines, "n", tmp_path, lookup, candidate_set="reader_silver")
    assert again["imported"] == 0 and again["already_present"] == 4
    assert (tmp_path / "n-candidates.reader_silver.jsonl").read_text(encoding="utf-8") == snapshot
    assert not (tmp_path / "n-candidates.jsonl").exists()  # base candidate file untouched
