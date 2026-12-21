"""Fixtures for Spec 12: shot pacing, reaction close-up, per-novel style anchor, and tiered budget survival."""

from __future__ import annotations

import json

from echotales.core.models import StoryBibleSnapshot
from echotales.pipeline.persona.prompt import CLIP_TOKEN_LIMIT, count_tokens, fit_tiers_to_budget
from echotales.pipeline.render.facts import Rule, plan_render_facts
from echotales.pipeline.storyboard.schema import (
    Layer,
    Letter,
    LetterKind,
    Panel,
    Purpose,
    Segment,
    Shape,
    Shot,
    Storyboard,
)
from echotales.pipeline.storyboard.sequence import plan_sequence


def test_finish_12_blocks_three_identical_shots():
    # Three consecutive BEAT panels defaulting to Shot.MEDIUM must not emit 3 medium shots in a row.
    panels = [
        Panel(panel_id=f"p{i}", segment_id="s", layer=Layer.PRESENT, purpose=Purpose.BEAT, shot=Shot.MEDIUM)
        for i in range(3)
    ]
    board = Storyboard(novel_id="synthetic", chapter=1, panels=panels)
    plan = plan_sequence(board)
    shots = [p["shot"] for p in plan["panels"]]
    assert not all(s == "medium" for s in shots), f"Expected hard block on triple repeat, got {shots}"

    # Even when panels 0 and 1 are frozen to medium, panel 2 must pick an alternative if available.
    obs_force_two = (
        {"panel_id": "p0", "observed": {"readable": True}, "planned_shot": "medium"},
        {"panel_id": "p1", "observed": {"readable": True}, "planned_shot": "medium"},
    )
    plan_two = plan_sequence(board, observations=obs_force_two)
    shots_two = [p["shot"] for p in plan_two["panels"]]
    assert shots_two[:2] == ["medium", "medium"]
    assert shots_two[2] != "medium"

    # visual_hold=True allows a deliberate triple repeat.
    obs_hold = (
        {"panel_id": "p0", "observed": {"readable": True}, "planned_shot": "medium"},
        {"panel_id": "p1", "observed": {"readable": True}, "planned_shot": "medium"},
        {"panel_id": "p2", "visual_hold": True},
    )
    plan_hold = plan_sequence(board, observations=obs_hold)
    assert [p["shot"] for p in plan_hold["panels"]] == ["medium", "medium", "medium"]

    # Escape hatch: single frozen shot on panel 2 is allowed and traced.
    obs_frozen = (
        {"panel_id": "p0", "observed": {"readable": True}, "planned_shot": "medium"},
        {"panel_id": "p1", "observed": {"readable": True}, "planned_shot": "medium"},
        {"panel_id": "p2", "observed": {"readable": True}, "planned_shot": "medium"},
    )
    plan_frozen = plan_sequence(board, observations=obs_frozen)
    assert [p["shot"] for p in plan_frozen["panels"]] == ["medium", "medium", "medium"]
    assert any(
        "forced triple-shot repeat (no alternative)" in line
        for line in plan_frozen["panels"][2]["decision_trace"]
    )


