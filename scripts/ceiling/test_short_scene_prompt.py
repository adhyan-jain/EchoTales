"""T1 short scene-state prompt: DB persona identity codes, CLIP budget survival, flag off by default (synthetic inputs only)."""

from __future__ import annotations

import importlib
import sqlite3
from pathlib import Path

import pytest

from scripts.ceiling import auto_panel_engine as ape
from scripts.ceiling import short_scene_prompt as ssp
from scripts.ceiling import style_lock as sl
from scripts.ceiling.test_style_lock import _sample_bible, _sample_panel


def _db(tmp_path: Path) -> Path:
    p = tmp_path / "t.db"
    c = sqlite3.connect(p)
    c.executescript(
        """
        CREATE TABLE self_entity (id TEXT, novel_id TEXT, canonical_label TEXT);
        CREATE TABLE self_persona_binding (self_id TEXT, persona_id TEXT);
        CREATE TABLE attribute (id INTEGER PRIMARY KEY, target_kind TEXT, target_id TEXT, key TEXT, value TEXT,
                                learned_chapter INT, retracted_chapter INT);
        INSERT INTO self_entity VALUES ('s1','n','Mira'), ('s2','n','Old Tam');
        INSERT INTO self_persona_binding VALUES ('s1','p1'), ('s2','p2');
        INSERT INTO attribute (target_kind,target_id,key,value,learned_chapter) VALUES
          ('PERSONA','p1','age','15',1), ('PERSONA','p1','age_band','adult',1), ('PERSONA','p1','gender','female',1),
          ('PERSONA','p1','hair_color','red',1), ('PERSONA','p1','typical_attire','clothing of Mira''s chest',1),
          ('PERSONA','p1','distinguishing_features','complicated look',1),
          ('PERSONA','p2','age_band','adult',1), ('PERSONA','p2','gender','male',1), ('PERSONA','p2','gender','unknown',1),
          ('PERSONA','p2','typical_attire','grey wool cloak',3);
        """
    )
    c.commit()
    c.close()
    return p


def test_flag_off_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ECHOTALES_SHORT_SCENE_STATE", raising=False)
    assert ssp.enabled() is False
    assert "a single figure" not in ape.compile_autonomous_prompt(_sample_panel(), _sample_bible(), {})


def test_persona_rows_join_through_binding_and_respect_chapter(tmp_path: Path) -> None:
    db = _db(tmp_path)
    rows = ssp.persona_identity_rows(db, "n", "Mira", 1)
    assert rows["hair_color"] == ["red"] and rows["age"] == ["15"]
    # the attire row of Old Tam was learned in chapter 3, after the chapter we ask about
    assert "typical_attire" not in ssp.persona_identity_rows(db, "n", "Old Tam", 2)
    assert ssp.persona_identity_rows(db, "n", "Old Tam", 3)["typical_attire"] == ["grey wool cloak"]
    assert ssp.persona_identity_rows(None, "n", "Mira", 1) == {}


def test_explicit_age_beats_bare_adult_band_and_noisy_rows_are_dropped(tmp_path: Path) -> None:
    rows = ssp.persona_identity_rows(_db(tmp_path), "n", "Mira", 1)
    code = ssp.identity_code("Mira", [], rows)
    assert code["who"] == "teenage girl"
    assert code["hair"] == "red hair"
    assert code["outfit"] == ""  # "clothing of Mira's chest" is an extraction artefact, not an outfit
    assert code["mark"] == ""  # "complicated look" names no visible mark


def test_adult_band_only_when_nothing_more_specific(tmp_path: Path) -> None:
    rows = ssp.persona_identity_rows(_db(tmp_path), "n", "Old Tam", 3)
    assert ssp.identity_code("Old Tam", [], rows)["who"] == "adult man"
    assert ssp.identity_code("Old Tam", ["white-haired, wrinkled elder"], rows)["who"] == "elderly man"
    assert ssp.identity_code("Nobody", [], {})["who"] == ""


def test_cues_supply_hair_outfit_and_mark_without_db_rows() -> None:
    code = ssp.identity_code(
        "Fang", ["disheveled hair", "deep green robes torn to shreds", "a scar across the left cheek", "he is 15 years old"], {}
    )
    assert code["hair"] == "disheveled hair"
    assert "robes" in code["outfit"]
    assert "scar" in code["mark"]
    assert code["who"] == "teenage man" or code["who"].endswith("boy")


