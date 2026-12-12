"""Tests for closed-enum scene-state inference, genre-neutral slot replacement, contradiction checks, and RI-token ban."""

from __future__ import annotations

import logging
import os
import re
from pathlib import Path
from unittest import mock

import pytest

from scripts.ceiling.scene_state import (
    VALID_BG_RELATIONS,
    VALID_BODY_STATES,
    VALID_FORMATIONS,
    VALID_POPULATIONS,
    VALID_TIME_OF_DAY,
    InferredSceneState,
    NovelVocab,
    check_prompt_contradictions,
    enforce_continuity,
    evaluate_scene_state_accuracy,
    infer_scene_states,
    render_slot_phrases,
)
from scripts.ceiling.world_director import build_v3_sentinels


def test_closed_enums_match_spec() -> None:
    assert set(VALID_TIME_OF_DAY) == {"morning", "midday", "afternoon", "sunset", "night"}
    assert set(VALID_POPULATIONS) == {"solo", "solo_faceless_bg", "small_group", "crowd"}
    assert set(VALID_BG_RELATIONS) == {"none", "hostile_far_side", "allied_behind", "ritual_same_direction"}
    assert set(VALID_FORMATIONS) == {"none", "ring_facing_subject", "rows_facing_focus", "standoff_two_sides"}
    assert set(VALID_BODY_STATES) == {"unharmed", "wounded_bloody_torn"}


def test_no_ri_specific_tokens_in_scene_state_module() -> None:
    src = Path("scripts/ceiling/scene_state.py").read_text(encoding="utf-8")
    ri_tokens = [
        r"\bGu\b",
        r"\bcultivation\b",
        r"\bxuanhuan\b",
        r"\bancestral\b",
        r"\bFang Yuan\b",
        r"\bclan head\b",
        r"\belder\b",
    ]
    for pat in ri_tokens:
        matches = re.findall(pat, src, flags=re.IGNORECASE)
        assert not matches, f"RI-specific token {pat!r} found in scene_state.py: {matches}"


def test_infer_scene_states_stub_returns_closed_enums_and_reasons() -> None:
    blocks = [
        "They stood on the cliff edge in a tense standoff for six hours until evening.",
        "He laughed at the setting sun, coat torn and stained with blood.",
        "Late in the night, spring rain fell on the village as the leader prayed.",
        "Alone in his room at night, he looked out the window at the rain.",
    ]
    windows = [
        {"id": "s01", "block_range": [0, 0], "continuous_with_prev": False},
        {"id": "s02", "block_range": [1, 1], "continuous_with_prev": True},
        {"id": "s03", "block_range": [2, 2], "continuous_with_prev": False},
        {"id": "s04", "block_range": [3, 3], "continuous_with_prev": True},
    ]
    with mock.patch.dict(os.environ, {"ECHOTALES_LLM_MODE": "stub"}):
        states = infer_scene_states(blocks, windows)

    assert set(states.keys()) == {"s01", "s02", "s03", "s04"}
    for sid, st in states.items():
        assert isinstance(st, InferredSceneState), sid
        assert st.time_of_day in VALID_TIME_OF_DAY
        assert st.population in VALID_POPULATIONS
        assert st.bg_relation in VALID_BG_RELATIONS
        assert st.formation in VALID_FORMATIONS
        assert st.body_state in VALID_BODY_STATES
        assert st.location_id
        for field in ("time_of_day", "population", "bg_relation", "formation", "body_state", "location_id"):
            assert st.reasons.get(field), f"missing reason for {sid}.{field}"


def test_invalid_enum_falls_back_to_none_and_logs_warning(caplog: pytest.LogCaptureFixture) -> None:
    raw = [
        InferredSceneState(
            sentinel_id="s_bad",
            time_of_day="twilight_zone",
            population="duet",
            bg_relation="ambiguous",
            formation="triangle",
            body_state="sleepy",
            location_id="unknown_mars_base",
            reasons={},
        )
    ]
    with caplog.at_level(logging.WARNING, logger="scripts.ceiling.scene_state"):
        enforced = enforce_continuity(
            raw,
            continuous_flags=[False],
            allowed_locations={"mountain_cliff", "fy_room"},
        )
    st = enforced[0]
    assert st.time_of_day is None
    assert st.population is None
    assert st.bg_relation is None
    assert st.formation is None
    assert st.body_state is None
    assert st.location_id is None
    assert set(st.fallbacks.keys()) == {
        "time_of_day",
        "population",
        "bg_relation",
        "formation",
        "body_state",
        "location_id",
    }
    assert "fallback" in caplog.text.lower()


