"""Scenes and speakers of an invented chapter, with a scripted model."""
import json
from types import SimpleNamespace

import pytest
from echotales.core.enums import BlockType, SpanType
from echotales.core.models import Block, Chapter, Span
from echotales.core.store import Store
from echotales.pipeline.storyboard import chapter_read as cr
from echotales.pipeline.storyboard.inputs import ChapterInput, Line, RosterEntry, load_chapter

BLOCKS = {0: "“Give it back!” they shouted, the whole mob.", 1: "Mara stood on the quay.", 2: "“Never.”",
          3: "In the salt house the warden counted lamps.", 4: "“Light them,” said the head of the Salt clan.",
          5: "The elders bowed to the crowd."}


def shot(watching, spot):
    return cr.Shot(watching=watching, spot=spot)


SHOTS = {0: shot("mob", "quay"), 1: shot("Mara", "quay"), 2: shot("mob", "quay"),
         3: shot("warden", "salt house"), 4: shot("warden", "salt house"), 5: shot("elders", "salt house")}


class Client:
    """Answers by schema name; `moves` says what each possible cut turns out to be."""

    model = "scripted"

    def __init__(self, scenes=(), speakers=(), move="other people somewhere else", second=None, thought=(), there=None, voices=(), places=()):
        self.places = list(places)  # answers when a refused place is asked again
        self.voices = list(voices)  # (block, words) for each time it is asked who says a line
        self.there = there or {}  # name -> (block, physically there)
        self.scenes, self.speakers, self.move, self.prompts = list(scenes), list(speakers), move, []
        # the second opinion agrees with the first unless `second` says otherwise; `thought` answers the tie-breaks
        self.second, self.thought, self.first, self.requests = second or {}, list(thought), {}, []

    def complete(self, request, schema):
        self.prompts.append(request.prompt)
        self.requests.append(request)
        if schema.__name__ == "Track":
            value = schema(**{name: SHOTS[int(name[1:])] for name in schema.model_fields})
        elif schema is cr.Move:
            value = schema(before_spot="a", after_spot="b", change=self.move)
        elif schema.__name__ == "There":
            value = schema(**{f: dict(zip(("block", "doing", "physically_there"), (a[0], "", a[1]), strict=True))
                              for f, a in ((f, self.there.get(schema.model_fields[f].description, (0, False)))
                                           for f in schema.model_fields)})
        elif schema is cr.Where:
            value = schema(place=self.places.pop(0) if self.places else "not said")
        elif schema is cr.Voice:
            block, who = self.voices.pop(0) if self.voices else (0, "")
            value = schema(block=block, who=who)
        elif schema is cr.SceneRead:
            value = schema(**self.scenes.pop(0))
        elif schema.__name__ == "Second":
            value = schema(**{t: {"addressed_to": "", "speaker": self.second.get(t, self.first[t])} for t in schema.model_fields})
        elif schema.__name__.startswith("Heard"):
            answer = self.thought.pop(0)
            if answer is None:
                raise cr.LLMError("no thought")
            value = schema(addressed_to="", speaker=answer)
        else:
            self.first = self.speakers.pop(0)
            value = schema(**self.first)
        return SimpleNamespace(value=value)


def scene(place, present, talked=(), things=(), **over):
    return {"place": place, "indoors": False, "time_of_day": "not said", "memory": False, "present": [p if isinstance(p, dict) else {"who": p, "kind": "thing" if p == "lamps" else "person"} for p in present],
            "talked_about": list(talked), "things": list(things), **over}


@pytest.fixture
def world(monkeypatch):
    """Mara and Odo Salt are known people, and Odo holds the title "head of the Salt clan"."""
    cards = [{"entity_id": "e:odo", "facts": [{"aspect": "office", "value": "leader of the Salt clan"}]},
             {"entity_id": None, "facts": [{"aspect": "office", "value": "elder"}]}]
    monkeypatch.setattr(cr, "load_cards", lambda store, novel_id: cards)
    known = {"mara": "e:mara", "odo salt": "e:odo"}
    monkeypatch.setattr(cr, "Names", lambda store, novel_id: SimpleNamespace(
        resolve=lambda subject, chapter: known.get(subject.lower())))
    lines = [Line("s0", 0, "speech", "“Give it back!”"), Line("s1", 0, "narration", "they shouted."),
             Line("s2", 2, "speech", "“Never.”"), Line("s3", 4, "speech", "“Light them,”")]
    inp = ChapterInput("n", 1.0, dict(BLOCKS), lines, [RosterEntry("e:mara", "Mara"), RosterEntry("e:odo", "Odo Salt")], [])
    monkeypatch.setattr(cr, "load_chapter", lambda *a, **k: inp)
    return inp


