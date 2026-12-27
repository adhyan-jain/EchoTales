"""World cards on an invented novel: evidence checks, window splitting and name resolution."""
import json
from collections import Counter

import pytest
from echotales.core.enums import OBSERVER_READER, BlockType
from echotales.core.interval import FuzzyInterval
from echotales.core.models import (
    Block,
    Chapter,
    DiscoursePosition,
    Persona,
    Self,
    SelfPersonaBinding,
)
from echotales.core.state import StateResolver
from echotales.core.store import Store
from echotales.pipeline.knowledge import world_cards as wc

BLOCKS = {3: "Warden Ossa was an old woman; her hair had gone white.", 4: "Her frame was unsteady."}


def fact(**over):
    row = dict(block=3, quote="her hair had gone white", subject="Ossa", kind="person", aspect="hair", value="white",
               lasting=True)
    return wc.CardFact(**{**row, **over})


def test_quote_is_moved_to_the_block_that_holds_it():
    assert wc.grounded(fact(block=4), BLOCKS).block == 3


def test_invented_quote_or_value_is_dropped():
    assert wc.grounded(fact(quote="her hair was red"), BLOCKS) is None
    assert wc.grounded(fact(block=4, quote="Her frame was unsteady", aspect="build", value="sturdy"), BLOCKS) is None


def test_gender_may_be_read_from_a_pronoun():
    assert wc.grounded(fact(aspect="gender", value="female"), BLOCKS)


def test_windows_keep_every_block_once():
    blocks = {i: "x" * 900 for i in range(7)}
    parts = list(wc.windows(blocks, 2000))
    assert [i for part in parts for i in part] == list(range(7)) and len(parts) == 4


def test_a_repeated_fact_is_kept_once_and_a_failed_window_is_counted():
    class Client:
        calls = 0

        def complete(self, request, schema):
            self.calls += 1
            if self.calls == 2:
                raise wc.LLMError("cut off")
            return type("Reply", (), {"value": schema(facts=[fact(), fact()])})

    kept, stats = wc.read_chapter(Client(), 1.0, {3: BLOCKS[3] + " " * wc.WINDOW_CHARS, 4: BLOCKS[4]})
    assert len(kept) == 1 and stats["failed_windows"] == 1 and stats["proposed"] == 2

def test_a_value_must_be_the_kind_of_thing_its_aspect_holds():
    good = {"face": "wrinkled", "office": "captain of the guard", "member_of": "Salt clan", "rank": "third rank",
            "mark": "scar on her chin", "clothing": "grey linen robe", "build": "hunched back", "age": "fifteen"}
    bad = {"face": "smug", "office": "called out by an elder", "member_of": "not a dream", "rank": "most admired",
           "mark": "startled look", "clothing": "silent as a statue", "build": "stretched out her hand", "age": "calm"}
    assert [a for a, v in good.items() if not wc.fits(a, v)] == []
    assert [a for a, v in bad.items() if wc.fits(a, v)] == []
    assert wc.fits("face", "thin lips") and not wc.fits("face", "lips curled up")


def test_credits_and_trailing_notes_are_not_story():
    blocks = {0: "Translator: Quill Editor: Quill", 1: "Ossa woke.", 2: "She rose.", 3: "* * *", 4: "TL Note:",
              5: "Ossa means bone."}
    assert wc.note_blocks(blocks) == {0, 4, 5}


def store_with(tmp_path, mentions):
    store = Store(tmp_path / "n.db")
    db = store.conn
    db.execute("PRAGMA foreign_keys=OFF")
    db.execute("PRAGMA ignore_check_constraints=ON")

    def insert(table, **values):
        for _, column, kind, required, default, _key in db.execute(f"PRAGMA table_info({table})").fetchall():
            if required and default is None and column not in values:
                values[column] = 0 if kind.upper() in {"INTEGER", "REAL"} else "x"
        db.execute(f"INSERT INTO {table} ({','.join(values)}) VALUES ({','.join('?' * len(values))})", [*values.values()])

    for person in {target for _, _, target in mentions}:
        insert("self_entity", id=person, novel_id="n", canonical_label=person.title(), kind="SELF")
    for i, (chapter, text, target) in enumerate(mentions):
        insert("mention", id=f"m{i}", novel_id="n", chapter=chapter, text=text, target_id=target)
    db.commit()
    return store


