# A kneeling man with his forehead to the floor was asked for raised eyes, and was drawn twice: once bowing and
# once standing to show the face the prompt asked for.
import pytest
from echotales.pipeline.render.expressions import face_seen
from echotales.pipeline.storyboard.schema import CastMember
from test_finish_16_induction import add_chapter
from test_finish_16_induction import story_store as story_store
from test_finish_16_prompt import capture_requests as capture_requests
from test_finish_16_prompt import render
from test_finish_18_scene_direction import board, panel, scene


@pytest.mark.parametrize("action,cue,kept", [
    ("Kit presses his forehead to the floor.", "eyes raised, earnest look", False),
    ("Kit lies prostrate before the altar.", "head slightly bowed, calm grave face", False),
    ("Kit prays with eyes tightly shut.", "eyes raised, earnest look", False),
    ("Kit closes her eyes and prays.", "level commanding gaze, chin raised", False),
    ("Kit prays with eyes tightly shut.", "eyes closed, face still", True),
    ("Kit prays with eyes tightly shut.", "brows gathered in concentration", True),
    ("Kit looks up from the floor.", "eyes raised, earnest look", True),
])
def test_a_face_cue_the_action_hides_or_contradicts_is_left_out(action, cue, kept):
    assert face_seen(cue, action) == (cue if kept else "")


def test_action_that_hides_face_drops_expression_cue(tmp_path, story_store, capture_requests):
    add_chapter(story_store, 3, "Kit presses his forehead to the floor.")
    storyboard = board([scene("hall", "hall", 0, 0)], [
        panel("floor", "hall", [0], "Kit presses his forehead to the floor.", purpose="beat", emotion="earnest"),
    ])
    render(tmp_path, storyboard, backend="zimage", store=story_store)
    floor, = [request["prompt"] for request in capture_requests]
    assert "earnest" not in floor and "eyes raised" not in floor


def test_one_person_is_named_once_and_two_are_still_listed(tmp_path, story_store, capture_requests):
    add_chapter(story_store, 3, "Kit waits.", "He waits.", "Kit and Ren wait.")
    storyboard = board([scene("hall", "hall", 0, 2)], [
        panel("named", "hall", [0], purpose="beat", emotion="earnest"),
        panel("unnamed", "hall", [1], "He waits.", purpose="beat"),
        panel("pair", "hall", [2], "Kit and Ren wait.",
              [CastMember(entity_id="kit", name="Kit"), CastMember(entity_id="ren", name="Ren")], purpose="beat"),
    ])
    render(tmp_path, storyboard, backend="zimage", store=story_store)
    named, unnamed, pair = [request["prompt"] for request in capture_requests]
    assert named.count("Kit") == 1 and "present characters" not in named
    assert unnamed.count("Kit") == 1 and "present characters: Kit" in unnamed
    assert "present characters: Kit, Ren" in pair
