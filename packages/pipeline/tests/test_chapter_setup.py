"""Rooms and unnamed groups of a chapter, from its scene read and the novel's cards (invented novel)."""

import hashlib
import io
from types import SimpleNamespace

import pytest
from echotales.core.enums import OBSERVER_READER, BlockType, TargetKind
from echotales.core.interval import FuzzyInterval
from echotales.core.models import (
    Attribute,
    Block,
    Chapter,
    DiscoursePosition,
    Persona,
    SelfPersonaBinding,
)
from echotales.core.store import Store
from echotales.pipeline.render import performer_portraits
from echotales.pipeline.render.cast_roster import load_cast_roster
from echotales.pipeline.render.facts import Contract
from echotales.pipeline.storyboard import chapter_setup as cs
from PIL import Image

TEXT = {
    1.0: ["The Salt clan hall held a long table.", "The Salt clan elders wore loose grey robes.", "Lamps burned."],
    5.0: ["The Salt clan met again.", "Elder Odo of the Salt clan stroked his white beard."],
    6.0: ["The Reed clan sent Elder Finn, whose red hair shone."],
}


def fact(aspect, value, chapter, block=0, lasting=True):
    return {"aspect": aspect, "value": value, "lasting": lasting,
            "evidence": [{"chapter": chapter, "block": block, "quote": value}]}


def card(name, *facts, entity_id="e", kind="person"):
    return {"name": name, "kind": kind, "entity_id": entity_id, "facts": list(facts)}


CARDS = [
    card("Odo", fact("office", "elder", 5.0, 1), fact("hair", "white beard", 5.0, 1), fact("age", "old", 5.0, 1)),
    card("Finn", fact("office", "elder", 6.0), fact("hair", "red hair", 6.0)),
    card("Rook", fact("office", "elder", 5.0), fact("member_of", "Reed clan", 6.0), fact("hair", "black hair", 5.0)),
    card("Wren", fact("office", "elder", 5.0), fact("clothing", "blue coat", 5.0)),
    card("hall elder", fact("hair", "white", 5.0), entity_id=None),
    card("Mara", fact("office", "clan head", 5.0), fact("hair", "brown hair", 5.0)),
]


def store():
    return SimpleNamespace(get_chapter=lambda novel, chapter: SimpleNamespace(
        blocks=[SimpleNamespace(index=i, text=t) for i, t in enumerate(TEXT[chapter])]))


def contract():
    return {"novel_id": "n", "chapter": 1.0, "story_start": 0, "read_by": "m", "anonymous_roles": ["clan elders", "mob"], "scenes": [
        {"start": 0, "end": 2, "indoors": True, "present_names": ["Mara", "clan elders", "mob"], "absent_names": [],
         "things": [{"block": 0, "words": "a long table"}, {"block": 2, "words": "Brass lamps"}, {"block": 2, "words": "the window"}]}]}


#: The real reader of a body's gender, kept before the fixture below replaces it.
BODY_GENDER = cs._body_gender


@pytest.fixture(autouse=True)
def no_bodies(monkeypatch):
    monkeypatch.setattr(cs, "_body_gender", lambda *_: "")


def test_a_group_is_cast_from_its_own_clan_with_faces_told_later():
    casts = cs.group_casts(store(), contract(), CARDS)
    assert list(casts) == ["n:anon:reviewed:clan_elders"]  # nobody in the novel is titled "mob"
    role = casts["n:anon:reviewed:clan_elders"]
    # Finn and Rook are of the other clan, Wren has no face, Mara is not an elder
    assert {m["id"] for m in role["members"]} == {"odo", "hall-elder"}
    odo = next(m for m in role["members"] if m["id"] == "odo")
    assert (odo["age"], odo["look"], odo["evidence"]) == ("old", "white beard", ["5:1", "5:1"])
    assert next(m for m in role["members"] if m["id"] == "hall-elder")["look"] == "white hair"
    assert "grey robes" in role["garment"]


def test_somebody_already_in_the_scene_by_name_is_not_also_in_the_group():
    here = contract()
    here["scenes"][0]["present_names"].append("Odo")
    assert [m["id"] for m in cs.group_casts(store(), here, CARDS)["n:anon:reviewed:clan_elders"]["members"]] == ["hall-elder"]


def test_room_facts_load_in_the_renderer(tmp_path):
    path = cs.write_setting(contract(), "key", tmp_path)
    rule = Contract.model_validate_json(path.read_text()).rules[0]
    assert (rule.setting_scope, rule.first_block, rule.last_block, rule.disclosed_from) == ("indoor", 0, 2, 2)
    assert rule.clause == "The place shows a long table, brass lamps."


@pytest.mark.parametrize("age,facts,body,expected", [
    ("old", ["female"], None, "old woman"),
    ("", ["male"], None, "man"),
    ("young lady", ["female"], None, "young lady"),
    ("human", ["male"], None, "human man"),
    ("old", ["male", "female"], None, "old"),
    ("old", [], "female", "old woman"),
    ("old", [], "unknown", "old"),
    ("old", [], "", "old"),
])
def test_the_age_names_the_sex_only_when_the_text_gives_it(monkeypatch, age, facts, body, expected):
    monkeypatch.setattr(cs, "_body_gender", lambda *_: body)
    who = card("Ines", *(fact("gender", value, 5.0) for value in facts))
    assert cs._with_sex(None, "n", who, age, 1.0, 0) == expected