def test_a_title_means_the_holder_this_chapter_names(tmp_path):
    store = store_with(tmp_path, [(1, "the warden", "ossa"), (2, "The warden", "brel"), (1, "Ossa", "ossa")])
    names = wc.Names(store, "n")
    assert names.resolve("warden", 1) == "ossa" and names.resolve("the warden", 2) == "brel"
    assert names.resolve("the warden", 9) is None and names.resolve("Ossa", 9) == "ossa"


def test_cards_merge_repeats_keep_conflicts_and_survive_the_store(tmp_path):
    store = store_with(tmp_path, [(1, "the warden", "ossa"), (1, "Ossa", "ossa")])
    rows = [fact_row(store, 1, fact(), fact(subject="the warden")),
            fact_row(store, 5, fact(value="grey"), fact(subject="Salt Hall", kind="place", aspect="layout"))]
    path = tmp_path / "facts.jsonl"
    path.write_text("\n".join(map(json.dumps, rows)))
    wc.save_cards(store, "n", wc.build_cards(store, "n", path))
    cards = {c["id"]: c for c in wc.load_cards(store, "n")}
    assert set(cards) == {"ossa", "place:salt hall"}
    assert [(f["value"], len(f["evidence"])) for f in cards["ossa"]["facts"]] == [("white", 2), ("grey", 1)]


def test_a_look_told_later_holds_from_the_start_of_that_body_only(tmp_path):
    store = Store(tmp_path / "n.db")
    store.conn.execute("PRAGMA foreign_keys=OFF")
    blocks = [Block(index=i, block_type=BlockType.PROSE, text="x") for i in range(10)]
    for number in (1, 9):
        store.add_chapter(Chapter(novel_id="n", number=number, title="", source_href="", blocks=blocks))
    store.add_self(Self(id="ossa", novel_id="n", canonical_label="Ossa",
                        first_attested_pos=DiscoursePosition(chapter=1)))
    for body, begin, end in (("old", 1.0, 1.5), ("young", 1.5, float("inf"))):
        store.add_persona(Persona(id=body, novel_id="n", body_label=body, first_attested_pos=DiscoursePosition(chapter=1)))
        store.add_self_persona_binding(SelfPersonaBinding(
            self_id="ossa", persona_id=body, interval=FuzzyInterval.point_known(begin, end),
            learned_at_pos=DiscoursePosition(chapter=1), observer_id=OBSERVER_READER))

    def told(aspect, value, chapter, block, lasting=True, times=1):
        return {"aspect": aspect, "value": value, "lasting": lasting,
                "evidence": [{"chapter": chapter, "block": block, "quote": "x"}] * times}

    card = {"entity_id": "ossa", "facts": [
        told("mark", "bleeding wounds", 1, 2, lasting=False), told("clothing", "torn green robe", 1, 2),
        told("hair", "black", 9, 1, times=2), told("hair", "red", 9, 2), told("age", "fifteen", 9, 3),
        told("clothing", "grey linen robe", 9, 4), told("skin", "pale", 9, 5, lasting=False)]}

    def seen(body, at):
        return {a.key: a.value for a in StateResolver(store, "n").resolve_admissible_attributes(
            body, position=at, knowledge_pos=DiscoursePosition(chapter=1, offset=9))}

    for _ in range(2):  # a rerun replaces what it wrote
        wc.write_looks(store, "n", [card])
        assert seen("old", 1.1) == {"typical_attire": "torn green robe"}
        assert seen("old", 1.3) == {"typical_attire": "torn green robe", "current_condition": "bleeding wounds"}
        assert seen("young", 1.6) == {"hair_color": "black", "age": "fifteen", "typical_attire": "grey linen robe"}
    assert store.conn.execute("select count(*) from attribute").fetchone()[0] == 6


