"""Ticket 05: local caption pass fills display_text / display_omit for narration only, behind a grounding check."""

from types import SimpleNamespace

import pytest
from echotales.pipeline.llm.base import LLMError
from echotales.pipeline.llm.client import ModelClient
from echotales.pipeline.llm.stub import StubProvider
from echotales.pipeline.llm.tasks import TASK_PROFILES, Task
from echotales.pipeline.storyboard.captions import CaptionAnswers, grounding_failure, write_captions
from echotales.pipeline.storyboard.schema import (
    CastMember,
    Letter,
    LetterKind,
    Panel,
    Segment,
    Storyboard,
)

NAMES = {"Lin Fan"}
LONG = "The old gate of the mountain sect stood open while Lin Fan walked slowly through the cold morning mist alone."
NAMED = "Lin Fan reached the gate."
PLAIN = "Rain fell on the grey rooftops."
COUNTED = "Three guards watched the road."


def _board() -> Storyboard:
    seg = Segment(segment_id="s1", chapter=1, block_from=0, block_to=4, layer="present")
    letters = [
        Letter(kind=LetterKind.NARRATION, text=LONG, source_span_id="sp1"),
        Letter(kind=LetterKind.SPEECH, text="Open the gate!", speaker_id="e1", source_span_id="sp2"),
        Letter(kind=LetterKind.NARRATION, text=NAMED, source_span_id="sp3"),
        Letter(kind=LetterKind.THOUGHT, text="Why now?", speaker_id="e1", source_span_id="sp4"),
    ]
    p1 = Panel(panel_id="p1", segment_id="s1", layer="present", purpose="establishing", letters=letters,
               visual="a mountain gate in mist", cast=[CastMember(entity_id="e1", name="Lin Fan")])
    p2 = Panel(panel_id="p2", segment_id="s1", layer="present", purpose="establishing",
               letters=[Letter(kind=LetterKind.NARRATION, text=PLAIN), Letter(kind=LetterKind.NARRATION, text=COUNTED)])
    return Storyboard(novel_id="N", chapter=1, segments=[seg], panels=[p1, p2])


class FakeLLM:
    def __init__(self, items=None, *, boom=False):
        self.items, self.boom, self.calls = items or [], boom, []

    def complete(self, task, prompt, schema, **kw):
        self.calls.append((task, prompt))
        if self.boom:
            raise LLMError("down")
        return SimpleNamespace(value=schema.model_validate({"items": self.items}))


def _item(pid, idx, action="caption", text=""):
    return {"panel_id": pid, "letter_index": idx, "action": action, "display_text": text}


def _run(items, **kw):
    llm = FakeLLM(items, **kw)
    out, receipts = write_captions(_board(), llm, known_names=NAMES)
    return out, {(r["panel_id"], r["letter_index"]): r for r in receipts}, llm


@pytest.mark.parametrize("source,caption", [
    ("Mira Vale waits, one hand moving.", "Mira Vale's hand moves."),
    ("Mira Vale waits, one hand moving.", "Mira Vale’s hand moves."),
    ("Mira Vale waits.", "Mira Vale' waits."),
    ("Mira Vale waits.", "Mira Vale’ waits."),
    ("Mira Vale’s hand moves.", "Mira Vale waits."),
])
def test_possessive_name_matches_base_name(source, caption):
    assert grounding_failure(caption, source, {"Mira Vale"}) == ""
    assert grounding_failure("Mira Vex's hand moves.", source, {"Mira Vale"}).startswith("invented_name")


def test_too_long_captions_get_one_grounded_batch_repair():
    long_caption = "The old gate of the mountain sect stood open as Lin Fan walked slowly through the cold mist"
    long_named = "Lin Fan reached the gate, the gate that Lin Fan reached, and at the gate was Lin Fan"
    invented_long = "Zhao Wei walks through the old gate of the mountain sect in the cold morning mist"

    class RepairLLM(FakeLLM):
        def complete(self, task, prompt, schema, **kw):
            self.calls.append((task, prompt))
            items = ([_item("p1", 0, text=long_caption), _item("p1", 2, text=long_named),
                      _item("p2", 0, text="Zhao watches the rain."), _item("p2", 1, text=invented_long)]
                     if len(self.calls) == 1 else
                     [_item("p1", 0, text="Lin Fan walks through the mist."),
                      _item("p1", 2, text="Zhao reaches the gate.")])
            return SimpleNamespace(value=schema.model_validate({"items": items}))

    llm = RepairLLM()
    out, receipts = write_captions(_board(), llm, known_names=NAMES)
    rec = {(r["panel_id"], r["letter_index"]): r for r in receipts}
    assert len(llm.calls) == 2
    prompt = llm.calls[1][1]
    assert long_caption in prompt and LONG in prompt and str(len(long_caption.split())) in prompt
    assert "Zhao watches the rain." not in prompt and invented_long not in prompt
    assert out.panels[0].letters[0].display_text == "Lin Fan walks through the mist."
    assert rec[("p1", 0)]["repaired"] is True
    assert rec[("p1", 0)]["first_display_text"] == long_caption
    assert rec[("p1", 0)]["display_text"] == "Lin Fan walks through the mist."
    assert out.panels[0].letters[2].display_text is None
    assert rec[("p1", 2)]["reason"].startswith("invented_name")
    assert rec[("p1", 2)]["repaired"] is True
    assert rec[("p1", 2)]["first_display_text"] == long_named
    assert rec[("p1", 2)]["display_text"] == NAMED
    assert rec[("p2", 0)]["reason"].startswith("invented_name")
    assert not rec[("p2", 0)].get("repaired", False)


