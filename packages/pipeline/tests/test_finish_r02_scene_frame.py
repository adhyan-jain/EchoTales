"""One resolved frame per panel (enclosure, opening, weather, lights, orientation) read by every setting clause.

A real chapter moved from a rainy village night into a lit pavilion for a kneeling ceremony; every later
panel kept "Cool diffuse rain light" and drew the indoor prayer as an outdoor grey courtyard with the
elders facing each other. All text below is invented.
"""

import re

from echotales.pipeline.storyboard.scene_objects import SceneFrame, block_evidence, project_scene
from echotales.pipeline.storyboard.schema import CastMember, Panel, Segment, Storyboard
from test_finish_16_induction import add_chapter
from test_finish_16_induction import story_store as story_store
from test_finish_16_prompt import capture_requests as capture_requests
from test_finish_16_prompt import render

IONA = CastMember(entity_id="iona", name="Iona")
PARISH = CastMember(entity_id="parish", name="Parishioners")
RAIN = re.compile(r"\b(?:rain\w*|wet|drizzl\w*|storm\w*)\b", re.I)
STORM = [
    "Rain fell softly over the mill town at night.",
    "Iona stepped into the stone chapel. Bright lights filled the chapel.",
    "Iona knelt facing a tall black cabinet holding memorial plaques, with copper lamps on both sides.",
    "Twelve parishioners knelt behind her.",
    "After the service, Iona walked into a covered hallway.",
    "Iona bowed her head in the hallway.",
    "Iona stepped into a small room. Rain blew through the open window.",
]


def storyboard(store, blocks, plan, *, place="mill town"):
    add_chapter(store, 1, *blocks)
    store.set_style_override("invented", "Victorian engraved linework", approved_by="Editor")
    segment = Segment(segment_id="s", chapter=1, block_from=0, block_to=len(blocks) - 1, layer="present", place=place)
    panels = [
        Panel(panel_id=name, segment_id="s", layer="present", source_blocks=[block], cast=cast or [IONA],
              purpose="beat", visual=visual)
        for name, block, visual, cast in plan
    ]
    return Storyboard(novel_id="invented", chapter=1, segments=[segment], panels=panels)


def prompts(tmp_path, store, capture_requests, blocks, plan, **kwargs):
    render(tmp_path, storyboard(store, blocks, plan, **kwargs), backend="zimage", store=store)
    return {request["panel_id"]: request["prompt"] for request in capture_requests}


def test_one_segment_moves_from_storm_to_chapel_to_room(tmp_path, story_store, capture_requests):
    found = prompts(tmp_path, story_store, capture_requests, STORM, [
        ("town", 0, "Rain over the mill town.", None),
        ("enter", 1, "Iona enters the chapel.", None),
        ("kneel", 2, "Iona kneels in prayer.", None),
        ("group", 3, "Twelve parishioners kneel behind Iona.", [IONA, PARISH]),
        ("hall", 4, "Iona walks along the hallway.", None),
        ("bow", 5, "Iona bows her head.", None),
        ("room", 6, "Iona watches the room.", None),
    ])
    assert "cool rain light" in found["town"].casefold()
    for name in ("enter", "kneel", "group"):
        assert not RAIN.search(found[name]), (name, found[name])
        assert "inside the stone chapel" in found[name]
    for name in ("kneel", "group"):
        assert "warm practical interior light from" in found[name].casefold()
        assert "bright lights" in found[name].casefold() and "copper lamps" in found[name]
    assert "kneeling toward the tall black cabinet" in found["kneel"]
    assert "all facing the tall black cabinet" in found["group"]
    # The place change to the hallway ends the chapel's frame, orientation included.
    assert not RAIN.search(found["hall"]) and "cabinet" not in found["bow"] and "facing" not in found["bow"]
    assert "inside the covered hallway" in found["bow"]
    assert "rain outside the open window" in found["room"]
    assert "cool rain light" not in found["room"].casefold()


def test_audible_rain_is_not_visible_rain(tmp_path, story_store, capture_requests):
    found = prompts(tmp_path, story_store, capture_requests, [
        "Iona stepped into the stone chapel.", "The sound of rain on the roof filled the room."],
        [("a", 1, "Iona listens.", None)], place="chapel")
    assert not RAIN.search(found["a"])


def test_unknown_enclosure_adds_no_setting_wording(tmp_path, story_store, capture_requests):
    found = prompts(tmp_path, story_store, capture_requests, ["Iona waited."],
                    [("a", 0, "Iona waits.", None)], place="the far shore")
    assert not RAIN.search(found["a"])
    assert not re.search(r"\b(?:inside|outdoors?|indoors?)\b", found["a"], re.I)


def test_frame_grammar(monkeypatch):
    assert block_evidence("Iona stepped into the stone chapel.").enclosure == "interior"
    assert block_evidence("Iona stepped into Marrow Hill.").enclosure == ""
    assert block_evidence("The sound of rain on the roof drummed softly.").weather == ""
    assert block_evidence("Rain blew through the open window.").opening == "open window"
    assert block_evidence("Iona watched the opening ceremony.").opening == ""
    assert block_evidence("The rain stopped.").weather_ended
    story = ["Rain fell over the town.", "Iona stepped into the stone chapel.", "Iona stepped outside."]
    frames = {}
    for blocks, last in ((story, 0), (story, 1), (story, 2)):
        board = Storyboard(novel_id="invented", chapter=1, segments=[
            Segment(segment_id="s", chapter=1, block_from=0, block_to=2, layer="present", place="the town")],
            panels=[Panel(panel_id="p", segment_id="s", layer="present", source_blocks=[last], purpose="beat")])
        *_, frame = next(project_scene(board, dict(enumerate(blocks))))
        frames[last] = frame
    assert isinstance(frames[0], SceneFrame)
    assert [frames[i].enclosure for i in (0, 1, 2)] == ["exterior", "interior", "exterior"]
    assert not frames[1].rain_visible



def test_no_stated_target_adds_no_orientation(tmp_path, story_store, capture_requests):
    found = prompts(tmp_path, story_store, capture_requests, [
        "Iona stepped into the stone chapel.", "A tall black cabinet stood at the front.", "Iona knelt on the flagstones."],
        [("a", 2, "Iona kneels.", None)], place="chapel")
    assert not re.search(r"toward|facing", found["a"])


def test_fronted_locative_is_a_place_change_and_text_beats_planned_place(tmp_path, story_store, capture_requests):
    # The real segment's planned place was temple-like, so its rainy village establishing shots drew interior.
    found = prompts(tmp_path, story_store, capture_requests, [
        "Light rain fell on the hill at night; dozens of tiny lights shone along the slope.",
        "In the middle of the town stood a great chapel. A service was being held.",
        "A tall black cabinet holding memorial plaques stood at the front, with copper lamps on both sides.",
        "Iona knelt facing the tall black cabinet.",
    ], [
        ("hill", 0, "The hill at night.", None),
        ("chapel", 1, "The service begins.", None),
        ("kneel", 3, "Iona kneels in prayer.", None),
    ], place="chapel")
    assert "cool rain light" in found["hill"].casefold() and "inside" not in found["hill"]
    for name in ("chapel", "kneel"):
        assert "inside the great chapel" in found[name] and not RAIN.search(found[name]), found[name]
    assert "kneeling toward the tall black cabinet" in found["kneel"]
    assert "memorial plaques" in found["kneel"]  # the new place keeps the objects stated a block later
