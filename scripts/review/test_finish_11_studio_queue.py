"""Manga-first ordering and review counts across synthetic candidate sets."""

import json
import threading
import urllib.request
from http.server import ThreadingHTTPServer

from echotales.core.enums import BlockType
from echotales.core.models import Block, Chapter
from echotales.core.store import Store

from scripts.review.annotation_studio.server import (
    AnnotationStudioState,
    load_workspace,
    make_handler,
)


def test_queue_counts_and_approval(tmp_path):
    novel = "synthetic"
    db = tmp_path / "studio.db"
    store = Store(db)
    store.add_novel(novel, novel, "fake.epub", "epub")
    for ch in range(1, 5):
        store.add_chapter(Chapter(novel_id=novel, number=float(ch), title=f"c{ch}", source_href="fake",
                                  blocks=[Block(index=0, block_type=BlockType.PROSE, text="Alice speaks.")]))
    store.conn.commit()
    store.close()
    out = tmp_path / "out"
    out.mkdir()
    rows = [
        ("other1", "a", 1, "mentions", {}, "machine_candidate"),
        ("speaker3", "a", 3, "mentions", {"note": "[speaker:Alice]"}, "machine_candidate"),
        ("character2", "a", 2, "characters", {}, "machine_candidate"),
        ("appearance3", "a", 3, "claims", {"category": "appearance_canon"}, "machine_candidate"),
        ("chapter4", "a", 4, "claims", {"category": "appearance_canon"}, "machine_candidate"),
        ("appearance1", "b", 1, "claims", {"category": "appearance_canon"}, "machine_candidate"),
        ("speaker1", "b", 1, "mentions", {"speaker": "Alice"}, "uncertain_machine"),
        ("approved", "b", 2, "claims", {"review": {"edit_diff": {}}}, "human_verified"),
        ("corrected", "b", 2, "claims", {"review": {"edit_diff": {"key": ["a", "b"]}}}, "human_verified"),
        ("rejected", "b", 2, "claims", {}, "rejected_machine"),
    ]
    for name in ("a", "b"):
        records = []
        for cid, candidate_set, chapter, layer, extra, status in rows:
            if candidate_set != name:
                continue
            records.append({"cand_id": cid, "candidate_set": name, "chapter": chapter, "layer": layer,
                            "status": status, "evidence_chapter": chapter, "evidence_start": 0,
                            "evidence_end": 5, "evidence_quote": "Alice", "offset": 0,
                            "surface": "Alice", "identity": "Alice", "kind": "character",
                            "alias_type": "RIGID_NAME", **extra})
        (out / f"{novel}-candidates.{name}.jsonl").write_text(
            "".join(json.dumps(record) + "\n" for record in records), encoding="utf-8")
    state = AnnotationStudioState(db, novel, out)
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler({novel: state}))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        def get(path):
            with urllib.request.urlopen(base + path) as response:
                return json.load(response)

        assert get("/api/candidates?chapter=1")["counts"] == {
            "a": {"total": 5, "pending": 5, "approved": 0, "corrected": 0, "rejected": 0},
            "b": {"total": 5, "pending": 2, "approved": 1, "corrected": 1, "rejected": 1},
        }
        queue = get("/api/queue")
        assert [r["cand_id"] for r in queue["candidates"]] == [
            "appearance1", "appearance3", "character2", "speaker1", "speaker3", "other1", "chapter4"]
        assert queue["pending_total"] == 7 and queue["counts"]["b"]["rejected"] == 1
        limited = get("/api/queue?limit=2&all=1")
        assert [r["cand_id"] for r in limited["candidates"]] == ["appearance1", "appearance3"]
        assert limited["pending_total"] == 7
        request = urllib.request.Request(base + "/api/review", data=json.dumps(
            {"cand_id": "speaker1", "action": "approve", "reviewer": "owner"}).encode(),
            headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(request) as response:
            assert json.load(response)["candidate"]["status"] == "human_verified"
        mention = load_workspace(out, novel)["mentions"][0]
        assert mention["status"] == "human_verified"
        assert mention["from_candidate"] == "speaker1" and mention["evidence_chapter"] == 1
        assert get("/api/candidates")["counts"]["b"]["approved"] == 2
    finally:
        server.shutdown()
        server.server_close()
        state.close()
