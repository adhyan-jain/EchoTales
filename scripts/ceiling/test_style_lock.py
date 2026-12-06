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
    monkeypatch.setenv("ECHOTALES_STYLE_LOCK", "1")
    novels = [
        _sample_bible(world_id="novel-a", style_lead="Warm crimson-gold sunset palette."),
        _sample_bible(world_id="novel-b", style_lead="Cool indigo mist and pale moonlight."),
        _sample_bible(world_id="novel-c", style_lead=""),
    ]
    for wb in novels:
        pr = ape.compile_autonomous_prompt(_sample_panel(), wb, {"hero": {"label": "Hero", "cues": ["dark hair", "grey coat"]}})
        assert pr.startswith(sl.STYLE_LOCK_ANCHOR), f"prompt for {wb.world_id} did not start with STYLE_LOCK_ANCHOR: {pr[:120]}"
        anchor_pr = ape.build_anchor_portrait_prompt({"label": "Hero", "cues": ["dark hair"]}, wb.style_lead)
        assert anchor_pr.startswith(sl.STYLE_LOCK_ANCHOR), f"anchor prompt did not start with STYLE_LOCK_ANCHOR: {anchor_pr[:120]}"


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
    assert pr.startswith(sl.STYLE_LOCK_ANCHOR)
    assert "Cool slate-blue mist and warm amber lantern glow." in pr