def test_only_narration_changes_and_speech_is_untouched():
    items = [_item("p1", 0, text="Lin Fan walks through the mist."), _item("p1", 1, text="Hi."),
             _item("p1", 3, "omit")]
    out, rec, _ = _run(items)
    for i in (1, 3):
        let = out.panels[0].letters[i]
        assert (let.display_text, let.display_omit) == (None, False)
    assert ("p1", 1) not in rec and ("p1", 3) not in rec
    assert out.panels[0].letters[0].text == LONG  # evidence stays exact


def test_good_caption_accepted_and_input_board_not_mutated():
    board = _board()
    llm = FakeLLM([_item("p1", 0, text="Lin Fan walks through the mist.")])
    out, receipts = write_captions(board, llm, known_names=NAMES)
    assert out.panels[0].letters[0].display_text == "Lin Fan walks through the mist."
    assert board.panels[0].letters[0].display_text is None
    r = next(r for r in receipts if (r["panel_id"], r["letter_index"]) == ("p1", 0))
    assert r["action"] == "caption" and r["reason"] == "" and r["words_before"] == 20 and r["words_after"] == 6
    assert (r["source_text"], r["display_text"]) == (LONG, "Lin Fan walks through the mist.")


@pytest.mark.parametrize("text,why", [
    ("Zhao Wei walks through the mist.", "invented_name"),
    ("Lin Fan walks through seven mists.", "invented_number"),
    ("Lin Fan walks through 40 mists.", "invented_number"),
    ("Lin Fan walks through blades of pale blue light.", "added_words"),  # what the visual says is not narration
    ("The old gate of the mountain sect stood open as Lin Fan walked slowly through the cold mist.", "too_long"),
])
def test_ungrounded_caption_falls_back_with_reason(text, why):
    out, rec, _ = _run([_item("p1", 0, text=text)])
    assert out.panels[0].letters[0].display_text is None
    r = rec[("p1", 0)]
    assert r["action"] == "kept_exact" and r["reason"].startswith(why)


def test_sixteen_words_is_allowed_and_seventeen_is_not():
    most = "Lin Fan walked slowly through the cold morning mist while the old mountain gate stood open"
    assert len(most.split()) == 16
    _, rec, _ = _run([_item("p1", 0, text=most), _item("p1", 2, text=most + " now")])
    assert rec[("p1", 0)]["action"] == "caption"
    assert rec[("p1", 2)]["reason"].startswith("too_long")


def test_number_word_matches_digits_in_source():
    _, rec, _ = _run([_item("p2", 1, text="3 guards watch the road.")])
    assert rec[("p2", 1)]["action"] == "caption"


def test_omit_accepted_on_plain_description_refused_on_name_or_number():
    out, rec, _ = _run([_item("p2", 0, "omit"), _item("p2", 1, "omit")])
    assert rec[("p2", 0)]["action"] == "omit" and out.panels[1].letters[0].display_omit is True
    assert (rec[("p2", 0)]["source_text"], rec[("p2", 0)]["display_text"]) == (PLAIN, None)
    assert out.panels[1].letters[0].display_text is None
    assert rec[("p2", 1)]["reason"] == "omit_refused:number"


def test_a_named_line_is_omitted_only_when_the_picture_shows_that_person():
    for cast, action in (([CastMember(entity_id="e1", name="Lin Fan")], "omit"), ([], "kept_exact")):
        board = _board()
        board.panels[0].cast = cast
        _, receipts = write_captions(board, FakeLLM([_item("p1", 2, "omit")]), known_names=NAMES)
        [row] = [r for r in receipts if (r["panel_id"], r["letter_index"]) == ("p1", 2)]
        assert row["action"] == action and row["reason"] == ("" if cast else "omit_refused:name")


def test_missing_answer_and_llm_error_keep_exact_text():
    out, rec, _ = _run([])
    assert {r["reason"] for r in rec.values()} == {"no_answer"}
    assert all(r["source_text"] == r["display_text"] for r in rec.values())
    out, rec, _ = _run([], boom=True)
    assert all(r["action"] == "kept_exact" and r["reason"].startswith("llm_error") for r in rec.values())
    assert all(x.display_text is None and not x.display_omit for p in out.panels for x in p.letters)