def test_a_described_title_goes_to_its_one_holder(tmp_path):
    store = store_with(tmp_path, [(5, "Ossa", "ossa"), (5, "Brel", "brel")])
    rows = [fact_row(store, 1, *(fact(subject=s) for s in (
                "head of the Salt clan", "clan elder", "elder of the Salt clan"))),
            fact_row(store, 5, *(
                fact(subject=who, aspect="office", value=office, quote=f"the {office}") for who, office in (
                    ("Ossa", "clan leader of the Salt Clan"), ("Ossa", "clan elder"), ("Ossa", "elder of the Salt clan"),
                    ("Brel", "elder of the Salt clan"))))]
    path = tmp_path / "facts.jsonl"
    path.write_text("\n".join(map(json.dumps, rows)))
    cards = wc.build_cards(store, "n", path)
    assert set(cards) == {"ossa", "brel", "person:clan elder", "person:elder of the salt clan"}
    assert [f["value"] for f in cards["ossa"]["facts"] if f["aspect"] == "hair"] == ["white"]


def test_gender_is_counted_per_body_from_paragraphs_naming_one_person(tmp_path):
    store = store_with(tmp_path, [(1, "Ossa", "ossa"), (2, "Ossa", "ossa"), (2, "Brel", "brel"), (3, "Ossa", "ossa")])
    store.conn.execute("UPDATE mention SET block_index=0")
    text = {1: 'Ossa took his coat and his hat; he left as he came, and he hid his face. "She lied, she did, she did!"',
            2: "Ossa saw Brel; she, she, she, she, she, she and her dog.",
            3: "Ossa woke. She saw her hands, her hair; she touched her face, and she wept."}
    for number, words in text.items():
        store.add_chapter(Chapter(novel_id="n", number=number, title="", source_href="",
                                  blocks=[Block(index=0, block_type=BlockType.PROSE, text=words)]))
    for body, begin, end in (("first", 1.0, 3.0), ("second", 3.0, float("inf"))):
        store.add_persona(Persona(id=body, novel_id="n", body_label=body, first_attested_pos=DiscoursePosition(chapter=1)))
        store.add_self_persona_binding(SelfPersonaBinding(
            self_id="ossa", persona_id=body, interval=FuzzyInterval.point_known(begin, end),
            learned_at_pos=DiscoursePosition(chapter=int(begin)), observer_id=OBSERVER_READER))
    wc.write_looks(store, "n", [{"entity_id": "ossa", "facts": []}])
    assert dict(store.conn.execute("SELECT target_id, value FROM attribute WHERE key='gender'").fetchall()) == {
        "first": "male", "second": "female"}


def test_the_new_body_is_drawn_from_its_first_scene_not_from_the_line_that_explains_it(tmp_path):
    from types import SimpleNamespace

    from echotales.pipeline.bible.references import resolve_member_personas

    store = store_with(tmp_path, [])
    for body, begin, end, learned in (("old", 1.0, float("inf"), 0), ("old", 1.0, 1.5, 8), ("young", 1.5, float("inf"), 8)):
        store.add_persona(Persona(id=body, novel_id="n", body_label=body, first_attested_pos=DiscoursePosition(chapter=1)))
        store.add_self_persona_binding(SelfPersonaBinding(
            self_id="ossa", persona_id=body, interval=FuzzyInterval.point_known(begin, end),
            learned_at_pos=DiscoursePosition(chapter=1, offset=learned), observer_id=OBSERVER_READER))
    member = SimpleNamespace(entity_id="ossa", persona_id=None)
    resolver = StateResolver(store, "n")
    # Block 5 shows the boy; block 8 says what happened.
    assert resolve_member_personas(resolver, member, 1.5, DiscoursePosition(chapter=1, offset=5)) == {"young"}
    assert resolve_member_personas(resolver, member, 1.4, DiscoursePosition(chapter=1, offset=4)) == {"old"}


