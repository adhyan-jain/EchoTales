"""Unit tests for per-character body-state ledger (synthetic text only, no novel text)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from scripts.ceiling import body_state as bs


def test_blood_in_battle_does_not_carry_after_reincarnation() -> None:
    ledger = bs.BodyStateLedger()
    ledger.update_from_text(
        character="hero",
        epoch="adult_life",
        scene="scene_battle",
        text="Covered in blood with a deep gash on his shoulder, his robes torn to shreds.",
    )
    battle_terms = ledger.render_prompt_terms("hero", "adult_life", "scene_battle")
    assert any("blood" in t.lower() for t in battle_terms["positive"])
    assert not any("blood" in t.lower() for t in battle_terms["negative"])

    ledger.update_from_text(
        character="hero",
        epoch="reborn_youth",
        scene="scene_awakening",
        text="He sits up on the wooden bed in a plain clean tunic, looking at his small hands.",
        age=15,
    )
    reborn_terms = ledger.render_prompt_terms("hero", "reborn_youth", "scene_awakening")
    assert not any("blood" in t.lower() for t in reborn_terms["positive"])
    assert not any("torn" in t.lower() for t in reborn_terms["positive"])
    assert any("blood" in t.lower() for t in reborn_terms["negative"])
    assert any("torn" in t.lower() for t in reborn_terms["negative"])


def test_tattered_clothes_never_appear_without_textual_cause() -> None:
    ledger = bs.BodyStateLedger()
    ledger.update_from_text(
        character="hero",
        epoch="youth",
        scene="scene_hall",
        text="He stands quietly in the courtyard wearing a simple dark robe.",
    )
    state = ledger.get_state("hero", "youth", "scene_hall")
    assert state["torn_clothes"] is False
    assert state["citations"]["torn_clothes"] is None

    terms = ledger.render_prompt_terms("hero", "youth", "scene_hall")
    assert not any("torn" in t.lower() or "tattered" in t.lower() for t in terms["positive"])
    assert any("torn" in t.lower() for t in terms["negative"])


def test_stated_wound_persists_across_panels_of_same_scene() -> None:
    ledger = bs.BodyStateLedger()
    ledger.update_from_text(
        character="guard",
        epoch="epoch_1",
        scene="scene_ambush",
        text="A blade slashes across his cheek, leaving a bleeding wound.",
    )
    # Panel 2 in the same scene and epoch does not restate the wound
    ledger.update_from_text(
        character="guard",
        epoch="epoch_1",
        scene="scene_ambush",
        text="He narrows his eyes and raises his lantern toward the alley.",
    )
    state = ledger.get_state("guard", "epoch_1", "scene_ambush")
    assert state["wounds"] is True
    assert state["citations"]["wounds"] is not None

    terms = ledger.render_prompt_terms("guard", "epoch_1", "scene_ambush")
    assert any("wound" in t.lower() for t in terms["positive"])
    assert not any("wound" in t.lower() for t in terms["negative"])


def test_scene_change_clears_wound_unless_restated() -> None:
    ledger = bs.BodyStateLedger()
    ledger.update_from_text(
        character="guard",
        epoch="epoch_1",
        scene="scene_ambush",
        text="A blade leaves a bleeding wound on his arm.",
    )
    ledger.update_from_text(
        character="guard",
        epoch="epoch_1",
        scene="scene_next_day",
        text="He walks down the market street at dawn.",
    )
    state = ledger.get_state("guard", "epoch_1", "scene_next_day")
    assert state["wounds"] is False
    assert state["blood"] is False
    assert state["citations"]["wounds"] is None


def test_age_band_15_year_old_adds_adult_beard_demonic_fangs_to_negative() -> None:
    ledger = bs.BodyStateLedger()
    ledger.update_from_text(
        character="protagonist",
        epoch="youth",
        scene="scene_1",
        text="A 15-year-old boy sits by the window in neat robes.",
        age=15,
    )
    state = ledger.get_state("protagonist", "youth", "scene_1")
    assert state["age_band"] == "teen"

    terms = ledger.render_prompt_terms("protagonist", "youth", "scene_1")
    neg_blob = ", ".join(terms["negative"]).lower()
    for forbidden in ("adult", "beard", "demonic", "fangs"):
        assert forbidden in neg_blob, f"expected {forbidden!r} in negative terms"


def test_every_active_state_cites_source_words() -> None:
    ledger = bs.BodyStateLedger()
    text = "Bloodstained sleeves and tattered clothes after the fall, with a bruised shoulder."
    ledger.update_from_text(
        character="scout",
        epoch="e1",
        scene="s1",
        text=text,
    )
    state = ledger.get_state("scout", "e1", "s1")
    for field in ("blood", "wounds", "torn_clothes"):
        if state[field]:
            cite = state["citations"][field]
            assert cite is not None
            assert cite.lower() in text.lower()


def test_env_flag_is_off_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ECHOTALES_BODY_STATE", raising=False)
    assert bs.body_state_enabled() is False
    for val in ("1", "true", "on", "yes"):
        monkeypatch.setenv("ECHOTALES_BODY_STATE", val)
        assert bs.body_state_enabled() is True
    monkeypatch.setenv("ECHOTALES_BODY_STATE", "0")
    assert bs.body_state_enabled() is False


def test_module_has_no_novel_specific_strings() -> None:
    src = Path(bs.__file__).read_text(encoding="utf-8").lower()
    for word in ("fang", "yuan", "klein", "lotm", "reverend"):
        assert not re.search(rf"\b{word}\b", src)


def test_positive_body_state_suppresses_opposite_clean_phrases() -> None:
    """Defect 2: bloodstained must suppress 'uninjured unmarked skin'; wounded must suppress 'clean unstained'."""
    st_blood = bs.extract_body_state("palm upturned to reveal the bloodied imprint", attire_text="Linen shirts")
    terms_blood = bs.render_body_state_terms(st_blood)
    pos_blood = terms_blood["positive_clause"].lower()
    assert "bloodstained" in pos_blood
    assert "uninjured unmarked skin" not in pos_blood
    assert "clean unstained" not in pos_blood

    st_wound = bs.extract_body_state("wounded warrior clutching his side", attire_text="martial attire")
    terms_wound = bs.render_body_state_terms(st_wound)
    pos_wound = terms_wound["positive_clause"].lower()
    assert "wounded" in pos_wound
    assert "clean unstained" not in pos_wound
    assert "uninjured unmarked skin" not in pos_wound


def test_negated_wound_does_not_trigger_wounded_and_robe_is_attire_gated() -> None:
    """Defect 2: s09 'no visible wound' must not trigger wounded; 'robe' only when attire says robe."""
    st = bs.extract_body_state(
        "A cluster of elders talk in low voices. forehead knocked against floor (no visible wound).",
        attire_text="Linen shirts",
    )
    assert st["wounds"] is False
    terms = bs.render_body_state_terms(st)
    pos = terms["positive_clause"].lower()
    assert "wounded" not in pos
    assert "robe" not in pos
    assert "clean unstained clothes" in pos

    st_robe = bs.extract_body_state("standing calmly", attire_text="ceremonial white robes")
    assert "clean unstained robe" in bs.render_body_state_terms(st_robe)["positive_clause"].lower()