def test_enforce_continuity_time_never_moves_backward() -> None:
    raw = [
        InferredSceneState(
            sentinel_id="a",
            time_of_day="sunset",
            population="solo",
            bg_relation="none",
            formation="none",
            body_state="unharmed",
            location_id="fy_room",
            reasons={},
        ),
        InferredSceneState(
            sentinel_id="b",
            time_of_day="afternoon",
            population="solo",
            bg_relation="none",
            formation="none",
            body_state="unharmed",
            location_id="fy_room",
            reasons={},
        ),
    ]
    enforced = enforce_continuity(raw, continuous_flags=[False, True])
    assert enforced[1].time_of_day == "sunset"


def test_llm_infer_uses_num_ctx_4096() -> None:
    from scripts.ceiling.scene_state import _llm_infer_one

    fake_resp = mock.MagicMock()
    fake_resp.json.return_value = {
        "message": {
            "content": (
                '{"time_of_day": "night", "population": "solo", "bg_relation": "none", '
                '"formation": "none", "body_state": "unharmed", "location_id": "bedroom", '
                '"continuous_with_prev": false, "reasons": {}}'
            )
        }
    }
    with mock.patch("scripts.ceiling.scene_state.httpx.post", return_value=fake_resp) as post_mock:
        _llm_infer_one(
            "l01",
            "window",
            "prior",
            None,
            ["bedroom"],
            model="ministral-3:8b",
            ollama_url="http://127.0.0.1:11434/api/chat",
        )
    payload = post_mock.call_args.kwargs["json"]
    assert payload["options"]["num_ctx"] == 4096


def test_render_slot_phrases_uses_runtime_novel_vocab() -> None:
    st = InferredSceneState(
        sentinel_id="s07",
        time_of_day="night",
        population="crowd",
        bg_relation="ritual_same_direction",
        formation="rows_facing_focus",
        body_state="unharmed",
        location_id="hall",
    )
    generic = render_slot_phrases(st)
    assert "the place of worship" in generic["background_people"]
    assert "the figures" in generic["background_people"]

    lotm_vocab = NovelVocab(figures="parishioners", focus="the stone altar", garment="coats")
    lotm_slots = render_slot_phrases(st, vocab=lotm_vocab)
    assert "the stone altar" in lotm_slots["background_people"]
    assert "coats" in lotm_slots["subject_pose"]


def test_v3_flag_off_is_byte_identical_and_flag_on_replaces_slots_without_append() -> None:
    base = build_v3_sentinels()
    off = build_v3_sentinels(scene_states=None)
    assert [s.prompt for s in base] == [s.prompt for s in off]

    st = InferredSceneState(
        sentinel_id="s01_accuser1",
        time_of_day="morning",
        population="solo_faceless_bg",
        bg_relation="hostile_far_side",
        formation="standoff_two_sides",
        body_state="unharmed",
        location_id="mountain_cliff",
    )
    on = build_v3_sentinels(scene_states={"s01_accuser1": st})
    assert on[0].prompt != base[0].prompt
    assert "Scene state:" not in on[0].prompt
    assert "clear morning daylight" in on[0].prompt
    assert "Late-afternoon" not in on[0].prompt
    assert "behind him" not in on[0].prompt
    assert on[1].prompt == base[1].prompt


def test_invalid_slot_keeps_unchanged_v3_text() -> None:
    base = build_v3_sentinels()
    st = InferredSceneState(
        sentinel_id="s01_accuser1",
        time_of_day=None,
        population=None,
        bg_relation=None,
        formation=None,
        body_state=None,
        location_id=None,
        fallbacks={"time_of_day": "bad"},
    )
    on = build_v3_sentinels(scene_states={"s01_accuser1": st})
    assert on[0].prompt == base[0].prompt