@pytest.mark.parametrize("value,quote,stated", [
    ("elder", "one day Ossa would become one of the elders", False),
    ("elder", "she would surely become an elder", False),
    ("clan head", "“Clan head, we must look into this!”", False),
    ("clan head", "He bowed. “Salt clan leader!”", False),
    ("elder", "Yes, elder sir, at once", False),
    ("clan head", "a scout reporting to the clan head", False),
    ("clan elder", "the visitor from the Salt clan", False),
    ("elder", "Elder Odo Salt nodded", True),
    ("clan head", "the current clan leader Odo Salt", True),
    ("elder", "Odo is one of the elders", True),
    ("clan head", "“Clan head!” cried the clan head", True),
])
def test_an_office_needs_a_quote_that_states_it(value, quote, stated):
    assert wc.states_office(value, quote) is stated


def told(store, number, *texts, novel_id="n"):
    store.add_chapter(Chapter(novel_id=novel_id, number=number, title="", source_href="",
                              blocks=[Block(index=i, block_type=BlockType.PROSE, text=x) for i, x in enumerate(texts)]))


def fact_row(store, number, *facts, novel_id="n"):
    chapter = store.get_chapter(novel_id, number)
    if chapter is None:
        told(store, number, "The morning passed.", novel_id=novel_id)
        chapter = store.get_chapter(novel_id, number)
    return {"chapter": number, "source": wc.chapter_source({b.index: b.text for b in chapter.blocks}),
            "stats": {}, "facts": [f.model_dump() for f in facts]}


def build(tmp_path, store, *facts):
    path = tmp_path / "facts.jsonl"
    path.write_text(json.dumps(fact_row(store, 1, *facts)))
    cards = wc.build_cards(store, "n", path)
    wc.save_cards(store, "n", cards)
    return cards


def test_one_title_worded_two_ways_is_one_card_and_a_rebuild_leaves_no_old_one(tmp_path):
    store = store_with(tmp_path, [])
    wc.save_cards(store, "n", {"person:gone": {"name": "gone"}})
    build(tmp_path, store, fact(subject="elder of the academy"), fact(subject="academy elder"),
          fact(subject="academy elder", value="grey"), fact(subject="elder"), fact(subject="the elder", value="grey"))
    cards = {c["id"]: c for c in wc.load_cards(store, "n")}
    assert set(cards) == {"person:academy elder", "person:elder"}
    assert [len(f["evidence"]) for f in cards["person:academy elder"]["facts"]] == [2, 1]


def test_a_title_card_gets_its_sex_from_narration_that_names_nobody(tmp_path):
    store = store_with(tmp_path, [(1, "Brel", "brel")])
    store.conn.execute("UPDATE mention SET block_index=1")
    told(store, 1, 'The academy matron sat; she closed her book and she sighed as she rose with her bag in her hand. "He did, he did!"',
         "The academy matron watched Brel; he, he, he, he, he, he.")
    cards = build(tmp_path, store, fact(subject="academy matron"))
    assert [f["value"] for f in cards["person:academy matron"]["facts"] if f["aspect"] == "gender"] == ["female"]


def test_a_two_word_title_gets_a_sex_from_any_of_its_wordings(tmp_path):
    store = store_with(tmp_path, [])
    told(store, 1, "The elder of the academy stood; he folded his arms and he bowed his head as he left.",
         "The academy elder waved his hand.")
    cards = build(tmp_path, store, fact(subject="academy elder"), fact(subject="elder of the academy"),
                  fact(subject="elder"))
    genders = {c["name"]: [f["value"] for f in c["facts"] if f["aspect"] == "gender"] for c in cards.values()}
    assert genders == {"academy elder": ["male"], "elder": []}


@pytest.mark.parametrize("quote,stated", [
    ("Odo Salt, clan elder, spoke", True),
    ("Then Salt, clan elder, spoke", True),
    ("“Odo Salt, clan elder, we must go”", False),
    ('He said, "Odo Salt, clan elder, we must go"', False),
    ("Odo Salt, clan elder, we must go”", False),
    ("Yes, clan elder, at once", False),
])
def test_a_title_in_apposition_to_its_holder_is_not_an_address(quote, stated):
    assert wc.states_office("clan elder", quote, "Odo Salt") is stated