def test_a_scene_may_start_where_the_place_changes_or_everyone_is_replaced():
    assert cr.cuts(SHOTS) == [3, 5]
    # the mob comes back after Mara, so nothing inside the quay is a cut
    window = {0: shot("Odo", "window"), 1: shot("Odo", "window"), 2: shot("Mara", "window")}
    assert cr.cuts(window) == [2]


def test_same_spot_is_not_cut_and_a_silent_lead_in_joins_the_next_scene():
    assert cr.scene_spans(Client(move="same spot"), BLOCKS, SHOTS, {0, 2, 4}) == ([[0, 1, 2, 3, 4, 5]], [""])
    jump = "other people somewhere else"
    assert cr.scene_spans(Client(), BLOCKS, SHOTS, {0, 2, 4}) == ([[0, 1, 2], [3, 4], [5]], ["", jump, jump])
    early = {**SHOTS, 0: shot("gulls", "sky")}
    assert cr.scene_spans(Client(), BLOCKS, early, {2, 4})[0][0] == [0, 1, 2]


def test_wording_becomes_a_person_a_title_holder_or_one_role(world):
    people = cr.People(None, world)
    assert people.person("Mara") == "Mara"
    assert people.person("the clan head") is None  # nobody in this chapter holds it yet
    assert people.person("head of the Salt clan") == "Odo Salt"
    assert people.person("the clan head") == "Odo Salt"
    assert people.person("elder") is None
    assert people.role("the clan elders") == people.role("elders and important guests") == "clan elders"


def test_contract_has_scenes_speakers_and_only_things_the_text_names(world, tmp_path):
    client = Client(
        scenes=[scene("quay", ["Mara", "the mob"], ["Odo Salt"], [{"block": 1, "words": "the quay", "kind": "building or room part"},
                                                                  {"block": 1, "words": "a red boat", "kind": "furniture or object"},
                                                                  {"block": 1, "words": "Mara", "kind": "person or group"}]),
                scene("salt house", ["the head of the Salt clan"], indoors=True), scene("salt house", ["the elders", "Odo Salt", "lamps"])],
        speakers=[{"Q0": cr._ELSE, "Q1": "Mara"}, {"Q0": "Odo Salt"}])
    contract = cr.read_chapter_scenes(client, None, "n", 1.0, last=shot("Mara", "a boat"))
    assert "Mara at: a boat" in client.prompts[0]
    first, second = contract["scenes"]
    assert (first["start"], first["end"], first["present_names"], first["absent_names"]) == (0, 2, ["Mara", "mob"], ["Odo Salt"])
    assert [t["words"] for t in first["things"]] == ["the quay"]
    # the same room with the same person in it is one scene, and lamps are nobody
    assert (second["start"], second["end"], second["present_names"]) == (3, 5, ["Odo Salt", "elders"])
    # an unplaced voice goes to the scene's unnamed people, not to somebody with a name
    assert contract["speakers"] == {"0": "mob", "2": "Mara", "4": "Odo Salt"}
    assert contract["anonymous_roles"] == ["elders", "mob"]
    assert json.loads(cr.write_contract(contract, tmp_path).read_text())["ends"]["spot"] == "salt house"


def test_a_watched_person_is_present_and_a_plain_crowd_is_the_group_already_there(world):
    people = cr.People(None, world)
    reader = Client(scenes=[scene("salt house", ["the crowd", "the elders"])], speakers=[{"Q0": "Odo Salt"}])
    read = cr.read_scene(reader, world, [3, 4, 5], people, shot("warden", "salt house"), ["the head of the Salt clan"])
    assert read["present_names"] == ["elders", "Odo Salt"]
    reader = Client(scenes=[scene("salt house", ["the crowd"], ["Odo Salt"])], speakers=[{"Q0": cr._ELSE}])
    read = cr.read_scene(reader, world, [3, 4, 5], people, shot("warden", "salt house"), ["Odo Salt"])
    assert (read["present_names"], read["absent_names"]) == (["crowd"], ["Odo Salt"])