def test_contradiction_checker_detects_all_four_patterns() -> None:
    p_two_times = "Late-afternoon sunlight on the cliff. Bright midday light."
    assert any(c["type"] == "two_times_of_day" for c in check_prompt_contradictions(p_two_times))

    p_behind = "Cultivators stand behind him on the cliff."
    assert any(
        c["type"] == "behind_when_hostile"
        for c in check_prompt_contradictions(p_behind, bg_relation="hostile_far_side")
    )

    p_bow = "The clan head is bowing deeply toward a person in the hall."
    assert any(c["type"] == "bow_toward_person" for c in check_prompt_contradictions(p_bow))

    p_two_faces = (
        "Fang Yuan: strong chiseled masculine jawline, deep-set piercing narrow dark obsidian eyes. "
        "Another clause: strong chiseled masculine jawline, deep-set piercing narrow dark obsidian eyes."
    )
    assert any(c["type"] == "multiple_face_clauses" for c in check_prompt_contradictions(p_two_faces))


def test_all_14_flag_on_prompts_have_zero_contradictions() -> None:
    sample_states = {
        "s01_accuser1": InferredSceneState("s01_accuser1", "afternoon", "solo_faceless_bg", "allied_behind", "none", "unharmed", "mountain_cliff"),
        "s02_accuser4_female": InferredSceneState("s02_accuser4_female", "afternoon", "solo_faceless_bg", "allied_behind", "none", "unharmed", "mountain_cliff"),
        "s03_fy_cliff_calm": InferredSceneState("s03_fy_cliff_calm", "afternoon", "solo_faceless_bg", "hostile_far_side", "standoff_two_sides", "wounded_bloody_torn", "mountain_cliff"),
        "s04_fy_laughing": InferredSceneState("s04_fy_laughing", "sunset", "crowd", "hostile_far_side", "ring_facing_subject", "wounded_bloody_torn", "mountain_cliff"),
        "s05_crowd_reaction_laugh": InferredSceneState("s05_crowd_reaction_laugh", "sunset", "crowd", "hostile_far_side", "standoff_two_sides", "unharmed", "mountain_cliff"),
        "s06_energy_surge_boom": InferredSceneState("s06_energy_surge_boom", "sunset", "solo_faceless_bg", "hostile_far_side", "standoff_two_sides", "wounded_bloody_torn", "mountain_cliff"),
        "s07_clan_head_prayer": InferredSceneState("s07_clan_head_prayer", "night", "crowd", "ritual_same_direction", "rows_facing_focus", "unharmed", "ancestral_hall"),
        "s08_elders_kowtow": InferredSceneState("s08_elders_kowtow", "night", "crowd", "ritual_same_direction", "rows_facing_focus", "unharmed", "ancestral_hall"),
        "s09_corridor_elder": InferredSceneState("s09_corridor_elder", "night", "small_group", "allied_behind", "none", "unharmed", "ancestral_hall_corridor"),
        "s10_bai_ning_bing_inset": InferredSceneState("s10_bai_ning_bing_inset", "night", "solo", "none", "none", "unharmed", "thought_inset"),
        "s11_clan_head_window": InferredSceneState("s11_clan_head_window", "night", "solo", "none", "none", "unharmed", "garret_window"),
        "s12_reborn_eyes_match_cut": InferredSceneState("s12_reborn_eyes_match_cut", "night", "solo", "none", "none", "unharmed", "fy_room"),
        "s13_young_palms_fist": InferredSceneState("s13_young_palms_fist", "night", "solo", "none", "none", "unharmed", "fy_room"),
        "s14_reborn_window": InferredSceneState("s14_reborn_window", "night", "solo", "none", "none", "unharmed", "fy_room"),
    }
    specs = build_v3_sentinels(scene_states=sample_states)
    for sp in specs:
        st = sample_states[sp.sentinel_id]
        issues = check_prompt_contradictions(sp.prompt, bg_relation=st.bg_relation)
        assert not issues, f"{sp.sentinel_id} had contradictions: {issues}"


