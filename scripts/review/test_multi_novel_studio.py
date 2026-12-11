"""Studio serves several novels from one out-dir: routing by ?novel=, and gold safety across novels."""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from echotales.core.enums import BlockType
from echotales.core.models import Block, Chapter
from echotales.core.store import Store
from echotales.pipeline.eval.annotation_records import read_candidates
from echotales.pipeline.eval.studio_adapter import load_workspace, to_goldset

from scripts.review.annotation_studio.import_candidates import import_rows
from scripts.review.annotation_studio.server import (
    AnnotationStudioState,
    apply_review,
    discover_states,
    make_handler,
)

RI, LOTM = "reverend-insanity", "lord-of-the-mysteries"
STORY = {RI: "Fang Yuan looked at his uncle.", LOTM: "Klein Moretti woke with a headache."}


def _db(tmp_path: Path, novel: str) -> Path:
    db = tmp_path / f"{novel}.db"
    store = Store(db)
    store.add_novel(novel, novel, "x.epub", "epub")
    store.add_chapter(Chapter(novel_id=novel, number=1.0, title="c1", source_href="c1.html",
                              blocks=[Block(index=0, block_type=BlockType.PROSE, text=STORY[novel])]))
    store.conn.commit()
    store.close()
    return db


def _mention(surface: str) -> str:
    return json.dumps({"layer": "mentions", "chapter": 1, "offset": 0, "surface": surface, "identity": surface,
                       "kind": "character", "alias_type": "RIGID_NAME", "evidence_quote": surface,
                       "evidence_start": 0, "evidence_end": len(surface), "evidence_chapter": 1,
                       "model_id": "gpt-6.2", "run_id": "orig"})


def _setup(tmp_path: Path) -> tuple[Path, dict[str, AnnotationStudioState]]:
    out = tmp_path / "studio"
    dbs = tmp_path / "db"
    dbs.mkdir()
    for n in (RI, LOTM):
        _db(dbs, n)
        import_rows([_mention(STORY[n].split(" looked")[0].split(" woke")[0])], n, out,
                    lambda ch, n=n: STORY[n], run_id="r", candidate_set="owner_gpt62")
    return out, discover_states(dbs / f"{RI}.db", RI, out, db_dir=dbs)


def test_discover_finds_every_novel_with_candidates_and_a_db(tmp_path: Path) -> None:
    out, states = _setup(tmp_path)
    try:
        assert list(states) == [RI, LOTM]  # primary first = default
        (out / "ghost-novel-candidates.owner_gpt62.jsonl").write_text("{}\n")
        assert "ghost-novel" not in discover_states(tmp_path / "db" / f"{RI}.db", RI, out, db_dir=tmp_path / "db")
    finally:
        for s in states.values():
            s.close()


def test_http_routes_by_novel_and_rejects_unknown(tmp_path: Path) -> None:
    _, states = _setup(tmp_path)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(states))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    get = lambda p: json.loads(urllib.request.urlopen(base + p).read())  # noqa: E731
    try:
        assert get("/api/meta")["novel_id"] == RI  # no ?novel= means the primary
        meta = get(f"/api/meta?novel={LOTM}")
        assert meta["novel_id"] == LOTM and meta["novels"] == [RI, LOTM]
        assert all(c["split"] == "" for c in meta["chapters"])  # the dev/test split was drawn for RI only
        assert get("/api/meta")["chapters"][0]["split"] == "dev"
        c = get(f"/api/candidates?novel={LOTM}")["candidates"]
        assert len(c) == 1 and c[0]["surface"] == "Klein Moretti"
        assert get(f"/api/chapter?number=1&novel={LOTM}")["blocks"][0]["text"] == STORY[LOTM]
        try:
            urllib.request.urlopen(f"{base}/api/meta?novel=nope")
            raise AssertionError("unknown novel must 404")
        except urllib.error.HTTPError as e:
            assert e.code == 404
    finally:
        srv.shutdown()
        srv.server_close()
        for s in states.values():
            s.close()


def test_review_in_one_novel_never_touches_another(tmp_path: Path) -> None:
    out, states = _setup(tmp_path)
    try:
        ri_before = (out / f"{RI}-candidates.owner_gpt62.jsonl").read_bytes()
        cid = read_candidates(out, LOTM)[0]["cand_id"]
        apply_review(out, states[LOTM].store, LOTM, {"cand_id": cid, "action": "approve", "reviewer": "o"})
        assert len(to_goldset(load_workspace(out, LOTM)).mentions) == 1
        assert to_goldset(load_workspace(out, RI)).mentions == []  # RI has no human record
        assert (out / f"{RI}-candidates.owner_gpt62.jsonl").read_bytes() == ri_before
        assert not (out / f"{RI}-workspace.v2.json").exists()
        assert (out / f"{LOTM}-mentions.jsonl").exists() and not (out / f"{RI}-mentions.jsonl").exists()
    finally:
        for s in states.values():
            s.close()


def test_new_novel_rows_are_machine_candidates_and_excluded_from_gold(tmp_path: Path) -> None:
    out, states = _setup(tmp_path)
    try:
        recs = read_candidates(out, LOTM)
        assert all(r["status"] == "machine_candidate" and r["evidence_ok"] is True for r in recs)
        assert recs[0]["machine_provenance"]["model_id"] == "gpt-6.2"
        assert to_goldset(load_workspace(out, LOTM)).mentions == []  # nothing is gold until approved
        # re-importing the same drafts (a later cumulative zip repeats earlier rows) adds nothing
        rep = import_rows([_mention("Klein Moretti")], LOTM, out, lambda ch: STORY[LOTM], run_id="r2",
                          candidate_set="owner_gpt62")
        assert rep["imported"] == 0 and rep["already_present"] == 1
    finally:
        for s in states.values():
            s.close()