def test_finish_12_prefers_reaction_closeup_after_intensity():
    # A HERO panel followed by a neutral beat favors close/medium_close/extreme_close.
    board_hero = Storyboard(
        novel_id="synthetic",
        chapter=1,
        panels=[
            Panel(panel_id="h", segment_id="s", layer=Layer.PRESENT, purpose=Purpose.HERO, shot=Shot.LOW_ANGLE),
            Panel(panel_id="after", segment_id="s", layer=Layer.PRESENT, purpose=Purpose.BEAT, shot=Shot.MEDIUM),
        ],
    )
    plan_hero = plan_sequence(board_hero)
    assert plan_hero["panels"][1]["shot"] in {"close", "medium_close", "extreme_close"}
    assert any(
        "reaction close-up favored after high-intensity beat" in line
        for line in plan_hero["panels"][1]["decision_trace"]
    )

    # A panel with a SHOUT letter also triggers the reaction close-up preference.
    board_shout = Storyboard(
        novel_id="synthetic",
        chapter=1,
        panels=[
            Panel(
                panel_id="sh",
                segment_id="s",
                layer=Layer.PRESENT,
                purpose=Purpose.DIALOGUE,
                shot=Shot.MEDIUM,
                letters=[Letter(kind=LetterKind.SHOUT, text="Stop!", source_span_id="s1")],
            ),
            Panel(panel_id="after", segment_id="s", layer=Layer.PRESENT, purpose=Purpose.BEAT, shot=Shot.MEDIUM),
        ],
    )
    plan_shout = plan_sequence(board_shout)
    assert plan_shout["panels"][1]["shot"] in {"close", "medium_close", "extreme_close"}

    # An ESTABLISHING panel after high intensity does NOT get forced into a close-up.
    board_est = Storyboard(
        novel_id="synthetic",
        chapter=1,
        panels=[
            Panel(
                panel_id="b",
                segment_id="s",
                layer=Layer.PRESENT,
                purpose=Purpose.BEAT,
                shape=Shape.BLEED,
                shot=Shot.WIDE,
            ),
            Panel(
                panel_id="est",
                segment_id="s",
                layer=Layer.PRESENT,
                purpose=Purpose.ESTABLISHING,
                shot=Shot.WIDE,
            ),
        ],
    )
    plan_est = plan_sequence(board_est)
    assert plan_est["panels"][1]["shot"] in {"wide", "extreme_wide"}


def test_finish_12_per_novel_style_anchor_no_hardcoded_terms():
    from echotales.pipeline.bible.world_style import (
        NEUTRAL_STYLE_ANCHOR,
        derive_novel_style_anchor,
    )

    forbidden = {"xianxia", "cultivation", "guofeng", "hanfu", "gu master", "qing mao", "fang yuan"}

    # Missing both override and facts falls back to the neutral anchor.
    assert derive_novel_style_anchor(None) == NEUTRAL_STYLE_ANCHOR
    assert derive_novel_style_anchor({}) == NEUTRAL_STYLE_ANCHOR

    facts_a = {
        "medium": "watercolor illustration",
        "era": "1920s",
        "palette": "muted amber",
        "architecture_hint": "art deco",
    }
    facts_b = {
        "medium": "clean digital ink",
        "era": "late industrial",
        "palette": "cool slate",
        "architecture_hint": "glass towers",
    }
    anchor_a = derive_novel_style_anchor(facts_a)
    anchor_b = derive_novel_style_anchor(facts_b)
    assert anchor_a != anchor_b
    assert len(anchor_a.split()) <= 14
    assert len(anchor_b.split()) <= 14
    for term in forbidden:
        assert term not in anchor_a.lower()
        assert term not in anchor_b.lower()
        assert term not in NEUTRAL_STYLE_ANCHOR.lower()

    # Owner-set style_override lives on StoryBibleSnapshot (default None) and takes precedence.
    snap_default = StoryBibleSnapshot(novel_id="n", chapter=1.0)
    assert snap_default.style_override is None
    snap_custom = StoryBibleSnapshot(novel_id="n", chapter=1.0, style_override="woodblock print, charcoal ink")
    assert derive_novel_style_anchor(facts_a, style_override=snap_custom.style_override) == "woodblock print, charcoal ink"


