"""Unit tests for rule-based panel staging spec (synthetic text only, no novel text)."""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts.ceiling import staging_spec as ss


def _panel(
    *,
    subject_ref: str = "hero",
    participants: list[str] | None = None,
    action: str = "",
    setting: str = "",
) -> dict:
    return {
        "subject_ref": subject_ref,
        "participants": participants if participants is not None else [],
        "action": action,
        "setting": setting,
    }


def test_kneeling_elders_facing_memorial_tablets() -> None:
    p = _panel(
        subject_ref="GROUP:elders",
        participants=["elder_1", "elder_2", "elder_3"],
        action="kneeling elders bow in reverence facing memorial tablets",
        setting="ancestral hall",
    )
    spec = ss.extract_staging_spec(p)
    assert spec["relation"] == "worshipping"
    assert spec["facing"] == "toward_object"
    assert spec["formation"] == "rows"
    assert spec["object_of_focus"] is not None
    assert "tablet" in spec["object_of_focus"].lower()
    for field in ("relation", "facing", "formation", "object_of_focus"):
        assert spec["citations"][field], f"expected citation for {field}"
    clause = ss.render_staging_clause(spec)
    assert clause
    assert len(clause.split()) <= 15


def test_hostile_crowd_around_one_person() -> None:
    p = _panel(
        subject_ref="hero",
        participants=["hero", "crowd"],
        action="an angry hostile crowd surrounds him, closing in around one person",
        setting="courtyard",
    )
    spec = ss.extract_staging_spec(p)
    assert spec["relation"] == "hostile"
    assert spec["facing"] == "toward_focal"
    assert spec["formation"] == "ring"
    for field in ("relation", "facing", "formation"):
        assert spec["citations"][field]
    clause = ss.render_staging_clause(spec)
    assert clause
    assert len(clause.split()) <= 15


def test_two_people_talking_pair_toward_each_other() -> None:
    p = _panel(
        subject_ref="speaker_a",
        participants=["speaker_a", "speaker_b"],
        action="two people talking quietly in conversation",
        setting="corridor",
    )
    spec = ss.extract_staging_spec(p)
    assert spec["relation"] == "conversing"
    assert spec["facing"] == "toward_each_other"
    assert spec["formation"] == "pair"
    for field in ("relation", "facing", "formation"):
        assert spec["citations"][field]
    clause = ss.render_staging_clause(spec)
    assert clause
    assert len(clause.split()) <= 15


def test_allied_group_in_line() -> None:
    p = _panel(
        subject_ref="leader",
        participants=["leader", "guard_1", "guard_2"],
        action="allies stand beside him in a line behind the leader",
        setting="gatehouse",
    )
    spec = ss.extract_staging_spec(p)
    assert spec["relation"] == "allied"
    assert spec["formation"] == "line"
    assert spec["citations"]["relation"]
    assert spec["citations"]["formation"]


def test_examining_palms_hands_apart_not_clasped() -> None:
    p = _panel(
        subject_ref="hero",
        participants=["hero"],
        action="sitting alone, examining palms carefully",
        setting="wooden room",
    )
    spec = ss.extract_staging_spec(p)
    assert spec["hands"] is not None
    low = spec["hands"].lower()
    assert "apart" in low
    assert "not clasped" in low
    assert spec["citations"]["hands"]
    clause = ss.render_staging_clause(spec)
    assert "apart" in clause.lower()
    assert len(clause.split()) <= 15


def test_unknown_text_falls_back_to_solo_single() -> None:
    p = _panel(
        subject_ref="hero",
        participants=[],
        action="drifting mist over quiet water",
        setting="dusk",
    )
    spec = ss.extract_staging_spec(p)
    assert spec["relation"] == "solo"
    assert spec["facing"] == "toward_camera"
    assert spec["formation"] == "single"
    assert spec["object_of_focus"] is None
    assert spec["hands"] is None
    assert spec["citations"] == {
        "relation": None,
        "facing": None,
        "formation": None,
        "object_of_focus": None,
        "hands": None,
    }
    clause = ss.render_staging_clause(spec)
    assert len(clause.split()) <= 15


def test_every_non_none_field_has_citation_from_input() -> None:
    p = _panel(
        subject_ref="hero",
        participants=["hero", "acolyte_1", "acolyte_2"],
        action="kneeling in prayer facing the stone altar, hands clasped",
        setting="temple",
    )
    spec = ss.extract_staging_spec(p)
    blob = f"{p['action']} {p['setting']}".lower()
    for field in ("relation", "facing", "formation", "object_of_focus", "hands"):
        cite = spec["citations"][field]
        if cite is not None:
            assert cite.lower() in blob


def test_env_flag_is_off_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ECHOTALES_STAGING_SPEC", raising=False)
    assert ss.staging_spec_enabled() is False
    for val in ("1", "true", "on", "yes"):
        monkeypatch.setenv("ECHOTALES_STAGING_SPEC", val)
        assert ss.staging_spec_enabled() is True
    monkeypatch.setenv("ECHOTALES_STAGING_SPEC", "0")
    assert ss.staging_spec_enabled() is False


def test_mirror_reflection_is_solo_and_corner_noun_not_hostile() -> None:
    """Defect 3: l07 mirror/reflection scene must be solo, never 'hostile, facing focal subject'."""
    p = _panel(
        subject_ref="hero",
        participants=[],
        action="tilts head slightly, downward toward his own reflection in the mirror, stillness of horror",
        setting="the crimson moonlight illuminating the corner of the cracked dressing mirror",
    )
    spec = ss.extract_staging_spec(p)
    assert spec["relation"] == "solo"
    assert spec["formation"] == "single"
    assert "hostile" not in ss.render_staging_clause(spec).lower()


def test_single_person_and_pair_of_eyes_do_not_trigger_ring_or_pair() -> None:
    """Defect 3: s02 single woman shouting must not get 'hostile ring'; 'pair of eyes' must not get 'pair'."""
    p_s02 = _panel(
        subject_ref="GROUP:factions",
        participants=[],
        action="A single female cultivator stands rigid and shaking with fury, one hand pointing at her enemy, a few blurred warriors stand ringed behind her",
        setting="open mountainside clearing, seen from the encircling ring",
    )
    spec_s02 = ss.extract_staging_spec(p_s02)
    assert spec_s02["relation"] == "solo"
    assert spec_s02["formation"] == "single"

    p_eyes = _panel(
        subject_ref="hero",
        participants=[],
        action="A pair of clear young eyes, full of complex feeling",
        setting="inside a room at an open wooden window",
    )
    spec_eyes = ss.extract_staging_spec(p_eyes)
    assert spec_eyes["formation"] == "single"
    assert ss.staging_spec_enabled() is False


def test_module_has_no_novel_specific_strings() -> None:
    src = Path(ss.__file__).read_text(encoding="utf-8").lower()
    for word in ("fang", "yuan", "klein", "lotm", "reverend"):
        assert word not in src