def test_evaluate_scene_state_accuracy_with_denominators() -> None:
    pred = {
        "s01": InferredSceneState(
            sentinel_id="s01",
            time_of_day="afternoon",
            population="solo_faceless_bg",
            bg_relation="allied_behind",
            formation="none",
            body_state="unharmed",
            location_id="mountain_cliff",
        ),
        "s02": InferredSceneState(
            sentinel_id="s02",
            time_of_day="night",
            population="solo",
            bg_relation="none",
            formation="none",
            body_state="unharmed",
            location_id="other",
        ),
    }
    gold = {
        "s01": {
            "time_of_day": "afternoon",
            "population": "solo_with_faceless_bg",
            "bg_relation": "allied",
            "formation": "old male accuser pointing, faceless cultivators behind him",
            "body_state": "unharmed, pointing angrily",
            "location_id": "mountain_cliff",
        },
        "s02": {
            "time_of_day": "afternoon",
            "population": "solo",
            "bg_relation": "none",
            "formation": "solo",
            "body_state": "unharmed",
            "location_id": "other",
        },
    }
    acc = evaluate_scene_state_accuracy(pred, gold)
    assert acc["fields"]["time_of_day"]["correct"] == 1
    assert acc["fields"]["time_of_day"]["total"] == 2
    assert acc["fields"]["population"]["correct"] == 2
    assert acc["fields"]["population"]["total"] == 2
    assert acc["fields"]["bg_relation"]["correct"] == 2
    assert acc["fields"]["bg_relation"]["total"] == 2


def test_two_col_v3state_sheet_builds_png(tmp_path) -> None:
    from PIL import Image

    from scripts.ceiling.run_v3_sentinels import build_two_col_v3state_sheet

    v3_dir = tmp_path / "v3"
    v3_dir.mkdir()
    new_dir = tmp_path / "new"
    new_dir.mkdir()
    Image.new("RGB", (64, 64), (20, 40, 60)).save(v3_dir / "s01_accuser1.png")
    Image.new("RGB", (64, 64), (80, 40, 20)).save(new_dir / "s01_accuser1.png")
    report = {
        "sentinels": [
            {
                "id": "s01_accuser1",
                "path": str(new_dir / "s01_accuser1.png"),
                "status": "PASS",
                "rel": {"argmax_group": "accuser_male", "argmax_score": 0.61, "margin": 0.12},
            }
        ]
    }
    out = build_two_col_v3state_sheet(report, v3_dir, tmp_path / "sheet.png")
    assert out.exists()
    with Image.open(out) as im:
        assert im.width > 700
        assert im.height > 400


def test_segment_scenes_splits_on_separators_after_min_blocks() -> None:
    from scripts.ceiling.scene_state import segment_scenes

    blocks = [
        "Dialogue line 1.",
        "Dialogue line 2.",
        "……",  # short 2-block lead-in: should NOT split into its own tiny scene
        "Narration on the cliff in the afternoon.",
        "Enemies surrounded him.",
        "More tension.",
        "Sunset arrived.",
        "……",  # after 7 blocks: real scene break
        "Night rain fell on the village.",
        "Inside the hall, they prayed.",
    ]
    windows = [
        {"id": "w1", "block_range": [0, 1]},
        {"id": "w2", "block_range": [3, 6]},
        {"id": "w3", "block_range": [8, 9]},
    ]
    scenes, win_to_scene = segment_scenes(blocks, windows)
    assert len(scenes) == 2
    assert win_to_scene["w1"] == 0
    assert win_to_scene["w2"] == 0
    assert win_to_scene["w3"] == 1


