"""Faces differ inside one beat, a cast person keeps one face, and dress and place follow the text. Text is invented."""

import hashlib
import json
import re

import pytest
from echotales.pipeline.render.cast_roster import load_cast_roster
from echotales.pipeline.render.expressions import _COMPILED, face, plan_faces, speaking_face
from echotales.pipeline.render.performer_slots import (
    GroupCast,
    PerformerSlot,
    armed_groups,
    assign_group_casts,
    assign_performer_slots,
    group_clause,
    group_shot,
    slot_clause,
)
from echotales.pipeline.storyboard.scene_objects import project_scene
from echotales.pipeline.storyboard.schema import CastMember, Panel, Segment, Storyboard
from test_finish_r03_performer_slots import ROLE, panel

SEGMENTS = {"s": Segment(segment_id="s", chapter=1, block_from=0, block_to=9, layer="present", place="gate")}


def silent(pid, block, emotion, *, shot="medium", cast=None):
    return Panel(panel_id=pid, segment_id="s", layer="present", purpose="beat", shot=shot, emotion=emotion,
                 cast=cast or [CastMember(entity_id=ROLE, name="picket line")], visual="They wait.", source_blocks=[block])


def expressions(clause, feeling):
    from echotales.pipeline.render.expressions import family

    return [f for f in _COMPILED[family(feeling)][1] if f in clause]


def test_every_family_has_six_distinct_faces_without_age_or_sex():
    for _, faces in _COMPILED:
        assert len(set(faces)) == 6
        assert not re.search(r"\b(?:man|woman|old|young|his|her|beard)\b", " ".join(faces))


def test_five_people_in_one_beat_show_five_expressions():
    board = [silent("a", 0, "tense")]
    cast = assign_group_casts(board, {0: "The picket line waited."}, SEGMENTS, {})["a"]
    assert len(expressions(group_clause(cast, garment=""), "tense")) == 5


def test_one_person_changes_expression_when_the_feeling_returns():
    board = [silent("a", 0, "calm"), silent("b", 0, "calm")]
    lead = [CastMember(entity_id="iona", name="Iona")]
    named = [p.model_copy(update={"cast": lead}) for p in board]
    faces = plan_faces(named)
    assert faces["a"] != faces["b"]
    assert plan_faces([p.model_copy(update={"cast": []}) for p in board]) == {}


def test_a_crowd_keeps_its_own_feeling_beside_a_calm_lead():
    lead = [CastMember(entity_id="iona", name="Iona"), CastMember(entity_id=ROLE, name="picket line")]
    board = [silent("a", 0, "rage"), silent("b", 1, "calm", cast=lead)]
    clause = group_clause(assign_group_casts(board, {0: "They waited.", 1: "Iona waited."}, SEGMENTS, {})["b"], garment="")
    assert expressions(clause, "rage") and not expressions(clause, "calm")


def test_the_line_shapes_the_speakers_mouth_and_text_cues_win():
    assert speaking_face("", "“Open the gate!”", 0) == "mouth open wide, shouting"
    assert "asking" in speaking_face("rage", "“Who let you in?”", 0)
    blocks = {0: "“Open the gate!” roared one of them."}
    slot = assign_performer_slots([panel("p", 0, "“Open the gate!”")], blocks)["p"]
    if slot.cue:
        assert not expressions(slot_clause(slot, "rage"), "rage")


def test_unknown_feeling_adds_nothing():
    assert face("plaid", 2) == "" and face("", 0) == ""


def test_a_crowd_frame_is_widened_and_a_portrait_is_not():
    cast = assign_group_casts([silent("a", 0, "tense", shot="medium_close")], {0: "They waited."}, SEGMENTS, {})["a"]
    assert "knees up" in group_shot(cast, "close")
    assert group_shot(cast, "wide") == ""


def test_later_lines_of_a_seen_group_belong_to_their_speaker():
    blocks = {i: t for i, t in enumerate(("“One.”", "“Two.”", "“Three.”"))}
    board = [panel(f"p{i}", i, blocks[i]).model_copy(update={"shot": "medium_close"}) for i in blocks]
    slots = assign_performer_slots(board, blocks, SEGMENTS)
    casts = assign_group_casts(board, blocks, SEGMENTS, slots)
    assert [len(casts[p.panel_id].members) for p in board] == [4, 2, 2]


def test_fighters_without_individual_descriptions_still_carry_arms():
    blocks = {0: "Warriors of all the factions stood there."}
    found = armed_groups([silent("a", 0, "awe")], blocks, SEGMENTS)["a"][ROLE]
    assert "armour" in found and "banner" in found
    assert armed_groups([silent("a", 0, "awe")], {0: "The bakers waited."}, SEGMENTS) == {}


