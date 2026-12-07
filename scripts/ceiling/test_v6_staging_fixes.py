"""Unit tests for V6 staging fixes: body_state ordering, ritual rear view, location shot variety, and paths defaults."""

from __future__ import annotations

from dataclasses import replace

from scripts.ceiling.scene_state import InferredSceneState, enforce_location_shot_variety
from scripts.ceiling.world_director import build_v3_sentinels


def _state(
    sid: str,
    *,
    location_id: str = "room_a",
    population: str = "solo",
    bg_relation: str = "none",
    formation: str = "none",
    body_state: str = "unharmed",
    shot_framing: str = "",
) -> InferredSceneState:
    return InferredSceneState(
        sentinel_id=sid,
        time_of_day="night",
        location_id=location_id,
        population=population,
        bg_relation=bg_relation,
        formation=formation,
        body_state=body_state,
        shot_framing=shot_framing,
    )


def test_body_state_placed_before_long_face_dna_in_prompt():
    st = {
        "s03_fy_cliff_calm": _state(
            "s03_fy_cliff_calm",
            location_id="mountain_cliff",
            body_state="wounded_bloody_torn",
        )
    }
    specs = {s.sentinel_id: s for s in build_v3_sentinels(scene_states=st)}
    pr = specs["s03_fy_cliff_calm"].prompt
    idx_wound = pr.lower().find("wounded and blood-stained")
    idx_jaw = pr.lower().find("chiseled masculine jawline")
    assert idx_wound != -1
    assert idx_jaw != -1
    assert idx_wound < idx_jaw, "body_state must appear before the long face DNA block"


def test_ritual_same_direction_uses_rear_view_at_front():
    st = {
        "s07_clan_head_prayer": _state(
            "s07_clan_head_prayer",
            location_id="ancestral_hall",
            population="crowd",
            bg_relation="ritual_same_direction",
            formation="rows_facing_focus",
        )
    }
    specs = {s.sentinel_id: s for s in build_v3_sentinels(scene_states=st)}
    pr = specs["s07_clan_head_prayer"].prompt.lower()
    assert "rear view" in pr or "backs to camera" in pr
    assert "eyes shut" not in pr, "front-facing facial cue should not be in a rear-view ritual prompt"


def test_enforce_location_shot_variety_diversifies_consecutive_same_location():
    states = [
        _state("p1", location_id="room_x"),
        _state("p2", location_id="room_x"),
        _state("p3", location_id="room_x"),
        _state("p4", location_id="cliff_y"),
    ]
    out = enforce_location_shot_variety(states)
    framings = [s.shot_framing for s in out[:3]]
    assert all(framings), "consecutive panels in same location must get explicit distinct framings"
    assert len(set(framings)) == 3, f"expected 3 distinct framings, got {framings}"
    # Different location does not force a rewrite if not consecutive in same room
    assert out[3].shot_framing == ""


def test_panel_output_defaults_use_paths_module():
    from pathlib import Path

    from scripts.ceiling import run_lotm_staging_check as lotm_chk
    from scripts.ceiling import run_v3_sentinels as v3_chk

    assert Path(v3_chk.DEFAULT_V6_OUT).as_posix().startswith("data/novels/RI/panels/ch1/")
    assert Path(lotm_chk.DEFAULT_LOTM_OUT).as_posix().startswith("data/novels/LOTM/panels/ch1/")
    assert len(lotm_chk.LOTM_PANEL_IDS) == 7