def test_scene_ledger_carries_forward_time_location_and_presence_without_changes() -> None:
    from scripts.ceiling.scene_state import infer_scene_states

    # Opening establishes afternoon, cliff, crowd, hostile_far_side, ring_facing_subject.
    # Shot 2 is pure internal monologue with no departure/arrival/location change:
    # ledger must carry forward population/bg_relation/formation/location_id/time_of_day.
    blocks = [
        "Dialogue opening.",
        "On the mountain cliff in the afternoon, a crowd of enemies surrounded him.",
        "He stood bleeding in torn clothes.",
        "He remembered his past life and laughed silently to himself.",
        "His thoughts drifted over many years without mentioning anyone else.",
    ]
    windows = [
        {"id": "s1", "block_range": [0, 0]},
        {"id": "s2", "block_range": [3, 4]},
    ]

    calls: list[str] = []

    def fake_post(url, *, json=None, timeout=None):
        content_prompt = json["messages"][0]["content"]
        calls.append(content_prompt)
        resp = mock.MagicMock()
        if "SCENE OPENING" in content_prompt:
            payload = {
                "time_of_day": "afternoon",
                "population": "crowd",
                "bg_relation": "hostile_far_side",
                "formation": "ring_facing_subject",
                "body_state": "wounded_bloody_torn",
                "location_id": "mountain_cliff",
                "reasons": {"time_of_day": "opening", "population": "opening", "bg_relation": "opening", "formation": "opening", "body_state": "opening", "location_id": "opening"},
            }
        elif "TARGET SCENE WINDOW (s1)" in content_prompt:
            payload = {
                "time_changed": False,
                "time_of_day": "afternoon",
                "presence_change_stated": False,
                "population": "solo",
                "bg_relation": "none",
                "formation": "none",
                "body_state": "unharmed",
                "location_changed": False,
                "location_id": "mountain_cliff",
                "continuous_with_prev": False,
                "reasons": {"time_of_day": "unchanged", "population": "unchanged", "bg_relation": "unchanged", "formation": "unchanged", "body_state": "unchanged", "location_id": "unchanged"},
            }
        else:
            # s2 monologue: model sees solo in window, but presence_change_stated is False
            payload = {
                "time_changed": False,
                "time_of_day": "morning",  # tries to move backward!
                "presence_change_stated": False,
                "population": "solo",
                "bg_relation": "none",
                "formation": "none",
                "body_state": "unharmed",
                "location_changed": False,
                "location_id": "unknown_place",
                "continuous_with_prev": True,
                "reasons": {"time_of_day": "monologue", "population": "only him", "bg_relation": "none", "formation": "none", "body_state": "none", "location_id": "none"},
            }
        import json as _json
        resp.json.return_value = {"message": {"content": _json.dumps(payload)}}
        return resp

    with (
        mock.patch.dict(os.environ, {"ECHOTALES_LLM_MODE": "local"}),
        mock.patch("scripts.ceiling.scene_state.httpx.post", side_effect=fake_post),
    ):
        states = infer_scene_states(blocks, windows, allowed_locations=["mountain_cliff"])

    assert any("SCENE OPENING" in c for c in calls)
    assert states["s1"].time_of_day == "afternoon"
    assert states["s1"].location_id == "mountain_cliff"
    assert states["s2"].time_of_day == "afternoon"  # never moves backward
    assert states["s2"].population == "crowd"  # carried forward from scene ledger
    assert states["s2"].bg_relation == "hostile_far_side"
    assert states["s2"].formation == "ring_facing_subject"
    assert states["s2"].location_id == "mountain_cliff"


def test_scene_ledger_updates_on_stated_departure_and_location_change() -> None:
    from scripts.ceiling.scene_state import infer_scene_states

    blocks = [
        "At night in the hall, everyone gathered.",
        "The crowd dispersed and left him alone in the study by the window.",
    ]
    windows = [
        {"id": "s1", "block_range": [0, 0]},
        {"id": "s2", "block_range": [1, 1]},
    ]

    def fake_post(url, *, json=None, timeout=None):
        import json as _json
        content_prompt = json["messages"][0]["content"]
        resp = mock.MagicMock()
        if "SCENE OPENING" in content_prompt:
            payload = {
                "time_of_day": "night",
                "population": "crowd",
                "bg_relation": "allied_behind",
                "formation": "none",
                "body_state": "unharmed",
                "location_id": "hall",
                "reasons": {},
            }
        elif "TARGET SCENE WINDOW (s1)" in content_prompt:
            payload = {
                "time_changed": False,
                "time_of_day": "night",
                "presence_change_stated": False,
                "population": "crowd",
                "bg_relation": "allied_behind",
                "formation": "none",
                "body_state": "unharmed",
                "location_changed": False,
                "location_id": "hall",
                "continuous_with_prev": False,
                "reasons": {},
            }
        else:
            payload = {
                "time_changed": False,
                "time_of_day": "night",
                "presence_change_stated": True,
                "population": "solo",
                "bg_relation": "none",
                "formation": "none",
                "body_state": "unharmed",
                "location_changed": True,
                "location_id": "study",
                "continuous_with_prev": True,
                "reasons": {},
            }
        resp.json.return_value = {"message": {"content": _json.dumps(payload)}}
        return resp

    with (
        mock.patch.dict(os.environ, {"ECHOTALES_LLM_MODE": "local"}),
        mock.patch("scripts.ceiling.scene_state.httpx.post", side_effect=fake_post),
    ):
        states = infer_scene_states(blocks, windows, allowed_locations=["hall", "study"])

    assert states["s1"].population == "crowd"
    assert states["s1"].location_id == "hall"
    assert states["s2"].population == "solo"
    assert states["s2"].bg_relation == "none"
    assert states["s2"].location_id == "study"