def test_one_call_for_a_segment_and_batches_split_at_eight_panels():
    board = _board()
    seg = board.segments[0]
    for k in range(10):
        board.panels.append(Panel(panel_id=f"q{k}", segment_id="s1", layer="present", purpose="establishing",
                                  letters=[Letter(kind=LetterKind.NARRATION, text=PLAIN)]))
    llm = FakeLLM()
    write_captions(board, llm, known_names=NAMES)
    assert [t for t, _ in llm.calls] == [Task.CAPTION] * 2 and seg.segment_id == "s1"


def test_returned_board_validates_and_round_trips():
    out, _, _ = _run([_item("p1", 0, text="Lin Fan walks through the mist."), _item("p2", 0, "omit")])
    back = Storyboard.model_validate_json(out.model_dump_json())
    assert back == out


def test_caption_task_uses_the_storyboard_model():
    assert TASK_PROFILES[Task.CAPTION].ollama_model == TASK_PROFILES[Task.STORYBOARD].ollama_model
    assert TASK_PROFILES[Task.CAPTION].temperature <= 0.2


def test_stub_mode_end_to_end_is_deterministic_and_valid(monkeypatch):
    monkeypatch.setenv("ECHOTALES_LLM_MODE", "stub")
    client = ModelClient(provider_override=StubProvider())
    a, ra = write_captions(_board(), client, known_names=NAMES)
    b, rb = write_captions(_board(), client, known_names=NAMES)
    assert a == b and ra == rb and len(ra) == 4
    assert {r["action"] for r in ra} == {"kept_exact"}
    Storyboard.model_validate_json(a.model_dump_json())
    assert CaptionAnswers().items == []


def test_a_telegram_is_no_caption_and_small_words_are_no_invention():
    from echotales.pipeline.storyboard.captions import grounding_failure
    source = "The group of guards was suddenly alarmed and they all took a long step away from the gate."
    assert grounding_failure("Group of guards suddenly alarmed, all took long step away.", source, set()) == "note_form"
    assert grounding_failure("The guards were still alarmed and took a long step away.", source, set()) == ""


def test_a_clipped_caption_beats_pasting_the_whole_long_line():
    from echotales.pipeline.storyboard.captions import CaptionItem, _decide
    source = "The old sailors had gathered below Mira on the quay, and a few of them were singing while the rest were laughing at her."
    board = _board()
    panel = board.panels[0]
    letter = panel.letters[0].model_copy(update={"text": source, "kind": LetterKind.NARRATION, "display_text": None})
    said = CaptionItem(panel_id=panel.panel_id, letter_index=0, action="caption",
                       display_text="Old sailors gathered below Mira, few singing, rest laughing.")
    assert grounding_failure(said.display_text, source, set()) == "note_form"
    assert _decide(panel, 0, letter, said, "", set())["action"] == "caption"


@pytest.mark.parametrize("source,caption,bare", [
    ("The porters were startled and they all took a long step away.", "Porters all take long step away.", True),
    ("The sun went down on the far side of the hill.", "The sun sets on far side of hill.", True),
    ("The sun went down on the far side of the hill.", "The sun went down behind the hill.", False),
    ("The baker's sons waited by the door.", "Sons waited by the door.", False),  # plural
    ("The ferry left the harbour of the Vale estate.", "The ferry left the Vale estate.", False),  # name
    ("A bell rang in the tall iron tower.", "A bell rang in the old tall tower.", False),
])
def test_a_caption_that_lost_its_articles_is_refused(source, caption, bare):
    assert (grounding_failure(caption, source, {"Vale"}) == "dropped_article") is bare


@pytest.mark.parametrize("second,action", [
    ("Lin Fan reached the gate.", "caption"),
    ("Lin Fan reaches gate.", "kept_exact"),
])
def test_a_bare_noun_is_asked_again_and_else_keeps_the_exact_line(second, action):
    class TwiceLLM(FakeLLM):
        def complete(self, task, prompt, schema, **kw):
            self.calls.append((task, prompt))
            text = "Lin Fan reaches gate." if len(self.calls) == 1 else second
            return SimpleNamespace(value=schema.model_validate({"items": [_item("p1", 2, text=text)]}))

    llm = TwiceLLM()
    _, receipts = write_captions(_board(), llm, known_names=NAMES)
    row = next(r for r in receipts if (r["panel_id"], r["letter_index"]) == ("p1", 2))
    assert len(llm.calls) == 2 and row["action"] == action
    assert row["display_text"] == (second if action == "caption" else NAMED)


def test_a_long_line_does_not_fall_back_to_a_caption_without_articles():
    from echotales.pipeline.storyboard.captions import CaptionItem, _decide
    source = "The old sailors had gathered below the tall mast, and a few of them were singing while the rest were laughing at it."
    panel = _board().panels[0]
    letter = panel.letters[0].model_copy(update={"text": source})
    said = CaptionItem(panel_id=panel.panel_id, letter_index=0, action="caption",
                       display_text="Old sailors gathered below tall mast, few singing, rest laughing.")
    assert _decide(panel, 0, letter, said, "", set())["action"] == "kept_exact"