def says(who, aspect, value, quote, subject_kind="person"):
    return fact(subject=who, aspect=aspect, value=value, quote=quote, kind=subject_kind)


def test_a_head_of_a_named_clan_is_the_one_member_who_holds_the_bare_office(tmp_path):
    store = store_with(tmp_path, [(1, "Salt Odo", "salt odo"), (1, "Brel", "brel")])
    cards = build(tmp_path, store, fact(subject="head of the Salt clan"), fact(subject="first head of the Salt clan"),
                  says("Salt Odo", "office", "clan leader", "the current clan leader"),
                  says("Brel", "office", "clan head", "the current clan head"))
    assert [f["aspect"] for f in cards["salt odo"]["facts"]] == ["office", "hair"]
    assert set(cards) == {"salt odo", "brel", "person:first head of the salt clan"}


def test_a_many_seat_office_is_not_joined_through_its_bare_form(tmp_path):
    store = store_with(tmp_path, [(1, "Salt Odo", "salt odo")])
    cards = build(tmp_path, store, fact(subject="captain of the Salt clan"),
                  says("Salt Odo", "office", "clan captain", "Odo is the clan captain"))
    assert "person:captain of the salt clan" in cards


def test_one_predecessor_worded_with_and_without_generation_is_one_card(tmp_path):
    store = store_with(tmp_path, [])
    cards = build(tmp_path, store, fact(subject="fourth clan head"), fact(subject="fourth generation clan leader"),
                  fact(subject="clan head"))
    assert set(cards) == {"person:fourth clan head", "person:clan head"}


def test_one_mention_does_not_make_a_grandchild_an_elder(tmp_path):
    store = store_with(tmp_path, [(1, "Pim", "pim"), (1, "Odo", "odo"), (1, "Brel", "brel")])
    cards = build(tmp_path, store, says("Pim", "office", "clan elder", "Pim, one of the elders"),
                  says("Odo", "kin", "grandfather of Pim", "Odo, the grandfather of Pim"),
                  says("Brel", "office", "clan elder", "Brel, one of the elders"))
    assert [f["aspect"] for f in cards.get("pim", {"facts": []})["facts"]] == []
    assert [f["aspect"] for f in cards["brel"]["facts"]] == ["office"]


@pytest.mark.parametrize("value,quote,stated", [
    ("Salt clan", "the pillar of the Salt clan, he said", True),
    ("Salt family", "a great help to our Salt family", True),
    ("Salt family", "he was a servant in the Salt family", True),
    ("clan", "these two are the clan's largest powers", False),
    ("clan", "she is the clan's largest power", True),
    ("Salt clan head's faction", "was pulled into the Salt clan head's faction", True),
    ("Salt family", "Ossa is only a little nuisance", False),
    ("other villages", "maybe he works for the other villages", False),
    ("Salt clan", "he saw half of the Salt Village", False),
    ("village", "he had walked out of the village", False),
    ("academy", "Ossa dared to block the academy gates", False),
    ("academy elder", "Ossa heard the academy elder call", False),
    ("Salt Family's servant", "it is the Salt Family's servant, he said", False),
])
def test_membership_needs_a_quote_that_states_belonging(value, quote, stated):
    assert wc.states_membership(value, quote, "Ossa") is stated


def test_a_post_talked_of_and_a_things_level_are_not_held_by_a_person(tmp_path):
    store = store_with(tmp_path, [(1, "Ossa", "ossa")])
    cards = build(tmp_path, store, says("vital lamp", "appearance", "brass", "the vital lamp was brass", "item"),
                  says("Ossa", "office", "harbour elder positions", "a mere harbour elder positions"),
                  says("Ossa", "rank", "rank six vital lamp", "her rank six vital lamp"),
                  says("Ossa", "rank", "rank two adept", "a rank two adept"))
    assert [f["value"] for f in cards["ossa"]["facts"]] == ["rank two adept"]


