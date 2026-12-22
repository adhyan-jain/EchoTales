"""Synthetic source-to-prompt coverage for anonymous group wardrobe."""

import pytest
from echotales.core.enums import AttributionMethod, SpanType
from echotales.core.models import Office, OfficeOccupancy
from echotales.pipeline.speakers.runner import attribute_novel
from echotales.pipeline.storyboard.group_evidence import extract_group_evidence
from echotales.pipeline.storyboard.schema import CastMember, Panel, Segment, Storyboard
from test_finish_16_induction import add_chapter
from test_finish_16_induction import story_store as story_store
from test_finish_16_prompt import capture_requests as capture_requests
from test_finish_16_prompt import render

REED = "the Reed Guild elders wear saffron sashes"
FLINT = "the Flint Abbey elders wear blue cords"


def _board(*scenes, place="council chamber"):
    segments = []
    panels = []
    for i, (start, end, role) in enumerate(scenes):
        segment_id = f"s{i}"
        segments.append(Segment(segment_id=segment_id, chapter=1, block_from=start, block_to=end,
                                layer="present", place=place))
        panels.append(Panel(panel_id=f"p{i}", segment_id=segment_id, layer="present", purpose="beat",
                            cast=[CastMember(entity_id=f"invented:anon:{i}", name=role)],
                            visual="The group waits by the gate", source_blocks=[start]))
    return Storyboard(novel_id="invented", chapter=1, panels=panels, segments=segments)


def _dispatch(tmp_path, story_store, capture_requests, board):
    story_store.set_style_override("invented", "Engraved linework", approved_by="Editor")
    capture_requests.clear()
    render(tmp_path, board, backend="zimage", store=story_store, resume=False)
    return capture_requests


def test_visiting_elders_take_wardrobe_from_their_own_scene(tmp_path, story_store, capture_requests):
    add_chapter(story_store, 1, "The doors opened.",
                "The Reed Guild’s visiting elders arrived at Flint Abbey. They wore saffron sashes.",
                "The Flint Abbey elders in blue cords waited.")
    board = _board((0, 1, "elders"), (2, 2, "elders"), place="Flint Abbey")
    reed, flint = _dispatch(tmp_path, story_store, capture_requests, board)
    assert REED in reed["prompt"] and REED in reed["protected"].values()
    assert "blue cords" not in reed["prompt"]
    assert FLINT in flint["prompt"] and FLINT in flint["protected"].values()
    assert "saffron sashes" not in flint["prompt"]


@pytest.mark.parametrize("source", [
    "The elders of Reed Guild wore saffron sashes.",
    "The Reed Guild elders dressed in saffron sashes.",
    "The Reed Guild elders with saffron sashes waited.",
    "The Reed Guild's bearded elders, wearing saffron sashes, marched.",
])
def test_explicit_collective_wardrobe(tmp_path, story_store, capture_requests, source):
    add_chapter(story_store, 1, source)
    request, = _dispatch(tmp_path, story_store, capture_requests, _board((0, 0, "elders")))
    assert REED in request["prompt"]
    assert REED in request["protected"].values()  # clothing only: "bearded" belongs to the faces, not the wardrobe
    assert "clean-shaven" not in request["prompt"] or "bearded" not in source


def test_qualified_cast_disambiguates_two_groups_in_one_scene(tmp_path, story_store, capture_requests):
    add_chapter(story_store, 1, "The elders of Reed Guild wore saffron sashes. "
                "The Flint Abbey elders in blue cords waited.")
    board = _board((0, 0, "elders of Reed Guild"), (0, 0, "Flint Abbey elders"), (0, 0, "elders"))
    reed, flint, ambiguous = _dispatch(tmp_path, story_store, capture_requests, board)
    assert REED in reed["prompt"] and "blue cords" not in reed["prompt"]
    assert FLINT in flint["prompt"] and "saffron sashes" not in flint["prompt"]
    assert "saffron sashes" not in ambiguous["prompt"] and "blue cords" not in ambiguous["prompt"]


def test_organisation_surface_includes_the_rest_of_its_name(tmp_path, story_store, capture_requests):
    add_chapter(story_store, 1, "The elders of the Order of the Red Rose wore saffron sashes. "
                "The elders of the Order of the Blue Rose wore blue cords.")
    board = _board((0, 0, "elders of the Order of the Red Rose"))
    request, = _dispatch(tmp_path, story_store, capture_requests, board)
    assert "the Order of the Red Rose elders wear saffron sashes" in request["prompt"]
    assert "blue cords" not in request["prompt"]


