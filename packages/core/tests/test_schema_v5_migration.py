"""A database created with the v4 DDL opens under the v5 Store with old rows intact and the new surface present."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from echotales.core.enums import AliasType, DesignationType, FrameType
from echotales.core.store import SCHEMA_VERSION, Store

FIXTURE = Path(__file__).parent / "fixtures" / "schema_v4.sql"

NEW_TABLES = {
    "ledger_observation", "ledger_argument", "ledger_claim", "continuity_edge", "hypothesis", "projection_support",
    "epistemic_state", "world_rule",
}


def _v4_database(path: Path) -> None:
    conn = sqlite3.connect(path)
    conn.executescript(FIXTURE.read_text())
    conn.execute("INSERT INTO schema_meta(key, value) VALUES ('version', '4')")
    conn.execute("INSERT INTO novel(id, title, source_path, adapter) VALUES ('n', 'Old Novel', 'p', 'generic')")
    conn.execute(
        "INSERT INTO narrative_segment(id, novel_id, chapter_from, offset_from, chapter_to, offset_to, timeline_id,"
        " story_seq_from, story_seq_to, segment_type, narrative_layer, canonicity, confidence)"
        " VALUES ('s1','n',1,0,1,50,'MAIN_TIMELINE',1,1,'MAIN','MAIN','CANONICAL',1.0)"
    )
    conn.execute(
        "INSERT INTO alias_binding(novel_id, alias, alias_norm, alias_type, target_kind, target_id, timeline_id,"
        " story_from_lb, story_from_ub, story_to_lb, story_to_ub, learned_chapter, learned_offset, observer_id,"
        " asserted_by, truth_status, evidence, confidence)"
        " VALUES ('n','Old Name','old name','RIGID_NAME','SELF','n:a','MAIN_TIMELINE',0,0,100,100,1,0,'READER',"
        " 'NARRATOR','TRUE','',1.0)"
    )
    conn.commit()
    conn.close()


def test_v4_database_opens_under_v5_with_rows_intact(tmp_path: Path) -> None:
    db = tmp_path / "old.db"
    _v4_database(db)
    assert SCHEMA_VERSION == 5
    with Store(db) as s:
        tables = {r["name"] for r in s.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert tables >= NEW_TABLES
        seg_cols = {r["name"] for r in s.conn.execute("PRAGMA table_info(narrative_segment)")}
        alias_cols = {r["name"] for r in s.conn.execute("PRAGMA table_info(alias_binding)")}
        assert {"frame_type", "parent_segment_id", "frame_reliability"} <= seg_cols
        assert {"designation_type", "audience_scope", "asserted_by_id"} <= alias_cols
        assert s.conn.execute("SELECT value FROM schema_meta WHERE key='version'").fetchone()[0] == "5"

        assert s.get_novel("n") is not None
        (seg,) = s.get_segments("n")
        assert seg.id == "s1" and seg.frame_type is FrameType.PRIMARY and seg.parent_segment_id is None
        (alias,) = s.all_aliases("n")
        assert alias.alias == "Old Name" and alias.alias_type is AliasType.RIGID_NAME
        assert alias.designation_type is None and alias.effective_designation_type is DesignationType.NAME

    # Reopening is idempotent (every migration step is guarded).
    with Store(db) as s:
        assert len(s.all_aliases("n")) == 1


def test_read_only_open_of_a_v4_database_reads_segments_and_claims(tmp_path: Path) -> None:
    # breakdown/context_pack opens canonical databases read-only and skips _migrate; the full suite caught
    # get_segments and the claims read failing on such a database (frame columns and ledger tables absent).
    import sqlite3

    from echotales.core.state import StateResolver
    from echotales.core.store import Store

    db = tmp_path / "v4.db"
    raw = sqlite3.connect(db)
    raw.executescript(FIXTURE.read_text())
    raw.execute(
        "INSERT INTO narrative_segment(id, novel_id, chapter_from, offset_from, chapter_to, offset_to, timeline_id,"
        " story_seq_from, story_seq_to, segment_type, narrative_layer, canonicity, confidence)"
        " VALUES ('s1','n1',1,0,1,9,'main',0,1,'MAIN','MAIN','CANONICAL',1.0)"
    )
    raw.commit()
    raw.close()
    store = Store.__new__(Store)
    store.path = str(db)
    store.conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    store.conn.row_factory = sqlite3.Row
    segs = store.get_segments("n1")
    assert [s.id for s in segs] == ["s1"]
    assert store.list_claims("n1") == []
    assert store.list_epistemic_states("n1") == []
    StateResolver(store, "n1")