def test_a_line_that_names_somebody_is_not_theirs_and_an_unplaced_voice_gets_the_words_of_the_text(world):
    people = cr.People(None, world)
    world.lines[2].text = "“Never, Mara.”"
    blocks = {**world.blocks, 1: "Mara stood on the quay among young sailors.", 2: "“Never, Mara.”"}
    inp = ChapterInput("n", 1.0, blocks, world.lines, world.roster, [])
    reader = Client(scenes=[scene("quay", ["Mara"])], speakers=[{"Q0": "Mara", "Q1": cr._ELSE}], voices=[(1, "young sailors")])
    read = cr.read_scene(reader, inp, [0, 1, 2], people, shot("Mara", "quay"))
    assert read["speakers"] == {0: "Mara", 2: "young sailors"}
    refused = Client(scenes=[scene("quay", ["Mara"])], speakers=[{"Q0": "Mara", "Q1": "Mara"}])
    with pytest.raises(ValueError):
        cr.read_scene(refused, inp, [0, 1, 2], people, shot("Mara", "quay"))


def test_a_short_leaving_in_the_same_company_is_not_a_scene():
    room = {"set": "her room", "layer": "present", "indoors": True, "present_names": ["Mara", "Odo"], "start": 0, "end": 9}
    door = {**room, "set": "the door", "present_names": ["Odo"], "start": 10, "end": 10}
    assert cr._same_room(room, door)
    assert not cr._same_room(room, {**door, "end": 14})
    assert not cr._same_room(room, {**door, "present_names": ["Finn"]})


def chapter(world, blocks, lines):
    return ChapterInput("n", 1.0, blocks, [Line(f"s{i}", b, "speech", t) for i, (b, t) in enumerate(lines)],
                        world.roster, [])


@pytest.mark.parametrize(("after", "who"), [
    ("The harbour master sharply ordered.", "harbour master"),
    ("Odo Salt said.", "Odo Salt"),
    ("she said.", None),
    ("At the thought of Odo Salt, the harbour master laughed.", None),
    ("Odo Salt's clerk coughed.", None),
    ("“Now.” Odo Salt said.", None),
])
def test_the_narration_right_after_a_quote_says_who_spoke(world, after, who):
    people = cr.People(None, world)
    assert cr._speech_tag(f" {after}", ["Mara", "Odo Salt", "harbour master"], {"Mara", "Odo Salt"}, people) == who


def test_a_speech_tag_decides_the_line_even_when_it_names_the_speaker(world):
    inp = chapter(world, {0: "“Mara is fair!” Mara said."}, [(0, "“Mara is fair!”")])
    reader = Client(scenes=[scene("quay", ["Mara", "Odo Salt"])], speakers=[{"Q0": "Mara"}])
    assert cr.read_scene(reader, inp, [0], cr.People(None, inp), shot("Mara", "quay"))["speakers"] == {0: "Mara"}
    assert len([p for p in reader.prompts if "cannot be drawn" not in p]) == 2  # nothing left to ask a second time


@pytest.mark.parametrize(("thought", "who"), [("Mara", "Mara"), (None, "Odo Salt")])
def test_two_answers_that_differ_are_settled_by_thinking(world, thought, who):
    inp = chapter(world, {0: "A sailor walked in to Mara and Odo Salt.", 1: "“Aunt, why are you awake?”"},
                  [(1, "“Aunt, why are you awake?”")])
    reader = Client(scenes=[scene("quay", ["Mara", "Odo Salt", "a sailor"])], speakers=[{"Q0": "Mara"}],
                    second={"Q0": "Odo Salt"}, thought=[thought])
    assert cr.read_scene(reader, inp, [0, 1], cr.People(None, inp), shot("Mara", "quay"))["speakers"] == {1: who}
    assert reader.requests[-1].extra["think"] is True
    assert reader.requests[-1].extra["options"] == reader.requests[0].extra["options"]


def test_a_group_the_scene_text_never_names_is_not_there(world):
    inp = chapter(world, {0: "Night on the ridge. The elders slept."}, [])
    reader = Client(scenes=[scene("ridge", ["people on the ridge", "the clan elders"])])
    assert cr.read_scene(reader, inp, [0], cr.People(None, inp), shot("ridge", "ridge"))["present_names"] == ["clan elders"]


