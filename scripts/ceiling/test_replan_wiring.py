"""Tests for Re-plan 2026-12-06 wiring into auto_panel_engine (tests first)."""

from __future__ import annotations

import importlib

import pytest

from scripts.ceiling import action_pose, body_state, crowd_variety, staging_spec, style_lock
from scripts.ceiling import auto_panel_engine as ape
from scripts.ceiling.world_director import WorldBible


def count_tokens(text: str) -> int:
    return int(importlib.import_module("echotales.pipeline.persona.prompt").count_tokens(text))

_ALL_REPLAN_FLAGS = (
    "ECHOTALES_STYLE_LOCK",
    "ECHOTALES_STAGING_SPEC",
    "ECHOTALES_BODY_STATE",
    "ECHOTALES_CROWD_VARIETY",
    "ECHOTALES_ACTION_POSE",
    "ECHOTALES_REPLAN",
)


def _clear_flags(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in _ALL_REPLAN_FLAGS:
        monkeypatch.delenv(name, raising=False)


def _fixture_bible() -> WorldBible:
    return WorldBible(
        world_id="test-world",
        genre_label="xianxia",
        combat_aesthetic="qi blasts",
        attire_aesthetic="simple linen robes",
        elder_build_default="gaunt elder",
        forbidden_tropes="",
        style_lead="Muted ink-wash palette.",
    )


def _fixture_traits() -> dict[str, dict[str, object]]:
    return {
        "hero": {
            "label": "Fang Yuan",
            "cues": ["15-year-old boy", "short black hair", "dark eyes", "green robe"],
        },
        "GROUP:elders": {
            "label": "clan elders",
            "tier": "crowd",
            "count": 4,
            "cues": ["five elders", "grey robes", "stern"],
        },
    }


def _fixture_panels() -> list[ape.AutoPanelSpec]:
    return [
        ape.AutoPanelSpec(
            panel_id="p01",
            beat_index=0,
            shot_framing="Medium shot",
            time_grade="Dawn light",
            subject_ref="hero",
            subject_action_and_emotion="examining his palms calmly",
            gaze_direction="looking down at his hands",
            choreography="",
            setting_anchor="Quiet stone courtyard",
        ),
        ape.AutoPanelSpec(
            panel_id="p02",
            beat_index=1,
            shot_framing="Close-up",
            time_grade="Cold moonlight",
            subject_ref="hero",
            subject_action_and_emotion="standing in bloodstained robes",
            gaze_direction="staring out of the window",
            choreography="alone by the sill",
            setting_anchor="Wooden study",
            narrative_layer="past",
        ),
        ape.AutoPanelSpec(
            panel_id="p03",
            beat_index=2,
            shot_framing="Wide shot",
            time_grade="Torchlight",
            subject_ref="GROUP:elders",
            subject_action_and_emotion="hostile elders surrounding him",
            gaze_direction="glaring at the youth",
            choreography="forming a ring",
            setting_anchor="Ancestral hall",
        ),
    ]


def test_all_flags_off_byte_identical_to_baseline(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_flags(monkeypatch)
    wb = _fixture_bible()
    traits = _fixture_traits()
    panels = _fixture_panels()

    expected = {
        "p01": (
            "Muted ink-wash palette. Medium shot. Setting: Quiet stone courtyard. Dawn light. "
            "Fang Yuan: 15-year-old boy; short black hair; dark eyes; green robe, "
            "examining his palms calmly, looking down at his hands. "
            "Appearance & attire: 15-year-old boy; short black hair; dark eyes; green robe. "
            "Natural colouring unchanged by the coloured light: black hair, dark eyes."
        ),
        "p02": (
            "Muted ink-wash palette. Close-up. Setting: Wooden study. "
            "Muted desaturated flashback memory lighting, Cold moonlight. "
            "Fang Yuan: standing in bloodstained robes, staring out of the window. "
            "Appearance & attire: 15-year-old boy; short black hair; dark eyes; green robe. "
            "alone by the sill."
        ),
        "p03": (
            "Muted ink-wash palette. Wide shot. Setting: Ancestral hall. Torchlight. "
            "clan elders: five elders; grey robes; stern, hostile elders surrounding him, glaring at the youth. "
            "Appearance & attire: five elders; grey robes; stern, simple linen robes. forming a ring."
        ),
    }

    for pnl in panels:
        got = ape.compile_autonomous_prompt(pnl, wb, traits)  # type: ignore[arg-type]
        assert got == expected[pnl.panel_id], f"panel {pnl.panel_id} drifted with all flags off"


def test_replan_umbrella_flag_enables_all_five(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_flags(monkeypatch)
    assert not style_lock.style_lock_enabled()
    assert not staging_spec.staging_spec_enabled()
    assert not body_state.body_state_enabled()
    assert not crowd_variety.crowd_variety_enabled()
    assert not action_pose.action_pose_enabled()

    monkeypatch.setenv("ECHOTALES_REPLAN", "1")
    assert style_lock.style_lock_enabled()
    assert staging_spec.staging_spec_enabled()
    assert body_state.body_state_enabled()
    assert crowd_variety.crowd_variety_enabled()
    assert action_pose.action_pose_enabled()


def test_body_state_flag_wires_positive_and_negative(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_flags(monkeypatch)
    monkeypatch.setenv("ECHOTALES_BODY_STATE", "1")
    wb = _fixture_bible()
    traits = _fixture_traits()
    pnl = _fixture_panels()[0]
    neg: list[str] = []

    pr = ape.compile_autonomous_prompt(pnl, wb, traits, negative_out=neg)  # type: ignore[arg-type]
    assert "15-year-old" in pr
    assert count_tokens(pr) <= 75
    neg_low = ", ".join(neg).lower()
    assert "blood" in neg_low
    assert "adult" in neg_low
    assert "beard" in neg_low


def test_action_pose_flag_wires_positive_and_negative(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_flags(monkeypatch)
    monkeypatch.setenv("ECHOTALES_ACTION_POSE", "1")
    wb = _fixture_bible()
    traits = _fixture_traits()
    pnl = _fixture_panels()[0]
    neg: list[str] = []

    pr = ape.compile_autonomous_prompt(pnl, wb, traits, negative_out=neg)  # type: ignore[arg-type]
    assert "hands apart palms up" in pr
    assert "looking down" in pr
    assert count_tokens(pr) <= 75
    neg_low = ", ".join(neg).lower()
    assert "clasped hands" in neg_low
    assert "praying hands" in neg_low


def test_crowd_variety_flag_wires_distinct_members(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_flags(monkeypatch)
    monkeypatch.setenv("ECHOTALES_CROWD_VARIETY", "1")
    wb = _fixture_bible()
    traits = _fixture_traits()
    pnl = _fixture_panels()[2]

    pr = ape.compile_autonomous_prompt(pnl, wb, traits)  # type: ignore[arg-type]
    assert "1." in pr
    assert any(f"{i}." in pr for i in (2, 3, 4))
    assert count_tokens(pr) <= 75


def test_clip_77_budget_and_crowded_truncation_report(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_flags(monkeypatch)
    monkeypatch.setenv("ECHOTALES_REPLAN", "1")
    wb = _fixture_bible()
    traits = _fixture_traits()
    crowded_pnl = ape.AutoPanelSpec(
        panel_id="p_crowded",
        beat_index=5,
        shot_framing="Wide shot",
        time_grade="Dim torchlight in ancestral hall",
        subject_ref="hero",
        subject_action_and_emotion="kneeling and examining his palms with bloodstained robes",
        gaze_direction="looking down",
        choreography="surrounded by hostile elders in a ring before the ancestral altar",
        setting_anchor="Grand ancestral hall with carved stone pillars",
    )
    neg: list[str] = []
    pr = ape.compile_autonomous_prompt(crowded_pnl, wb, traits, negative_out=neg)  # type: ignore[arg-type]

    tok = count_tokens(pr)
    assert tok <= 75, f"Prompt exceeded CLIP 75-token usable limit: {tok} tokens -> {pr}"
    assert pr.startswith(style_lock.STYLE_LOCK_ANCHOR)
    assert "Fang Yuan" in pr

    # Report which priority categories survived truncation
    survived = {
        "style_anchor": style_lock.STYLE_LOCK_ANCHOR in pr,
        "subject_identity": "Fang Yuan" in pr,
        "action_pose": ("kneeling" in pr or "hands apart" in pr or "looking down" in pr),
        "staging": ("hostile" in pr or "ring" in pr or "altar" in pr),
        "body_state": ("15-year-old" in pr or "bloodstained" in pr),
        "crowd": ("1." in pr and "2." in pr),
    }
    print(f"\n[CROWDED_TRUNCATION_REPORT] tokens={tok}/75 survived={survived} prompt={pr!r}")
    assert survived["style_anchor"]
    assert survived["subject_identity"]
    # Crowd is lowest priority and must be truncated before higher-priority clauses under tight CLIP budget
    assert not survived["crowd"]

    # Negatives from body_state, action_pose, and style_lock are all forwarded
    neg_low = ", ".join(neg).lower()
    assert "photorealistic" in neg_low
    assert "clasped hands" in neg_low
    assert "adult" in neg_low
