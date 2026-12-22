"""Staging pass: an empty picture gets something to act, a peak gets an insert, and nothing enters the plot."""
from types import SimpleNamespace

import pytest
from echotales.pipeline.llm.base import LLMError
from echotales.pipeline.storyboard.schema import CastMember, Panel, Segment, Storyboard
from echotales.pipeline.storyboard.staging import needs_staging, stage_board

BLOCKS = {
    0: "The harbour council met in the customs house.",
    1: "“It feels like only yesterday that the fleet sailed,” a councillor said.",
    2: "“Tomarr's daughter outsailed us all,” another muttered.",
    3: "A single lamp flame bent in the draught. Her eyes were like deep pools of water.",
}
NAMES = {"Ines Tomarr", "council"}


def _panel(n, visual, cast=("council",), **kw):
    return Panel(panel_id=f"p{n}", segment_id="s", layer="present", purpose="dialogue", visual=visual, emotion="tense",
                 cast=[CastMember(entity_id=c, name=c) for c in cast], source_blocks=[n], **kw)


def _board():
    return Storyboard(novel_id="N", chapter=1, panels=[
        _panel(0, "Councillors gather round a long table."), _panel(1, "council speaks"),
        _panel(2, "council inside customs house"), _panel(3, "A woman waits by the door.")],
        segments=[Segment(segment_id="s", chapter=1, block_from=0, block_to=3, layer="present", place="customs house")])


def _stage(panels=(), inserts=(), boom=False):
    seen = []

    def complete(task, prompt, schema, **kw):
        seen.append(prompt)
        if boom:
            raise LLMError("down")
        return SimpleNamespace(value=schema.model_validate({"panels": list(panels), "inserts": list(inserts)}))

    board, receipts = stage_board(_board(), SimpleNamespace(complete=complete), source_blocks=BLOCKS, known_names=NAMES)
    return board, receipts, seen


def _one(visual, feeling="nostalgic", pid="p1"):
    return {"panel_id": pid, "feeling": feeling, "visual": visual}


def test_only_pictures_that_say_nothing_are_staged():
    assert [needs_staging(p, "customs house") for p in _board().panels] == [False, True, True, False]
    assert needs_staging(_panel(1, "council stands in dramatic silhouette against customs house"))
    assert not needs_staging(_panel(1, "council speaks", withheld=True))


def test_a_line_gets_its_own_gesture_and_feeling():
    board, _, _ = _stage([_one("One councillor rests both palms on the table and gazes at the window.")])
    assert board.panels[1].visual.startswith("One councillor rests")
    assert board.panels[1].emotion == "nostalgic"
    assert board.panels[0].visual == _board().panels[0].visual and board.panels[0].emotion == "tense"


@pytest.mark.parametrize("visual,reason", [
    ("council speaks", "empty_staging"),
    ("Ines Tomarr leans over the table, smiling.", "absent_person"),
    ("One councillor grips a sword under the table.", "invented_object"),
    ("One councillor turns to Rudolf with a frown.", "invented_name"),
    ("One councillor says “never again” and turns away.", "quotes_dialogue"),
])
def test_a_staging_that_adds_plot_is_refused_but_its_feeling_is_kept(visual, reason):
    board, receipts, _ = _stage([_one(visual, "bitter regret", "p2")])
    assert board.panels[2].visual == "council inside customs house"
    assert board.panels[2].emotion == "bitter regret"
    assert next(r for r in receipts if r.get("panel_id") == "p2")["reason"].startswith(reason)


def test_an_insert_needs_the_words_it_is_cut_from():
    good = {"panel_id": "p3", "quote": "A single lamp flame bent in the draught", "visual": "A lamp flame bending sideways"}
    board, _, _ = _stage(inserts=[good, {**good, "quote": "single lamp flame"}])
    assert [p.panel_id for p in board.panels] == ["p0", "p1", "p2", "p3i", "p3"]
    insert = board.panels[3]
    assert (insert.shot, insert.cast, insert.letters, insert.source_blocks) == ("insert", [], [], [3])
    for bad in ({"quote": "a burning letter"}, {"visual": "A door standing open"}, {"visual": "Ines Tomarr by a lamp flame"},
                {"quote": "Her eyes were like deep pools of water", "visual": "Deep pools of still water"}):
        assert len(_stage(inserts=[{**good, **bad}])[0].panels) == 4, bad


def test_a_scene_still_opens_on_where_it_is():
    board, _, _ = _stage(inserts=[{"panel_id": "p0", "quote": "the customs house", "visual": "A brass customs seal"}])
    assert [p.panel_id for p in board.panels][:2] == ["p0", "p0i"]


def test_a_dead_model_changes_nothing():
    board, receipts, _ = _stage(boom=True)
    assert board == _board() and receipts[0]["reason"] == "llm_error:LLMError"