def test_the_place_asked_for_is_a_room_not_a_part_of_one():
    assert "never a part of one such as a window or a door" in cr.SCENE


@pytest.mark.parametrize(("answer", "there"), [((5, True), True), ((5, False), False), ((99, True), False)])
def test_someone_watched_and_talked_about_is_asked_for_once_and_needs_a_block_of_the_scene(world, answer, there):
    reader = Client(scenes=[scene("salt house", ["the elders"], ["Odo Salt", "Mara"])],
                    speakers=[{"Q0": "elders"}], there={"Odo Salt": answer})
    read = cr.read_scene(reader, world, [3, 4, 5], cr.People(None, world), shot("warden", "salt house"), ["Odo Salt"])
    assert ("Odo Salt" in read["present_names"], "Odo Salt" in read["absent_names"]) == (there, not there)
    asked = [r for r in reader.requests if "Odo Salt" in r.prompt and "physically" in r.prompt]
    assert len(asked) == 1
    assert "Mara" not in asked[0].prompt  # talked about, never watched: nothing to settle


def test_a_few_unclosed_words_inside_a_sentence_are_narration_and_appear_once(tmp_path):
    texts = {0: ["It made him think of the word", "‘drown’", "!"],
             1: ["She was the", "Salt Aunt", "of the house."],
             2: ["He said,", "“Come”", "and left."],
             3: ["She sighed.", "“Worried…”", "He laughed."],
             6: ["He heard", "‘go’", "“Now.”"],
             4: ["He muttered", "“Alright, no need to go.”", "and sat."],
             5: ["", "“Come here”", ""]}
    spans, blocks = [], []
    for b, parts in texts.items():
        text, at = " ".join(filter(None, parts)).replace(" !", "!"), 0
        blocks.append(Block(index=b, block_type=BlockType.PROSE, text=text))
        for i, part in enumerate(parts):
            if part:
                at = text.index(part, at)
                kind = (SpanType.INNER_MONOLOGUE if b == 1 else SpanType.DIALOGUE) if i == 1 or (b, i) == (6, 2) else SpanType.NARRATION_ACTION
                spans.append(Span(id=f"s:{b}:{i}", novel_id="n", chapter=1, block_index=b, start=at,
                                  end=at + len(part), span_type=kind, text=part))
    store = Store(tmp_path / "n.db")
    store.add_novel("n", "N", "n.epub", "generic")
    store.add_chapter(Chapter(novel_id="n", number=1, title="One", source_href="1", blocks=blocks))
    store.add_spans(spans)
    lines = load_chapter(store, "n", 1.0, contract=False).lines
    assert [(ln.block, ln.text) for ln in lines if ln.kind != "narration"] == [
        (2, "“Come”"), (3, "“Worried…”"), (4, "“Alright, no need to go.”"), (5, "“Come here”"), (6, "‘go’"), (6, "“Now.”")]
    for b in (0, 1):
        assert [(ln.kind, ln.text, ln.span_id) for ln in lines if ln.block == b] == [
            ("narration", blocks[b].text, f"s:{b}:0")]


def test_someone_who_enters_is_not_offered_for_the_lines_before(world):
    inp = chapter(world, {0: "“Who is late?” asked the elders.", 1: "Mara walked in.", 2: "“I am here.”"},
                  [(0, "“Who is late?”"), (2, "“I am here.”")])

    def read(first):
        reader = Client(scenes=[scene("hall", ["the elders"], ["Mara"])], there={"Mara": (1, True)},
                        speakers=[{"Q0": first, "Q1": "Mara"}])
        return reader, cr.read_scene(reader, inp, [0, 1, 2], cr.People(None, inp), shot("elders", "hall"), ["Mara"])

    reader, got = read("elders")
    assert got["speakers"] == {0: "elders", 2: "Mara"}
    assert "FIRST" in next(p for p in reader.prompts if "talked about in this scene" in p)
    with pytest.raises(ValueError):
        read("Mara")


