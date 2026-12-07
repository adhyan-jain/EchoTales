"""Unit tests for Re-plan item 1: cel-shaded manhwa/anime style lock (synthetic inputs only)."""

from __future__ import annotations

import re

import pytest

from scripts.ceiling import auto_panel_engine as ape
from scripts.ceiling import style_lock as sl
from scripts.ceiling.world_director import WorldBible

_FORBIDDEN_REALISM_RE = re.compile(
    r"\b(?:photorealistic|hyperrealistic|realistic|photographic|photograph|photo|3d|cgi|unreal\s+engine|live[\s-]+action|raytracing|dslr)\b",
    re.I,
)


def _sample_panel(**overrides: object) -> ape.AutoPanelSpec:
    defaults: dict[str, object] = dict(
        panel_id="p01",
        beat_index=0,
        shot_framing="Medium shot of a young scholar",
        time_grade="Dim lantern light",
        subject_ref="hero",
        subject_action_and_emotion="standing calmly by a wooden desk",
        gaze_direction="looking toward the doorway",
        choreography="",
        setting_anchor="Quiet wooden study at night",
    )
    defaults.update(overrides)
    return ape.AutoPanelSpec(**defaults)  # type: ignore[arg-type]


def _sample_bible(**overrides: object) -> WorldBible:
    defaults: dict[str, object] = dict(
        world_id="synthetic-world",
        genre_label="fantasy",
        combat_aesthetic="sword qi",
        attire_aesthetic="linen robes",
        elder_build_default="lean elder",
        forbidden_tropes="",
        style_lead="Muted slate-blue and warm amber lantern light.",
    )
    defaults.update(overrides)
    return WorldBible(**defaults)  # type: ignore[arg-type]


def test_style_lock_off_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ECHOTALES_STYLE_LOCK", raising=False)
    assert sl.style_lock_enabled() is False

    pr = ape.compile_autonomous_prompt(_sample_panel(), _sample_bible(), {})
    assert not pr.startswith(sl.STYLE_LOCK_ANCHOR)

    monkeypatch.setenv("ECHOTALES_STYLE_LOCK", "1")
    assert sl.style_lock_enabled() is True


def test_every_assembled_prompt_starts_with_style_anchor(monkeypatch: pytest.MonkeyPatch) -> None:
    from scripts.ceiling.world_director import WORLD_STYLE_LEAD

    monkeypatch.setenv("ECHOTALES_STYLE_LOCK", "1")
    ri_wb = _sample_bible(world_id="reverend-insanity", style_lead="")
    ri_pr = ape.compile_autonomous_prompt(_sample_panel(), ri_wb, {"hero": {"label": "Hero", "cues": ["dark hair"]}})
    assert ri_pr.startswith(WORLD_STYLE_LEAD), f"RI prompt did not start with WORLD_STYLE_LEAD: {ri_pr[:120]}"
    assert "Flat 2D cel-shaded" not in ri_pr
    assert ri_pr.count(WORLD_STYLE_LEAD) == 1

    novels = [
        _sample_bible(world_id="novel-a", style_lead="Warm crimson-gold painterly palette."),
        _sample_bible(world_id="novel-b", style_lead="Cool indigo mist and pale ink wash."),
    ]
    for wb in novels:
        pr = ape.compile_autonomous_prompt(_sample_panel(), wb, {"hero": {"label": "Hero", "cues": ["dark hair", "grey coat"]}})
        lead_prefix = wb.style_lead.rstrip(".")
        assert pr.startswith(lead_prefix), f"prompt for {wb.world_id} did not start with its style_lead: {pr[:120]}"
        assert "Flat 2D cel-shaded" not in pr
        assert pr.count(lead_prefix) == 1, f"doubled style_lead in prompt: {pr[:160]}"
        anchor_pr = ape.build_anchor_portrait_prompt({"label": "Hero", "cues": ["dark hair"]}, wb.style_lead)
        assert anchor_pr.startswith(wb.style_lead), f"anchor prompt did not start with style_lead: {anchor_pr[:120]}"
        assert "Flat 2D cel-shaded" not in anchor_pr

    empty_wb = _sample_bible(world_id="novel-c", style_lead="")
    empty_pr = ape.compile_autonomous_prompt(_sample_panel(), empty_wb, {"hero": {"label": "Hero", "cues": ["dark hair"]}})
    assert "Flat 2D cel-shaded" not in empty_pr


