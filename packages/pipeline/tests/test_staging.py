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
        answer = {"panels": list(panels)} if "panels" in schema.model_fields else {"inserts": list(inserts)}
        return SimpleNamespace(value=schema.model_validate(answer))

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
    assert insert.visual == "A lamp flame bending sideways. A single lamp flame bent in the draught"
    assert (insert.shot, insert.cast, insert.letters, insert.source_blocks) == ("insert", [], [], [3])
    for bad in ({"quote": "a burning letter"}, {"quote": "Her eyes were like deep pools of water", "visual": "Deep pools of still water"}):
        assert len(_stage(inserts=[{**good, **bad}])[0].panels) == 4, bad


def test_a_scene_still_opens_on_where_it_is():
    board, _, _ = _stage(inserts=[{"panel_id": "p0", "quote": "the customs house", "visual": "A brass customs seal"}])
    assert [p.panel_id for p in board.panels][:2] == ["p0", "p0i"]


def test_a_dead_model_changes_nothing():
    board, receipts, _ = _stage(boom=True)
    assert board == _board() and receipts[0]["reason"] == "llm_error:LLMError"


def test_someone_who_is_only_spoken_about_stays_out_of_the_picture():
    board, _, _ = _stage([_one("One councillor points at Ines Tomarr with a trembling hand.")])
    assert board.panels[1].visual == "One councillor points at someone out of frame with a trembling hand."


def test_an_embroidered_close_up_falls_back_to_the_books_words():
    quote = "A single lamp flame bent in the draught"
    for visual in ("A lamp flame dripping blood", "Ines Tomarr's sword by a lamp flame"):
        board, _, _ = _stage(inserts=[{"panel_id": "p3", "quote": quote, "visual": visual}])
        assert board.panels[3].visual == quote


def test_a_cliche_in_front_of_a_real_action_is_cut_and_the_action_kept():
    source = _board()
    source.panels[1].visual = "council stands in dramatic silhouette against customs house; she slowly closes the ledger, em"
    board, _ = stage_board(source, SimpleNamespace(complete=lambda t, p, schema, **kw: SimpleNamespace(value=schema())),
                           source_blocks=BLOCKS, known_names=NAMES)
    assert board.panels[1].visual == "she slowly closes the ledger"


def test_a_named_hand_is_a_hand_and_a_shouted_line_is_not_a_picture():
    blocks = {**BLOCKS, 3: "Ines Tomarr's hand closed on the rail. “Give up the Tomarr rail!!” he cried."}

    def run(quote, visual):
        answer = {"inserts": [{"panel_id": "p3", "quote": quote, "visual": visual}]}
        llm = SimpleNamespace(complete=lambda t, p, schema, **kw: SimpleNamespace(
            value=schema.model_validate(answer if "inserts" in schema.model_fields else {})))
        return [p.visual for p in stage_board(_board(), llm, source_blocks=blocks, known_names=NAMES)[0].panels
                if p.shot == "insert"]

    assert run("Ines Tomarr's hand closed on the rail", "Ines Tomarr's hand, 5 thin fingers closing on a rail") == [
        "a person’s hand, thin fingers closing on a rail. a person’s hand closed on the rail"]
    assert run("Give up the Tomarr rail!!", "Tomarr rail") == []


def test_narration_that_has_no_picture_gives_no_close_up():
    source = _board()
    source.panels[3].shape, source.panels[3].cast = "text_only", []
    answer = {"inserts": [{"panel_id": "p3", "quote": "A single lamp flame bent", "visual": "A lamp flame"}]}
    llm = SimpleNamespace(complete=lambda t, p, schema, **kw: SimpleNamespace(
        value=schema.model_validate(answer if "inserts" in schema.model_fields else {})))
    board, receipts = stage_board(source, llm, source_blocks=BLOCKS, known_names=NAMES)
    assert len(board.panels) == 4 and receipts[-1]["reason"] == "told_not_shown"


def test_a_close_up_of_a_thing_leaves_out_the_book_words_that_name_somebody():
    blocks = {**BLOCKS, 3: "The grey rock beneath his feet was stained a deep red."}
    answer = {"inserts": [{"panel_id": "p3", "quote": blocks[3].rstrip("."), "visual": "Rock, stained deep red"}]}
    llm = SimpleNamespace(complete=lambda t, p, schema, **kw: SimpleNamespace(
        value=schema.model_validate(answer if "inserts" in schema.model_fields else {})))
    board, _ = stage_board(_board(), llm, source_blocks=blocks, known_names=NAMES)
    assert [p.visual for p in board.panels if p.shot == "insert"] == ["Rock, stained deep red"]
