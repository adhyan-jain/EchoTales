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
    low = pr.lower()
    assert "youthful smooth 15-year-old face" in low
    assert "clean unstained robe" in low
    assert "uninjured unmarked skin" in low
    assert "neat intact garments" in low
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
    low = pr.lower()
    assert "hands apart, open palms up, separate hands" in low
    assert "looking down, eyes averted" in low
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


def test_style_lock_anchor_short_and_positive() -> None:
    anchor = style_lock.STYLE_LOCK_ANCHOR
    words = anchor.split()
    assert len(words) <= 20, f"STYLE_LOCK_ANCHOR too long ({len(words)} words): {anchor!r}"
    low = anchor.lower()
    assert "2d" in low
    assert "cel-shaded" in low
    assert "lineart" in low
    assert "flat colour" in low
    assert "flat 2d" in low
    assert "illustration" in low


def test_positive_exclusion_phrases_in_compiled_prompt(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_flags(monkeypatch)
    monkeypatch.setenv("ECHOTALES_REPLAN", "1")
    wb = _fixture_bible()
    traits = _fixture_traits()
    pnl = _fixture_panels()[0]
    neg: list[str] = []

    pr = ape.compile_autonomous_prompt(pnl, wb, traits, negative_out=neg)  # type: ignore[arg-type]
    low = pr.lower()
    assert "muted ink-wash palette" in low
    assert "flat 2d cel-shaded" not in low
    assert "clean unstained robe" in low
    assert "uninjured unmarked skin" in low
    assert "neat intact garments" in low
    assert "youthful smooth 15-year-old face" in low
    assert "hands apart, open palms up, separate hands" in low
    assert "looking down, eyes averted" in low

    neg_low = ", ".join(neg).lower()
    assert "photorealistic" in neg_low
    assert "blood" in neg_low
    assert "adult" in neg_low
    assert "clasped hands" in neg_low


def test_no_clip_truncation_and_crowded_under_512_qwen_budget(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_flags(monkeypatch)
    monkeypatch.setenv("ECHOTALES_REPLAN", "1")
    assert not hasattr(ape, "_fit_to_budget"), "_fit_to_budget must be removed from auto_panel_engine"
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

    # Word-count proxy (no Qwen3 tokenizer loaded on CPU)
    word_count = len(pr.split())
    print(f"\n[CROWDED_PROMPT_REPORT] word_count_proxy={word_count}/512 prompt={pr!r}")
    assert word_count < 512, f"Prompt exceeded 512-token Qwen3 budget proxy: {word_count} words -> {pr}"
    assert pr.startswith("Muted ink-wash palette.")
    assert "Flat 2D cel-shaded" not in pr
    assert "Fang Yuan" in pr

    present = {
        "style_anchor": "Muted ink-wash palette." in pr,
        "subject_identity": "Fang Yuan" in pr,
        "action_pose": (
            "kneeling" in pr
            and "hands apart, open palms up, separate hands" in pr
            and "looking down, eyes averted" in pr
        ),
        "staging": ("ring" in pr or "altar" in pr),
        "body_state": ("youthful smooth 15-year-old face" in pr and "bloodstained" in pr),
        "crowd": ("background clan elders with varied faces and builds, in grey robes" in pr and "1." not in pr),
    }
    for key, ok in present.items():
        assert ok, f"Missing expected clause {key!r} in non-truncated prompt: {pr!r}"

    # Negatives from body_state, action_pose, and style_lock are all forwarded
    neg_low = ", ".join(neg).lower()
    assert "photorealistic" in neg_low
    assert "clasped hands" in neg_low
    assert "adult" in neg_low


@pytest.mark.parametrize(
    "shot_framing,is_ecu",
    [
        ("Close-up", False),
        ("Extreme close-up", True),
        ("MCU of the hero", False),
        ("soft-edged oval vignette inset, medium close-up", False),
        ("tight shot on his eyes", False),
    ],
)
def test_non_crowd_close_shot_emits_no_crowd_clause(
    monkeypatch: pytest.MonkeyPatch, shot_framing: str, is_ecu: bool
) -> None:
    _clear_flags(monkeypatch)
    monkeypatch.setenv("ECHOTALES_REPLAN", "1")
    wb = _fixture_bible()
    traits = _fixture_traits()
    pnl = ape.AutoPanelSpec(
        panel_id="p_close",
        beat_index=1,
        shot_framing=shot_framing,
        time_grade="Cold moonlight",
        subject_ref="hero",
        subject_action_and_emotion="smiling coldly",
        gaze_direction="looking forward",
        choreography="surrounded by elders in the distance",
        setting_anchor="Ancestral hall",
        is_extreme_closeup=is_ecu,
    )
    pr = ape.compile_autonomous_prompt(pnl, wb, traits)  # type: ignore[arg-type]
    assert "1." not in pr
    assert "2." not in pr
    assert "background clan elders" not in pr.lower()


def test_crowd_subject_roster_excludes_composition_and_repeats_group_cues_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_flags(monkeypatch)
    monkeypatch.setenv("ECHOTALES_REPLAN", "1")
    wb = _fixture_bible()
    traits = {
        "hero": {
            "label": "Fang Yuan",
            "cues": ["deep green robes torn to shreds", "short black hair"],
        },
        "GROUP:elders": {
            "label": "clan elders",
            "tier": "crowd",
            "count": 3,
            "composition": "elders engage in physical altercations during competition",
            "attire_cues": ["loose white ceremonial garments", "torn deep green robes"],
            "moods": ["solemn", "wary"],
            "cues": [
                "elders engage in physical altercations during competition",
                "loose white ceremonial garments",
                "solemn",
                "wary",
            ],
        },
    }
    pnl = ape.AutoPanelSpec(
        panel_id="p_crowd",
        beat_index=2,
        shot_framing="Wide shot",
        time_grade="Torchlight",
        subject_ref="GROUP:elders",
        subject_action_and_emotion="elders kneeling in rows",
        gaze_direction="heads bowed",
        choreography="Fang Yuan in torn deep green robes stands nearby",
        setting_anchor="Ancestral hall",
    )
    pr = ape.compile_autonomous_prompt(pnl, wb, traits)  # type: ignore[arg-type]
    assert "1." in pr and "2." in pr and "3." in pr
    assert "elders engage in physical altercations" not in pr
    assert "torn deep green robes" not in pr.split("Setting:")[0]
    assert pr.count("loose white ceremonial garments") == 1
    assert pr.count("solemn") == 1


@pytest.mark.parametrize(
    "shot_framing,action_text",
    [
        ("medium close-up low angle on one cultivator", "A single cultivator stands braced"),
        ("Medium shot", "A single cultivator points accusingly"),
        ("Close-up", "One elder glares coldly"),
    ],
)
def test_crowd_subject_close_or_single_emits_one_unnumbered_member(
    monkeypatch: pytest.MonkeyPatch,
    shot_framing: str,
    action_text: str,
) -> None:
    _clear_flags(monkeypatch)
    monkeypatch.setenv("ECHOTALES_REPLAN", "1")
    wb = _fixture_bible()
    traits = {
        "hero": {"label": "Fang Yuan", "cues": ["deep green robes", "short black hair"]},
        "GROUP:cultivators": {
            "label": "sect cultivators",
            "tier": "crowd",
            "count": 3,
            "attire_cues": ["varied sect martial attire (NOT hero green)"],
            "moods": ["wary", "roaring"],
        },
    }
    pnl = ape.AutoPanelSpec(
        panel_id="p_single_crowd",
        beat_index=2,
        shot_framing=shot_framing,
        time_grade="Sunset",
        subject_ref="GROUP:cultivators",
        subject_action_and_emotion=action_text,
        gaze_direction="glaring ahead",
        choreography="",
        setting_anchor="Mountain clearing",
    )
    pr = ape.compile_autonomous_prompt(pnl, wb, traits)  # type: ignore[arg-type]
    assert "1." not in pr
    assert "2." not in pr
    assert "3." not in pr
    assert "not " not in pr.lower()
    assert "green" not in pr.lower()
    assert "varied sect martial attire in browns, greys, blues and blacks" in pr
