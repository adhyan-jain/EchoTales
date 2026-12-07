"""Unit tests for V7 root-cause fixes A, B, D, E (tests-first)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from PIL import Image

from scripts.ceiling import world_style as ws_mod
from scripts.ceiling.ccip_utils import FaceBox, PersonBox
from scripts.ceiling.scene_state import (
    InferredSceneState,
    NovelVocab,
    enforce_location_shot_variety,
    render_location_clause,
    render_slot_phrases,
)
from scripts.ceiling.staging_image_gate import evaluate_image_staging
from scripts.ceiling.world_director import WORLD_STYLE_LEAD, build_v3_sentinels


def _state(
    sid: str,
    *,
    time_of_day: str = "afternoon",
    location_id: str = "mountain_cliff",
    population: str = "solo",
    bg_relation: str = "none",
    formation: str = "none",
    body_state: str = "unharmed",
    shot_framing: str = "",
) -> InferredSceneState:
    return InferredSceneState(
        sentinel_id=sid,
        time_of_day=time_of_day,
        location_id=location_id,
        population=population,
        bg_relation=bg_relation,
        formation=formation,
        body_state=body_state,
        shot_framing=shot_framing,
    )


def test_A_every_rendered_prompt_contains_location_clause_even_with_shot_variety() -> None:
    raw_states = [
        _state("s01_accuser1", time_of_day="afternoon", location_id="mountain_cliff"),
        _state("s02_accuser4_female", time_of_day="afternoon", location_id="mountain_cliff"),
        _state("s12_reborn_eyes_match_cut", time_of_day="night", location_id="fy_room"),
        _state("s13_young_palms_fist", time_of_day="night", location_id="fy_room"),
        _state("s14_reborn_window", time_of_day="night", location_id="fy_room"),
        _state("s10_bai_ning_bing_inset", time_of_day="night", location_id="thought_inset"),
    ]
    varied = enforce_location_shot_variety(raw_states)
    st_map = {s.sentinel_id: s for s in varied}
    specs = {s.sentinel_id: s for s in build_v3_sentinels(scene_states=st_map) if s.sentinel_id in st_map}

    for sid, st in st_map.items():
        pr = specs[sid].prompt.lower()
        # Location anchor must survive shot_framing variety
        if st.location_id == "mountain_cliff":
            assert "cliff" in pr, f"{sid} lost cliff location: {pr}"
        elif st.location_id == "fy_room":
            assert "bedroom" in pr and "window" in pr and "rain" in pr, f"{sid} lost window/rain/bedroom: {pr}"
        elif st.location_id == "thought_inset":
            assert "mist" in pr or "smoky" in pr, f"{sid} lost inset background: {pr}"

    # Generic fallback for arbitrary location_id
    custom_st = _state("x1", location_id="clock_tower_balcony")
    assert "clock tower balcony" in render_location_clause(custom_st, vocab=NovelVocab()).lower()


def test_B_world_style_lead_keeps_style_anchor_first_and_excludes_book_wide_lights_and_locations() -> None:
    ws = {
        "tech_level": "pre_industrial",
        "supernatural_or_magic": True,
        "real_world_analogue": {"value": "17th-century China; agrarian villages", "evidence": ["q"]},
        "light_sources": [
            {"value": "moonlit windows", "evidence": ["q"]},
            {"value": "lanterns", "evidence": ["q"]},
        ],
        "architecture": [{"value": "dark-timber halls", "evidence": ["q"]}],
        "dress": [{"value": "silk clan robes", "evidence": ["q"]}],
        "everyday_objects": [{"value": "bamboo scroll", "evidence": ["q"]}],
        "transport": [],
        "absent_things": [],
    }
    vis = {"palette": {"value": "dark crimson and sepia ink", "evidence": ["q"]}}
    lead = ws_mod.build_world_style_lead(ws, style_anchor=WORLD_STYLE_LEAD, visual_style=vis)
    assert lead.startswith(WORLD_STYLE_LEAD), "STYLE_ANCHOR must stay first"
    assert "dark crimson and sepia ink" in lead
    assert "17th-century China" in lead
    # Pre-industrial tech label must NOT be printed into the prompt
    assert "pre-industrial" not in lead.lower()
    assert "pre_industrial" not in lead.lower()
    # Book-wide light sources and everyday objects must NOT leak into the lead
    assert "moonlit windows" not in lead.lower()
    assert "lanterns" not in lead.lower()
    assert "bamboo scroll" not in lead.lower()


def test_D_ritual_same_direction_strips_frontal_face_and_standing_cues() -> None:
    st_map = {
        "s07_clan_head_prayer": _state(
            "s07_clan_head_prayer",
            time_of_day="night",
            location_id="ancestral_hall",
            population="crowd",
            bg_relation="ritual_same_direction",
            formation="rows_facing_focus",
        )
    }
    specs = {s.sentinel_id: s for s in build_v3_sentinels(scene_states=st_map)}
    pr = specs["s07_clan_head_prayer"].prompt.lower()
    assert "rear view" in pr or "backs to camera" in pr
    assert "kneeling" in pr
    assert "upright regal stance" not in pr, "standing stance cue must be stripped for kneeling ritual"
    assert "firm steady eyes" not in pr, "frontal eye description must be stripped for rear-view ritual"
    assert "no visible face" in pr


def test_E_faceless_background_rule_scoped_to_background_only_and_solo_requires_face(tmp_path: Path) -> None:
    st_bg = _state(
        "s01_accuser1",
        population="solo_faceless_bg",
        bg_relation="allied_behind",
        location_id="mountain_cliff",
    )
    phrases = render_slot_phrases(st_bg, vocab=NovelVocab(figures="cultivators"))
    bg = phrases["background_people"].lower()
    assert "distant" in bg and "background" in bg
    assert "main foreground subject's face is clearly visible" in bg

    st_solo = _state("l01_waking_headache", population="solo", bg_relation="none", location_id="bedroom")
    solo_phrases = render_slot_phrases(st_solo, vocab=NovelVocab())
    assert "faceless" not in solo_phrases["background_people"].lower()
    assert "silhouette" not in solo_phrases["background_people"].lower()

    # Solo gate fails if 0 faces are detected (prevents faceless protagonist passing)
    img = tmp_path / "p.png"
    Image.new("RGB", (512, 640)).save(img)
    res_faceless = evaluate_image_staging(
        SimpleNamespace(sentinel_id="l01_waking_headache", population="solo", bg_relation="none", formation="none"),
        img,
        persons=[PersonBox(0.9, (100, 100, 400, 600))],
        faces=[],
    )
    assert not res_faceless.passed
    res_with_face = evaluate_image_staging(
        SimpleNamespace(sentinel_id="l01_waking_headache", population="solo", bg_relation="none", formation="none"),
        img,
        persons=[PersonBox(0.9, (100, 100, 400, 600))],
        faces=[FaceBox(Image.new("RGB", (16, 16)), True, 0.9, (200, 120, 300, 220), (200, 120, 300, 220))],
    )
    assert res_with_face.passed
