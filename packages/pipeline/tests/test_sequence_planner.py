import json

import pytest
from echotales.pipeline.storyboard.schema import (
    Layer,
    Letter,
    LetterKind,
    Panel,
    Purpose,
    Segment,
    Shot,
    Storyboard,
)
from echotales.pipeline.storyboard.sequence import plan_sequence


def test_source_coverage_multilabel_and_hypotheses():
    board = Storyboard(novel_id="synthetic", chapter=1, segments=[Segment(segment_id="s", chapter=1, block_from=0, block_to=2, layer=Layer.PRESENT, place="Room", palette="soft")], panels=[Panel(panel_id="p", segment_id="s", layer=Layer.PRESENT, purpose=Purpose.BEAT, visual="A door opens", source_blocks=[0], emotion="wary", letters=[Letter(kind=LetterKind.NARRATION, text="The rank was secret.", source_span_id="span")])])
    before = board.model_dump()
    plan = plan_sequence(board, observations=({"source_span_id": "span", "labels": ["drawable", "actable", "needed_exposition"], "hypothesis": "The door may be locked"},))
    panel = plan["panels"][0]
    assert {"visual", "acting", "caption"} <= set(panel["modalities"])
    assert panel["protected"]["letter_0"] == "The rank was secret."
    assert panel["protected"]["letter_0_source_span_id"] == "span"
    assert panel["hypotheses"] == ["The door may be locked"]
    assert "The door may be locked" not in panel["protected"].values()
    assert plan["pages"] == [[0]]
    assert board.model_dump() == before
    json.dumps(plan)


def test_page_grouping_and_intentional_repetition():
    panels = [Panel(panel_id=str(i), segment_id="a" if i < 2 else "b", layer=Layer.PRESENT, purpose=Purpose.DIALOGUE, shot=Shot.MEDIUM, source_blocks=[i]) for i in range(5)]
    board = Storyboard(novel_id="synthetic", chapter=1, panels=panels)
    plan = plan_sequence(board, observations=({"panel_id": "1", "repeat_shot": True},))
    assert [p["panel_id"] for p in plan["panels"]] == list(map(str, range(5)))
    assert plan["panels"][0]["shot"] == plan["panels"][1]["shot"]
    assert [i for page in plan["pages"] for i in page] == list(range(5))
    assert plan["pages"][0] == [0, 1]


def test_empty_and_quality():
    board = Storyboard(novel_id="synthetic", chapter=1)
    assert plan_sequence(board) == {"panels": [], "pages": [], "page_plan": []}
    with pytest.raises(ValueError):
        plan_sequence(board, quality="unknown")


def test_render_feedback_freezes_accepted_shot_and_influences_next():
    board = Storyboard(novel_id="synthetic", chapter=1, panels=[
        Panel(panel_id=str(i), segment_id="s", layer=Layer.PRESENT, purpose=Purpose.DIALOGUE, shot=Shot.MEDIUM)
        for i in range(3)
    ])
    obs = ({"panel_id": "1", "observed": {"readable": True}, "planned_shot": "medium",
            "duplicates": [{"panel_id": "0", "kind": "near"}]},)
    plan = plan_sequence(board, quality="preview", observations=obs)
    assert plan["panels"][1]["shot"] == "medium"
    assert plan["panels"][2]["shot"] != "medium"
    assert "favor shot variation" in plan["panels"][2]["decision_trace"][-1]


def test_ledger_distinguishes_evidence_from_hypothesis_and_memory():
    board = Storyboard(novel_id="synthetic", chapter=1, panels=[
        Panel(panel_id="a", segment_id="s", layer=Layer.PRESENT, purpose=Purpose.BEAT,
              visual="A key", source_blocks=[2], letters=[Letter(kind=LetterKind.NARRATION, text="A key.", source_span_id="x")]),
        Panel(panel_id="b", segment_id="s", layer=Layer.MEMORY, purpose=Purpose.BEAT,
              visual="A remembered door", letters=[Letter(kind=LetterKind.MEMORY, text="A door.", source_span_id="y")]),
    ])
    plan = plan_sequence(board, observations=({"panel_id": "b", "labels": ["diagram", "crosscut"], "hypothesis": "The key fits"},))
    second = plan["panels"][1]
    assert {"memory", "diagram", "crosscut"} <= set(second["modalities"])
    assert second["audience"]["previous_panel_id"] == "a"
    assert second["audience"]["confirmed_visuals"] == []
    assert second["audience"]["lettered_span_ids"] == []
    assert second["audience"]["hypotheses"] == ["The key fits"]
    assert second["story_purpose"]["source_span_ids"] == ["y"]