def test_staging_closeup_on_surrounded_subject_puts_enemies_far_side_not_behind() -> None:
    from scripts.ceiling.scene_state import SceneFacts, staging

    facts = SceneFacts(
        scene_id="scene_0",
        time_of_day="sunset",
        scene_population="crowd",
        arrangement="ring_facing_subject",
        body_state="wounded_bloody_torn",
        location_id="mountain_cliff",
        sides={"hero": "lone", "accuser_1": "coalition", "accuser_2": "coalition", "crowd": "coalition"},
        hostile_pairs=(("lone", "coalition"),),
    )

    # Close-up/medium on surrounded hero with no allies: truly solo, no background figures
    st_hero = staging("medium", "hero", facts, sentinel_id="s03")
    assert st_hero.population == "solo"
    assert st_hero.bg_relation == "none"
    assert st_hero.formation == "none"
    assert st_hero.time_of_day == "sunset"
    assert st_hero.body_state == "wounded_bloody_torn"

    # Close-up/medium on accuser: solo_faceless_bg, allied_behind (his own side behind him)
    st_accuser = staging("medium", "accuser_1", facts, sentinel_id="s01")
    assert st_accuser.population == "solo_faceless_bg"
    assert st_accuser.bg_relation == "allied_behind"
    assert st_accuser.formation == "none"

    # Wide/establishing shot: follows scene_facts population and shows ring arrangement
    st_wide = staging("wide", "hero", facts, sentinel_id="s04")
    assert st_wide.population == "crowd"
    assert st_wide.bg_relation == "hostile_far_side"
    assert st_wide.formation == "ring_facing_subject"


def test_staging_ritual_arrangement_gives_ritual_same_direction() -> None:
    from scripts.ceiling.scene_state import SceneFacts, staging

    facts = SceneFacts(
        scene_id="scene_1",
        time_of_day="night",
        scene_population="crowd",
        arrangement="rows_facing_focus",
        body_state="unharmed",
        location_id="ceremonial_hall",
        sides={"leader": "congregation", "followers": "congregation"},
        hostile_pairs=(),
    )
    st_wide = staging("wide", "leader", facts, sentinel_id="s07")
    assert st_wide.population == "crowd"
    assert st_wide.bg_relation == "ritual_same_direction"
    assert st_wide.formation == "rows_facing_focus"


def test_staging_lotm_scene_gives_sensible_output() -> None:
    from scripts.ceiling.scene_state import SceneFacts, staging

    lotm_facts = SceneFacts(
        scene_id="lotm_s0",
        time_of_day="night",
        scene_population="solo",
        arrangement="none",
        body_state="wounded_bloody_torn",
        location_id="bedroom",
        sides={"protagonist": "lone"},
        hostile_pairs=(),
    )
    st_mirror = staging("close_up", "protagonist", lotm_facts, sentinel_id="l07_mirror_temple_wound")
    assert st_mirror.population == "solo"
    assert st_mirror.bg_relation == "none"
    assert st_mirror.formation == "none"
    assert st_mirror.time_of_day == "night"
    assert st_mirror.body_state == "wounded_bloody_torn"
    assert st_mirror.location_id == "bedroom"

    # Also test a LotM multi-person standoff scene (genre-neutrality)
    lotm_standoff = SceneFacts(
        scene_id="lotm_s1",
        time_of_day="night",
        scene_population="small_group",
        arrangement="standoff_two_sides",
        body_state="unharmed",
        location_id="alleyway",
        sides={"detective": "investigators", "partner": "investigators", "cultist": "cult"},
        hostile_pairs=(("investigators", "cult"),),
    )
    st_det = staging("close_up", "detective", lotm_standoff, sentinel_id="l_det")
    assert st_det.population == "solo_faceless_bg"
    assert st_det.bg_relation == "allied_behind"
    st_cult = staging("close_up", "cultist", lotm_standoff, sentinel_id="l_cult")
    assert st_cult.population == "solo"
    assert st_cult.bg_relation == "none"
    assert st_cult.formation == "none"