def test_a_role_many_people_have_stays_in_its_chapter_and_off_the_named_holder(tmp_path):
    store = store_with(tmp_path, [(1, "Ossa", "ossa"), (1, "Rune Master", "ossa")])
    told(store, 1, "Rune Masters came. Other Rune Masters left. A young man sat by a young man.")
    told(store, 2, "Rune Masters came. The young man rose.")
    rows = [fact_row(store, n, *facts) for n, facts in (
        (1, [says("Ossa", "office", "Rune Master", "Ossa the Rune Master"), fact(subject="young man")]),
        (2, [fact(subject="Rune Master"), fact(subject="young man", value="grey")]))]
    path = tmp_path / "facts.jsonl"
    path.write_text("\n".join(map(json.dumps, rows)))
    cards = wc.build_cards(store, "n", path)
    assert set(cards) == {"ossa", "person:young man@1", "person:young man@2", "person:rune master@2"}
    assert [f["aspect"] for f in cards["ossa"]["facts"]] == ["office"]
    assert cards["person:young man@2"]["name"] == "young man (chapter 2)"


def test_a_family_name_before_a_known_name_is_that_person(tmp_path):
    store = store_with(tmp_path, [(1, "Ossa Vane", "ossa vane"), (1, "Salt Brel", "salt brel"), (1, "Salt Pim", "salt pim")])
    names = wc.Names(store, "n")
    assert names.resolve("Salt Ossa Vane", 1) == "ossa vane" and names.resolve("Sallt Ossa Vane", 1) == "ossa vane"
    assert names.resolve("Poor Ossa Vane", 1) is None


def test_a_thing_only_passed_by_gets_no_card(tmp_path):
    store = store_with(tmp_path, [])
    cards = build(tmp_path, store, says("wind", "effect", "blew", "the wind blew", "creature"),
                  says("Echo Moth", "effect", "repeats sound", "the Echo Moth repeats sound", "creature"),
                  says("hall", "layout", "two doors", "the hall had two doors", "place"))
    assert set(cards) == {"creature:echo moth", "place:hall"}


@pytest.mark.parametrize("subject,aspect,value,empty", [
    ("Echo Moth", "appearance", "Echo Moth", True),
    ("hall", "appearance", "this hall", True),
    ("Salt clan", "member_of", "the Salt clan", True),
    ("Salt clan elder", "member_of", "Salt clan", False),
    ("dark green houses", "appearance", "dark green", False),
])
def test_a_fact_that_only_repeats_its_subject_says_nothing(subject, aspect, value, empty):
    assert wc.says_nothing(subject, aspect, value) is empty


def kin(value, block):
    return says("Ossa", "kin", value, "it is said").model_copy(update={"block": block})


@pytest.mark.parametrize("facts,left", [
    ([("older sister of Pim", 1), ("older sister", 2), ("little sister of Pim", 3)],
     ["older sister of Pim", "older sister"]),
    ([("older brother of Pim", 1), ("Pim's younger brother", 2)], []),
    ([("mother of Pim", 1), ("daughter of Pim", 2), ("mother of Pim", 3)], ["mother of Pim"]),
    ([("mother of Pim", 1), ("daughter of Brel", 2)], ["mother of Pim", "daughter of Brel"]),
    ([("father", 1), ("son", 2)], ["father", "son"]),
    ([("older brother of Pim", 1), ("younger brother of Brel", 2), ("younger brother", 3)],
     ["older brother of Pim", "younger brother of Brel", "younger brother"]),
])
def test_opposite_relations_to_one_person_keep_the_better_attested_side(tmp_path, facts, left):
    store = store_with(tmp_path, [(1, "Ossa", "ossa")])
    report = Counter()
    path = tmp_path / "facts.jsonl"
    path.write_text(json.dumps(fact_row(store, 1, *(kin(*f) for f in facts))))
    cards = wc.build_cards(store, "n", path, report=report)
    assert [f["value"] for f in cards.get("ossa", {"facts": []})["facts"]] == left
    assert report["contradicted"] == len({v for v, _ in facts}) - len(left)