def test_audience_receipts_are_incremental_and_require_explicit_acceptance():
    panels = [Panel(panel_id=str(i), segment_id="s", layer=Layer.PRESENT, purpose=Purpose.BEAT,
                    visual="Door", letters=[Letter(kind=LetterKind.NARRATION, text="Long text " * 100,
                                                    source_span_id=f"span{i}")]) for i in range(40)]
    board = Storyboard(novel_id="synthetic", chapter=1, panels=panels)
    observations = ({"panel_id": "0", "observed": {"readable": True}},
                    {"panel_id": "1", "accepted": True, "confirmed_visuals": [
                        {"description": "Door", "evidence": "review-1"}, {"description": "No evidence"}],
                     "lettered_span_ids": ["span1", "unrelated"]})
    plan = plan_sequence(board, observations=observations)
    assert plan["panels"][0]["audience"]["confirmed_visuals"] == []
    assert plan["panels"][1]["audience"]["confirmed_visuals"] == [{"description": "Door", "evidence": "review-1"}]
    assert plan["panels"][1]["audience"]["lettered_span_ids"] == ["span1"]
    assert plan["panels"][2]["audience"]["confirmed_visuals"] == []
    assert len(json.dumps(plan)) < 150000
    assert plan["panels"][0]["story_purpose"]["scene"]["role"] == "opens scene"
    assert plan["panels"][2]["story_purpose"]["scene"]["role"] == "continues scene"


def test_creative_context_uses_classifier_and_masks_future_details():
    board = Storyboard(novel_id="synthetic", chapter=1, panels=[
        Panel(panel_id="a", segment_id="s", layer=Layer.PRESENT, purpose=Purpose.BEAT,
              emotion="wary", letters=[Letter(kind=LetterKind.NARRATION, text="She glared.", source_span_id="a")]),
        Panel(panel_id="b", segment_id="s", layer=Layer.PRESENT, purpose=Purpose.BEAT,
              emotion="furious", letters=[Letter(kind=LetterKind.NARRATION,
                  text="According to a rumour, the system might follow an ancient history and a strategy.", source_span_id="b")]),
        Panel(panel_id="c", segment_id="s", layer=Layer.PRESENT, purpose=Purpose.BEAT, visual="future secret"),
    ])
    plan = plan_sequence(board)
    second = plan["panels"][1]
    assert {"reported", "hypothetical", "abstract_mechanics", "history", "strategy"} <= set(second["modalities"])
    assert second["creative_context"]["acting_transition"]
    assert second["creative_context"]["narration"][0]["classification"] == "needed_exposition"
    assert "future secret" not in json.dumps(second)
    assert second["audience"]["confirmed_visuals"] == []
    assert second["protected"]["letter_0"] == board.panels[1].letters[0].text


def test_visual_hold_is_deliberate_and_explained():
    board = Storyboard(novel_id="synthetic", chapter=1, panels=[
        Panel(panel_id=str(i), segment_id="s", layer=Layer.PRESENT, purpose=Purpose.DIALOGUE, shot=Shot.MEDIUM)
        for i in range(2)])
    plan = plan_sequence(board, observations=({"panel_id": "1", "visual_hold": True},))
    assert plan["panels"][1]["repeat_intent"]
    assert plan["panels"][0]["shot"] == plan["panels"][1]["shot"]
    assert any("Visual hold" in line for line in plan["panels"][1]["decision_trace"])


def test_storyboard_shot_rationale_survives_sequence_planning():
    rationale = "Frame the empty doorway after the threat leaves to make the silence register."
    board = Storyboard(novel_id="synthetic", chapter=1, panels=[
        Panel(panel_id="p", segment_id="s", layer=Layer.PRESENT, purpose=Purpose.BEAT,
              shot_reason=rationale),
    ])
    panel = plan_sequence(board)["panels"][0]
    assert panel["shot_reason"] == rationale
    assert panel["story_purpose"]["shot_reason"] == rationale
    assert f"storyboard shot rationale: {rationale}" in panel["decision_trace"]


