"""Unit tests for rule-based action/gesture pose vocabulary (synthetic text only)."""

from __future__ import annotations

import pytest

from scripts.ceiling import action_pose as ap


def test_examining_palms_hands_apart_palms_up_and_negatives() -> None:
    res = ap.extract_action_pose("He sits alone, examining his palms in the dim light.")
    pos = res["positive_clause"].lower()
    neg = res["negative_clause"].lower()
    assert "hands apart" in pos
    assert "palms up" in pos
    assert "clasped hands" in neg
    assert "praying hands" in neg
    assert res["citations"]["hands"]
    assert len(res["positive_clause"].split()) <= 12


def test_owner_defect_g61_checking_palms_not_clasped() -> None:
    res = ap.extract_action_pose("Checking palms carefully after waking up.")
    pos = res["positive_clause"].lower()
    neg = res["negative_clause"].lower()
    assert "hands apart" in pos
    assert "palms up" in pos
    assert "clasped" not in pos
    assert "clasped hands" in neg
    assert "praying hands" in neg
    assert res["citations"]["hands"]


def test_clenching_fist() -> None:
    res = ap.extract_action_pose("He stands silent, clenching his fist at his side.")
    pos = res["positive_clause"].lower()
    assert "clenched" in pos
    assert "fist" in pos
    assert res["negative"]
    assert res["citations"]["hands"]


def test_reaching_out() -> None:
    res = ap.extract_action_pose("She steps forward, reaching out toward the wooden door.")
    pos = res["positive_clause"].lower()
    assert "reaching" in pos or "outstretched" in pos
    assert res["negative"]
    assert res["citations"]["hands"]


def test_holding_named_object() -> None:
    res = ap.extract_action_pose("Walking through the hall, holding a brass lantern.")
    pos = res["positive_clause"].lower()
    neg = res["negative_clause"].lower()
    assert "holding" in pos
    assert "lantern" in pos
    assert "empty hands" in neg
    assert res["citations"]["hands"]


def test_gaze_looking_down_at() -> None:
    res = ap.extract_action_pose("Looking down at the stone floor without speaking.")
    pos = res["positive_clause"].lower()
    neg = res["negative_clause"].lower()
    assert "looking down" in pos
    assert "camera" in neg or "eye contact" in neg
    assert res["citations"]["gaze"]


def test_gaze_looking_out_of_window() -> None:
    res = ap.extract_action_pose("He stands quietly, looking out of the window at the rain.")
    pos = res["positive_clause"].lower()
    neg = res["negative_clause"].lower()
    assert "back" in pos or "three-quarter" in pos
    assert "facing camera" in neg or "frontal" in neg
    assert res["citations"]["gaze"]


def test_gaze_staring_at_someone() -> None:
    res = ap.extract_action_pose("Staring at the stranger across the courtyard.")
    pos = res["positive_clause"].lower()
    neg = res["negative_clause"].lower()
    assert "eyeline toward" in pos
    assert "looking away" in neg or "averted" in neg
    assert res["citations"]["gaze"]


def test_posture_kneeling() -> None:
    res = ap.extract_action_pose("Kneeling on the cold flagstones in silence.")
    pos = res["positive_clause"].lower()
    neg = res["negative_clause"].lower()
    assert "kneeling" in pos
    assert "standing" in neg
    assert res["citations"]["posture"]


def test_posture_kowtowing_forehead_to_ground() -> None:
    res = ap.extract_action_pose("Kowtowing deeply before the ancestral hall.")
    pos = res["positive_clause"].lower()
    assert "forehead to ground" in pos
    assert res["negative"]
    assert res["citations"]["posture"]


def test_posture_standing() -> None:
    res = ap.extract_action_pose("Standing near the archway in a dark coat.")
    pos = res["positive_clause"].lower()
    neg = res["negative_clause"].lower()
    assert "standing" in pos
    assert "sitting" in neg or "kneeling" in neg
    assert res["citations"]["posture"]


def test_posture_sitting_at_desk() -> None:
    res = ap.extract_action_pose("Sitting at a desk with a stack of ledgers.")
    pos = res["positive_clause"].lower()
    neg = res["negative_clause"].lower()
    assert "sitting at desk" in pos
    assert "standing" in neg
    assert res["citations"]["posture"]


def test_posture_lying() -> None:
    res = ap.extract_action_pose("Lying on the narrow bed staring at the ceiling.")
    pos = res["positive_clause"].lower()
    neg = res["negative_clause"].lower()
    assert "lying" in pos
    assert "standing" in neg
    assert res["citations"]["posture"]


def test_unknown_text_returns_empty_never_invents() -> None:
    res = ap.extract_action_pose("Drifting mist over quiet water at dusk.")
    assert res["hands"] is None
    assert res["gaze"] is None
    assert res["posture"] is None
    assert res["positive"] == []
    assert res["negative"] == []
    assert res["positive_clause"] == ""
    assert res["negative_clause"] == ""
    assert res["citations"] == {"hands": None, "gaze": None, "posture": None}


def test_combined_positive_clause_fits_twelve_tokens() -> None:
    res = ap.extract_action_pose(
        "Kneeling on the floor, reaching out while looking out of the window."
    )
    tokens = res["positive_clause"].split()
    assert 0 < len(tokens) <= 12


def test_env_flag_default_off_and_mapping_input(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ECHOTALES_ACTION_POSE", raising=False)
    assert ap.action_pose_enabled() is False
    monkeypatch.setenv("ECHOTALES_ACTION_POSE", "1")
    assert ap.action_pose_enabled() is True

    res = ap.extract_action_pose({
        "action": "sitting at his desk",
        "gaze_direction": "looking down at the ledger",
    })
    assert "sitting at desk" in res["positive_clause"]
    assert "looking down" in res["positive_clause"].lower()
    assert len(res["positive_clause"].split()) <= 12


def test_holding_requires_explicit_object_noun_not_body_part_or_onto() -> None:
    """Defect 3: 'holding onto their wounds' and 'clutching his side' must not emit 'holding ...'."""
    res_wounds = ap.extract_action_pose(
        "The warriors take a step backwards, some holding onto their wounds; the stained rock lies between them."
    )
    assert "holding" not in res_wounds["positive_clause"].lower()
    assert "lying" not in res_wounds["positive_clause"].lower()

    res_side = ap.extract_action_pose("He stands motionless at the centre, clutching his side.")
    assert "holding" not in res_side["positive_clause"].lower()


def test_explicit_hand_pose_in_action_suppresses_conflicting_hand_clause() -> None:
    """Defect 4: s01 'one hand outstretched palm up' and s02 'one hand pointing' must not get conflicting hand poses."""
    res_s01 = ap.extract_action_pose({
        "action": "A single male cultivator stands braced, one hand outstretched palm up as if demanding something",
        "choreography": "leaning forward with his other hand on his weapon",
    })
    pos_s01 = res_s01["positive_clause"].lower()
    assert "hands apart" not in pos_s01
    assert "separate hands" not in pos_s01

    res_s02 = ap.extract_action_pose({
        "action": "A single female cultivator stands rigid, one hand pointing at her enemy",
        "choreography": "with her other hand gripping a weapon",
    })
    assert "holding" not in res_s02["positive_clause"].lower()
