"""Owner-gold import (candidate set + supersede), all-layer review actions, and gold safety."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from echotales.core.enums import BlockType
from echotales.core.models import Block, Chapter
from echotales.core.store import Store
from echotales.pipeline.eval.annotation_records import read_candidates, write_candidates
from echotales.pipeline.eval.studio_adapter import load_workspace, to_goldset

from scripts.review.annotation_studio.import_candidates import import_rows
from scripts.review.annotation_studio.server import ReviewError, apply_review, review_progress

NOVEL = "n"
STORY = "Fang Yuan looked at his uncle."


def _store(tmp_path: Path) -> Store:
    store = Store(tmp_path / "n.db")
    store.add_novel(NOVEL, "N", "n.epub", "epub")
    store.add_chapter(Chapter(novel_id=NOVEL, number=1.0, title="c1", source_href="c1.html",
                              blocks=[Block(index=0, block_type=BlockType.PROSE, text=STORY)]))
    store.conn.commit()
    return store


def _row(layer: str, **kw) -> str:
    base = {"layer": layer, "chapter": 1, "evidence_quote": "his uncle", "evidence_start": 20,
            "evidence_end": 29, "evidence_chapter": 1, "model_id": "gpt-6.2", "run_id": "orig"}
    return json.dumps(base | kw)


def _mention(offset: int, surface: str, identity: str = "Fang Yuan") -> str:
    return _row("mentions", offset=offset, surface=surface, identity=identity, kind="character",
                alias_type="RIGID_NAME", evidence_quote=surface, evidence_start=offset,
                evidence_end=offset + len(surface))


SHA = "ab" * 32


def _import(out: Path, lines: list[str]) -> dict:
    return import_rows(lines, NOVEL, out, lambda ch: STORY, run_id="run-1", candidate_set="owner_gpt62",
                       extra_provenance={"source_zip_sha256": SHA})


def test_candidate_set_supersedes_base_without_touching_it(tmp_path: Path) -> None:
    out = tmp_path / "g"
    old = [{"cand_id": "old1", "layer": "mentions", "status": "machine_candidate", "chapter": 1.0, "offset": 0},
           {"cand_id": "old36", "layer": "mentions", "status": "machine_candidate", "chapter": 36.0, "offset": 0}]
    write_candidates(out, NOVEL, old)
    base = out / f"{NOVEL}-candidates.jsonl"
    before = base.read_bytes()
    (out / f"{NOVEL}-candidates.supersedes.json").write_text(
        json.dumps([{"set": "owner_gpt62", "chapter_min": 1, "chapter_max": 35}]))
    rep = _import(out, [_mention(0, "Fang Yuan"), _mention(0, "Fang Yuan", "Other"), _row("claims", subject="Fang Yuan")])
    assert rep["imported"] == 3 and rep["by_layer"] == {"mentions": 2, "claims": 1}
    assert rep["duplicate_flagged"] == 2  # flagged, not deleted
    recs = read_candidates(out, NOVEL)
    ids = {r["cand_id"] for r in recs}
    assert "old1" not in ids and "old36" in ids  # ch1-35 superseded, ch36+ kept
    dups = [r for r in recs if r.get("duplicate_key")]
    assert len(dups) == 2 and all(r["duplicate_count"] == 2 for r in dups)
    mp = next(r for r in recs if r.get("candidate_set"))["machine_provenance"]
    assert mp["source_zip_sha256"] == SHA and mp["import_run_id"] == "run-1" and mp["model_id"] == "gpt-6.2"
    assert base.read_bytes() == before  # old file never rewritten by import
    # reviewing an owner-set record leaves the base file byte-identical too
    store = _store(tmp_path)
    try:
        apply_review(out, store, NOVEL, {"cand_id": next(r["cand_id"] for r in recs if r["layer"] == "claims"),
                                         "action": "approve", "reviewer": "o"})
    finally:
        store.close()
    assert base.read_bytes() == before
    assert any(r["cand_id"] == "old1" for r in map(json.loads, base.read_text().splitlines()))


def test_already_human_mention_is_not_reimported(tmp_path: Path) -> None:
    out = tmp_path / "g"
    out.mkdir()
    (out / f"{NOVEL}-workspace.v2.json").write_text(json.dumps({"schema_version": 2, "mentions": [
        {"id": "h", "chapter": 1.0, "offset": 0, "surface": "Fang Yuan", "status": "human_independent"}]}))
    rep = _import(out, [_mention(0, "Fang Yuan"), _mention(5, "Yuan")])
    assert rep["already_human_skipped"] == 1 and rep["imported"] == 1


def test_machine_layers_never_reach_gold_until_approved(tmp_path: Path) -> None:
    out = tmp_path / "g"
    _import(out, [_mention(0, "Fang Yuan"), _row("claims", subject="s", key="k", value="v"),
                  _row("probes", question="q", gold_answer="UNKNOWN"), _row("offices", title="t")])
    store = _store(tmp_path)
    try:
        assert not (out / f"{NOVEL}-workspace.v2.json").exists()
        ws = load_workspace(out, NOVEL)
        assert len(to_goldset(ws).mentions) == 0
        cands = read_candidates(out, NOVEL)
        by = {c["layer"]: c["cand_id"] for c in cands}
        # uncertain and reject keep the record machine-side
        apply_review(out, store, NOVEL, {"cand_id": by["claims"], "action": "uncertain", "reviewer": "o", "seconds_on_item": 3})
        apply_review(out, store, NOVEL, {"cand_id": by["probes"], "action": "reject", "reviewer": "o"})
        assert len(to_goldset(load_workspace(out, NOVEL)).mentions) == 0
        assert next(c for c in read_candidates(out, NOVEL) if c["cand_id"] == by["claims"])["status"] == "uncertain_machine"
        # an uncertain record can still be approved later; every layer is reviewable
        res = apply_review(out, store, NOVEL, {"cand_id": by["claims"], "action": "correct",
                                               "edited": {"value": "v2"}, "reviewer": "o", "seconds_on_item": 2})
        rec = res["workspace"]["claims"][0]
        assert rec["status"] == "human_verified" and rec["review"]["edit_diff"] == {"value": ["v", "v2"]}
        apply_review(out, store, NOVEL, {"cand_id": by["offices"], "action": "approve", "reviewer": "o"})
        assert len(to_goldset(load_workspace(out, NOVEL)).mentions) == 0  # non-mention layers add no gold mentions
        apply_review(out, store, NOVEL, {"cand_id": by["mentions"], "action": "approve", "reviewer": "o"})
        gs = to_goldset(load_workspace(out, NOVEL))
        assert len(gs.mentions) == 1 and gs.mentions[0].annotation_status == "human_verified"
        with pytest.raises(ReviewError):
            apply_review(out, store, NOVEL, {"cand_id": by["probes"], "action": "approve"})  # rejected is final
    finally:
        store.close()


def test_duplicate_mention_cannot_be_approved_twice_and_progress_counts(tmp_path: Path) -> None:
    out = tmp_path / "g"
    _import(out, [_mention(0, "Fang Yuan"), _mention(0, "Fang Yuan", "Other"), _row("claims", subject="s")])
    store = _store(tmp_path)
    try:
        a, b = [c["cand_id"] for c in read_candidates(out, NOVEL) if c["layer"] == "mentions"]
        apply_review(out, store, NOVEL, {"cand_id": a, "action": "approve", "reviewer": "o"})
        with pytest.raises(ReviewError, match="duplicate"):
            apply_review(out, store, NOVEL, {"cand_id": b, "action": "approve", "reviewer": "o"})
        apply_review(out, store, NOVEL, {"cand_id": b, "action": "reject", "reviewer": "o"})
        prog = review_progress(out, NOVEL)
        assert prog["by_chapter"]["1"]["mentions"] == {"reviewed": 2, "uncertain": 0, "total": 2}
        assert prog["total"]["claims"] == {"reviewed": 0, "uncertain": 0, "total": 1}
    finally:
        store.close()
