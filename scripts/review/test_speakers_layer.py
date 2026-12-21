"""`speakers` layer review: sidecar export, never a GoldMention, correction, rejection, and the review lock."""

import json
import threading
from pathlib import Path

from echotales.core.enums import BlockType
from echotales.core.models import Block, Chapter
from echotales.core.store import Store

from scripts.review.annotation_studio.import_candidates import import_rows
from scripts.review.annotation_studio.server import (  # noqa: F401
    apply_review,
    load_workspace,
    make_handler,
)

NOVEL = "synthetic"
TEXT = "“Go,” said Alice. “Now!”"


def _setup(tmp_path: Path):
    store = Store(tmp_path / "s.db")
    store.add_novel(NOVEL, NOVEL, "fake.epub", "epub")
    store.add_chapter(Chapter(novel_id=NOVEL, number=1.0, title="c1", source_href="x",
                              blocks=[Block(index=0, block_type=BlockType.PROSE, text=TEXT)]))
    store.conn.commit()
    out = tmp_path / "out"
    out.mkdir()
    rows = []
    for start, quote, speaker in ((0, "“Go,”", "Alice"), (TEXT.index("“Now!”"), "“Now!”", "")):
        rows.append(json.dumps({
            "layer": "speakers", "chapter": 1.0, "evidence_chapter": 1, "evidence_start": start,
            "evidence_end": start + len(quote), "evidence_quote": quote, "speaker": speaker,
            "span_type": "speech", "note": "", "candidate_set": "reader_silver"}))
    rep = import_rows(rows, NOVEL, out, lambda ch: TEXT, candidate_set="reader_silver")
    assert rep["imported"] == 2 and rep["evidence_ok_true"] == 2 and rep["by_layer"] == {"speakers": 2}
    cands = [json.loads(x) for x in (out / f"{NOVEL}-candidates.reader_silver.jsonl").read_text().splitlines()]
    return store, out, {c["evidence_quote"]: c["cand_id"] for c in cands}


def _review(out, store, cid, action, **extra):
    return apply_review(out, store, NOVEL, {"cand_id": cid, "action": action, "reviewer": "owner", **extra})


def test_approve_writes_speakers_sidecar_and_never_a_gold_mention(tmp_path):
    store, out, ids = _setup(tmp_path)
    try:
        _review(out, store, ids["“Go,”"], "approve")
        sidecar = [json.loads(x) for x in (out / f"{NOVEL}-speakers.jsonl").read_text().splitlines()]
        assert [(r["speaker"], r["status"], r["provenance"]) for r in sidecar] == [("Alice", "human_verified", "human")]
        assert (out / f"{NOVEL}-mentions.jsonl").read_text().strip() == ""  # no GoldMention was created
        assert load_workspace(out, NOVEL)["mentions"] == []
    finally:
        store.close()


def test_correct_changes_speaker_and_reject_keeps_candidate_only(tmp_path):
    store, out, ids = _setup(tmp_path)
    try:
        res = _review(out, store, ids["“Now!”"], "correct", edited={"speaker": "Bob", "span_type": "thought"})
        assert res["candidate"]["review"]["edit_diff"] == {"speaker": ["", "Bob"], "span_type": ["speech", "thought"]}
        rec = load_workspace(out, NOVEL)["speakers"][0]
        assert (rec["speaker"], rec["span_type"], rec["status"]) == ("Bob", "thought", "human_verified")
        res = _review(out, store, ids["“Go,”"], "reject")
        assert res["candidate"]["status"] == "rejected_machine"
        assert len(load_workspace(out, NOVEL)["speakers"]) == 1
        sidecar = (out / f"{NOVEL}-speakers.jsonl").read_text().splitlines()
        assert len(sidecar) == 1 and json.loads(sidecar[0])["speaker"] == "Bob"
        assert (out / f"{NOVEL}-mentions.jsonl").read_text().strip() == ""
    finally:
        store.close()


def test_concurrent_approvals_both_persist(tmp_path):
    """Without the lock both threads load the same empty workspace and the later save drops the earlier one."""
    store, out, ids = _setup(tmp_path)
    try:
        barrier = threading.Barrier(2)
        errors: list[BaseException] = []

        def go(cid):
            try:
                barrier.wait()
                _review(out, store, cid, "approve")
            except BaseException as exc:
                errors.append(exc)

        threads = [threading.Thread(target=go, args=(cid,)) for cid in ids.values()]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert not errors, errors
        assert {r["from_candidate"] for r in load_workspace(out, NOVEL)["speakers"]} == set(ids.values())
        assert len((out / f"{NOVEL}-speakers.jsonl").read_text().splitlines()) == 2
        cands = [json.loads(x) for x in (out / f"{NOVEL}-candidates.reader_silver.jsonl").read_text().splitlines()]
        assert {c["status"] for c in cands} == {"human_verified"}
    finally:
        store.close()