@pytest.mark.parametrize("move", ["walked to another spot", "time jump"])
def test_after_a_walk_the_place_before_is_named_so_it_can_be_kept(world, move):
    client = Client(move=move, scenes=[scene("quay", ["Mara"]), scene("salt house", ["Odo Salt"]), scene("loft", ["Odo Salt"])],
                    speakers=[{"Q0": "Mara", "Q1": "Mara"}, {"Q0": "Odo Salt"}])
    cr.read_chapter_scenes(client, None, "n", 1.0)
    asked = [p for p in client.prompts if "place: the room" in p]
    assert "quay" not in asked[0].split("It starts with")[0]
    assert ("The scene before this one was at: quay." in asked[1]) == (move == "walked to another spot")


def test_a_whole_sentence_is_not_a_thing(world):
    words = "the lamps of the house shone like a long band in the night"
    inp = chapter(world, {0: f"Odo Salt saw {words}."}, [])
    things = [{"block": 0, "words": w, "kind": "light"} for w in (words, "the lamps of the house")]
    reader = Client(scenes=[scene("quay", ["Odo Salt"], things=things)])
    read = cr.read_scene(reader, inp, [0], cr.People(None, inp), shot("Odo Salt", "quay"))
    assert [t["words"] for t in read["things"]] == ["the lamps of the house"]


def voices(world, present, answers, spoken=("Q0",), who=cr._ELSE):
    """Lines at blocks 1, 2 and 9 of a quay scene, each given `who` by the first reading."""
    blocks = {0: "A crowd and a band of youths came by Mara and an aunt, some of them laughing.", **dict.fromkeys(range(1, 10), "Waves."),
              1: "“Look.”", 2: "“Them.”", 9: "“Gone.”", 8: "The porters shrugged."}
    at = {"Q0": 1, "Q1": 2, "Q2": 9}
    inp = chapter(world, blocks, [(at[t], blocks[at[t]]) for t in spoken])
    reader = Client(scenes=[scene("quay", present)], speakers=[dict.fromkeys(spoken, who)], voices=answers)
    read = cr.read_scene(reader, inp, list(range(10)), cr.People(None, inp), shot("Mara", "quay"))
    return read, [r for r in reader.requests if "Who are the people" in r.prompt]


def test_an_unplaced_voice_is_asked_for_and_taken_from_the_block_named(world):
    read, asked = voices(world, ["Mara"], [(0, "a band of youths"), (8, "the porters")], ("Q0", "Q1", "Q2"))
    assert read["speakers"] == {1: "band of youths", 2: "band of youths", 9: "porters"}
    assert len(asked) == 2  # the two neighbouring lines share a question
    assert not any(r.extra.get("think") for r in asked)


@pytest.mark.parametrize(("second", "who"), [((0, "youths"), "youths"), ((1, "youths"), "youths"), ((0, "sailors"), "aunt"),
                                           ((0, "some of them"), "aunt")])
def test_words_that_are_not_in_the_block_named_are_refused_and_thought_over(world, second, who):
    read, asked = voices(world, ["Mara", "an aunt"], [(8, "youths"), second])
    assert read["speakers"] == {1: who}
    assert [r.extra.get("think", False) for r in asked] == [False, True]


def test_a_group_only_called_a_crowd_takes_its_name_from_the_text(world):
    read, _ = voices(world, ["Mara", {"who": "youths", "kind": "group of people"}], [], who="youths")
    assert read["speakers"] == {1: "youths"}
    read, asked = voices(world, ["Mara", {"who": "a crowd", "kind": "group of people"}], [(0, "youths")], who="crowd")
    assert (read["speakers"], read["present_names"], len(asked)) == ({1: "youths"}, ["Mara", "youths"], 1)


def test_a_name_heard_only_inside_quotation_marks_names_nobody(world):
    blocks = {0: "The wind rose.", 1: "“Die, wretch!”"}
    inp = chapter(world, blocks, [(1, blocks[1])])
    reader = Client(scenes=[scene("quay", ["Mara"])], speakers=[{"Q0": cr._ELSE}], voices=[(1, "wretch"), (1, "wretch")])
    read = cr.read_scene(reader, inp, [0, 1], cr.People(None, inp), shot("Mara", "quay"))
    assert (read["speakers"], read["present_names"]) == ({1: "unseen voice"}, ["Mara", "unseen voice"])