@pytest.mark.parametrize("source", [
    "At Reed Guild, the elders wore saffron sashes.",
    "The elders in saffron sashes waited at Reed Guild.",
    "The Reed Guild elders did not wear saffron sashes.",
    "The steward denied that the elders of Reed Guild wore saffron sashes.",
    "If the Reed Guild elders came, they might wear saffron sashes.",
    "The elders of Reed Guild or Flint Abbey wore saffron sashes.",
    "The Reed Guild elders greeted the Flint Abbey elders. They wore saffron sashes.",
    "One of the Reed Guild elders arrived. They wore saffron sashes.",
])
def test_unbound_or_unasserted_wardrobe_is_not_dispatched(tmp_path, story_store, capture_requests, source):
    add_chapter(story_store, 1, source)
    request, = _dispatch(tmp_path, story_store, capture_requests, _board((0, 0, "elders")))
    assert "saffron sashes" not in request["prompt"]


def test_group_and_clothing_keep_exact_spans_across_adjacent_blocks():
    mention = "The Reed Guild’s elders arrived."
    wardrobe = "They wore saffron sashes."
    blocks = {5: mention, 6: wardrobe, 7: mention, 8: wardrobe}
    rows = extract_group_evidence(blocks)
    assert [(r.group.block, r.owner.block, r.clothing[0].block) for r in rows] == [(5, 5, 6), (7, 7, 8)]
    for row in rows:
        for span, expected in zip((row.group, row.owner, *row.clothing),
                                  ("elders", "Reed Guild", "saffron sashes"), strict=True):
            assert blocks[span.block][span.start:span.end] == span.text == expected
    assert not extract_group_evidence({5: mention, 7: wardrobe})[0].clothing


def test_appended_chapter_cannot_change_earlier_prompts(tmp_path, story_store, capture_requests):
    add_chapter(story_store, 1, "The elders of Reed Guild wore saffron sashes.",
                "The elders stood at a second gate.")
    board = _board((0, 0, "elders"), (1, 1, "elders"))
    earlier = [r["prompt"] for r in _dispatch(tmp_path, story_store, capture_requests, board)]
    assert REED in earlier[0] and "saffron sashes" not in earlier[1]
    add_chapter(story_store, 3, "The elders of Flint Abbey wore blue cords.")
    assert [r["prompt"] for r in _dispatch(tmp_path, story_store, capture_requests, board)] == earlier


def test_epithet_speaker_uses_occupancy_at_chapter_position(story_store):
    add_chapter(story_store, 1, "“Open the gate,” the clan head said.")
    office = Office(id="head", novel_id="invented", name="clan head", name_norm="clan head")
    story_store.add_office(office)
    for holder, start, end in [("former", 0, 1), ("current", 1, 2), ("next", 2, None)]:
        story_store.add_office_occupancy(OfficeOccupancy(
            id=holder, novel_id="invented", office_id=office.id, holder_self_id=holder,
            valid_from=start, valid_until=end,
        ))
    report = attribute_novel("invented", story_store)
    line, = [span for span in story_store.get_spans("invented", 1) if span.span_type is SpanType.DIALOGUE]
    assert line.speaker_self_id == "current"
    assert line.attribution_method is AttributionMethod.EPITHET_SLOT
    assert report.office_attributed == 1


def test_they_wore_and_were_the_clans_elders_binds_to_the_named_clan():
    # RI ch1 shape: the clan is named first, then "they wore ..., and were all the clan's elders".
    from echotales.pipeline.storyboard.group_evidence import _clauses, extract_group_evidence

    blocks = {
        0: "The head of the Reed clan knelt at the altar.",
        1: "Behind him were over ten people kneeling. They wore saffron ceremonial garments, and were all the "
           "clan's elders, important members, and those with authority.",
    }
    assert _clauses("clan elders", extract_group_evidence(blocks)) == (
        "the Reed clan elders wear saffron ceremonial garments",
    )


def test_two_named_clans_leave_the_bare_kind_unresolved():
    from echotales.pipeline.storyboard.group_evidence import _clauses, extract_group_evidence

    blocks = {
        0: "The head of the Ashford clan met the head of the Brennan clan.",
        1: "Behind them were many people. They wore grey cloaks, and were all the clan's elders.",
    }
    assert _clauses("clan elders", extract_group_evidence(blocks)) == ("the clan elders wear grey cloaks",)