def test_no_prompt_contains_realistic_photo_or_3d_terms(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ECHOTALES_STYLE_LOCK", "1")
    assert not _FORBIDDEN_REALISM_RE.search(sl.STYLE_LOCK_ANCHOR)

    pnl = _sample_panel(
        shot_framing="Photorealistic 3D render medium shot of a man",
        time_grade="Realistic cinematic DSLR camera lighting",
        subject_action_and_emotion="standing in hyperrealistic live-action pose",
        setting_anchor="Photograph of a CGI wooden hall with raytracing",
    )
    wb = _sample_bible(style_lead="Realistic photographic 3D palette with warm amber glow.")
    pr = ape.compile_autonomous_prompt(pnl, wb, {"hero": {"label": "Hero", "cues": ["realistic skin", "dark coat"]}})
    assert not _FORBIDDEN_REALISM_RE.search(pr), f"forbidden realism term remained in prompt: {pr}"

    anchor_pr = ape.build_anchor_portrait_prompt(
        {"label": "Hero", "cues": ["photorealistic 3D portrait", "dark hair"]},
        wb.style_lead,
    )
    assert not _FORBIDDEN_REALISM_RE.search(anchor_pr), f"forbidden realism term remained in anchor prompt: {anchor_pr}"


def test_negative_terms_include_realistic_photo_and_3d() -> None:
    neg = sl.style_lock_negative_prompt().lower()
    for term in ("photorealistic", "realistic", "photographic", "photo", "3d"):
        assert term in neg, f"expected {term!r} in style lock negative prompt"


def test_induced_palette_preserved_after_style_anchor(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ECHOTALES_STYLE_LOCK", "1")
    wb = _sample_bible(style_lead="Cool slate-blue mist and warm amber lantern glow.")
    pr = ape.compile_autonomous_prompt(_sample_panel(), wb, {})
    assert pr.startswith("Cool slate-blue mist and warm amber lantern glow.")
    assert "Flat 2D cel-shaded" not in pr
    assert pr.count("Cool slate-blue mist and warm amber lantern glow.") == 1


def test_style_lead_sanitiser_drops_content_and_scene_time_clauses(monkeypatch: pytest.MonkeyPatch) -> None:
    """Defect 1: RI induced style_lead from Replan_prompts.jsonl leaked blood, torn cloth, dusk, sunset, dying."""
    monkeypatch.setenv("ECHOTALES_REPLAN", "1")
    ri_style_lead = (
        "firm dark contour lines, heavier on armour-less robes and torn cloth, thin on faces. "
        "hard cel shading plus painted blood and dusk glow; matte stone and wood surfaces. "
        "dusk blood-orange and deep red against gray rock in the prologue; night blue-black with warm village lights after. "
        "low-key and tense: sunset afterglow on a dying man, then rain-soft night with scattered warm lamps."
    )
    pnl = _sample_panel(
        panel_id="s12_reborn_eyes_match_cut",
        shot_framing="extreme close-up on a pair of eyes in profile",
        time_grade="drizzling spring night rain, cool night air, distant glowing village lights",
        subject_action_and_emotion="A pair of clear young eyes, full of complex feeling",
        gaze_direction="out of the window toward the distant village lights",
        setting_anchor="inside a room at an open wooden window on a drizzling spring night",
    )
    wb = _sample_bible(style_lead=ri_style_lead)
    pr = ape.compile_autonomous_prompt(pnl, wb, {"hero": {"label": "Hero", "cues": ["15-year-old boy"]}})
    low = pr.lower()
    for leaked in ("blood", "torn", "dusk", "sunset", "dying", "armour", "prologue", "lamps"):
        assert leaked not in low, f"leaked term {leaked!r} found in prompt: {pr}"
    assert "firm dark contour lines" in low
    assert "matte stone and wood surfaces" in low


def test_lotm_style_lead_dedupes_anchor_clauses_while_keeping_donghua_look(monkeypatch: pytest.MonkeyPatch) -> None:
    """LotM uses its donghua style_lead as anchor with no generic flat line, no WORLD_STYLE_LEAD leak, and no doubling."""
    monkeypatch.setenv("ECHOTALES_REPLAN", "1")
    from scripts.ceiling.world_director import DONGHUA_STYLE_LEAD, LOTM_PALETTE, WORLD_STYLE_LEAD

    wb = _sample_bible(world_id="lord-of-the-mysteries", style_lead=f"{DONGHUA_STYLE_LEAD} {LOTM_PALETTE}")
    pr = ape.compile_autonomous_prompt(_sample_panel(), wb, {})
    assert pr.startswith(DONGHUA_STYLE_LEAD.rstrip("."))
    assert "Flat 2D cel-shaded" not in pr
    assert WORLD_STYLE_LEAD not in pr
    assert "Korean dark-fantasy webtoon" not in pr
    assert pr.count("Hand-painted 2D anime donghua key frame") == 1
    low = pr.lower()
    for keep in ("donghua", "painterly", "cinematic", "muted rich colour"):
        assert keep in low, f"expected donghua look term {keep!r} in prompt: {pr}"


def test_ri_and_lotm_replan_prompts_use_own_style_lead_no_leak(monkeypatch: pytest.MonkeyPatch) -> None:
    """RI REPLAN starts with WORLD_STYLE_LEAD (no Flat 2D cel-shaded); LotM REPLAN has no WORLD_STYLE_LEAD (K3)."""
    monkeypatch.setenv("ECHOTALES_REPLAN", "1")
    monkeypatch.setenv("ECHOTALES_LLM_MODE", "stub")
    from scripts.ceiling.world_director import DONGHUA_STYLE_LEAD, WORLD_STYLE_LEAD
    from scripts.diagnostic import replan_eval

    ri_prompts = replan_eval._compile_ri_replan_prompts()
    assert len(ri_prompts) == 14
    for sid, pr in ri_prompts.items():
        assert pr.startswith(WORLD_STYLE_LEAD), f"{sid}: RI prompt did not start with WORLD_STYLE_LEAD: {pr[:120]}"
        assert "Flat 2D cel-shaded" not in pr, f"{sid}: generic flat line leaked into RI prompt"
        assert pr.count(WORLD_STYLE_LEAD) == 1, f"{sid}: doubled WORLD_STYLE_LEAD"

    lotm_prompts = replan_eval._compile_lotm_replan_prompts()
    assert len(lotm_prompts) == 7
    for sid, pr in lotm_prompts.items():
        assert pr.startswith(DONGHUA_STYLE_LEAD.rstrip(".")), f"{sid}: LotM prompt did not start with DONGHUA_STYLE_LEAD: {pr[:120]}"
        assert "Flat 2D cel-shaded" not in pr, f"{sid}: generic flat line leaked into LotM prompt"
        assert WORLD_STYLE_LEAD not in pr, f"{sid}: WORLD_STYLE_LEAD leaked into LotM prompt (K3)"
        assert "Korean dark-fantasy webtoon" not in pr, f"{sid}: RI genre term leaked into LotM prompt"