def test_ledger_costume_overrides_cue_outfit() -> None:
    code = ssp.identity_code("A", ["blue coat"], {}, costume="grey tunic")
    assert code["outfit"] == "grey tunic"


def test_figure_count_only_when_text_names_no_one_else() -> None:
    assert ssp.figure_count_phrase("A", False, "stands at the window", ["B"]) == "a single figure alone in frame"
    assert ssp.figure_count_phrase("A", False, "faces B across the table", ["B"]) == ""
    assert ssp.figure_count_phrase("A", False, "elders gather around", []) == ""
    assert ssp.figure_count_phrase("GROUP:x", True, "anything", []) == ""


def test_compiled_prompt_fits_clip_budget_and_keeps_lead_and_subject() -> None:
    long = "a very long clause " * 12
    prompt, rep = ssp.compile_short_prompt(
        style_lead=sl.STYLE_LOCK_ANCHOR, era_phrase="17th-century China (Ming/Qing transition) with Daoist/alchemical, clan halls, clan robes",
        c_label="Fang Yuan", c_info={"persona_rows": {"gender": ["male"], "age": ["15"], "hair_color": ["black"]}},
        cues=["deep green robes", "a scar on the cheek"], is_group=False, costume="", shot=long, action=long, gaze=long,
        setting=long, time_grade="night", choreography=long, other_labels=[],
    )
    count_tokens = importlib.import_module("echotales.pipeline.persona.prompt").count_tokens

    assert count_tokens(prompt) <= 77 and rep["tokens"] <= 77
    assert rep["kept"][:2] == ["lead", "subject"]
    assert "teenage boy" in prompt and "black hair" in prompt
    assert rep["dropped"], "a long scene line must lose its lowest-priority clauses, and the report must say which"
    assert "choreo" in rep["dropped"] or "gaze" in rep["dropped"]


def test_compile_autonomous_prompt_uses_short_path_under_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ECHOTALES_SHORT_SCENE_STATE", "1")
    wb = _sample_bible(style_lead=f"{sl.STYLE_LOCK_ANCHOR} medieval hall, wooden beams")
    neg: list[str] = []
    pr = ape.compile_autonomous_prompt(
        _sample_panel(), wb, {"hero": {"label": "Hero", "cues": ["a boy of 15", "dark coat"], "tier": "A"}}, negative_out=neg
    )
    assert pr.startswith(sl.STYLE_LOCK_ANCHOR.rstrip("."))
    assert "Hero" in pr and "dark coat" in pr and "single figure" in pr
    assert neg == list(sl.STYLE_LOCK_NEGATIVE_TERMS)
    count_tokens = importlib.import_module("echotales.pipeline.persona.prompt").count_tokens

    assert count_tokens(pr) <= 77


def test_planner_label_resolves_to_cast_entity_and_places_stay_unresolved() -> None:
    traits = {
        "fang_yuan": {"label": "Fang Yuan", "tier": "A"},
        "fang_zhi": {"label": "Fang Zhi", "tier": "B"},
        "GROUP:elders": {"label": "Gu Yue Clan Elders", "tier": "crowd"},
    }
    r = ssp.resolve_subject_ref
    assert r("fang_yuan", traits) == "fang_yuan"
    assert r("Fang Yuan", traits) == "fang_yuan"
    assert r("Fang Yuan’s feet and lower legs", traits) == "fang_yuan"
    assert r("Fang Yuan and the surrounding siege forces", traits) == "fang_yuan"
    assert r("The siege forces and Fang Zhi", traits) == "fang_zhi"
    assert r("The cavernous chamber and its surroundings", traits) == "The cavernous chamber and its surroundings"
    assert r("GROUP:elders", traits) == "GROUP:elders"
    assert r("none", traits) == "none"


def test_non_cast_subject_gets_label_only_and_underscored_time_is_spaced() -> None:
    prompt, rep = ssp.compile_short_prompt(
        style_lead="lead", era_phrase="", c_label="The cavern", c_info={}, cues=[], is_group=False, costume="", shot="wide",
        action="light filters in", gaze="", setting="a lair", time_grade="dim_mountain_light", choreography="", other_labels=[],
    )
    assert "person" not in prompt and "dim mountain light" in prompt and rep["identity"] == {}


def test_descriptor_subject_resolves_only_when_unique() -> None:
    traits = {"chief": {"label": "North Clan Head"}}
    assert ssp.resolve_subject_ref("the clan head", traits) == "chief"
    traits["other"] = {"label": "South Clan Head"}
    assert ssp.resolve_subject_ref("the clan head", traits) == "the clan head"
