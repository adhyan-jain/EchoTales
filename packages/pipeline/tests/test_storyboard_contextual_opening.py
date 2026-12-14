"""Production openings are judged by their purpose; legacy validation remains opt-in compatible."""

from echotales.pipeline.storyboard.critic import enforce_shot_variety
from echotales.pipeline.storyboard.inputs import ChapterInput, Scene
from echotales.pipeline.storyboard.qa_audits import enforce_expression_variety
from echotales.pipeline.storyboard.schema import (
    CastMember,
    Layer,
    Panel,
    Purpose,
    Segment,
    Shape,
    Shot,
)
from echotales.pipeline.storyboard.validators import (
    Report,
    WPanel,
    audit,
    audit_v2,
    repair,
    repair_v2,
)


def _fixture(purpose: Purpose, shot: Shot = Shot.WIDE) -> tuple[list[WPanel], list[Segment], ChapterInput]:
    alice = CastMember(entity_id="alice", name="Alice")
    segment = Segment(
        segment_id="scene-1", chapter=1, block_from=1, block_to=1, layer=Layer.PRESENT,
        place="courtyard", present_cast=[alice],
    )
    panel = Panel(
        panel_id="p1", segment_id="scene-1", layer=Layer.PRESENT, purpose=purpose,
        shape=Shape.WIDE, shot=shot, visual="Alice stands in the dawn courtyard",
        cast=[alice], source_blocks=[1], shot_reason="Establish the place and Alice's relation to it",
    )
    inp = ChapterInput(
        novel_id="synthetic", chapter=1, blocks={1: "Alice stands in the dawn courtyard."},
        lines=[], roster=[], scenes=[Scene(block_from=1, block_to=1, place="courtyard", present_ids=["alice"])],
    )
    return [WPanel(panel)], [segment], inp


def test_contextual_establishing_opening_is_not_replaced_by_a_mandatory_hook() -> None:
    wps, segments, inp = _fixture(Purpose.ESTABLISHING)
    report = Report()

    wps = repair(wps, segments, inp, set(), report, contextual_opening=True)
    wps = repair_v2(wps, segments, inp, {}, None, report, contextual_opening=True)

    assert len(wps) == 1
    panel = wps[0].panel
    assert (panel.purpose, panel.shape, panel.shot) == (Purpose.ESTABLISHING, Shape.WIDE, Shot.WIDE)
    assert [person.entity_id for person in panel.cast] == ["alice"]
    assert not any(event["rule"] in {"no_cold_open", "cold_open_hero"} for event in report.log)
    assert "no_cold_open" not in audit(wps, segments, inp, set(), contextual_opening=True)
    assert "cold_open_hero" not in audit_v2(wps, segments, inp, {}, None, contextual_opening=True)


def test_contextual_explicit_cold_open_keeps_its_intended_frame_and_cast() -> None:
    wps, segments, inp = _fixture(Purpose.COLD_OPEN)
    report = Report()

    result = repair_v2(wps, segments, inp, {}, None, report, contextual_opening=True)

    assert len(result) == 1
    panel = result[0].panel
    assert (panel.purpose, panel.shape, panel.shot) == (Purpose.COLD_OPEN, Shape.WIDE, Shot.WIDE)
    assert [person.entity_id for person in panel.cast] == ["alice"]
    assert not any(event["rule"] == "cold_open_hero" for event in report.log)


def test_legacy_opening_repairs_remain_the_default() -> None:
    wps, segments, inp = _fixture(Purpose.ESTABLISHING)
    wps = repair(wps, segments, inp, set(), Report())
    assert wps[0].panel.purpose is Purpose.COLD_OPEN

    wps, segments, inp = _fixture(Purpose.COLD_OPEN)
    result = repair_v2(wps, segments, inp, {}, None, Report())
    assert result[0].panel.shot is Shot.EXTREME_CLOSE
    assert result[0].panel.cast == []


def test_contextual_direction_preserves_intentional_shot_and_expression_repetition() -> None:
    wps, segments, inp = _fixture(Purpose.DIALOGUE)
    repeated = [
        WPanel(wps[0].panel.model_copy(update={"panel_id": f"p{i}", "emotion": "calm"}))
        for i in range(4)
    ]
    shots_before = [item.panel.shot for item in repeated]
    emotions_before = [item.panel.emotion for item in repeated]

    assert enforce_shot_variety(repeated, allow_repetition=True) == 0
    assert enforce_expression_variety(repeated, {}, break_streaks=False) == 0
    assert [item.panel.shot for item in repeated] == shots_before
    assert [item.panel.emotion for item in repeated] == emotions_before

    repaired = repair_v2(
        repeated, segments, inp, {}, None, Report(),
        contextual_opening=True, preserve_sequence_choices=True,
    )
    assert [item.panel.shot for item in repaired] == shots_before