@pytest.mark.parametrize(("place", "before", "kept"), [
    ("the quay", "", "the quay"),
    ("whose room or what kind of room it is", "", ""),
    ("the salt house", "the salt house", "the salt house"),
    ("not said", "", ""),
])
def test_a_place_needs_its_words_in_the_text_or_the_scene_before(world, place, before, kept):
    reader = Client(scenes=[scene(place, ["Mara"])])
    inp = chapter(world, {0: "Mara stood on the quay."}, [])
    assert cr.read_scene(reader, inp, [0], cr.People(None, inp), shot("Mara", "quay"), before=before)["set"] == kept


def test_a_translators_or_editors_note_is_not_read_and_the_numbers_stay(tmp_path):
    texts = ["Mara sailed.", "T/N Note: two chapters today.", "[TL note: a pun.]", "Translator's Note - sorry.",
             "(Editor's note: fixed.)", "TN: hello.", "Editor's notes covered the desk.", "Odo slept.",
             "TN Note: late again.", "Author's Note: (thanks)", "Translator: Finn Editor: Rook", "The author slept: at last."]
    store = Store(tmp_path / "n.db")
    store.add_novel("n", "N", "n.epub", "generic")
    store.add_chapter(Chapter(novel_id="n", number=1, title="One", source_href="1",
                              blocks=[Block(index=i, block_type=BlockType.PROSE, text=t) for i, t in enumerate(texts)]))
    assert list(load_chapter(store, "n", 1.0, contract=False).blocks) == [0, 6, 7, 11]


@pytest.mark.parametrize(("second", "thought", "who"), [
    ("Odo Salt", "sailor", "Odo Salt"),  # a third name: the second answer stands
    (cr._ELSE, "sailor", "Mara"),  # a third name, and the second named nobody
    (cr._ELSE, cr._ELSE, "sailor"),  # nobody either time: the scene's unnamed person
])
def test_a_tie_break_that_matches_neither_answer_is_ignored(world, second, thought, who):
    inp = chapter(world, {0: "A sailor stood with Mara and Odo Salt.", 1: "“Yes.”"}, [(1, "“Yes.”")])
    reader = Client(scenes=[scene("quay", ["Mara", "Odo Salt", "a sailor"])], speakers=[{"Q0": "Mara"}],
                    second={"Q0": second}, thought=[thought])
    got = cr.read_scene(reader, inp, [0, 1], cr.People(None, inp), shot("Mara", "quay"))["speakers"][1]
    assert got == who


def test_a_scene_without_a_place_does_not_lose_the_name_for_the_next(world):
    client = Client(scenes=[scene("quay", ["Mara"]), scene("cellar", ["Odo Salt"]), scene("quay", ["the elders"])],
                    speakers=[{"Q0": "Mara", "Q1": "Mara"}, {"Q0": "Odo Salt"}])
    contract = cr.read_chapter_scenes(client, None, "n", 1.0)
    assert [s["set"] for s in contract["scenes"]] == ["quay", "", "quay"]


def test_one_of_a_group_and_the_group_are_one_role_but_a_titled_one_stays_apart(world):
    people = cr.People(None, world)
    assert people.role("guard") == people.role("the guards") == "guard"
    assert people.role("harbour elder") != people.role("the elders")


def test_animals_are_not_people_unless_they_are_named_cast(world):
    inp = chapter(world, {0: "Mara led the oxen and the porters past Odo Salt."}, [])
    present = [{"who": "the oxen", "kind": "animal"}, {"who": "Odo Salt", "kind": "animal"},
               {"who": "porters", "kind": "group of people"}]
    reader = Client(scenes=[scene("quay", present)])
    read = cr.read_scene(reader, inp, [0], cr.People(None, inp), shot("Mara", "quay"))
    assert read["present_names"] == ["Odo Salt", "porters"]


def test_a_second_voice_in_one_block_is_listed_present(world):
    blocks = {0: "The porters waited by Mara.", 1: "“Go.” “No.”"}
    inp = chapter(world, blocks, [(1, "“Go.”"), (1, "“No.”")])
    reader = Client(scenes=[scene("quay", ["Mara"])], speakers=[{"Q0": "Mara", "Q1": cr._ELSE}], voices=[(0, "porters")])
    read = cr.read_scene(reader, inp, [0, 1], cr.People(None, inp), shot("Mara", "quay"))
    assert (read["speakers"], read["present_names"]) == ({1: "Mara"}, ["Mara", "porters"])