@pytest.fixture
def studio(monkeypatch):
    """A renderer that paints a flat square per seed and a screen that passes every face."""
    calls = []

    def render(requests, backend):
        calls.extend(requests)
        receipts = []
        for request in requests:
            image = io.BytesIO()
            Image.new("RGB", (8, 8), tuple(hashlib.sha256(str(request["seed"]).encode()).digest()[:3])).save(image, "PNG")
            path = cs.Path(request["output_path"])
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(image.getvalue())
            receipts.append(dict(request, sha256=hashlib.sha256(image.getvalue()).hexdigest()))
        return receipts, None

    monkeypatch.setattr(performer_portraits, "_screen", lambda pixels, accepted, alike=None: (0, None))

    def draw(casts, folder):
        return cs.draw_casts(casts, novel_id="n", style="Flat ink", folder=folder, render=render,
                             receipt_matches=lambda *_: True, token_counter=len, limit=10_000)

    return SimpleNamespace(calls=calls, draw=draw)


def member(name, look="red hair"):
    return {"id": name, "age": "old man", "look": look, "evidence": ["5:1"]}


def roles(**members):
    return {role: {"garment": "", "members": [member(n) for n in names]} for role, names in members.items()}


def test_a_person_has_one_face_in_every_role_and_chapter(tmp_path, studio):
    first = studio.draw(roles(elders=["odo", "finn"], guards=["odo"]), tmp_path)
    assert len(studio.calls) == 2
    assert first["elders"]["members"][0]["portrait"] == first["guards"]["members"][0]["portrait"]
    assert "elderly man, deeply wrinkled face, red hair" in studio.calls[0]["prompt"]
    later = roles(elders=["odo"])
    later["elders"]["members"][0]["look"] = "red hair, a scar"  # the cards grew; the face stays
    again = studio.draw(later, tmp_path)
    assert len(studio.calls) == 2
    assert again["elders"]["members"][0]["sha256"] == first["elders"]["members"][0]["sha256"]


def test_a_person_without_a_usable_portrait_is_left_out(tmp_path, studio, monkeypatch):
    monkeypatch.setattr(performer_portraits, "_screen", lambda *_: (None, "portrait_face_count"))
    assert studio.draw(roles(elders=["odo"]), tmp_path) == {}
    monkeypatch.setattr(performer_portraits, "_screen",
                        lambda pixels, accepted, alike=None: (None, "invalid_portrait_image") if accepted else (0, None))
    drawn = studio.draw(roles(elders=["finn", "odo"], guards=["odo"]), tmp_path / "other")
    assert [m["id"] for m in drawn["elders"]["members"]] == ["finn"]
    assert list(drawn) == ["elders"]


def test_the_cast_file_loads_in_the_renderer(tmp_path, studio):
    casts = studio.draw(roles(elders=["odo"]), tmp_path / "cast")
    path = cs.write_casts(casts, contract(), "key", tmp_path / "render_facts")
    loaded, _ = load_cast_roster(path, "key")
    assert loaded["elders"].members[0].portrait == casts["elders"]["members"][0]["portrait"]
    assert cs.write_casts({}, contract(), "key", tmp_path / "render_facts") is None and not path.exists()


def test_gender_is_read_from_the_body_held_at_that_point(tmp_path):
    real = Store(tmp_path / "n.db")
    real.conn.execute("PRAGMA foreign_keys=OFF")
    real.add_chapter(Chapter(novel_id="n", number=1, title="", source_href="",
                             blocks=[Block(index=i, block_type=BlockType.PROSE, text="x") for i in range(10)]))
    start = DiscoursePosition(chapter=1)
    for body, begin, end, sex in (("first", 1.0, 1.5, "male"), ("second", 1.5, float("inf"), "female")):
        real.add_persona(Persona(id=body, novel_id="n", body_label=body, first_attested_pos=start))
        real.add_self_persona_binding(SelfPersonaBinding(
            self_id="ossa", persona_id=body, interval=FuzzyInterval.point_known(begin, end),
            learned_at_pos=start, observer_id=OBSERVER_READER))
        real.add_attribute("n", Attribute(
            target_kind=TargetKind.PERSONA, target_id=body, key="gender", value=sex,
            interval=FuzzyInterval.point_known(begin, end), evidence="x", observer_id=OBSERVER_READER,
            learned_at_pos=start, provenance_tag="world_card"))
    assert [BODY_GENDER(real, "n", "ossa", 1.0, block) for block in (0, 7)] == ["male", "female"]


def test_a_new_title_counts_from_the_chapter_that_says_so():
    newly = card("Ivo", fact("office", "elder", 5.0), fact("hair", "red hair", 5.0))
    newly["facts"][0]["evidence"][0] = {"chapter": 5.0, "block": 0, "quote": "Ivo was newly made elder"}

    def ids(chapter):
        return [m["id"] for m in cs.group_members(store(), "n", "clan elders", "Salt clan", [newly], set(), chapter, 0)]

    assert (ids(1.0), ids(5.0)) == ([], ["ivo"])


def test_somebody_talked_about_is_not_in_the_group():
    here = contract()
    here["scenes"][0]["absent_names"].append("Odo")
    assert [m["id"] for m in cs.group_casts(store(), here, CARDS)["n:anon:reviewed:clan_elders"]["members"]] == ["hall-elder"]


def test_hair_told_with_the_beard_is_both():
    told = fact("hair", "white", 5.0)
    told["evidence"][0]["quote"] = "his white beard and hair"
    assert cs._look("hair", [told]) == "white hair and beard"


def test_what_cannot_be_seen_is_not_a_thing_in_the_place():
    scene = {"start": 0, "end": 1, "indoors": True, "things": [
        {"block": 0, "words": "the smell of cut hay"}, {"block": 1, "words": "a long table"}]}
    assert [r["clause"] for r in cs.setting_rules({"scenes": [scene]})] == ["The place shows a long table."]
