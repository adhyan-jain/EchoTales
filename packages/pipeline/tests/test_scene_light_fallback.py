# Most panels of a real chapter got no light at all, so they were drawn with the raw approved lead: flat, or
# washed in the lead's palette colour. The approved look put a light sentence in every prompt.
import pytest
from echotales.pipeline.bible.world_style import scene_lighting_map
from echotales.pipeline.storyboard.scene_objects import SceneFrame
from echotales.pipeline.storyboard.schema import Panel, Segment, Storyboard

INDOOR = "Muted warm amber ambient light, deep umber shadows"
NATURAL = "Natural colour in soft directional light, deep shadows"


def grade(blocks, panels, frames=None, segments=None):
    ids = sorted({p[1] for p in panels})
    segments = segments or [Segment(segment_id=s, chapter=1, layer="present", place="hall",
                                    block_from=0, block_to=9) for s in ids]
    board = Storyboard(novel_id="invented", chapter=1, segments=segments, panels=[
        Panel(panel_id=name, segment_id=segment, visual="Kit waits.",
              **{"layer": "present", "purpose": "beat", "source_blocks": [block], **(extra[0] if extra else {})})
        for name, segment, block, *extra in panels])
    frames = frames or {p.panel_id: SceneFrame(enclosure="interior", since=0) for p in board.panels}
    return scene_lighting_map(board, dict(enumerate(blocks)), {}, frames)


def test_a_panel_takes_the_light_stated_later_in_the_same_place():
    out = grade(["Kit waits.", "The hall is candlelit."], [("a", "s", 0), ("b", "s", 1)])
    assert out["a"] == out["b"] == "Warm amber-gold candle light on faces and cloth, deep umber-black shadows overhead"


def test_only_the_time_of_day_carries_to_another_place():
    frames = {"a": SceneFrame(enclosure="exterior", since=0), "b": SceneFrame(enclosure="interior", since=1)}
    out = grade(["Kit waits.", "That night a candle burns."], [("a", "s", 0), ("b", "s", 1)], frames)
    assert "candle" in out["b"]
    assert out["a"] == "Slate-blue night, deep black shadows"


@pytest.mark.parametrize("enclosure,expected", [("interior", INDOOR), ("exterior", NATURAL), ("unknown", NATURAL)])
def test_a_segment_without_light_gets_a_fallback_and_borrows_from_no_other_segment(enclosure, expected):
    frames = {name: SceneFrame(enclosure=enclosure, since=0) for name in "ab"}
    out = grade(["Kit waits.", "The hall is candlelit."], [("a", "s", 0), ("b", "t", 1)], frames)
    assert out["a"] == expected


def test_withheld_imagined_dream_and_text_panels_stay_empty_and_lend_nothing():
    out = grade(["Kit waits.", "A candle burns.", "A candle burns.", "A candle burns.", "A candle burns."], [
        ("a", "s", 0), ("withheld", "s", 1, {"withheld": True}), ("imagined", "s", 2, {"layer": "imagined"}),
        ("dream", "s", 3, {"layer": "dream"}), ("text", "s", 4, {"shape": "text_only"})])
    assert out == {"a": INDOOR, "withheld": "", "imagined": "", "dream": "", "text": ""}


def test_a_drawn_panel_outside_its_segment_layer_gets_the_fallback_without_borrowing():
    out = grade(["Kit remembers.", "The hall is candlelit."], [("a", "s", 0, {"layer": "memory"}), ("b", "s", 1)])
    assert out["a"] == INDOOR
