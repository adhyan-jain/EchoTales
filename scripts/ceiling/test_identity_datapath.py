"""Tests for identity data-path fixes (a) persona join, (b) subject_ref resolution, and unknown-age omission."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from unittest import mock

import pytest

from scripts.ceiling import auto_panel_engine as ape
from scripts.ceiling import run_autonomous_suite as ras
from scripts.ceiling import short_scene_prompt as ssp


def _make_persona_db(tmp_path: Path) -> Path:
    db_p = tmp_path / "persona_test.db"
    conn = sqlite3.connect(db_p)
    conn.executescript(
        """
        CREATE TABLE novel (id TEXT PRIMARY KEY);
        CREATE TABLE chapter (novel_id TEXT, number REAL, blocks_json TEXT);
        CREATE TABLE self_entity (id TEXT, novel_id TEXT, canonical_label TEXT, kind TEXT);
        CREATE TABLE self_persona_binding (
            id INTEGER PRIMARY KEY, self_id TEXT, persona_id TEXT,
            story_from_lb REAL, story_to_ub REAL
        );
        CREATE TABLE alias_binding (
            novel_id TEXT, alias TEXT, alias_norm TEXT, target_kind TEXT, target_id TEXT
        );
        CREATE TABLE attribute (
            id INTEGER PRIMARY KEY, novel_id TEXT, target_kind TEXT, target_id TEXT,
            key TEXT, value TEXT, learned_chapter INT, retracted_chapter INT,
            attribute_certainty TEXT, provenance_tag TEXT
        );
        INSERT INTO novel VALUES ('n');
        INSERT INTO chapter VALUES ('n', 1.0, '["b0","b1","b2","b3","b4","b5","b6","b7","b8","b9"]');
        INSERT INTO self_entity VALUES
            ('s_mira', 'n', 'Mira', 'SELF'),
            ('s_tam', 'n', 'Old Tam', 'SELF'),
            ('s_anon', 'n', 'Shadow Walker', 'SELF'),
            ('s_reborn', 'n', 'Lin Feng', 'SELF'),
            ('loc_1', 'n', 'Mountain Peak', 'LOCATION');
        INSERT INTO self_persona_binding VALUES
            (1, 's_mira', 'p_mira', 1.0, 999.0),
            (2, 's_tam', 'p_tam', 1.0, 999.0),
            (3, 's_anon', 'p_anon', 1.0, 999.0),
            (4, 's_reborn', 'p_reborn_b1', 1.0, 1.5),
            (5, 's_reborn', 'p_reborn_b2', 1.5, 999.0);
        INSERT INTO alias_binding VALUES
            ('n', 'Young Master Lin', 'young master lin', 'SELF', 's_reborn'),
            ('n', 'the mountain', 'the mountain', 'SELF', 'loc_1');
        INSERT INTO attribute (novel_id, target_kind, target_id, key, value, learned_chapter, retracted_chapter, attribute_certainty, provenance_tag) VALUES
            ('n', 'PERSONA', 'p_mira', 'age_band', 'adult', 1, NULL, 'designed', 'designed'),
            ('n', 'PERSONA', 'p_mira', 'age', '15', 1, NULL, 'established', 'text'),
            ('n', 'PERSONA', 'p_mira', 'gender', 'female', 1, NULL, 'established', 'text'),
            ('n', 'PERSONA', 'p_mira', 'hair_color', 'red', 1, NULL, 'established', 'text'),
            ('n', 'PERSONA', 'p_mira', 'skin_tone', 'pale', 1, NULL, 'established', 'text'),
            ('n', 'PERSONA', 'p_mira', 'typical_attire', 'grey wool cloak', 1, NULL, 'established', 'text'),
            ('n', 'PERSONA', 'p_mira', 'status', 'poor', 1, NULL, 'established', 'text'),
            ('n', 'PERSONA', 'p_tam', 'age_band', 'adult', 1, NULL, 'designed', 'designed'),
            ('n', 'PERSONA', 'p_tam', 'age_stage', 'elderly', 1, NULL, 'established', 'text'),
            ('n', 'PERSONA', 'p_tam', 'gender', 'male', 1, NULL, 'established', 'text'),
            ('n', 'PERSONA', 'p_tam', 'typical_attire', 'clothing of Old Tam’s chest', 1, NULL, 'established', 'text'),
            ('n', 'PERSONA', 'p_anon', 'age_band', 'adult', 1, NULL, 'designed', 'designed'),
            ('n', 'PERSONA', 'p_anon', 'gender', 'unknown', 1, NULL, 'unknown', 'text'),
            ('n', 'PERSONA', 'p_reborn_b1', 'typical_attire', 'green robes', 1, NULL, 'established', 'text'),
            ('n', 'PERSONA', 'p_reborn_b1', 'current_condition', 'covered in blood', 1, NULL, 'established', 'text'),
            ('n', 'PERSONA', 'p_reborn_b2', 'age', '15', 1, NULL, 'established', 'text'),
            ('n', 'PERSONA', 'p_reborn_b2', 'gender', 'male', 1, NULL, 'established', 'text');
        """
    )
    conn.commit()
    conn.close()
    return db_p


def test_extract_canon_cast_traits_joins_persona_and_omits_designed_adult(tmp_path: Path) -> None:
    db_p = _make_persona_db(tmp_path)
    bd = {
        "chapter": 1,
        "beats": [{"beat_index": 1, "block_from": 0, "block_to": 3}],
        "participants": {
            "named": [
                {"entity_id": "mira", "label": "Mira", "entry_block": 1, "appearance_cues": []},
                {"entity_id": "old_tam", "label": "Old Tam", "entry_block": 2, "appearance_cues": []},
                {"entity_id": "shadow", "label": "Shadow Walker", "entry_block": 2, "appearance_cues": []},
                {"entity_id": "lin_feng", "label": "Young Master Lin", "entry_block": 2, "appearance_cues": []},
            ]
        },
    }
    traits = ape.extract_canon_cast_traits(db_p, "n", None, bd)
    mira_txt = " ; ".join(traits["mira"]["cues"]).lower()
    assert "15 years old" in mira_txt
    assert "female" in mira_txt
    assert "red hair" in mira_txt
    assert "pale skin" in mira_txt
    assert "grey wool cloak" in mira_txt
    assert "poor" in mira_txt
    assert "adult" not in mira_txt
    assert traits["mira"].get("age") == "15"

    tam_txt = " ; ".join(traits["old_tam"]["cues"]).lower()
    assert "elderly" in tam_txt
    assert "male" in tam_txt
    assert "adult" not in tam_txt
    assert "clothing of old tam" not in tam_txt

    anon_txt = " ; ".join(traits["shadow"]["cues"]).lower()
    assert "adult" not in anon_txt
    assert "unknown" not in anon_txt
    assert "age" not in traits["shadow"]

    # Epoch-scoped persona binding: block 2 -> body1 (green robes, covered in blood), block 8 -> body2 (15yo male)
    b1_txt = " ; ".join(traits["lin_feng"]["cues"]).lower()
    assert "green robes" in b1_txt
    assert "covered in blood" in b1_txt
    assert "15 years old" not in b1_txt

    bd_later = {
        "chapter": 1,
        "beats": [{"beat_index": 1, "block_from": 6, "block_to": 9}],
        "participants": {
            "named": [{"entity_id": "lin_feng", "label": "Lin Feng / Young Master Lin", "entry_block": 8, "appearance_cues": []}]
        },
    }
    traits_later = ape.extract_canon_cast_traits(db_p, "n", None, bd_later)
    b2_txt = " ; ".join(traits_later["lin_feng"]["cues"]).lower()
    assert "15 years old" in b2_txt
    assert "green robes" not in b2_txt
    assert "covered in blood" not in b2_txt


def test_extract_canon_cast_traits_against_ri_baseline_db() -> None:
    db_p = Path("data/scratch/e2e_baseline_20261211/reverend-insanity.db")
    w01_p = Path("data/scratch/e2e_baseline_20261211/v7/ch1/bd/w01.json")
    w08_p = Path("data/scratch/e2e_baseline_20261211/v7/ch1/bd/w08.json")
    if not (db_p.exists() and w01_p.exists() and w08_p.exists()):
        pytest.skip("RI baseline DB or window breakdowns not present locally")

    w01 = json.loads(w01_p.read_text(encoding="utf-8"))
    t1 = ape.extract_canon_cast_traits(db_p, "reverend-insanity", None, w01)
    fy1 = " ; ".join(t1["fang_yuan"]["cues"]).lower()
    assert "deep green robes" in fy1
    assert "deathly pale skin" in fy1
    assert "male" in fy1
    assert "adult" not in fy1

    w08 = json.loads(w08_p.read_text(encoding="utf-8"))
    t8 = ape.extract_canon_cast_traits(db_p, "reverend-insanity", None, w08)
    fy8 = " ; ".join(t8["fang_yuan"]["cues"]).lower()
    assert "male" in fy8
    assert "deep green robes" not in fy8
    assert "covered in blood" not in fy8
    assert "deep red" not in fy8
    assert "adult" not in fy8


def test_resolve_subject_ref_handles_qualified_labels_and_groups() -> None:
    traits = {
        "fang_yuan": {"label": "Fang Yuan / Gu Yue Fang Yuan", "tier": "A"},
        "GROUP:post_ceremony_elders": {"label": "Gu Yue Clan Elders (crowd)", "tier": "crowd"},
    }
    assert ssp.resolve_subject_ref("Fang Yuan", traits) == "fang_yuan"
    assert ssp.resolve_subject_ref("Gu Yue Fang Yuan", traits) == "fang_yuan"
    assert ssp.resolve_subject_ref("fang_yuan (implied, as a shadowy figure)", traits) == "fang_yuan"
    assert ssp.resolve_subject_ref("post_ceremony_elders (crowd)", traits) == "GROUP:post_ceremony_elders"


def test_default_harness_resolves_subject_ref_with_short_prompt_off(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ECHOTALES_SHORT_SCENE_STATE", raising=False)
    monkeypatch.setenv("ECHOTALES_REPLAN", "1")
    assert ssp.enabled() is False

    bd = {
        "scene_id": "w01",
        "chapter": 1,
        "time": {"story_time": "dusk", "time_of_day": "sunset", "relation_to_previous": "later"},
        "location": {"name": "mountain cliff", "visual_details": ["jagged rock"], "lighting_weather": "dusk glow"},
        "participants": {
            "named": [{"entity_id": "fang_yuan", "label": "Fang Yuan", "epoch": "present", "appearance_cues": ["deep green robes", "long black hair"]}],
            "groups": [{"group_id": "post_ceremony_elders", "label": "Elders (crowd)", "composition": "surrounding"}],
        },
        "beats": [{"beat_index": 1, "block_from": 0, "block_to": 5, "summary": "Standoff on the cliff."}],
        "must_not_show": [],
        "implied_facts": [],
        "object_states": [],
        "figurative_spans": [],
    }
    bd_p = tmp_path / "w01.json"
    bd_p.write_text(json.dumps(bd), encoding="utf-8")

    db_p = _make_persona_db(tmp_path)
    anchor_p = tmp_path / "fy_anchor.png"
    from PIL import Image

    Image.new("RGB", (128, 128), (120, 100, 90)).save(anchor_p)

    fake_plan = {
        "panels": [
            {
                "panel_id": "p01",
                "beat_index": 1,
                "narrative_layer": "present",
                "setting_anchor": "on a mountain cliff",
                "caption_summary": "Fang Yuan stands on the cliff.",
                "shot_framing": "Medium shot",
                "time_grade": "Dusk",
                "subject_ref": "Fang Yuan",
                "subject_action_and_emotion": "calmly standing",
                "gaze_direction": "forward",
                "choreography": "standing alone on rock",
                "aspect_w": 768,
                "aspect_h": 960,
            }
        ]
    }
    det_calls: list[object] = []

    def fake_t2i(jobs):
        for j in jobs:
            j.out_path.parent.mkdir(parents=True, exist_ok=True)
            Image.new("RGB", (j.width, j.height), (80, 80, 80)).save(j.out_path)

    def fake_detail(jobs):
        for j in jobs:
            det_calls.append(j)
            j.out_path.parent.mkdir(parents=True, exist_ok=True)
            j.out_path.write_bytes(j.src_path.read_bytes())

    from scripts.ceiling.ccip_utils import FaceBox

    fake_face = [FaceBox(Image.new("RGB", (32, 32)), True, 0.9, (20, 20, 80, 80), (20, 20, 80, 80))]
    with (
        mock.patch("scripts.ceiling.run_autonomous_suite._chapter_facts", return_value=[]),
        mock.patch("scripts.ceiling.auto_panel_engine._planner_result", return_value=fake_plan),
        mock.patch("scripts.ceiling.auto_panel_engine.extract_world_bible_from_data", return_value=ape.WorldBible(
            world_id="reverend-insanity", genre_label="xianxia", combat_aesthetic="robes", attire_aesthetic="robes",
            elder_build_default="gaunt", forbidden_tropes="", world_forbidden_props=(), world_prop_replacements="",
            style_lead="2D cel-shaded anime",
        )),
        mock.patch("scripts.ceiling.auto_panel_engine._unload_ollama"),
        mock.patch("scripts.ceiling.auto_panel_engine.render_t2i_batch", side_effect=fake_t2i),
        mock.patch("scripts.ceiling.auto_panel_engine.render_face_detail_batch", side_effect=fake_detail),
        mock.patch("scripts.ceiling.auto_panel_engine.detect_faces", return_value=fake_face),
        mock.patch("scripts.ceiling.auto_panel_engine.embed_ccip", return_value=[0.0] * 8),
        mock.patch("scripts.ceiling.auto_panel_engine._vlm_check", return_value={"prop_error": "PASS", "setting_error": "PASS", "collage_error": "PASS"}),
        mock.patch("scripts.ceiling.run_autonomous_suite._vlm_check", return_value={"prop_error": "PASS"}),
    ):
        res = ras.run_chapter_scenes(
            "test", "n", db_p, 1, [bd_p], tmp_path / "out",
            picks={"fang_yuan": str(anchor_p)}, spec_key_map={"fang_yuan": "fy_body2"},
        )

    assert len(res["panels"]) == 1
    prompts_row = json.loads((tmp_path / "out" / "w01" / "prompts.jsonl").read_text(encoding="utf-8").splitlines()[0])
    assert prompts_row["subject_ref"] == "fang_yuan"
    assert "deep green robes" in prompts_row["prompt"]
    assert "chiseled diamond-oval masculine face" in prompts_row["prompt"]
    assert det_calls and det_calls[0].anchor_ref_path == anchor_p


def test_unknown_age_default_consumers_treat_adult_as_sentinel() -> None:
    """Confirm packages/ consumers are NOT safe for age_band='unknown' without refactoring (persona/build.py keeps 'adult')."""
    import importlib

    bible_mod = importlib.import_module("echotales.core.bible")
    interval_mod = importlib.import_module("echotales.core.interval")
    compiler = importlib.import_module("echotales.pipeline.render.compiler")

    ep = bible_mod.AppearanceEpoch(
        self_id="s1", persona_id="p1", epoch_label="e1", interval=interval_mod.FuzzyInterval.open_ended(1.0), age_band="unknown"
    )
    assert "unknown" in ep.summary_prompt_clause()
    cb = compiler.CharacterBrief(name="Hero", gender="male", age_band="unknown")
    pb = compiler.PanelBrief(novel_id="n", characters=[cb])
    secs, _, _, _ = compiler._characters(pb, compiler.PROFILES["noobai-xl-1.1"], compiler.AppearanceInText.SHORT)
    assert "unknown" in secs[0].text
