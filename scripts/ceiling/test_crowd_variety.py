"""Unit tests for deterministic crowd-member variety descriptors (synthetic text only, no novel text)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from scripts.ceiling import crowd_variety as cv


def test_five_elders_give_five_distinct_old_descriptors() -> None:
    members = cv.describe_crowd_members("elders", 5, seed=42)
    assert len(members) == 5
    descriptors = [m["descriptor"] for m in members]
    assert len(set(descriptors)) == 5

    old_markers = ("old", "elder", "elderly", "aged", "senior")
    for m in members:
        for key in ("age", "hair", "beard", "build", "expression", "descriptor"):
            assert m.get(key)
        assert any(tok in m["age"].lower() for tok in old_markers)


def test_same_seed_gives_same_output_and_different_seed_varies() -> None:
    a = cv.describe_crowd_members("warriors", 4, seed=101, text="armed warriors stand watch")
    b = cv.describe_crowd_members("warriors", 4, seed=101, text="armed warriors stand watch")
    c = cv.describe_crowd_members("warriors", 4, seed=202, text="armed warriors stand watch")
    assert a == b
    assert a != c


def test_group_facts_from_text_are_respected() -> None:
    text = "The clan elders kneel in white ceremonial garments before the stone hall."
    members = cv.describe_crowd_members("elders", 4, seed=7, text=text)
    assert len(members) == 4
    for m in members:
        assert "white ceremonial" in m["descriptor"].lower()


def test_explicit_group_facts_are_respected() -> None:
    members = cv.describe_crowd_members(
        "servants",
        3,
        seed=9,
        group_facts=["grey linen aprons"],
    )
    assert len(members) == 3
    assert len({m["descriptor"] for m in members}) == 3
    for m in members:
        assert "grey linen aprons" in m["descriptor"].lower()


def test_never_contradicts_named_character_locked_look() -> None:
    locked = {
        "clan_head": {
            "age": "middle-aged",
            "hair": "long black hair",
            "beard": "clean-shaven",
            "attire": "deep indigo robe",
        }
    }
    members = cv.describe_crowd_members(
        "elders",
        5,
        seed=12,
        text="Five elders in white ceremonial garments gather in the hall.",
        locked_looks=locked,
    )
    assert len(members) == 5
    for m in members:
        # Crowd elders must remain old and must not copy the named character's locked look
        assert m["hair"].lower() != "long black hair"
        assert "deep indigo robe" not in m["descriptor"].lower()


def test_locked_group_member_preserves_locked_traits() -> None:
    locked = {
        "elder_1": {
            "age": "elderly",
            "hair": "braided silver hair",
            "beard": "clean-shaven",
        }
    }
    members = cv.describe_crowd_members(
        "elders",
        3,
        seed=5,
        locked_looks=locked,
    )
    assert len(members) == 3
    assert members[0]["hair"] == "braided silver hair"
    assert members[0]["beard"] == "clean-shaven"
    assert len({m["descriptor"] for m in members}) == 3


def test_render_crowd_clause_is_concise_and_nonempty() -> None:
    members = cv.describe_crowd_members("clansmen", 3, seed=3)
    clause = cv.render_crowd_clause(members)
    assert clause
    assert "1." in clause or "member" in clause.lower() or len(clause.split(",")) >= 3


def test_env_flag_is_off_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ECHOTALES_CROWD_VARIETY", raising=False)
    assert cv.crowd_variety_enabled() is False
    for val in ("1", "true", "on", "yes"):
        monkeypatch.setenv("ECHOTALES_CROWD_VARIETY", val)
        assert cv.crowd_variety_enabled() is True
    monkeypatch.setenv("ECHOTALES_CROWD_VARIETY", "0")
    assert cv.crowd_variety_enabled() is False


def test_module_has_no_novel_specific_strings() -> None:
    src = Path(cv.__file__).read_text(encoding="utf-8").lower()
    for word in ("fang", "yuan", "klein", "lotm", "reverend"):
        assert not re.search(rf"\b{word}\b", src)


def test_render_crowd_clause_places_group_cues_once_after_roster() -> None:
    members = cv.describe_crowd_members("elders", 3, seed=7)
    clause = cv.render_crowd_clause(members, group_cues=["loose white robes", "solemn"])
    assert clause.startswith("1. ")
    assert "; 2. " in clause
    assert "; 3. " in clause
    assert clause.endswith("loose white robes, solemn")
    assert clause.count("loose white robes") == 1
    assert clause.count("solemn") == 1


def test_render_background_clause_for_named_subject_wide_shot() -> None:
    clause = cv.render_background_clause("elders", attire_cues=["grey robes"])
    assert clause == "background elders with varied faces and builds, in grey robes"
    no_attire = cv.render_background_clause("warriors", attire_cues=[])
    assert no_attire == "background warriors with varied faces and builds"


def test_filter_named_cues_drops_lead_costume_and_keeps_group_attire() -> None:
    named = ["deep green robes torn to shreds", "disheveled hair"]
    group_attire = ["torn deep green robes", "varied sect martial attire (NOT lead green)"]
    filtered = cv.filter_named_cues(group_attire, named)
    assert "torn deep green robes" not in filtered
    assert "varied sect martial attire (NOT lead green)" in filtered


def test_render_crowd_clause_single_member_has_no_numbering() -> None:
    members = cv.describe_crowd_members("cultivators", 1, seed=4)
    clause = cv.render_crowd_clause(members, group_cues=["varied sect martial attire"])
    assert clause
    assert not clause.startswith("1.")
    assert "1." not in clause
    assert "2." not in clause
    assert "varied sect martial attire" in clause


def test_render_crowd_and_background_rephrase_not_colour_positively() -> None:
    members = cv.describe_crowd_members("cultivators", 3, seed=4)
    crowd_clause = cv.render_crowd_clause(
        members,
        group_cues=["varied sect martial attire (NOT hero green)", "wary"],
    )
    assert "not " not in crowd_clause.lower()
    assert "green" not in crowd_clause.lower()
    assert "varied sect martial attire in browns, greys, blues and blacks" in crowd_clause

    bg_clause = cv.render_background_clause(
        "cultivators",
        attire_cues=["varied sect martial attire (NOT hero green)"],
    )
    assert "not " not in bg_clause.lower()
    assert "green" not in bg_clause.lower()
    assert "varied sect martial attire in browns, greys, blues and blacks" in bg_clause