def test_declared_hero_beat_gets_a_reveal_aware_page_opening():
    board = Storyboard(novel_id="synthetic", chapter=1, panels=[
        Panel(panel_id="setup-a", segment_id="s", layer=Layer.PRESENT, purpose=Purpose.DIALOGUE),
        Panel(panel_id="setup-b", segment_id="s", layer=Layer.PRESENT, purpose=Purpose.REACTION,
              beat="foreshadow"),
        Panel(panel_id="reveal", segment_id="s", layer=Layer.PRESENT, purpose=Purpose.HERO,
              is_hero_beat=True),
        Panel(panel_id="after", segment_id="s", layer=Layer.PRESENT, purpose=Purpose.REACTION),
    ])
    plan = plan_sequence(board)
    reveal_page = next(page for page in plan["page_plan"] if "reveal" in page["panel_ids"])
    assert reveal_page["panel_ids"][0] == "reveal"
    assert reveal_page["opens_hero_beat"] is True
    assert reveal_page["opening_reason"] == "reveal or hero beat receives a fresh page opening"
    assert plan["page_plan"][0]["closing_hook"] == "foreshadow"


def test_shot_reason_reconciles_inconsistent_default_shot():
    board = Storyboard(novel_id="synthetic", chapter=1, panels=[
        Panel(
            panel_id="p-est",
            segment_id="s",
            layer=Layer.PRESENT,
            purpose=Purpose.BEAT,
            shot=Shot.MEDIUM,
            shot_reason="Establishing wide view of the misty pond before the character enters.",
        ),
        Panel(
            panel_id="p-ecu",
            segment_id="s",
            layer=Layer.PRESENT,
            purpose=Purpose.BEAT,
            shot=Shot.MEDIUM,
            shot_reason="Extreme close-up on the glowing seed in her palm.",
        ),
        Panel(
            panel_id="p-eyes",
            segment_id="s",
            layer=Layer.PRESENT,
            purpose=Purpose.REACTION,
            shot=Shot.MEDIUM,
            shot_reason="Show her wide-eyed shock at the threshold.",
        ),
        Panel(
            panel_id="p-card",
            segment_id="s",
            layer=Layer.PRESENT,
            purpose=Purpose.TITLE_CARD,
            shot=Shot.MEDIUM,
            shot_reason="Wide panoramic title card.",
        ),
    ])
    plan = plan_sequence(board)
    panels = {p["panel_id"]: p for p in plan["panels"]}
    assert panels["p-est"]["shot"] == "wide"
    assert any("reconciled from shot_reason (was medium)" in line for line in panels["p-est"]["decision_trace"])
    assert panels["p-ecu"]["shot"] == "extreme_close"
    assert panels["p-eyes"]["shot"] != "wide"
    assert panels["p-card"]["shot"] == "medium"


def test_prior_visual_memory_is_disclosure_filtered_and_not_protected():
    board = Storyboard(novel_id="synthetic", chapter=2, panels=[
        Panel(panel_id="p", segment_id="s", layer=Layer.PRESENT,
              purpose=Purpose.BEAT, source_blocks=[2])])
    prior = {"panel_id": "old", "disclosure_position": {"chapter": 1},
             "intended_only": {"shot": "wide"}}
    future = {"panel_id": "future", "disclosure_position": {"chapter": 3}}
    plan = plan_sequence(board, arc_memory={"records": [prior, future]})
    entry = plan["panels"][0]
    assert entry["creative_context"]["prior_visual_history"] == [prior]
    assert "prior_visual_history" not in entry["protected"]


@pytest.mark.parametrize("reason", [
    "Avoid a wide shot", "Not a close-up", "Medium shot instead of a close-up",
    "Choose a wide shot or a close-up",
])
def test_ambiguous_or_negated_rationale_does_not_override_framing(reason):
    from echotales.pipeline.storyboard.sequence import _shot_from_reason

    assert _shot_from_reason(reason) is None
