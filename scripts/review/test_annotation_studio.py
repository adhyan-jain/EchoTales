"""Tests for the RI Human Annotation Studio server and GoldMention JSONL export."""

from __future__ import annotations

import json
from pathlib import Path

from echotales.core.enums import AliasType, BlockType
from echotales.core.models import Block, Chapter
from echotales.core.store import Store
from echotales.pipeline.eval.gold import MentionKind, Provenance, ReviewDepth, read_gold

from scripts.review.annotation_studio.server import (
    AnnotationStudioState,
    build_chapter_payload,
    save_workspace_and_export,
)


def _make_store(tmp_path: Path) -> Store:
    db = tmp_path / "ri.db"
    store = Store(db)
    store.add_novel("reverend-insanity", "Reverend Insanity", "ri.epub", "epub")
    store.add_chapter(
        Chapter(
            novel_id="reverend-insanity",
            number=1.0,
            title="Chapter 1",
            source_href="ch1.html",
            blocks=[
                Block(index=0, block_type=BlockType.PROSE, text="Fang Yuan looked at his uncle."),
                Block(index=1, block_type=BlockType.DIALOGUE, text="\"Senior brother, wait!\""),
            ],
        )
    )
    store.conn.commit()
    return store


def test_chapter_payload_offsets_match_story_text(tmp_path: Path) -> None:
    store = _make_store(tmp_path)
    try:
        ch = store.get_chapter("reverend-insanity", 1.0)
        assert ch is not None
        payload = build_chapter_payload(store, "reverend-insanity", 1.0)
        assert payload is not None
        assert len(payload["blocks"]) == 2
        story = ch.story_text
        for blk in payload["blocks"]:
            assert story[blk["start"] : blk["end"]] == blk["text"]
    finally:
        store.close()


def test_save_workspace_and_export_roundtrips_through_read_gold(tmp_path: Path) -> None:
    store = _make_store(tmp_path)
    out_dir = tmp_path / "gold"
    try:
        ch = store.get_chapter("reverend-insanity", 1.0)
        assert ch is not None
        story = ch.story_text
        uncle_off = story.index("his uncle")
        voc_off = story.index("Senior brother")

        ws = {
            "annotator": "adhyan",
            "characters": [{"id": "c1", "name": "Gu Yue Dong Tu", "kind": "character", "aliases": []}],
            "mentions": [
                {
                    "id": "m1",
                    "chapter": 1.0,
                    "offset": uncle_off,
                    "surface": "his uncle",
                    "mention_category": "relational",
                    "kind": "character",
                    "alias_type": "RELATIONAL_DEICTIC",
                    "possessor": "Fang Yuan",
                    "identity": "Gu Yue Dong Tu",
                    "is_unresolved": False,
                },
                {
                    "id": "m2",
                    "chapter": 1.0,
                    "offset": voc_off,
                    "surface": "Senior brother",
                    "mention_category": "vocative",
                    "kind": "character",
                    "alias_type": "RELATIONAL_DEICTIC",
                    "is_address": True,
                    "is_unresolved": True,
                    "identity": "",
                },
            ],
            "cannot_link": [
                {
                    "id": "cl1",
                    "chapter": 1.0,
                    "entity_a": "Fang Yuan",
                    "entity_b": "Gu Yue Dong Tu",
                    "reason": "simultaneous_distinct_presence",
                    "is_hard": True,
                    "evidence_quote": "Fang Yuan looked at his uncle.",
                }
            ],
            "offices": [
                {
                    "id": "o1",
                    "title": "Clan Head",
                    "org": "Gu Yue Clan",
                    "holder": "Gu Yue Bo",
                    "valid_from": 1.0,
                    "valid_until": None,
                }
            ],
            "events": [
                {
                    "id": "e1",
                    "event_type": "REINCARNATION",
                    "story_chapter": 1.0,
                    "learned_chapter": 1.0,
                    "self_identity": "Fang Yuan",
                    "persona": "15yo Fang Yuan",
                    "observers": ["READER"],
                }
            ],
            "claims": [
                {
                    "id": "c1",
                    "chapter": 1.0,
                    "category": "fact",
                    "truth_status": "CLAIMED",
                    "subject": "Gu Yue Chi Chen",
                    "key": "talent",
                    "value": "B grade",
                    "asserted_by": "CHARACTER",
                }
            ],
            "probes": [
                {
                    "id": "p1",
                    "probe_type": "unknown_abstention",
                    "query_chapter": 1.0,
                    "observer": "READER",
                    "question": "Who is Senior brother?",
                    "gold_answer": "UNKNOWN",
                }
            ],
        }
        res = save_workspace_and_export(out_dir, store, "reverend-insanity", ws)
        assert res["saved"] is True
        assert res["counts"]["mentions"] == 2
        assert res["counts"]["mentions_unresolved"] == 1

        gold = read_gold(Path(res["exported"]["mentions"]), novel_id="reverend-insanity")
        assert len(gold.confirmed_only) == 2
        m_uncle, m_voc = gold.mentions[0], gold.mentions[1]
        assert m_uncle.provenance is Provenance.HUMAN
        assert m_uncle.review_depth is ReviewDepth.PER_RECORD
        assert m_uncle.confirmed_by == "adhyan"
        assert m_uncle.identity == "Gu Yue Dong Tu"
        assert m_uncle.alias_type is AliasType.RELATIONAL_DEICTIC
        assert "[cat:relational]" in m_uncle.note
        assert "[possessor:Fang Yuan]" in m_uncle.note

        assert m_voc.identity == ""
        assert m_voc.kind is MentionKind.CHARACTER
        assert "[unresolved:true]" in m_voc.note
        assert "[vocative:true]" in m_voc.note

        cl_lines = Path(res["exported"]["cannot_link"]).read_text(encoding="utf-8").strip().splitlines()
        assert len(cl_lines) == 1
        assert json.loads(cl_lines[0])["is_hard"] is True

        state = AnnotationStudioState(tmp_path / "ri.db", "reverend-insanity", out_dir)
        try:
            chapters = state.chapter_list()
            assert chapters[0]["mention_count"] == 2
            assert chapters[0]["split"] == "dev"
        finally:
            state.close()
    finally:
        store.close()