@pytest.fixture
def roster_file(tmp_path):
    (tmp_path / "face.png").write_bytes(b"pixels")
    person = {"id": "red", "age": "older", "look": "long red hair, proud face", "portrait": "face.png",
              "sha256": hashlib.sha256(b"pixels").hexdigest(), "evidence": ["4:2"]}
    path = tmp_path / "ch1.cast.json"
    path.write_text(json.dumps({"source_key": "k", "decided_by": "test",
                                "roles": {ROLE: {"garment": "heavy white robes", "members": [person]}}}))
    return path


def test_roster_people_come_first_and_keep_their_face(roster_file):
    roster, digest = load_cast_roster(roster_file, "k")
    assert digest
    blocks = {0: "“One.”", 1: "They waited."}
    board = [panel("p0", 0, blocks[0]), silent("a", 1, "tense")]
    slots = assign_performer_slots(board, blocks, SEGMENTS, roster)
    assert slots["p0"].person == "red" and "red hair" in slot_clause(slots["p0"])
    people = [m for c in assign_group_casts(board, blocks, SEGMENTS, slots, roster).values() for m in c.members]
    assert {m.look for m in people if m.person} <= {"long red hair, proud face"}
    clause = group_clause(assign_group_casts(board, blocks, SEGMENTS, slots, roster)["a"], garment="plain robes")
    assert "red hair" in clause and "heavy white robes" in clause and "plain robes" not in clause


def test_a_stale_or_edited_roster_stops_the_run(roster_file):
    with pytest.raises(ValueError, match="another version"):
        load_cast_roster(roster_file, "other")
    (roster_file.parent / "face.png").write_bytes(b"edited")
    with pytest.raises(ValueError, match="changed"):
        load_cast_roster(roster_file, "k")
    assert load_cast_roster(roster_file.parent / "none.json", "k") == ({}, "")


def test_people_who_left_a_room_are_where_the_next_sentence_puts_them():
    blocks = {0: "They knelt inside the chapel.", 1: "The bakers slowly walked out of the chapel.",
              2: "In the hallway, sighs were heard from the bakers.", 3: "“A year has gone by.”",
              4: "The baker was the last to walk out of the chapel."}
    board = Storyboard(novel_id="n", chapter=1, segments=[Segment(
        segment_id="s", chapter=1, block_from=0, block_to=4, layer="present", place="chapel")],
        panels=[silent(f"p{i}", i, "") for i in blocks])
    places = {pid: frame.place for pid, *_, frame in project_scene(board, blocks)}
    assert places["p0"] and "chapel" in places["p0"]
    assert all("hallway" in places[f"p{i}"] for i in (1, 2, 3, 4)), places


def test_an_opening_time_phrase_is_not_a_place():
    from echotales.pipeline.storyboard.scene_objects import block_evidence

    assert block_evidence("In the end, the bakers left.").stands_in == ""


def test_a_reviewed_age_reads_as_plain_english():
    people = [PerformerSlot("", "g", "elders", i, "", age) for i, age in enumerate(("elderly woman", "elderly", "older", ""))]
    clause = group_clause(GroupCast("elders", tuple(people)), garment="")
    assert "in front an elderly woman," in clause and "at left an elderly person," in clause
    assert "at right an older person," in clause and "behind at left a person," in clause


def test_a_close_up_of_a_thing_is_led_by_the_thing_and_not_by_clothes():
    from echotales.pipeline.adaptation import _object_lead, _object_shot

    lead = "Painted comic art, layered fabric folds, realistic facial proportions, rim light. Harbour kingdom: long wool coats"
    assert _object_lead(lead) == "Painted comic art, rim light, Harbour kingdom"
    assert "one object alone" in _object_shot("Brass lamp, dented. The hand let it fall")
    assert "a person's eyes alone" in _object_shot("Eyes, grey, bright")
    assert "a person's hand alone" in _object_shot("a person’s hand, thin fingers closing on a rail")


def test_a_reviewed_age_outranks_a_defaulted_adult_in_the_face_redraw():
    from echotales.pipeline.adaptation import _face_prompt

    who = CastMember(entity_id="iona", name="Iona")
    board = silent("a", 0, "calm", cast=[who])
    info = {"world_style": {"lead": "Painted comic art"}}
    traits = {"age_band": "adult", "eye_color": "grey"}
    prompt = _face_prompt(board, who, {}, info, traits, None, facts=["Iona is a girl of twelve."])
    assert "Iona is a girl of twelve" in prompt and "eye color: grey" in prompt and "adult" not in prompt
