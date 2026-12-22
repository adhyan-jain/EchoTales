# Grades that named no colour ("Low-key indoor light") drew a lit hall and a rain night grey, and a lead whose
# palette word had been cut to bare "ink" was read as an ink painting.
import pytest
from echotales.pipeline.bible.world_style import _grade, grade_colour, scene_style
from echotales.pipeline.storyboard.scene_objects import SceneFrame
from test_scene_light_fallback import grade

LIT = "light on faces and cloth, deep umber-black shadows overhead"


def test_indoor_grades_name_their_colour_and_only_a_real_source():
    assert _grade("indoor", "", False, False, "candle") == f"Warm amber-gold candle {LIT}"
    assert _grade("indoor", "night", False, False, "", ("lanterns",)) == f"Warm amber-gold lantern {LIT}"
    assert _grade("indoor", "night", False, False, "", ("many lights",)) == f"Warm amber-gold {LIT}"
    assert _grade("indoor", "night", False, False, "") == "Dim slate-blue night light, deep black shadows"
    assert grade(["Kit waits."], [("a", "s", 0)])["a"] == "Muted warm amber ambient light, deep umber shadows"


@pytest.mark.parametrize("time,rain,outside", [
    ("night", True, "rain night"), ("night", False, "night"), ("", True, "rain")])
def test_a_lit_room_shows_the_weather_through_its_opening(time, rain, outside):
    out = _grade("indoor", time, False, False, "lamp", opening="window", rain_outside=rain)
    assert out.endswith(f", cool slate-blue {outside} outside the window")


def test_outdoor_grades_are_coloured():
    assert _grade("outdoor", "sunset", False, False, "") == (
        "Burning orange-red sunset sky, warm rim light, long black shadows")
    assert "blood-red" in _grade("outdoor", "dusk", False, False, "")
    assert _grade("outdoor", "night", False, True, "") == "Slate-blue rain night, deep black shadows"
    assert _grade("outdoor", "night", False, True, "", ("lanterns",)) == (
        "Small warm points of lantern light in a slate-blue rain night")


def test_a_time_stated_in_a_panels_later_block_holds_for_the_segment():
    out = grade(["Rain falls.", "It was already late in the night.", "Kit waits."],
                [("a", "s", 0, {"source_blocks": [0, 1]}), ("b", "s", 2)])
    assert out["a"] == out["b"] == "Dim slate-blue night light, deep black shadows"


@pytest.mark.parametrize("opening,carried", [("At the very same moment, Ren looks up.", True), ("Ren looks up.", False)])
def test_night_carries_into_a_scene_only_when_the_text_says_it_is_simultaneous(opening, carried):
    out = grade(["It is night.", opening, "Ren waits."], [("a", "s", 0), ("b", "t", 1, {"withheld": True}), ("c", "t", 2)])
    assert ("night" in out["c"]) is carried
    assert out["b"] == ""


@pytest.mark.parametrize("light,colour", [
    (f"Warm amber-gold {LIT}, cool slate-blue rain night outside the window", "amber"),
    ("Dim slate-blue night light, deep black shadows", "slate-blue"),
    ("Burning orange-red sunset sky, warm rim light, long black shadows", "crimson"),
    ("Natural colour in soft directional light, deep shadows", "")])
def test_the_scene_colour_replaces_the_palette_word_cut_from_the_lead(light, colour):
    assert grade_colour(light) == colour
    lead = scene_style(None, None, extracted_facts={}, style_override="Dark crimson-and-ink painting.",
                       source_blocks={}, grade=light, frame=SceneFrame())["lead"]
    assert lead == (f"Dark {colour}-and-ink painting." if colour else "Dark ink painting.")
