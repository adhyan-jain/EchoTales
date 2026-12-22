"""Anonymous group speakers get one visual slot per spoken source span, apart from `speaker_id`.

RI ch1 v10 p001-p003 drew one cloned crowd for 4 turns because the reviewed contract maps every turn to one
role id and the prompt named only the role. All text below is invented.
"""

from echotales.pipeline.render.performer_slots import assign_performer_slots, slot_clause
from echotales.pipeline.storyboard.schema import CastMember, Letter, Panel
from test_finish_16_induction import story_store as story_store
from test_finish_16_prompt import capture_requests as capture_requests

ROLE = "invented:anon:reviewed:picket_line"
CAST = [CastMember(entity_id=ROLE, name="picket line")]
GENDER_AGE = ("young", "old", "elderly", "male", "female", "man", "woman", "boy", "girl", "youthful", "adult")


def panel(pid, block, text, *, kind="speech", span=None, role=ROLE):
    letter = Letter(kind=kind, text=text, speaker_id=role, source_span_id=span or f"invented:1:{block}:0")
    return Panel(panel_id=pid, segment_id="s", layer="present", purpose="dialogue", cast=CAST,
                 visual="picket line speaks", letters=[letter], source_blocks=[block])


def board(blocks):
    return [panel(f"p{i}", i, blocks[i]) for i in range(len(blocks))]


PLAIN = {0: "“Open the gate!”", 1: "“We are not leaving.”", 2: "“Bring the foreman out.”", 3: "“Nobody sleeps tonight.”"}


def test_four_turns_get_four_slots_and_one_speaker_in_front():
    slots = assign_performer_slots(board(PLAIN), PLAIN)
    assert [slots[f"p{i}"].ordinal for i in range(4)] == [0, 1, 2, 3]
    assert len({slot.span_id for slot in slots.values()}) == 4
    clause = slot_clause(slots["p0"])
    assert "one distinct speaker in front of the picket line" in clause


def test_span_shown_in_two_panels_keeps_one_slot():
    panels = board(PLAIN)
    panels.insert(2, panel("again", 1, PLAIN[1]))
    slots = assign_performer_slots(panels, PLAIN)
    assert slots["again"] == slots["p1"]
    assert slots["p2"].ordinal == 2


def test_chorus_line_stays_the_crowd():
    blocks = {0: "The picket line shouted in unison, “Open the gate!”", 1: "“We are not leaving.”"}
    slots = assign_performer_slots(board(blocks), blocks)
    assert "p0" not in slots
    assert slots["p1"].ordinal == 0


def test_no_demographic_default_without_text():
    slots = assign_performer_slots(board(PLAIN), PLAIN)
    for slot in slots.values():
        clause = slot_clause(slot).casefold()
        assert not any(word in clause.split() for word in GENDER_AGE), clause
    assert len({slot.look for slot in slots.values()}) == 4
    assert all(slot.look in slot_clause(slot) for slot in slots.values())


def test_text_cues_are_distributed_across_slots():
    blocks = {
        0: "The picket line stood in the rain, some of them young, some old and wounded.",
        1: "“Open the gate!”", 2: "“We are not leaving.”", 3: "“Bring the foreman out.”",
    }
    panels = [panel(f"p{i}", i, blocks[i]) for i in (1, 2, 3)]
    slots = assign_performer_slots(panels, blocks)
    ages = [slots[f"p{i}"].age for i in (1, 2, 3)]
    assert set(ages) == {"young", "older"}
    assert ages[0] != ages[1]
    assert all(slots[f"p{i}"].cue == "wounded" for i in (1, 2, 3))


def test_own_words_beat_group_cues_and_later_blocks_are_not_disclosed():
    blocks = {
        0: "The picket line waited.", 1: "“I am wounded, open the gate!”",
        2: "Later the picket line grew frail and old.",
    }
    slots = assign_performer_slots([panel("p1", 1, blocks[1])], blocks)
    assert slots["p1"].cue == "wounded"


def test_named_speakers_are_not_slotted():
    named = Panel(panel_id="n", segment_id="s", layer="present", purpose="dialogue",
                  cast=[CastMember(entity_id="iona", name="Iona")], visual="Iona speaks",
                  letters=[Letter(kind="speech", text="“Hello.”", speaker_id="iona", source_span_id="invented:1:0:0")],
                  source_blocks=[0])
    assert assign_performer_slots([named], {0: "“Hello.”"}) == {}


def test_dispatched_prompts_name_one_distinct_speaker_per_turn(tmp_path, story_store, capture_requests):
    from echotales.pipeline.storyboard.schema import Segment, Storyboard
    from test_finish_16_induction import add_chapter
    from test_finish_16_prompt import render

    blocks = ["The picket line stood at the gate.", "“Open the gate!”", "“We are not leaving.”", "“Bring the foreman out.”"]
    add_chapter(story_store, 1, *blocks)
    story_store.set_style_override("invented", "Victorian engraved linework", approved_by="Editor")
    panels = [panel(f"t{i}", i, blocks[i]) for i in (1, 2, 3)]
    board_ = Storyboard(novel_id="invented", chapter=1, panels=panels,
                        segments=[Segment(segment_id="s", chapter=1, block_from=0, block_to=3, layer="present", place="gate")])
    render(tmp_path, board_, backend="zimage", store=story_store)
    found = {r["panel_id"]: r["prompt"] for r in capture_requests}
    assert len(found) == 3
    for prompt in found.values():
        assert "one distinct speaker in front of the picket line" in prompt
        assert "picket line speaks" not in prompt
    assert all(p.letters[0].speaker_id == ROLE for p in board_.panels)


def test_scene_description_after_the_turns_counts_and_needs_no_role_noun():
    # RI ch1 shape: the turns come first, the narration describes the people around later in the same scene,
    # and never uses the role's own noun.
    from echotales.pipeline.storyboard.schema import Segment

    blocks = {
        0: "“Open the gate!”", 1: "“We are not leaving.”", 2: "“Bring the foreman out.”",
        3: "Around her stood not just grizzled elders but also young apprentices; some were jeering, some holding "
           "onto their wounds while looking on fearfully.",
        4: "Later that night the picket line grew frail.",
    }
    panels = [panel(f"p{i}", i, blocks[i]) for i in (0, 1, 2)]
    segments = {"s": Segment(segment_id="s", chapter=1, block_from=0, block_to=4, layer="present", place="gate")}
    slots = assign_performer_slots(panels, blocks, segments)
    assert [slots[f"p{i}"].age for i in (0, 1, 2)] == ["older", "young", "older"]
    assert [slots[f"p{i}"].cue for i in (0, 1, 2)] == ["jeering", "wounded", "fearful"]
    clause = slot_clause(slots["p0"])
    assert clause.startswith("one distinct older speaker in front of the picket line, jeering")
    assert "frail" not in clause
