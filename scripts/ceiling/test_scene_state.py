"""Tests for scene-state inference, continuity enforcement, accuracy scoring, and v3+state prompt gating."""

from __future__ import annotations

import os
from unittest import mock

from scripts.ceiling.scene_state import (
    InferredSceneState,
    enforce_continuity,
    evaluate_scene_state_accuracy,
    format_scene_state_clause,
    infer_scene_states,
)
from scripts.ceiling.world_director import build_v3_sentinels


def test_infer_scene_states_stub_returns_all_fields_and_reasons() -> None:
    blocks = [
        "They stood on the cliff edge in a tense standoff for six hours until evening.",
        "Fang Yuan laughed at the setting sun, robes torn and stained with blood.",
        "Late in the night, spring rain fell on the village as the clan head prayed.",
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
        assert st.population in {"solo", "solo_with_faceless_bg", "group"}
        assert st.bg_relation in {"hostile", "allied", "none"}
        assert st.time_of_day
        assert st.formation
        assert st.body_state
        assert st.location_id
        assert st.location_text
        assert isinstance(st.must_not, list)
        for field in ("time_of_day", "population", "bg_relation", "formation", "body_state", "location_id"):
            assert st.reasons.get(field), f"missing reason for {sid}.{field}"


def test_enforce_continuity_time_never_moves_backward_and_location_reused() -> None:
    raw = [
        InferredSceneState(
            sentinel_id="a",
            time_of_day="sunset",
            population="solo",
            bg_relation="none",
            formation="alone",
            body_state="unharmed",
            location_id="fy_room",
            location_text="dark timber bedroom with open lattice window overlooking rainy village",
            must_not=[],
            reasons={},
        ),
        InferredSceneState(
            sentinel_id="b",
            time_of_day="afternoon",  # invalid backward jump in continuous scene
            population="solo",
            bg_relation="none",
            formation="alone",
            body_state="unharmed",
            location_id="fy_room",
            location_text="different description that should be replaced",
            must_not=[],
            reasons={},
        ),
    ]
    enforced = enforce_continuity(raw, continuous_flags=[False, True])
    assert enforced[1].time_of_day == "sunset"
    assert enforced[1].location_text == enforced[0].location_text


def test_evaluate_scene_state_accuracy_with_denominators() -> None:
    pred = {
        "s01": InferredSceneState(
            sentinel_id="s01",
            time_of_day="afternoon",
            population="solo_with_faceless_bg",
            bg_relation="allied",
            formation="old male accuser pointing, faceless cultivators behind him",
            body_state="unharmed, pointing angrily",
            location_id="mountain_cliff",
            location_text="jagged mountain cliff",
            must_not=["ninja"],
            reasons={},
        ),
        "s02": InferredSceneState(
            sentinel_id="s02",
            time_of_day="night",  # mismatch
            population="solo",
            bg_relation="none",
            formation="solo",
            body_state="unharmed",
            location_id="other",
            location_text="other",
            must_not=[],
            reasons={},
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
            "must_not": ["ninja"],
        },
        "s02": {
            "time_of_day": "afternoon",
            "population": "solo",
            "bg_relation": "none",
            "formation": "solo",
            "body_state": "unharmed",
            "location_id": "other",
            "must_not": [],
        },
    }
    acc = evaluate_scene_state_accuracy(pred, gold)
    assert acc["fields"]["time_of_day"]["correct"] == 1
    assert acc["fields"]["time_of_day"]["total"] == 2
    assert acc["fields"]["population"]["correct"] == 2
    assert acc["fields"]["population"]["total"] == 2


def test_v3_flag_off_is_byte_identical_and_flag_on_injects_clause() -> None:
    base = build_v3_sentinels()
    off = build_v3_sentinels(scene_states=None)
    assert [s.prompt for s in base] == [s.prompt for s in off]

    st = InferredSceneState(
        sentinel_id="s01_accuser1",
        time_of_day="afternoon",
        population="solo_with_faceless_bg",
        bg_relation="allied",
        formation="old male accuser pointing in foreground, few faceless allies behind him",
        body_state="unharmed, pointing angrily",
        location_id="mountain_cliff",
        location_text="rocky mountain cliff ledge",
        must_not=["ninja"],
        reasons={},
    )
    clause = format_scene_state_clause(st)
    on = build_v3_sentinels(scene_states={"s01_accuser1": st})
    assert on[0].prompt != base[0].prompt
    assert clause in on[0].prompt
    assert on[1].prompt == base[1].prompt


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