def test_finish_12_indoor_scene_never_gets_outdoor_clause(tmp_path):
    from echotales.pipeline.bible.world_style import classify_setting_scope, scene_style

    assert classify_setting_scope("stone chamber", "") == "indoor"
    assert classify_setting_scope("mountain road", "") == "outdoor"

    seg = Segment(segment_id="s", chapter=1, block_from=0, block_to=2, layer=Layer.PRESENT, place="stone chamber")
    panel = Panel(
        panel_id="p",
        segment_id="s",
        layer=Layer.PRESENT,
        purpose=Purpose.BEAT,
        visual="She reads by a lantern",
        source_blocks=[1],
    )
    style = scene_style(
        seg,
        panel,
        extracted_facts={
            "setting": "dim masonry walls, towering mountain forest, open sky",
            "local_facts": [
                {"block": 1, "wardrobe": "linen cloak", "props": ["brass lantern"]},
                {"block": 9, "wardrobe": "fur coat", "props": ["global sword"]},
            ],
        },
    )
    assert style["scope"] == "indoor"
    assert "forest" not in style["setting"].lower()
    assert "sky" not in style["setting"].lower()
    assert "dim masonry walls" in style["setting"].lower()
    assert style["wardrobe"] == "linen cloak"
    assert style["props"] == ["brass lantern"]

    # Global outdoor Rule(kind="setting", setting_scope="outdoor") is skipped on an indoor panel.
    board = Storyboard(novel_id="n", chapter=1, segments=[seg], panels=[panel])
    path = tmp_path / "facts.json"
    rule = Rule(
        name="sky_backdrop",
        clause="Clear blue sky with drifting clouds",
        kind="setting",
        setting_scope="outdoor",
        first_block=0,
        last_block=2,
        disclosed_from=1,
        evidence_blocks=[1],
    )
    path.write_text(json.dumps({"source_key": "k", "reviewer": "test", "rules": [rule.model_dump()]}))
    result = plan_render_facts(board, path, "k")
    assert "reviewed_sky_backdrop" not in result["panels"]["p"]

    # Same rule DOES apply to an outdoor panel.
    out_seg = Segment(segment_id="out", chapter=1, block_from=0, block_to=2, layer=Layer.PRESENT, place="open courtyard")
    out_panel = Panel(panel_id="po", segment_id="out", layer=Layer.PRESENT, purpose=Purpose.BEAT, source_blocks=[1])
    out_board = Storyboard(novel_id="n", chapter=1, segments=[out_seg], panels=[out_panel])
    out_result = plan_render_facts(out_board, path, "k")
    assert out_result["panels"]["po"]["reviewed_sky_backdrop"] == "Clear blue sky with drifting clouds"


def test_finish_12_style_and_wardrobe_survive_clip_77_budget():
    style = "watercolor ink illustration, muted amber palette"
    wardrobe = "dark wool coat"
    tier1 = ["medium close shot", "1boy solo", style, "stone chamber", "looks at ledger", "no text, no lettering"]
    tier2 = [wardrobe, "dim lantern light"]
    tier3 = [
        " ".join(["rationale"] * 40),
        " ".join(["camera"] * 40),
        " ".join(["spatial"] * 40),
    ]
    prompt = fit_tiers_to_budget([tier1, tier2, tier3], limit=CLIP_TOKEN_LIMIT - 2)
    assert style in prompt
    assert wardrobe in prompt
    assert count_tokens(prompt) <= CLIP_TOKEN_LIMIT - 2


def test_finish_12_klein_zimage_budget_keeps_tiers():
    from echotales.pipeline.adaptation import _prompt_token_limit

    assert _prompt_token_limit("clip") == CLIP_TOKEN_LIMIT - 2 == 75
    assert _prompt_token_limit("klein") == 440
    assert _prompt_token_limit("zimage") == 440

    style = "clean digital ink, cool slate palette, glass towers"
    wardrobe = "tailored grey overcoat"
    tier1 = ["wide shot", "2boys", style, "wet street plaza", "two rivals pause at the crosswalk", "no text, no lettering"]
    tier2 = [wardrobe, "tense posture", "overcast rain light", "folded umbrella"]
    tier3 = [" ".join(["background_notes"] * 300)]
    prompt = fit_tiers_to_budget([tier1, tier2, tier3], limit=440)
    for clause in (*tier1, *tier2):
        assert clause in prompt
    assert count_tokens(prompt) <= 440
    assert count_tokens(prompt) <= 512