def test_other_novel_and_legacy_rows_do_not_count_or_build(tmp_path, capsys):
    store = store_with(tmp_path, [])
    told(store, 1, "Neri wore a blue coat.")
    told(store, 1, BLOCKS[3], novel_id="other")
    foreign = fact_row(store, 1, fact(), novel_id="other")
    legacy = fact_row(store, 1, fact())
    del legacy["source"]
    path = tmp_path / "facts.jsonl"
    path.write_text("\n".join(map(json.dumps, (foreign, legacy))))
    assert wc.chapters_read(path, {1: {0: "Neri wore a blue coat."}}) == set()
    assert wc.build_cards(store, "n", path) == {}
    assert capsys.readouterr().out.splitlines() == ["Ignored 2 world card fact rows"]


def test_runner_preserves_stored_cards_when_no_row_matches(tmp_path, monkeypatch):
    import sys

    from scripts import world_cards_run as run

    store = store_with(tmp_path, [])
    told(store, 1, BLOCKS[3])
    path = tmp_path / "facts.jsonl"
    path.write_text(json.dumps(fact_row(store, 1, fact())))
    told(store, 1, "Neri wore a blue coat.")
    wc.save_cards(store, "n", {"kept": {"id": "kept"}})

    class Client:
        def complete(self, request, schema):
            raise wc.LLMError("cut off")

        def unload(self):
            pass

    monkeypatch.setattr(run, "PatientOllama", lambda *a, **k: Client())
    monkeypatch.setattr(run, "yielding", lambda chapters, client: chapters)
    monkeypatch.setattr(sys, "argv", ["world_cards_run", "--db", str(store.path), "--out", str(path)])
    with pytest.raises(SystemExit, match="not read"):
        run.main()
    assert wc.load_cards(store, "n") == [{"id": "kept"}]


def test_world_card_run_publishes_facts_to_the_store_on_each_run(tmp_path, monkeypatch):
    import sys
    from types import SimpleNamespace

    from scripts import world_cards_run as run

    store = store_with(tmp_path, [(1, "Ossa", "ossa")])
    store.add_chapter(Chapter(novel_id="n", number=1, title="", source_href="",
                              blocks=[Block(index=i, block_type=BlockType.PROSE, text=text)
                                      for i, text in BLOCKS.items()]))
    store.conn.commit()
    calls = []

    class Client:
        def complete(self, request, schema):
            calls.append(request)
            hair = fact(quote="her hair had gone grey", value="grey") if "gone grey" in request.prompt else fact()
            return SimpleNamespace(value=schema(facts=[hair]))

        def unload(self):
            pass

    monkeypatch.setattr(run, "PatientOllama", lambda *a, **k: Client())
    monkeypatch.setattr(run, "yielding", lambda chapters, client: chapters)
    path = tmp_path / "facts.jsonl"
    monkeypatch.setattr(sys, "argv", ["world_cards_run", "--db", str(store.path), "--out", str(path)])
    for _ in range(2):
        run.main()
        card, = wc.load_cards(store, "n")
        hair, = [row for row in card["facts"] if row["aspect"] == "hair"]
        assert (card["id"], hair["value"], hair["evidence"]) == (
            "ossa", "white", [{"chapter": 1, "block": 3, "quote": "her hair had gone white"}])
    assert len(calls) == 1

    before = path.read_text().rstrip("\n")
    path.write_text(before)
    told(store, 1, BLOCKS[3].replace("white", "grey"), "   ", BLOCKS[4])
    store.conn.commit()
    run.main()
    assert len(calls) == 2
    assert "[1]" not in calls[-1].prompt
    old, new = path.read_text().splitlines()
    assert old == before
    assert json.loads(old)["source"] != json.loads(new)["source"]
    card, = wc.load_cards(store, "n")
    assert [f["value"] for f in card["facts"] if f["aspect"] == "hair"] == ["grey"]

    with path.open("a") as handle:
        handle.write(json.dumps(fact_row(store, 1)) + "\n")
    run.main()
    assert len(calls) == 2
    assert wc.load_cards(store, "n") == []