def test_http_server_endpoints(tmp_path: Path) -> None:
    import threading
    import urllib.request
    from http.server import ThreadingHTTPServer

    from scripts.review.annotation_studio.server import make_handler

    store = _make_store(tmp_path)
    store.close()
    out_dir = tmp_path / "gold_http"
    state = AnnotationStudioState(tmp_path / "ri.db", "reverend-insanity", out_dir)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(state))
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        base = f"http://127.0.0.1:{port}"
        with urllib.request.urlopen(f"{base}/") as r:
            assert r.status == 200
            assert b"EchoTales Annotation Studio" in r.read()
        with urllib.request.urlopen(f"{base}/api/meta") as r:
            meta = json.loads(r.read().decode("utf-8"))
            assert meta["novel_id"] == "reverend-insanity"
            assert len(meta["chapters"]) == 1
        with urllib.request.urlopen(f"{base}/api/chapter?number=1") as r:
            ch = json.loads(r.read().decode("utf-8"))
            assert len(ch["blocks"]) == 2
            assert ch["blocks"][0]["text"] == "Fang Yuan looked at his uncle."
        req = urllib.request.Request(
            f"{base}/api/annotations",
            data=json.dumps({"annotator": "adhyan", "mentions": []}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req) as r:
            saved = json.loads(r.read().decode("utf-8"))
            assert saved["saved"] is True
    finally:
        srv.shutdown()
        srv.server_close()
        state.close()


def test_save_stamps_status_writes_v2_and_leaves_v1_untouched(tmp_path: Path) -> None:
    store = _make_store(tmp_path)
    out_dir = tmp_path / "gold_v2"
    out_dir.mkdir()
    v1 = out_dir / "reverend-insanity-workspace.json"
    v1.write_text(json.dumps({"schema_version": 1, "annotator": "owner", "mentions": [], "claims": [{"id": "old"}]}))
    before = v1.read_bytes()
    try:
        res = save_workspace_and_export(
            out_dir,
            store,
            "reverend-insanity",
            {
                "annotator": "adhyan",
                "claims": [{"id": "new"}],
                "probes": [{"id": "ghost", "status": "machine_candidate"}],
            },
        )
        assert v1.read_bytes() == before
        saved = json.loads(Path(res["workspace"]).read_text())
        assert saved["schema_version"] == 2
        assert saved["claims"][0]["status"] == "human_independent"
        assert saved["claims"][0]["review"]["reviewer"] == "adhyan"
        assert saved["probes"] == [] and res["excluded_machine"] == 1
    finally:
        store.close()


def _seed_candidate(out_dir: Path, **over) -> dict:
    from echotales.pipeline.eval.annotation_records import write_candidates

    rec = {
        "cand_id": "cand-1", "id": "cand-1", "layer": "mentions", "status": "machine_candidate",
        "chapter": 1.0, "offset": 0, "surface": "Fang Yuan", "kind": "character", "alias_type": "RIGID_NAME",
        "identity": "Fang Yuan", "mention_category": "proper", "evidence_quote": "Fang Yuan",
        "evidence_start": 0, "evidence_end": 9, "evidence_ok": True,
        "machine_provenance": {"model_id": "m", "prompt_hash": "h", "run_id": "r"},
    } | over
    write_candidates(out_dir, "reverend-insanity", [rec])
    return rec


def test_review_approve_correct_reject_stamp_and_route(tmp_path: Path) -> None:
    from scripts.review.annotation_studio.server import ReviewError, apply_review

    store = _make_store(tmp_path)
    out_dir = tmp_path / "rev"
    try:
        _seed_candidate(out_dir)
        res = apply_review(out_dir, store, "reverend-insanity", {
            "cand_id": "cand-1", "action": "correct", "edited": {"identity": "Gu Yue Fang Yuan"},
            "seconds_on_item": 4.5, "reviewer": "adhyan",
        })
        rec = res["workspace"]["mentions"][0]
        assert rec["status"] == "human_verified" and rec["from_candidate"] == "cand-1"
        assert rec["review"]["edit_diff"] == {"identity": ["Fang Yuan", "Gu Yue Fang Yuan"]}
        assert rec["review"]["seconds_on_item"] == 4.5 and rec["review"]["reviewer"] == "adhyan"
        assert "cand_id" not in rec and "evidence_ok" not in rec
        # exported as per-record human gold, labelled human_verified
        exported = [json.loads(x) for x in (out_dir / "reverend-insanity-mentions.jsonl").read_text().splitlines()]
        assert exported[0]["identity"] == "Gu Yue Fang Yuan"
        try:
            apply_review(out_dir, store, "reverend-insanity", {"cand_id": "cand-1", "action": "approve"})
            raise AssertionError("second review must fail")
        except ReviewError:
            pass

        _seed_candidate(out_dir)
        res = apply_review(out_dir, store, "reverend-insanity", {"cand_id": "cand-1", "action": "reject", "reviewer": "adhyan"})
        assert res["candidate"]["status"] == "rejected_machine"
        assert len(res["workspace"]["mentions"]) == 1  # rejection adds nothing to the human workspace
    finally:
        store.close()


def test_http_validate_and_candidates_endpoints(tmp_path: Path) -> None:
    import threading
    import urllib.request
    from http.server import ThreadingHTTPServer

    from scripts.review.annotation_studio.server import make_handler

    store = _make_store(tmp_path)
    store.close()
    out_dir = tmp_path / "gold_val"
    _seed_candidate(out_dir)
    state = AnnotationStudioState(tmp_path / "ri.db", "reverend-insanity", out_dir)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(state))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        rep = json.loads(urllib.request.urlopen(f"{base}/api/validate").read())
        assert rep["unreviewed_machine"]["count"] == 1 and "summary" in rep
        assert len(json.loads(urllib.request.urlopen(f"{base}/api/candidates").read())["candidates"]) == 1
        assert json.loads(urllib.request.urlopen(f"{base}/api/meta").read())["pending_candidates"] == 1
    finally:
        srv.shutdown()
        srv.server_close()
        state.close()