@pytest.mark.parametrize(("first", "again", "kept"), [
    ("sky and earth", "the salt house", "the salt house"),
    ("the porters' caravan", "not said", ""),
    ("the door", "the door of the salt house", "the door of the salt house"),
    ("the door", "a window", "the door"),
    ("not said", "the moon", ""),
])
def test_a_place_that_cannot_be_drawn_is_asked_again_with_the_text_so_far(world, first, again, kept):
    inp = chapter(world, {0: "Porters led a caravan past the salt house.",
                          1: "Mara waited at the door, under sky and earth."}, [])
    reader = Client(scenes=[scene(first, ["Mara"])], places=[again])
    assert cr.read_scene(reader, inp, [1], cr.People(None, inp), shot("Mara", "door"))["set"] == kept
    assert "Porters led" in next(p for p in reader.prompts if "cannot be drawn" in p)


def placed(place, present=("Mara",), indoors=True, layer="present"):
    return {"set": place, "present_names": list(present), "indoors": indoors, "layer": layer}


@pytest.mark.parametrize(("now", "move", "got"), [
    (placed("stairs"), "walked to another spot", "stairs of the mill"),
    (placed("stairs", ["Finn"]), "other people somewhere else", "stairs"),
    (placed("stairs"), "time jump", "stairs"),
    (placed("", ["Finn"]), "walked to another spot", ""),
    (placed("", indoors=False), "walked to another spot", ""),
    (placed(""), "other people somewhere else", "the mill"),
    (placed("", layer="past"), "walked to another spot", ""),
    (placed("quay"), "walked to another spot", "quay"),
])
def test_a_missing_or_partial_place_takes_the_building_before_it(now, move, got):
    assert cr._carried(now, [placed("the mill"), placed("door")], move) == got


def test_a_part_of_a_part_lends_the_building():
    got = cr._carried(placed("roof"), [placed("the gate of the mill")], "walked to another spot")
    assert got == "roof of the mill"


def test_someone_the_camera_reaches_later_is_not_offered_for_earlier_lines(world):
    inp = chapter(world, {0: "“Who is late?”", 1: "Mara walked out last."}, [(0, "“Who is late?”")])
    reader = Client(scenes=[scene("hall", ["the elders", "Mara"])], there={"Mara": (1, True)},
                    speakers=[{"Q0": "Mara"}])
    with pytest.raises(ValueError):
        cr.read_scene(reader, inp, [0, 1], cr.People(None, inp), shot("elders", "hall"), ["elders", "Mara"])


@pytest.mark.parametrize("second", ["“Go ahead.”", "“Turn back.”"])
def test_each_quote_in_one_block_keeps_its_speaker_after_reloading_the_contract(world, tmp_path, monkeypatch, second):
    from echotales.pipeline.storyboard.story_contract import apply_input_contract

    from scripts.comic_pictures_run import board_for

    first = "“Turn back.”"
    world.blocks = {0: f"{first} Mara said. {second} Odo Salt replied.", 1: "“Wait.” Mara said."}
    world.lines = [Line("s0", 0, "speech", first, span_id="quote:0"),
                   Line("s1", 0, "speech", second, span_id="quote:1"),
                   Line("s2", 1, "speech", "“Wait.”", span_id="quote:2")]
    monkeypatch.setattr(cr, "track", lambda *a: {i: shot("Mara", "quay") for i in world.blocks})
    reader = Client(scenes=[scene("quay", ["Mara", "Odo Salt"])],
                    speakers=[{"Q0": "Mara", "Q1": "Odo Salt", "Q2": "Mara"}])
    contract = cr.read_chapter_scenes(reader, None, "n", 1.0)
    cr.write_contract(contract, tmp_path)

    apply_input_contract(world, tmp_path / "n.db")

    picture = {"scene": 0, "blocks": [0, 1], "who": ["Mara", "Odo Salt"], "picture": "Mara and Odo Salt talk."}
    people = {"Mara": {"look": "a round face"}, "Odo Salt": {"look": "a long face"}}
    board = board_for([picture], world, contract, [(people, {})])

    assert [(letter.text, letter.speaker_id, letter.source_span_id) for letter in board.panels[0].letters] == [
        (first, "e:mara", "quote:0"), (second, "e:odo", "quote:1"), ("“Wait.”", "e:mara", "quote:2")]
