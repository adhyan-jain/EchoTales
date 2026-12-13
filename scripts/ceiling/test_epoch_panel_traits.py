import json
import sqlite3

from scripts.ceiling.auto_panel_engine import extract_canon_cast_traits


def test_epoch_traits_and_default_compatibility(tmp_path):
    db = tmp_path / "invented.db"
    with sqlite3.connect(db) as conn:
        conn.executescript('''
        CREATE TABLE chapter (novel_id TEXT, number INT, blocks_json TEXT);
        CREATE TABLE self_entity (id TEXT, novel_id TEXT, canonical_label TEXT, kind TEXT);
        CREATE TABLE self_persona_binding (self_id TEXT, persona_id TEXT, story_from_lb REAL, story_to_ub REAL);
        CREATE TABLE attribute (id INTEGER PRIMARY KEY, novel_id TEXT, target_kind TEXT, target_id TEXT,
          key TEXT, value TEXT, timeline_id TEXT, story_from_lb REAL, story_from_ub REAL,
          story_to_lb REAL, story_to_ub REAL, learned_chapter INT, learned_offset INT, observer_id TEXT,
          asserted_by TEXT, truth_status TEXT, retracted_chapter INT, retracted_offset INT,
          evidence TEXT, confidence REAL, attribute_certainty TEXT, provenance_tag TEXT);
        INSERT INTO chapter VALUES ('n', 1, '[0,1,2,3,4,5,6,7,8,9]');
        INSERT INTO self_entity VALUES ('s', 'n', 'Mira', 'SELF');
        INSERT INTO self_persona_binding VALUES ('s', 'p', 1, 2);
        INSERT INTO attribute VALUES (1, 'n', 'PERSONA', 'p', 'age_band', 'child', 'MAIN_TIMELINE', 1, 1, 1.5, 1.5, 1, 0, 'READER', 'NARRATOR', 'TRUE', NULL, NULL, '', 1, 'established', 'text');
        INSERT INTO attribute VALUES (2, 'n', 'PERSONA', 'p', 'age_band', 'adult', 'MAIN_TIMELINE', 1.5, 1.5, 2, 2, 1, 0, 'READER', 'NARRATOR', 'TRUE', NULL, NULL, '', 1, 'established', 'text');
        INSERT INTO attribute VALUES (4, 'n', 'PERSONA', 'p', 'outfit', 'blue coat', 'MAIN_TIMELINE', 1.5, 1.5, 2, 2, 1, 0, 'READER', 'NARRATOR', 'TRUE', NULL, NULL, '', 1, 'established', 'text');
        INSERT INTO attribute VALUES (3, 'n', 'PERSONA', 'p', 'outfit', 'unknown', 'MAIN_TIMELINE', 1, 1, 2, 2, 1, 0, 'READER', 'NARRATOR', 'TRUE', NULL, NULL, '', 1, 'unknown', 'text');
        ''')
    def scene(block):
        return {"chapter": 1, "participants": {"named": [{"entity_id": "m", "label": "Mira", "entry_block": block}]}}

    default = extract_canon_cast_traits(db, "n", None, scene(2))
    off = extract_canon_cast_traits(db, "n", None, scene(2), epoch_traits=False)
    assert json.dumps(default).encode() == json.dumps(off).encode()
    child = extract_canon_cast_traits(db, "n", None, scene(2), epoch_traits=True)["m"]
    adult = extract_canon_cast_traits(db, "n", None, scene(8), epoch_traits=True)["m"]
    assert child["age_band"] == "child"
    assert adult["age_band"] == "adult"
    assert adult["outfit"] == "blue coat"
    assert "outfit" not in child


def test_unavailable_record_and_off():
    from scripts.ceiling.run_autonomous_suite import _record_epoch_availability

    record = {"panel_id": "invented"}
    _record_epoch_availability(record, {"m": {"cues": []}}, False)
    assert record == {"panel_id": "invented"}
    _record_epoch_availability(record, {"m": {"cues": []}}, True)
    assert record["epoch_traits"] == "unavailable"
