"""Ticket 02: optional Letter.display_text and Segment.story_pos fields stay backward compatible."""

import pytest
from echotales.pipeline.storyboard.schema import Letter, LetterKind, Segment, Storyboard
from pydantic import ValidationError

_OLD = (
    '{"novel_id":"N","chapter":1,"segments":[{"segment_id":"s1","chapter":1,"block_from":0,"block_to":3,'
    '"layer":"present"}],"panels":[]}'
)


def _seg(**kw):
    return Segment(segment_id="s", chapter=1, block_from=0, block_to=1, layer="present", **kw)


def test_old_json_round_trips_with_defaults():
    board = Storyboard.model_validate_json(_OLD)
    seg = board.segments[0]
    assert seg.story_pos is None and seg.story_pos_source == ""
    again = Storyboard.model_validate(board.model_dump(mode="json"))
    assert again.segments[0].story_pos is None


def test_display_text_keeps_text_and_round_trips():
    let = Letter(kind=next(iter(LetterKind)), text="Long source sentence.", display_text="Short.")
    assert let.text == "Long source sentence."
    back = Letter.model_validate(let.model_dump(mode="json"))
    assert (back.text, back.display_text) == ("Long source sentence.", "Short.")
    assert Letter(kind=next(iter(LetterKind)), text="x").display_text is None


@pytest.mark.parametrize("bad", ["", "   "])
def test_empty_display_text_rejected(bad):
    with pytest.raises(ValidationError):
        Letter(kind=next(iter(LetterKind)), text="x", display_text=bad)


def test_story_pos_validation():
    with pytest.raises(ValidationError):
        _seg(story_pos=-1.0, story_pos_source="reviewed")
    with pytest.raises(ValidationError):
        _seg(story_pos_source="reviewed")
    with pytest.raises(ValidationError):
        _seg(story_pos=1.5)
    with pytest.raises(ValidationError):
        _seg(story_pos=1.5, story_pos_source="guess")
    ok = _seg(story_pos=1.5, story_pos_source="narrated_in_place")
    assert Segment.model_validate(ok.model_dump(mode="json")).story_pos == 1.5


def test_display_omit_rules():
    n = Letter(kind=LetterKind.NARRATION, text="x", display_omit=True)
    assert Letter.model_validate(n.model_dump(mode="json")).display_omit is True
    with pytest.raises(ValidationError):
        Letter(kind=LetterKind.SPEECH, text="x", display_omit=True)
    with pytest.raises(ValidationError):
        Letter(kind=LetterKind.NARRATION, text="x", display_omit=True, display_text="y")
