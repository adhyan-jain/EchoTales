"""Silent members of a group are drawn as separate people, dealt from the text and stable across a scene.

RI ch1 v12's clan elders, asked only for "every face different", came back as two men repeated. Text here is invented.
"""

import re

from echotales.pipeline.render.performer_slots import (
    assign_group_casts,
    assign_performer_slots,
    group_clause,
)
from echotales.pipeline.storyboard.schema import CastMember, Panel, Segment
from test_finish_16_induction import story_store as story_store
from test_finish_16_prompt import capture_requests as capture_requests
from test_finish_r03_performer_slots import GENDER_AGE, PLAIN, ROLE, panel

SEGMENTS = {"s": Segment(segment_id="s", chapter=1, block_from=0, block_to=9, layer="present", place="gate")}


def silent(pid, block, *names, shot="medium"):
    cast = [CastMember(entity_id=f"invented:anon:{n}" if n.islower() else n, name=n) for n in names]
    return Panel(panel_id=pid, segment_id="s", layer="present", purpose="beat", shot=shot, cast=cast,
                 visual="They wait.", source_blocks=[block])


def casts(panels, blocks):
    return assign_group_casts(panels, blocks, SEGMENTS, assign_performer_slots(panels, blocks, SEGMENTS))


def test_silent_group_is_five_unlike_people():
    found = casts([silent("a", 0, "dock workers")], {0: "The dock workers waited."})["a"]
    assert len({person.look for person in found.members}) == 5
    clause = group_clause(found, garment="")
    assert all(person.look in clause for person in found.members)
    assert not any(word in re.findall(r"\w+", clause) for word in GENDER_AGE), clause


def test_text_ages_and_conditions_are_dealt_to_silent_members():
    blocks = {0: "The dock workers waited, some young, some old and wounded, some fearful."}
    members = casts([silent("a", 0, "dock workers")], blocks)["a"].members
    assert {m.age for m in members} == {"young", "older"}
    # A silent beat has its own expression; only the injury outlasts the scene's description.
    assert {m.cue for m in members} == {"wounded"}


def test_a_speaker_stays_the_same_person_behind_the_next_speaker():
    panels = [panel(f"p{i}", i, PLAIN[i]) for i in range(3)]
    slots = assign_performer_slots(panels, PLAIN, SEGMENTS)
    found = assign_group_casts(panels, PLAIN, SEGMENTS, slots)
    assert len(found["p0"].members) == 4
    assert slots["p0"] not in found["p0"].members
    assert slots["p1"] in found["p0"].members and slots["p0"] in found["p2"].members


def test_named_character_leaves_fewer_places_and_single_strangers_are_not_a_group():
    blocks = {0: "They waited."}
    found = casts([silent("a", 0, "Iona", "dock workers"), silent("b", 0, "hooded stranger"),
                   silent("c", 0, "dock workers", shot="extreme_wide"), silent("d", 0, "Iona")], blocks)
    assert set(found) == {"a"}
    assert len(found["a"].members) == 3
    assert "in front" not in group_clause(found["a"], garment="")


def test_a_beat_about_a_named_person_describes_no_onlookers():
    # Iona is in the scene, but this beat's cast lists only the crowd that watches.
    watched = silent("b", 1, "dock workers")
    watched.visual = "The dock workers watch Iona."
    found = casts([silent("a", 0, "Iona", "dock workers"), watched], {0: "Iona came.", 1: "They watched."})
    assert set(found) == {"a"}
    assert "around Iona" in group_clause(found["a"], garment="")


def test_kneeling_group_is_not_given_faces():
    kneeling = silent("a", 0, "dock workers")
    kneeling.visual = "The dock workers bowed their heads."
    assert casts([kneeling, silent("b", 1, "dock workers")], {0: "They bowed.", 1: "They left."}).keys() == {"b"}


def test_clothing_colours_only_when_the_text_dresses_nobody():
    found = casts([silent("a", 0, "dock workers")], {0: "They waited."})["a"]
    assert "in dark brown" in group_clause(found, garment="")
    dressed = group_clause(found, garment="grey wool coats")
    assert "in dark brown" not in dressed and "every one of them in grey wool coats" in dressed


def test_dispatched_prompt_keeps_every_member(tmp_path, story_store, capture_requests):
    from echotales.pipeline.storyboard.schema import Storyboard
    from test_finish_16_induction import add_chapter
    from test_finish_16_prompt import render

    blocks = ["The picket line stood at the gate, some young, some old.", "“Open the gate!”", "The picket line waited."]
    add_chapter(story_store, 1, *blocks)
    story_store.set_style_override("invented", "Victorian engraved linework", approved_by="Editor")
    quiet = Panel(panel_id="t2", segment_id="s", layer="present", purpose="beat", shot="medium",
                  cast=[CastMember(entity_id=ROLE, name="picket line")], visual="They wait.", source_blocks=[2])
    board = Storyboard(novel_id="invented", chapter=1, panels=[panel("t1", 1, blocks[1]), quiet],
                       segments=[Segment(segment_id="s", chapter=1, block_from=0, block_to=2, layer="present", place="gate")])
    render(tmp_path, board, backend="zimage", store=story_store)
    found = {r["panel_id"]: r for r in capture_requests}
    for pid, count in (("t1", 4), ("t2", 5)):
        clause = found[pid]["protected"]["group_cast"]
        assert clause in found[pid]["prompt"]
        assert clause.count(" person, ") == count
