"""The picture route on an invented story: stub model, stub renderer, no GPU."""

import hashlib
import importlib.util
import itertools
import json
import re
from pathlib import Path

import pytest
from echotales.pipeline.llm.base import LLMResult
from echotales.pipeline.render.engine import _prepare_face_anchors
from echotales.pipeline.storyboard import comic
from echotales.pipeline.storyboard.inputs import ChapterInput, Line, RosterEntry
from PIL import Image

REPO = Path(__file__).resolve().parents[3]

BLOCKS = {
    0: "The mill loft was narrow and smelled of flour.",
    1: "\"You sold my horse,\" Tansy said.",
    2: "\"I borrowed him,\" said Corvin, and counted the coins again.",
    3: "She waited. " + "word " * 60,
    4: "At the chapel the villagers knelt to pray before the altar.",
    5: "\"Keep them safe,\" Tansy whispered.",
}


def contract():
    def scene(start, end, names, place, time="evening"):
        return {"start": start, "end": end, "set": place, "indoors": True, "time_of_day": time, "layer": "present",
                "present_names": names, "absent_names": [], "things": [{"block": start, "words": "a flour sack"}]}

    return {"novel_id": "n", "chapter": 1.0, "anonymous_roles": ["villagers"], "source_sha256": "s",
            "speakers": {"1": "Tansy", "2": "Corvin", "5": "Tansy"},
            "scenes": [scene(0, 3, ["Tansy", "Corvin"], "mill loft"), scene(4, 5, ["Tansy", "villagers"], "chapel")]}


GOOD = ("Tansy bends across the flour sack with her open palm held out, waiting to be paid, while Corvin turns his "
        "shoulder to her and thumbs one knot after another into the neck of a small leather purse on his knee.")


class Stub:
    """Answers the note, then whatever picture texts are queued (the last one repeats)."""

    def __init__(self, *pictures, who=("Tansy",)):
        self.pictures, self.who, self.asked = list(pictures) or [GOOD], list(who), []

    def __call__(self, system, prompt, schema, temperature, seed):
        if schema is comic.Note:
            return comic.Note(scene="Corvin cheats and Tansy knows it.")
        self.asked.append(prompt)
        text = self.pictures.pop(0) if len(self.pictures) > 1 else self.pictures[0]
        who = [w for w in self.who if f"{w};" in prompt or f"{w}\n" in prompt]
        words = re.sub(r"^\(.*? says\) ", "", prompt.split("PASSAGE:\n")[1].split("\n")[0])
        return schema(words=words, instant="the debt", who=who, picture=text)


def test_every_block_is_in_one_picture_and_a_new_speaker_starts_one():
    pictures = comic.beats(BLOCKS, contract())
    assert [b for p in pictures for b in p["blocks"]] == list(BLOCKS)
    assert [p["blocks"] for p in pictures] == [[0, 1], [2], [3], [4, 5]]
    assert [p["scene"] for p in pictures] == [0, 0, 0, 1]


def test_an_invented_object_and_an_untold_touch_are_asked_again():
    stub = Stub("Tansy raises a sword high and hugs Corvin while he thumbs the coins into the purse on his knee "
                "and will not look at her at all, turned half away toward the sacks.", GOOD, who=("Tansy", "Corvin"))
    out = comic.direct(comic.beats(BLOCKS, contract())[:1], BLOCKS, contract(), stub, {})
    assert "there is no sword" in stub.asked[1] and "nobody touches" in stub.asked[1]
    assert out[0]["picture"] == GOOD and out[0]["faults"] == []


def test_colours_light_and_comparisons_are_removed():
    text = "Tansy grips the sack like a shield, her black hair loose. Long shadows cross the floor. Corvin's pale robe sags."
    assert comic.tidy(text) == "Tansy grips the sack, her hair loose. Corvin's robe sags."


def test_a_second_run_asks_nothing():
    done, pictures = {}, comic.beats(BLOCKS, contract())
    first = comic.direct(pictures, BLOCKS, contract(), Stub(), done)
    again = Stub()
    assert comic.direct(pictures, BLOCKS, contract(), again, json.loads(json.dumps(done))) == first
    assert not again.asked


def _compose(picture, *, limit=400, people=None, groups=None, scene=0):
    people = people or {"Tansy": {"id": "tansy", "age": "young woman", "look": "a long chin", "clothes": "a grey apron"}}
    return comic.compose(picture, contract()["scenes"][scene], BLOCKS, people=people, groups=groups or {},
                         facts=[{"first_block": 0, "last_block": 3, "clause": "The place shows a flour sack."}],
                         style="Ink style.", world="", count=lambda t: len(t.split()), limit=limit)


def test_a_look_is_written_once_where_the_name_first_stands():
    made = _compose({"blocks": [1], "picture": "Tansy waits. Tansy frowns.", "who": ["Tansy"], "view": "waist"})
    assert made["prompt"].count("a young woman with a long chin, in a grey apron") == 1
    assert made["prompt"].startswith("Ink style. Medium shot from the waist up") and ". Tansy, a young woman" in made["prompt"]
    assert "The place shows a flour sack." in made["prompt"] and "Amber lamplight" in made["prompt"]


def test_a_group_is_told_once_without_faces_and_only_when_the_picture_shows_it():
    groups = {"villagers": {"garment": "brown wool"}, "guards of the gate": {"garment": ""}}
    picture = {"blocks": [4], "picture": "The villagers kneel. Tansy folds her hands.", "who": ["Tansy"], "view": "behind"}
    made = _compose(picture, groups=groups, scene=1)["prompt"]
    assert made.count("turned toward Tansy") == 1 and "none looking at the viewer" in made
    assert "guards" not in made and "nobody faces another person" in made
    short = _compose(picture, groups=groups, scene=1, limit=len(made.split()) - 2)["prompt"]
    assert "brown wool" not in short and "folds her hands" in short and "a long chin" in short


def test_a_close_view_has_one_blurred_clause_in_place_of_the_crowd():
    picture = {"blocks": [4], "picture": "Tansy's eyes close, while behind her the villagers glare. The villagers kneel.",
               "who": ["Tansy"], "view": "face"}
    made = _compose(picture, groups={"villagers": {"garment": "brown wool"}}, scene=1)["prompt"]
    assert "Blurred figures far behind." in made and "villagers" not in made and "only one face" in made
    assert "her eyes close" in made


def test_a_group_listed_over_and_over_is_told_once_without_faces():
    picture = {"blocks": [4], "picture": "The villagers form a ring, faces grim. Villagers at the edge whisper.",
               "who": [], "view": "wide"}
    made = _compose(picture, groups={"villagers": {"garment": ""}}, scene=1)["prompt"]
    assert "grim" not in made and "whisper" not in made and "form a ring." in made


def test_the_other_hand_is_not_a_crowd():
    picture = {"blocks": [4], "picture": "Tansy lifts one hand, the other on the sill.", "who": ["Tansy"], "view": "waist"}
    made = _compose(picture, groups={"others": {"garment": ""}}, scene=1)["prompt"]
    assert "on the sill" in made


def test_two_talkers_get_a_gap_and_a_hug_the_text_never_told_is_cut():
    picture = {"blocks": [2], "picture": "Corvin counts. Tansy hugs him.", "who": ["Tansy", "Corvin"],
               "view": "waist", "instant": "the count"}
    made = _compose(picture)["prompt"]
    assert "hugs" not in made and "arm's length" in made


def _fact(aspect, value, chapter, block=0, lasting=True):
    return {"aspect": aspect, "value": value, "lasting": lasting, "evidence": [{"chapter": chapter, "block": block}]}


def _looks(chapter, cards, names, registry, blocks=BLOCKS):
    scene = {"start": 0, "end": 3, "present_names": names}
    return comic.looks(scene, chapter, cards, {}, {}, ["villagers", "a servant"], lambda card, age: age, blocks, registry)


def test_a_group_is_never_a_person_and_nobody_shares_a_face():
    names = ["Tansy", "Corvin", "houses of the east", "young heroes", "villagers", "a servant"]
    cards = [{"name": "Tansy", "kind": "person", "entity_id": None, "facts": [_fact("age", "young", 1.0)]}]
    registry: dict = {}
    people, groups = _looks(1.0, cards, names, registry)
    assert set(groups) == {"houses of the east", "young heroes", "villagers"}
    assert set(people) == {"Tansy", "Corvin", "a servant"}
    assert "sharp-featured" in people["Tansy"]["look"]
    faces = [registry[n]["face"] for n in ("Tansy", "Corvin", "a servant")]
    assert len(set(faces)) == 3
    assert _looks(2.0, cards, names, registry)[0]["Corvin"]["look"] == people["Corvin"]["look"]


def test_what_the_text_states_beats_filler_and_a_later_age_is_not_borrowed():
    cards = [{"name": "Tansy", "kind": "person", "entity_id": None, "facts": [
        _fact("clothing", "muddy boots", 1.0, lasting=False), _fact("age", "old", 9.0)]}]
    blocks = {0: "Tansy was in a yellow cloak that hung in rags. Her hair was matted and wet."}
    registry: dict = {}
    young = _looks(1.0, cards, ["Tansy"], registry, blocks)[0]["Tansy"]
    assert young["clothes"] == "a yellow cloak that hung in rags, muddy boots"
    assert "matted hair" in young["look"] and registry["Tansy"]["hair"] not in young["look"]
    assert young["age"] == ""
    old = _looks(9.0, cards, ["Tansy"], registry, {})[0]["Tansy"]
    assert old["age"] == "old" and old["clothes"] == "" and young["look"].startswith(old["look"].split(", long")[0][:40])


def test_neighbouring_pictures_differ_and_light_has_a_hue_and_a_rim():
    pictures = comic.direct(comic.beats(BLOCKS, contract()), BLOCKS, contract(), Stub(), {})
    assert all(a["view"] != b["view"] for a, b in itertools.pairwise(pictures))
    made = _compose(dict(pictures[0], who=["Tansy"]))["prompt"]
    assert "black shadow" in made and "rim light" in made


def test_drawing_again_draws_only_what_changed(tmp_path):
    drawn = []

    def render(requests):
        drawn.append([r["panel_id"] for r in requests])
        for r in requests:
            Path(r["output_path"]).write_bytes(b"png")

    requests = [{"panel_id": p, "prompt": p, "seed": 1, "width": 8, "height": 8} for p in "ab"]
    comic.draw(requests, tmp_path, render)
    comic.draw([requests[0], dict(requests[1], prompt="new")], tmp_path, render)
    assert drawn == [["a", "b"], ["b"]]


def test_pages_hold_three_to_five_and_turn_after_a_question():
    out = comic.pages(["a", "b", "why?", "c", "d", "e", "f", "g", "h"])
    assert [i for page in out for i in page] == list(range(9))
    assert out[0] == [0, 1, 2] and all(3 <= len(page) <= 5 for page in out)


def _run_script():
    spec = importlib.util.spec_from_file_location("comic_pictures_test", REPO / "scripts" / "comic_pictures_run.py")
    run = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(run)
    return run


def test_the_body_age_comes_from_the_scene_itself():
    blocks = {1: "Tansy looked at her own youthful, soft palms.", 2: "Corvin was twelve years old.",
              3: "Tansy and Corvin saw his young hands.", 4: "Tansy had been reborn, five hundred years back.",
              5: "Tansy rubbed his young, smooth hands."}
    assert comic.body_age("Tansy", ["Corvin"], blocks, range(1, 2)) == ("teenage", "girl")
    assert comic.body_age("Corvin", ["Tansy"], blocks, range(1, 3)) == ("twelve-year-old", "")
    assert comic.body_age("Tansy", ["Corvin"], blocks, range(3, 5)) == ("", "")
    assert comic.body_age("Tansy", ["Corvin"], blocks, range(5, 6)) == ("teenage", "boy")


def test_a_young_body_keeps_the_face_and_stays_young():
    blocks = {1: "Corvin raised his sword over the pass.", 2: "Corvin stared at his young palms.", 3: "Corvin rose."}
    scenes = [{"start": i, "end": i, "present_names": ["Corvin"], "layer": "present"} for i in blocks]
    registry: dict = {}
    grown, young, later = (comic.looks(s, 1.0, [], {}, {}, {}, lambda card, age: age, blocks, registry)[0]["Corvin"]
                           for s in scenes)
    assert "teenage" not in grown["age"] and young["age"] == later["age"] == "teenage boy"
    assert young["id"] == later["id"] == f"{grown['id']}-young"
    assert registry["Corvin"]["face"] in young["look"] and young["clothes"] == "plain simple everyday clothes"
    hair = [{"aspect": "hair", "value": value, "lasting": True, "evidence": [{"chapter": chapter, "block": 1, "quote": value}]}
            for value, chapter in (("long white hair", 1.0), ("short brown hair", 9.0))]
    cards = [{"name": "Corvin", "kind": "person", "entity_id": None, "facts": hair}]
    registry = {}
    grown, young, later = (comic.looks(s, 1.0, cards, {}, {}, {}, lambda card, age: age, blocks, registry)[0]["Corvin"]["look"]
                           for s in scenes)
    assert "white" in grown and "brown" not in grown
    assert all("short brown hair" in look and "white" not in look for look in (young, later))


def test_a_view_without_the_main_person_leaves_them_out():
    people = {"Tansy": {"id": "t", "age": "woman", "look": "a round face", "clothes": "a red coat"}}
    picture = {"view": "away", "who": ["Tansy"], "blocks": [1], "instant": "the pass",
               "picture": "Tansy stands on the ridge. Behind her, pine trees bend over a broken cart on the road."}
    made = comic.compose(picture, {"indoors": False, "set": "a pass", "time_of_day": "", "things": []}, {1: "Tansy looked."},
                         people=people, groups={}, facts=[], style="Ink.", world="", count=lambda t: len(t.split()),
                         limit=200)
    assert "pine trees" in made["prompt"].lower() and "Tansy" not in made["prompt"] and made["named"] == []


def test_a_front_and_centre_drawing_is_refused():
    answer = type("A", (), {"picture": "Tansy stands at the center of the hall " + "and the light falls " * 8, "who": []})
    assert any("middle" in f for f in comic._faults(answer, scene_text="", passage="", past=[], others=[]))


def test_an_empty_picture_joins_its_neighbour():
    rows = [{"scene": 0, "blocks": [1], "picture": ""}, {"scene": 0, "blocks": [2], "picture": "a"},
            {"scene": 0, "blocks": [3], "picture": " "}, {"scene": 1, "blocks": [4], "picture": "b"}]
    assert [p["blocks"] for p in comic._fold(rows)] == [[1, 2, 3], [4]]


def test_words_of_a_folded_block_are_still_lettered_beside_a_split_one():
    rows = [{"scene": 0, "blocks": [1], "picture": "a", "text": "She ran."},
            {"scene": 0, "blocks": [1], "picture": "", "text": "Then she fell."},
            {"scene": 0, "blocks": [2], "picture": ""},
            {"scene": 0, "blocks": [3, 4], "picture": "b", "caption": "Hours pass."}]
    folded = comic._fold([{**r, "view": "wide", "instant": "x", "who": []} for r in rows])
    blocks = {1: "She ran. Then she fell.", 2: "Nobody came.", 3: "Hours passed.", 4: "Many of them."}
    inp = ChapterInput("n", 1.0, blocks,
                       [Line(f"s{i}", i, "narration", t, span_id=f"n:1:b{i}") for i, t in blocks.items()], [], [])
    board = _run_script().board_for(folded, inp, contract(), [({}, {})] * 3)
    assert [[x.text for x in p.letters] for p in board.panels] == [["She ran. Then she fell.", "Nobody came."], ["Hours pass."]]


def test_a_failed_answer_draws_the_passage_and_is_asked_again():
    def fails(*_args):
        raise comic.LLMError("no answer")

    done = {}
    pictures = comic.direct(comic.beats(BLOCKS, contract()), BLOCKS, contract(), fails, done)
    assert sorted(i for p in pictures for i in p["blocks"]) == sorted(BLOCKS)
    assert not done["pictures"] and not done["scenes"]


def test_more_people_than_faces_still_get_one():
    dealt = set()
    for i in range(80):
        dealt.add(comic.casting(f"Person {i}", dealt)[0])
    assert len(dealt) == 64


def test_a_remembered_age_is_not_todays():
    blocks = {1: "When Corvin was ten years old, the mill burned."}
    assert comic.body_age("Corvin", [], blocks, range(1, 2)) == ("", "")


def test_captions_use_a_real_local_model_and_long_speech_splits(tmp_path, monkeypatch):
    run = _run_script()
    said = " ".join(["The road is long and the night is cold,"] * 6)
    inp = ChapterInput("n", 1.0, {1: said}, [Line("s", 1, "speech", said, span_id="n:1:b1")], [], [])
    board = run.board_for([{"scene": 0, "blocks": [1], "view": "wide", "picture": "x", "instant": "x", "who": []}],
                          inp, contract(), [({}, {})] * 3)
    made = run.split_balloons(board)
    texts = [x.text for x in made.panels[0].letters]
    assert len(texts) > 1 and " ".join(texts).split() == said.split()

    used = {}
    monkeypatch.setattr(run, "PatientOllama", lambda model, **k: model)
    monkeypatch.setattr(run, "ModelClient", lambda **k: used.update(k) or type("C", (), {"unload": lambda self: None})())
    monkeypatch.setattr(run.adaptation, "_known_names", lambda board, store: set())
    monkeypatch.setattr(run, "write_captions",
                        lambda board, llm, known_names: (board, [{"action": "kept_exact", "reason": "llm_error"}]))
    run.captioned(board, None, tmp_path, "local:8b")
    assert used["provider_override"] == "local:8b" and not (tmp_path / "storyboard.key").exists()


def test_the_run_letters_every_line_once_and_resumes(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("comic_pictures_test", REPO / "scripts" / "comic_pictures_run.py")
    run = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(run)
    lines = [Line(f"s{i}", i, "speech" if str(i) in contract()["speakers"] else "narration", text, span_id=f"n:1:b{i}")
             for i, text in BLOCKS.items()]
    inp = ChapterInput("n", 1.0, BLOCKS, lines, [RosterEntry("t", "Tansy"), RosterEntry("c", "Corvin")], [])
    monkeypatch.setattr(run, "load_chapter", lambda *a: inp)
    stub = Stub(who=("Tansy", "Corvin"))

    class Provider:
        def __init__(self, *a, **k):
            pass

        def complete(self, request, schema):
            value = stub(request.system, request.prompt, schema, request.temperature, 0)
            return LLMResult(value=value, model="stub", tier=None)

        def unload(self):
            pass

    class Client:
        def __init__(self, **kwargs):
            pass

        def unload(self):
            pass

    portraits = []

    def faces(casts, *, folder, **kwargs):
        portraits.extend(m["look"] for cast in casts.values() for m in cast["members"])
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "face.png").write_bytes(b"face")
        portrait = {"portrait": str(folder / "face.png"), "sha256": hashlib.sha256(b"face").hexdigest()}
        return {role: dict(cast, members=[dict(m, **portrait) for m in cast["members"]]) for role, cast in casts.items()}

    sessions, anchored = [], []

    def render(requests, backend):
        sessions.append([r["panel_id"] for r in requests])
        for r in requests:
            Path(r["output_path"]).parent.mkdir(parents=True, exist_ok=True)
            Image.new("RGB", (r["width"], r["height"]), "grey").save(r["output_path"])
            anchored.extend(_prepare_face_anchors(r.get("face_anchors", [])))
        return [], None

    monkeypatch.setattr(run, "gpu_used_mib", lambda: 0)
    monkeypatch.setattr(run, "PatientOllama", Provider)
    monkeypatch.setattr(run, "ModelClient", Client)
    monkeypatch.setattr(run, "write_captions", lambda board, llm, known_names: (board, []))
    monkeypatch.setattr(run.render_pool, "render", render)
    monkeypatch.setattr(run.adaptation, "_zimage_token_counter", lambda: lambda t: len(t.split()))
    monkeypatch.setattr(run.chapter_setup, "draw_casts", faces)
    monkeypatch.setattr("echotales.pipeline.render.anchor.detect_panel_boxes", lambda image: {"faces": None, "persons": None})

    (tmp_path / "story_contracts" / "n").mkdir(parents=True)
    (tmp_path / "story_contracts" / "n" / "ch1.json").write_text(json.dumps(contract()))
    facts = run.paths.novel_root("n", data_root=tmp_path) / "render_facts"
    facts.mkdir(parents=True)
    (facts / "ch1.json").write_text(json.dumps({"source_key": "s", "rules": []}))
    (facts.parent / "style_sheet.json").write_text(json.dumps({
        "look": {"medium": "Gouache", "line": "", "shading": "", "palette": ""},
        "period": "Bronze Age Aegean", "dress": "linen tunics", "buildings": "stone cottages",
        "objects": "", "made_from": "test",
    }))
    (tmp_path / "style.txt").write_text("Ink style.")
    argv = ["--root", str(tmp_path), "--db", str(tmp_path / "n.db"), "--novel", "n", "--chapter", "1",
            "--style-file", str(tmp_path / "style.txt"), "--out-suffix", "t"]
    run.main(argv)
    run.main(argv)

    (out,) = (run.paths.asset_dir("n", "adaptations", data_root=tmp_path) / "ch1").iterdir()
    board = json.loads((out / "storyboard.json").read_text())
    assert [x["text"] for p in board["panels"] for x in p["letters"]] == list(BLOCKS.values())
    assert len(sessions) == 1 and len(sessions[0]) == len(board["panels"])
    assert list((out / "comic").glob("*.png"))
    assert list((out / "webtoon").glob("*.png"))
    assert anchored and all(a["image_b64"] and a["prompt"].startswith("Ink style") for a in anchored)
    assert all("alone" in look for look in portraits)

    # One scene first, then the whole chapter into the same folder: the first scene's pictures are not drawn again.
    sessions.clear()
    again = [*argv[:-1], "u"]
    run.main([*again, "--only-scene", "1"])
    run.main(again)
    first, rest = sessions
    total = {r["panel_id"] for r in json.loads((out.parent / "v2_u" / "prompts.json").read_text())}
    assert first and not set(first) & set(rest) and set(first) | set(rest) == total




def _siege():
    """A lone person ringed by a crowd that shouts, with a lot of narration about the lone person."""
    blocks = {0: "Give it up, Tansy!", 1: "You will die today!", 2: "Tansy stood with her hair loose.",
              3: "The hunters surrounded her on every side.", 4: "Tansy did not move.", 5: "Tansy looked at the sky.",
              6: "I am not sorry.", 7: "Some of the hunters sneered while others held their wounds.",
              8: "Tansy breathed out.", 9: "Tansy shut her eyes."}
    story = {"novel_id": "n", "speakers": {"0": "hunters", "1": "hunters", "6": "Tansy"}, "anonymous_roles": ["hunters"],
             "scenes": [{"start": 0, "end": 9, "present_names": ["Tansy", "hunters"], "absent_names": [], "set": "a ridge",
                         "indoors": False, "time_of_day": "", "things": [], "layer": "present"}]}
    registry: dict = {}
    crowd = comic.members("hunters", blocks, 9, "", registry)
    people = {"Tansy": {"id": "tansy", "age": "woman", "look": "a round face", "clothes": "a red coat"},
              **{m["name"]: m for m in crowd}}
    looks = [(people, {"hunters": {"garment": "", "members": [m["name"] for m in crowd]}})]
    pictures = comic.shots(comic.beats(blocks, story), blocks, story, "Tansy", looks)
    return blocks, story, crowd, people, looks, pictures, registry


def test_a_surrounded_scene_shows_the_ring_the_speakers_and_not_only_the_lead():
    blocks, _, crowd, _, _, pictures, registry = _siege()
    assert len({(m["look"], m["weapon"]) for m in crowd}) == len(crowd) == 5
    assert comic.members("hunters", blocks, 9, "", registry) == crowd
    assert pictures[0]["view"] == "ring" and "closes around one small lone figure" in pictures[0]["picture"]
    shouted = next(p for p in pictures if p["blocks"] == [1])
    assert shouted["who"][0].startswith("hunters ") and "shouting" in shouted["picture"]
    assert next(p for p in pictures if 6 in p["blocks"])["who"] == ["Tansy"]
    led = ["Tansy" in p["who"] for p in pictures]
    assert sum(led) <= (len(led) + 1) // 2 and not any(all(led[i : i + 3]) for i in range(len(led) - 2))
    assert any("sneering" in p.get("picture", "") or "wound" in p.get("picture", "") for p in pictures)


def test_crowd_shots_are_drawn_as_written_and_ask_no_director():
    blocks, story, _, people, looks, pictures, _ = _siege()
    stub = Stub(who=("Tansy",))
    drawn = comic.direct(pictures, blocks, story, stub, {})
    written = [p for p in drawn if p.get("written")]
    assert written and all({k: v for k, v in p.items() if k != "letters"} in [{**q, "faults": []} for q in pictures] for p in written)
    one = next(p for p in written if p["blocks"] == [1])
    made = comic.compose(one, story["scenes"][0], blocks, people=people, groups=looks[0][1], facts=[], style="Ink.",
                         world="", count=lambda t: len(t.split()), limit=200, lead="Tansy")
    assert made["named"] == one["who"] and "Blurred" not in made["prompt"] and "Tansy" not in made["prompt"]
    listing = comic.shot_list(pictures, blocks, story["speakers"], "Tansy")
    assert listing.splitlines()[-1].startswith("lead in ")


def _ridge(blocks, speakers=None, things=()):
    """Shot plan for one outdoor scene: a lone person, a crowd of hunters."""
    story = {"novel_id": "n", "speakers": speakers or {}, "anonymous_roles": ["hunters"],
             "scenes": [{"start": min(blocks), "end": max(blocks), "present_names": ["Tansy", "hunters"],
                         "absent_names": [], "set": "a ridge", "indoors": False, "time_of_day": "",
                         "things": list(things), "layer": "present"}]}
    crowd = comic.members("hunters", blocks, max(blocks), "", {})
    people = {"Tansy": {"id": "tansy", "age": "woman", "look": "a round face", "clothes": "a red coat"},
              **{m["name"]: m for m in crowd}}
    looks = [(people, {"hunters": {"garment": "", "members": [m["name"] for m in crowd]}})]
    return story, looks, comic.shots(comic.beats(blocks, story), blocks, story, "Tansy", looks)


def _at(pictures, block):
    return next(p for p in pictures if block in p["blocks"])


def test_narration_about_one_persons_body_shows_that_person_not_the_crowd_it_mentions():
    blocks = {0: "Give it up!",
              1: "Fresh blood ran from every wound. After a while, Tansy had a red pool at her feet. "
                 "Hunters stood all about.",
              }
    _, _, pictures = _ridge(blocks, {"0": "hunters"})
    assert _at(pictures, 1)["who"] == ["Tansy"] and _at(pictures, 1)["view"] != "detail"
    _, _, pictures = _ridge({0: "Her hands shook and her eyes stayed on the dark path, wet with blood to the wrist."})
    assert (pictures[0]["who"], pictures[0]["view"]) == (["Tansy"], "detail")


def test_after_a_group_acts_the_narration_about_a_person_gets_its_own_picture():
    blocks = {0: "The hunters all took a long step back.",
              1: "By now the rock under Tansy was dark, and her face had turned very pale in the evening."}
    _, _, pictures = _ridge(blocks)
    assert [p["blocks"] for p in pictures] == [[0], [1]] and pictures[1]["who"] == ["Tansy"]


def test_a_rush_and_a_blast_are_two_action_pictures_each_with_its_own_words():
    run = _run_script()
    blocks = {0: "Give it up!",
              1: "All the hunters charged down the slope. With a deafening bang the flare burst over Tansy.",
              2: "……", 3: "A slower draw would have cost her the ridge."}
    story, looks, pictures = _ridge(blocks, {"0": "hunters"})
    charge, blast = [p for p in pictures if p.get("action")]
    assert (charge["view"], blast["view"]) == ("charge", "impact")
    assert blast["blocks"] == [1, 2] and not _at(pictures, 3).get("action")
    assert "charged down the slope" in charge["picture"] and "bang" not in charge["picture"]
    assert "one lone figure in a red coat" in blast["picture"] and "blinding" in blast["picture"]
    assert comic.BLOODIED not in blast["picture"]  # nothing in the scene wounds this person
    assert {pictures.index(charge), pictures.index(blast)} <= comic.big_moments(pictures, blocks)
    stub = Stub()
    comic.direct([charge, blast], blocks, story, stub, {})
    assert not stub.asked

    inp = ChapterInput("n", 1.0, blocks,
                       [Line(f"s{i}", i, "narration", t, span_id=f"n:1:b{i}") for i, t in blocks.items()], [], [])
    board = run.board_for(comic._fold([charge, blast]), inp, story, looks)
    assert len({p.panel_id for p in board.panels}) == 2
    said = " ".join(x.text for p in board.panels for x in p.letters)
    assert said.count("charged") == said.count("bang") == 1
    requests = run.requests_for([charge, blast], inp, story, looks, [], style="Ink.", world="", faces={},
                                count=lambda t: len(t.split()), limit=200, lead="Tansy")
    assert requests[0]["panel_id"] != requests[1]["panel_id"] and requests[0]["seed"] != requests[1]["seed"]
    assert all("face_anchors" not in r and "Nobody stands still" in r["prompt"] for r in requests)


def test_reflection_is_nobodys_face_and_the_leads_words_are_never_given_away():
    blocks = {0: "Tansy stood.", 1: "First words.", 2: "Second words.", 3: "Third words.",
              4: "To be hunted is to be alone. " + "There is no road home for such a person. " * 7, 5: "Fourth words."}
    _, _, pictures = _ridge(blocks, {str(i): "Tansy" for i in (1, 2, 3, 5)})
    assert all(p["who"] == ["Tansy"] for p in pictures if p["blocks"][0] in (1, 2, 3, 5))
    assert (_at(pictures, 4)["who"], _at(pictures, 4)["view"]) == ([], "thought")


def test_people_at_prayer_kneel_one_way_instead_of_watching():
    blocks = {0: "Tansy bowed before the shrine.", 1: "Behind her the hunters quietly followed suit."}
    _, _, pictures = _ridge(blocks)
    assert "kneeling" in _at(pictures, 1)["picture"] and "watching" not in _at(pictures, 1)["picture"]


ROAD = ("Corvin said quietly, \"You owe me.\" Tansy stood calm beside the mill wheel, one hand on the wet rope. "
        "The river ran on.")


def _answer(words, picture, who=("Tansy",), instant="the debt"):
    return type("A", (), {"words": words, "instant": instant, "picture": picture,
                          "who": [type("W", (), {"value": w}) for w in who]})


def _check(words, picture, *, passage=ROAD, others=()):
    return comic._faults(_answer(words, picture), scene_text=passage.lower(), passage=passage, past=[], others=list(others))


LONG = ("Tansy plants both boots beside the mill wheel and lets the rope run slowly through her fingers, her weight "
        "settled back on one heel while she watches the water turn under the boards.")


def test_the_words_of_the_passage_must_be_copied():
    assert _check("Tansy stood calm   beside the mill wheel", LONG) == []
    assert _check("\u201cYou owe me.\u201d", LONG) == [] == _check("(Corvin says) You owe me.", LONG)
    for words in ("Tansy laughs beside the wheel", ""):
        assert _check(words, LONG) == ["`words` is not in the passage; copy the words exactly"]


def test_an_expression_the_passage_does_not_give_is_refused():
    for extra in ("She laughs.", "She grins.", "Her eyes closed.", "She screams.", "Tears in her eyes, weeping."):
        faults = _check("The river ran on", f"{LONG} {extra}")
        assert len(faults) == 1 and faults[0].startswith("the passage has no"), extra
        assert "calm" in faults[0]
    told = "Tansy laughed and closed her eyes on the rope. The river ran on."
    assert _check("The river ran on", f"{LONG} She laughs, eyes closed.", passage=told) == []


def test_scenery_the_text_never_gave_is_refused():
    faults = _check("The river ran on", f"{LONG} A single leaf drifts from a tree over the cliff by an empty shell.")
    assert [f.split()[3] for f in faults] == ["leaf", "tree", "cliff", "shell"]


def test_an_invented_part_is_cut_and_the_rest_of_the_drawing_is_kept():
    done: dict = {}
    stub = Stub(f"{LONG} The rope sways, a cliff behind it. She laughs under a tree.")
    out = comic.direct([{"scene": 0, "blocks": [0], "view": "waist", "who": ["Tansy"]}], {0: ROAD},
                       {"scenes": [dict(contract()["scenes"][0], start=0, end=0)], "speakers": {}}, stub, done)
    assert out[0]["picture"] == f"{LONG} The rope sways." and "by" not in out[0] and len(stub.asked) == 1
    assert "tree" in next(iter(done["pictures"].values()))["refused"][0]["picture"]


def test_a_miscopied_quote_does_not_cost_the_drawing():
    def quoting(system, prompt, schema, temperature, seed):
        reply = Stub(LONG)(system, prompt, schema, temperature, seed)
        if hasattr(reply, "words"):
            reply.words = "words that are not there"
        return reply
    out = comic.direct([{"scene": 0, "blocks": [0], "view": "waist", "who": ["Tansy"]}], {0: ROAD},
                       {"scenes": [dict(contract()["scenes"][0], start=0, end=0)], "speakers": {}}, quoting, {})
    assert out[0]["picture"] == LONG and "by" not in out[0]


def test_without_a_drawing_an_idea_lends_its_words_and_a_person_shows_the_told_mood():
    idea = comic._by_code({"view": "thought"}, [0], {0: "To rule is to be alone."}, {}, [], [])
    assert idea["picture"] == ""
    recalled = comic._by_code({"view": "told"}, [0], {0: "Memories of the mill rose before her eyes."}, {}, [], [])
    assert recalled["picture"] == ""
    said = comic._by_code({"view": "face", "who": ["Tansy"]}, [0, 1],
                          {0: "\u201cI lost.\u201d", 1: "It was an outcome she had expected."}, {"0": "Tansy"}, ["Tansy"], [])
    assert said["picture"] == "Tansy, speaking, mouth open."


def test_three_bad_answers_give_a_picture_built_from_the_passage():
    blocks = {0: ROAD}
    scene = {"scenes": [dict(contract()["scenes"][0], start=0, end=0)], "speakers": {}}
    for bad in ("Tansy laughs under a tree.", "Shadows fill the air."):  # nothing left after trim, or after tidy
        done: dict = {}
        out = comic.direct([{"scene": 0, "blocks": [0], "view": "waist", "who": ["Tansy"]}], blocks, scene,
                           Stub(bad), done)
        assert out[0]["by"] == "code" and out[0]["faults"]
        assert out[0]["picture"] == "Tansy stood calm beside the mill wheel, one hand on the wet rope."
        assert next(iter(done["pictures"].values()))["by"] == "code"


def test_a_told_passage_is_asked_apart_from_the_scene():
    blocks = {0: "Years before, a clerk counted tickets in a lit bus depot."}
    scene = {"scenes": [dict(contract()["scenes"][0], start=0, end=0, set="a mill yard")], "speakers": {}}
    asked = []

    def ask(system, prompt, schema, temperature, seed):
        asked.append((system, prompt))
        assert "who" not in schema.model_fields and next(iter(schema.model_fields)) == "words"
        return schema(words="a clerk counted tickets", instant="a clerk counts",
                      picture="A tired clerk bends over a counter in the lit bus depot, thumbing through a thick stack "
                              "of tickets while a queue of travellers with bags waits behind the glass and shifts.")

    out = comic.direct([{"scene": 0, "blocks": [0], "view": "told", "who": ["Tansy"]}], blocks, scene, ask, {})
    system, prompt = asked[0]
    assert len(asked) == 1 and out[0]["who"] == [] and "by" not in out[0]
    assert system.startswith(comic._APART_SYSTEM) and "mill" not in prompt
    assert not any(k in prompt for k in ("SCENE:", "PLACE:", "IN IT:", "JUST BEFORE:"))


def test_a_group_stays_out_of_one_persons_picture():
    blocks = {0: ROAD}
    scene = {"scenes": [dict(contract()["scenes"][0], start=0, end=0, present_names=["Tansy", "the millers"])],
             "speakers": {}}
    out = comic.direct([{"scene": 0, "blocks": [0], "view": "waist", "who": ["Tansy"]}], blocks, scene,
                       Stub(f"{LONG} The millers step back from her."), {})
    assert out[0]["picture"] == LONG and out[0]["faults"] == []


def test_the_shown_examples_pass_their_own_checks():
    pairs = [(q, a, f"{q['text']} {q['things']} {q['place']}") for q, a in comic._EXAMPLES]
    pairs += [(q, a, q["text"]) for q, a in comic._APART_EXAMPLES.values()]
    for question, answer, allowed in pairs:
        made = _answer(answer["words"], comic.tidy(answer["picture"]), answer.get("who", []), answer["instant"])
        assert made.picture == answer["picture"]
        assert comic._faults(made, scene_text=allowed.lower(), passage=question["text"], past=[], others=[]) == []


def test_a_short_gpu_is_waited_for_and_the_first_error_is_kept(monkeypatch, capsys):
    run = _run_script()
    used = iter([5000, 5000, 0, 0])
    monkeypatch.setattr(run, "gpu_used_mib", lambda: next(used, 0))
    monkeypatch.setattr(run.time, "sleep", lambda s: None)
    errors = [RuntimeError("only 6.4 GiB of GPU memory is free (need 6.5)")]

    def job():
        if errors:
            raise errors.pop()
        return "drawn"

    assert run.when_gpu_free(job) == "drawn"
    assert capsys.readouterr().out.count("waiting for the GPU") == 1

    def broken():
        raise RuntimeError("bad prompt")

    with pytest.raises(RuntimeError, match="bad prompt"):
        run.when_gpu_free(broken)


def _card(value, aspect="effect"):
    return {"kind": "item", "name": "charm", "facts": [{"aspect": aspect, "value": value, "evidence": [{"chapter": 30.0}]}]}


def test_a_hostile_crowd_fights_with_the_powers_the_cards_show():
    blocks, story, plain, *_ = _siege()
    scene = story["scenes"][0]
    assert comic.hostile("hunters", scene, blocks, story["speakers"])
    meeting = dict(scene, present_names=["elders"])
    assert not comic.hostile("elders", meeting, {0: "Kill that debt, the elders said.", 9: "They drank tea."}, {"0": "elders"})
    assert [a[:2] for a in comic.powers([_card("spits green fire"), _card("a sea of fireflies")])] == [("green", "{c} flames in one hand")]
    attacks = comic.powers([_card("spits green fire"), _card("lightning that strikes twice", aspect="appearance")])
    registry: dict = {}
    crowd = comic.members("hunters", blocks, 9, "", registry, attacks=attacks)
    cast = [m for m in crowd if m["short"]]
    assert len(cast) == 3 == len({m["weapon"] for m in cast})
    assert all(registry[m["name"]]["power"]["invented"] for m in cast)
    assert [m["weapon"] for m in comic.members("hunters", blocks, 9, "", {})] == [m["weapon"] for m in plain]
    people = {"Tansy": {"id": "tansy", "age": "woman", "look": "a round face", "clothes": "a red coat"},
              **{m["name"]: m for m in crowd}}
    looks = [(people, {"hunters": {"garment": "", "members": [m["name"] for m in crowd]}})]
    charged = {**blocks, 8: "The hunters charged at her."}
    pictures = comic.shots(comic.beats(charged, story), charged, story, "Tansy", looks)
    for view in ("ring", "charge"):
        assert "flames in one hand" in next(p for p in pictures if p["view"] == view)["picture"], view
    assert "weapons swung" not in next(p for p in pictures if p["view"] == "charge")["picture"]


def test_time_going_by_is_a_quiet_picture_of_the_place():
    assert comic.time_passes("Tansy waited for six hours.") == "for six hours"
    for text in ("Three days later the snow came.", "She sat until evening came."):
        assert comic.time_passes(text)
    assert not comic.time_passes("She would wait for six hours.") and not comic.time_passes("He recalled how days passed.")
    blocks = {0: "Tansy sat on the stone.", 1: "Tansy waited for six hours.", 2: "Tansy stood."}
    story, _, pictures = _ridge(blocks)
    quiet = _at(pictures, 1)
    assert quiet["blocks"] == [1] and (quiet["view"], quiet["who"]) == ("quiet", [])
    assert quiet["written"] and quiet["caption"] == "For six hours." and "Tansy" not in quiet["picture"]
    stub = Stub()
    comic.direct([quiet], blocks, story, stub, {})
    assert stub.asked == []


@pytest.mark.parametrize("passage", ["She remembered an old woman.", "She once lived on Earth."])
def test_a_told_picture_drops_the_dark_light_and_the_period_of_the_present(passage):
    scene = {"time_of_day": "night", "indoors": True, "set": "a stone hall"}
    picture = {"blocks": [0], "view": "told", "who": [], "picture": "An old woman sells eels outside a station."}
    prompt = comic.compose(picture, scene, {0: passage}, people={}, groups={}, facts=[],
                           style="Colour comic art, fine lines, deep shadow. A dark old world.", world="Ancient setting.",
                           count=lambda s: len(s.split()), limit=200)["prompt"]
    assert prompt.startswith("Colour comic art, fine lines. A remembered moment") and "soft gold swirls" in prompt
    assert not any(word in prompt for word in ("deep shadow", "dark old world", "Ancient", "stone hall", "light,"))
    assert ("Present-day Earth" in prompt) == ("Earth" in passage)
    assert comic.time_passes("She waited for six hours. It was as if the hill burned.") == "for six hours"


def test_buildings_are_asked_for_only_where_the_scene_has_them():
    style = "Ink style. Old timber architecture with tiled roofs."
    scene = {"start": 0, "end": 1, "set": "", "indoors": False, "time_of_day": "", "things": []}
    blocks = {0: "The wind crossed the mountain.", 1: "Far below the mountain lay a village."}
    picture = {"blocks": [0], "picture": "A kite turns.", "who": [], "view": "wide"}

    def made(**changed):
        return comic.compose(picture, scene | changed, blocks, people={}, groups={}, facts=[], style=style, world="",
                             count=lambda t: len(t.split()), limit=400)["prompt"]

    assert "Open mountain land" in made() and "tiled" not in made()
    assert "tiled" in made(set="the lower village") and "timber" in made(set="a cellar", indoors=True)
    assert "tiled" not in made(set="Heron Mountain")


def test_first_members_of_different_groups_differ_and_faces_keep_the_feeling():
    groups = ["harbour guards", "river soldiers", "hill bandits", "gate guards"]
    firsts = [comic.members(g, {0: ""}, 0, "", {})[0] for g in groups]
    assert len({(m["look"].split(", ", 2)[2], m["clothes"], m["weapon"]) for m in firsts}) == len(groups)
    person = firsts[0]
    text = f"A {person['age']} with {person['look']}, in {person['clothes']}, roaring, mouth wide open."
    assert comic.feeling(text, person["name"], person["look"], alone=False) == "roaring, mouth wide open"
    assert comic.feeling("Tansy ties a knot. Orla glares at her.", "Tansy", "a long chin", alone=False) == ""


def test_only_the_clause_about_light_is_dropped():
    assert comic.tidy("She lifts the lamp, one knee on the wall, shadows behind her.") == "She lifts the lamp, one knee on the wall."
    assert comic.tidy("Shadows fill the yard, a dog beside the well. She waits.") == "She waits."


def test_an_idea_with_no_thing_in_it_is_not_drawn_and_asks_no_model():
    def never(*_):
        raise AssertionError("asked")
    story = {"speakers": {}, "scenes": [{"start": 0, "end": 1, "present_names": ["Tansy"], "absent_names": [], "things": [],
                                         "set": "", "indoors": False}]}
    rows = [{"scene": 0, "blocks": [0], "view": "side", "who": ["Tansy"], "picture": "Tansy waits.", "written": True},
            {"scene": 0, "blocks": [1], "view": "thought", "who": []}]
    made = comic.direct(rows, {0: "Tansy waited.", 1: "To rule is to be alone."}, story, never, {})
    assert [p["blocks"] for p in made] == [[0, 1]]


def test_the_lead_is_seen_differently_by_what_the_words_are_about():
    blocks = {0: "Hunters surrounded Tansy.", 1: "Give it up!", 2: "Tansy waited for six hours.",
              3: "The gray rock beneath Tansy's feet was stained red.", 4: "Never!"}
    _, _, pictures = _ridge(blocks, {"1": "hunters", "4": "hunters"})
    quiet, feet = _at(pictures, 2), _at(pictures, 3)
    assert quiet["view"] == "quiet" and "lone figure" in quiet["picture"] and "wide ring" in quiet["picture"]
    assert feet["view"] == "feet" and "rock beneath the feet" in feet["picture"]
    _, _, pictures = _ridge({0: "Tansy looked at the setting sun and laughed.", 1: "Never."}, {"1": "Tansy"})
    assert _at(pictures, 0)["view"] == "behind"
    _, _, pictures = _ridge({0: "Tansy bled from every wound. The rock beneath her feet was red."})
    assert _at(pictures, 0)["view"] != "feet"


def test_a_look_out_shows_one_back_and_words_about_the_eyes_show_the_eyes():
    _, _, pictures = _ridge({0: "Tansy looked at the setting sun and laughed.", 1: "Never."}, {"1": "Tansy"})
    out = _at(pictures, 0)
    assert out["written"] and "One person alone in a red coat" in out["picture"] and "the setting sun" in out["picture"]
    _, _, pictures = _ridge({0: "Give it up!", 1: "Tansy's expression was calm.",
                             2: "Her eyes were still as deep water and gave nothing away."}, {"0": "hunters"})
    views = [p["view"] for p in pictures if p["who"] == ["Tansy"]]
    assert "detail" not in views


def test_a_wounded_person_stays_wounded_for_the_scene_and_a_fragment_about_faces_is_not_drawn():
    scene = {"start": 0, "end": 2}
    blocks = {0: "Tansy stood there. Blood ran from her wounds.", 1: "The hunters were wounded too.", 2: "I am wounded!"}
    assert comic.hurt("Tansy", scene, blocks, {"2": "hunters"})
    assert not comic.hurt("Tansy", {"start": 1, "end": 2}, blocks, {"2": "hunters"})


def test_the_wounds_go_into_the_explosion_with_the_person():
    blocks = {0: "Tansy stood there. Blood ran from her wounds.",
              1: "With a loud bang, Tansy was engulfed in white light."}
    _, _, pictures = _ridge(blocks)
    assert f"in a red coat, {comic.BLOODIED}, was engulfed" in _at(pictures, 1)["picture"]


def test_a_crop_of_the_eyes_asks_for_no_landscape_round_it():
    story, looks, pictures = _ridge({0: "Give it up!", 1: "Her eyes were still as deep water and gave nothing away."},
                                    {"0": "hunters"})
    eyes = _at(pictures, 1)
    assert eyes["view"] == "eyes"
    made = comic.compose(eyes, story["scenes"][0] | {"set": ""}, {1: "Her eyes did not leave the mountain."},
                         people=looks[0][0], groups={}, facts=[], style="Ink.", world="",
                         count=lambda t: len(t.split()), limit=200)["prompt"]
    assert "fill the whole frame" in made and "wide sky" not in made and "below the nose" not in made


def test_a_long_run_in_one_room_moves_the_viewer_every_second_picture():
    blocks = {i: f'"Line {i}." they said.' for i in range(12)}
    speakers = {str(i): "elders" for i in blocks}

    def plan(indoors, count):
        story = {"novel_id": "n", "speakers": speakers, "anonymous_roles": ["elders"],
                 "scenes": [{"start": 0, "end": count - 1, "present_names": ["elders"], "absent_names": [],
                             "set": "a hall", "indoors": indoors, "time_of_day": "night", "things": [],
                             "layer": "present"}]}
        crowd = comic.members("elders", blocks, count - 1, "", {})
        looks = [({m["name"]: m for m in crowd}, {"elders": {"garment": "", "members": [m["name"] for m in crowd]}})]
        said = {i: blocks[i] for i in range(count)}
        pictures = comic.shots(comic.beats(said, story), said, story, "Tansy", looks)
        return story, looks, said, pictures

    story, looks, said, pictures = plan(True, 12)
    cameras = [p.get("camera", "") for p in pictures]
    assert not any(cameras[::2]) and all(cameras[1::2])
    assert "left" in cameras[1] and "right" in cameras[3] and plan(True, 12)[3] == pictures
    assert not any("height" in p.get("camera", "") for p in pictures if p["view"] == "below")
    made = comic.compose(pictures[1], story["scenes"][0], said, people=looks[0][0], groups=looks[0][1], facts=[],
                         style="Ink.", world="", count=lambda t: len(t.split()), limit=200)["prompt"]
    assert cameras[1] in made and "A hall, indoors" in made
    assert not any(p.get("camera") for p in plan(True, 6)[3] + plan(False, 12)[3])


def _hour_scene(start, end, layer="present", told="not said"):
    return {"start": start, "end": end, "layer": layer, "time_of_day": told}


def test_an_unread_hour_comes_from_the_scene_or_the_one_before_never_a_later_one():
    blocks = {0: "The caravan set out.", 1: "Dozens of lanterns shone on the slope.", 2: "They walked down the hall.",
              3: "Long ago he had been a boy.", 4: "He raised the Moonlight Charm. He had worked the entire night."}
    scenes = [_hour_scene(0, 0), _hour_scene(1, 1), _hour_scene(2, 2), _hour_scene(3, 3, "past"), _hour_scene(4, 4)]
    assert [s["time_of_day"] for s in comic.with_hours(scenes, blocks)] == ["", "night", "night", "", ""]
    assert comic.with_hours([_hour_scene(1, 1, told="dawn")], blocks)[0]["time_of_day"] == "dawn"


def test_clothes_last_until_the_text_or_another_body_changes_them():
    def look(clothes, who="mara"):
        return {"Mara": {"id": who, "clothes": clothes}}, {}

    looks = [look("white robes"), look(""), look("", "mara-young"), look("a red coat")]
    comic.keep_dressed([_hour_scene(n, n) for n in range(4)], looks)
    assert [people["Mara"]["clothes"] for people, _ in looks] == ["white robes", "white robes", "", "a red coat"]


def test_a_told_moment_is_dressed_for_its_own_world():
    style = "Fine colour comic. Old river world: long linen coats, wooden clogs. Tiled roofs."
    assert comic._period(style, "The boy learned quickly.") == "Everyone wears long linen coats, wooden clogs."
    assert comic._period(style, "He was once a clerk on Earth.").startswith("Present-day Earth")


def test_talkers_do_not_all_have_the_same_face():
    lines = ("Time flies too quickly.", "I hope the young ones do well.", "Agreed.", "We would not. We wouldn’t dare.",
             "Good night, take care.")
    assert len({comic._spoken_mood(line) for line in lines}) == len(lines)


def test_nobody_is_put_behind_a_person_who_is_alone():
    scene = {"start": 0, "end": 0, "set": "attic", "indoors": True, "time_of_day": "night", "things": []}
    picture = {"blocks": [0], "view": "full", "who": ["Mara"], "instant": "Mara waits",
               "picture": "Mara leans on the sill. Behind her, the clan head turns to the lights."}
    made = comic.compose(picture, scene, {0: "Mara waited."}, people={"Mara": {"id": "mara", "age": "woman", "look": "a round face"}},
                         groups={}, facts=[], style="Comic.", world="", count=lambda t: len(t.split()), limit=400)
    assert "leans on the sill" in made["prompt"] and "clan head" not in made["prompt"]


def _made(text, who=(), people=None, *, view="wide", passage="The rain fell.", **scene):
    base = {"start": 0, "end": 0, "set": "the lower village", "indoors": False, "time_of_day": "", "things": []}
    style = "Ink style, costume embroidery, sharp lines. Old world: wide robes, sashes. Timber houses with tiled roofs."
    return comic.compose({"blocks": [0], "picture": text, "who": list(who), "view": view}, base | scene, {0: passage},
                         people=people or {}, groups={}, facts=[], style=style, world="",
                         count=lambda t: len(t.split()), limit=400)["prompt"]


TANSY = {"Tansy": {"id": "t", "age": "a woman", "look": "a round face", "clothes": "a grey coat"}}


def test_an_empty_place_is_asked_for_without_clothes_or_faces():
    empty = _made("Small lights shine along the slope.", view="side")
    assert not re.search(r"robes|embroidery|profile", empty) and "sharp lines" in empty and "Timber" in empty
    assert "robes" in _made("Tansy waits by the well.", ["Tansy"], TANSY)
    assert "robes" in _made("Two men wait by the well.")


def test_the_one_who_leads_the_prayer_kneels_and_the_room_is_closed():
    prompt = _made("Smoke rises from the incense.", ["Tansy"], TANSY, indoors=True, set="the chapel")
    assert "Kneeling before it, turned away from us: Tansy" in prompt and "Also there" not in prompt
    assert "roof beams overhead" in prompt and "tiled roofs" not in prompt


def test_the_other_hand_needs_a_first_one():
    assert "the other" not in _made("Tansy stares ahead, the other clenched in the coat.", ["Tansy"], TANSY)
    assert "the other clenched" in _made("Tansy lifts one hand, the other clenched in the coat.", ["Tansy"], TANSY)


def test_rain_stays_outside_unless_the_text_wets_somebody():
    text = "Tansy stands by the window, rain dripping from the hair."
    assert "dripping" not in _made(text, ["Tansy"], TANSY, indoors=True)
    assert "dripping" in _made(text, ["Tansy"], TANSY, indoors=True, passage="She came in soaked.")
    assert "dripping" in _made(text, ["Tansy"], TANSY)


@pytest.mark.parametrize(("keep", "dropped", "step"), [
    ("near nameless named", "far", "static scenery clauses"),
    ("named", "far near nameless", "sentences without named people"),
    ("", "far near nameless named", "other sentences outside the instant"),
    (None, "far near nameless named", "other sentences outside the instant"),
])
def test_overlong_picture_drops_detail_in_order(keep, dropped, step):
    from echotales.core.loss_audit import loss_collector

    opening = "Tansy grips the frayed handle with both hands."
    details = {
        "near": "The floor is dusty.",
        "nameless": "A loose rope swings; a bell rings.",
        "named": "Tansy braces against the railing.",
        "far": "The walls are bare.",
    }
    action = "Corvin catches the handle before it slips away."
    picture = {"blocks": [1], "who": ["Tansy", "Corvin"], "view": "waist", "written": True,
               "instant": "Corvin catches the handle"}
    scene = contract()["scenes"][0] | {"set": ""}

    def compose(text, limit):
        return comic.compose(dict(picture, picture=text), scene, BLOCKS, people={}, groups={}, facts=[],
                             style="Ink style.", world="", count=lambda t: len(t.split()), limit=limit)

    expected = compose(" ".join([opening, *(details[key] for key in (keep or "").split()), action]), 400)["prompt"]
    full = " ".join([opening, *details.values(), action])
    limit = len(expected.split())
    with loss_collector() as events:
        if keep is None:
            with pytest.raises(ValueError, match="picture at block 1 does not fit"):
                compose(full, limit - 1)
        else:
            assert compose(full, limit)["prompt"] == expected

    event, = events
    assert event.stage == "comic.compose"
    assert event.dropped_clauses == tuple(details[key] for key in dropped.split())
    assert event.reason.endswith(step)


@pytest.mark.parametrize(("description", "positions"), [
    ("Tansy stands on the right. Corvin sits on the left.", ["right", "left"]),
    ("On the right, Tansy waits. On the left, Corvin sits.", ["right", "left"]),
    ("Tansy left quickly. Corvin sits on the left.", [None, "left"]),
    ("On the right, Tansy's bag rests on a chair. Corvin sits on the left.", [None, "left"]),
    ("Tansy stands on the right of Corvin. Corvin sits on the left.", [None, "left"]),
    ("Tansy stands on the right. Tansy stands on the left. Corvin sits on the left.", [None, "left"]),
])
def test_face_matching_uses_only_explicit_screen_positions(description, positions):
    from echotales.pipeline.render.anchor import map_faces_to_cast

    run = _run_script()
    inp = ChapterInput("n", 1.0, BLOCKS, [], [], [])
    people = {name: {"id": name, "look": "a round face", "age": "adult"}
              for name in ("Tansy", "Corvin")}
    picture = {"scene": 0, "blocks": [1], "view": "waist", "who": list(people),
               "picture": description, "written": True}
    faces = {name: {"path": f"{name}.png"} for name in people}
    request, = run.requests_for([picture], inp, contract(), [(people, {})], [], style="Ink.", world="",
                                faces=faces, count=lambda t: len(t.split()), limit=200)
    anchors = request["face_anchors"]
    assert [a["position"] for a in anchors] == positions
    left, right = (5, 5, 15, 15), (30, 5, 40, 15)
    assert map_faces_to_cast(anchors, [right, left], [(0, 0, 20, 30), (25, 0, 45, 30)]) == (
        {0: right, 1: left} if positions[0] else {})


def test_read_makes_distinct_whole_novel_sheets_and_keeps_edits(tmp_path, monkeypatch):
    from echotales.core.models import Chapter
    from echotales.core.store import Store
    from echotales.pipeline.bible.world_profile import WorldSetting
    from echotales.pipeline.storyboard import style_sheet

    script = REPO / "scripts" / "chapter_read_run.py"
    spec = importlib.util.spec_from_file_location("read_for_sheet", script)
    read = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(read)
    monkeypatch.setattr(read, "read_chapter_scenes", lambda *a, **kw: pytest.fail("contract was current"))
    novels = {
        "old": ("Bronze Age Aegean", "linen tunics", "stone cottages", "clay jars", "ochre"),
        "future": ("2040s coastal Norway", "heated parkas", "modular towers", "sensor tags", "cyan"),
    }
    db = tmp_path / "novels.db"
    with Store(db) as store:
        for novel, (_, dress, buildings, objects, _) in novels.items():
            store.add_novel(novel, novel, "synthetic", "generic")
            for number, words in [(1, "Someone waited."), (2, f"{dress}. {buildings}. {objects}.")]:
                store.add_chapter(Chapter.model_validate({
                    "novel_id": novel, "number": number, "title": "", "source_href": "",
                    "blocks": [{"index": 0, "text": words, "block_type": "PROSE"}],
                }))
        store.set_style_override("old", '{"medium": "Gouache", "palette": "ochre"}', approved_by="test")

    class FakeOllama(read.PatientOllama):
        def __init__(self, model, *, num_ctx, timeout):
            assert num_ctx == 4096

        def complete(self, request, schema):
            assert request.stage == "world_profile"
            events.append(request.stage)
            assert "[chapter 1 block 0]" in request.prompt and "[chapter 2 block 0]" in request.prompt
            period, dress, buildings, objects, palette = novels[novel]
            candidates = {quote: key for key, quote in re.findall(r"^(Q\d+): (.+)$", request.prompt, re.M)}

            def claim(value, evidence=f"{dress}."):
                return {"value": value, "evidence": [candidates[evidence]]}

            if schema is WorldSetting:
                values = {"real_world_analogue": claim(period), "dress": [claim(dress)],
                          "architecture": [claim(buildings, f"{buildings}.")],
                          "everyday_objects": [claim(objects, f"{objects}.")]}
            else:
                values = {field: claim(palette if field == "palette" else "fine ink") for field in schema.model_fields}
            return LLMResult(value=schema.model_validate(values), model="fake", tier="fake")

        def unload(self):
            events.append("unload")

    monkeypatch.setattr(read, "PatientOllama", FakeOllama)
    prompts = {}
    for novel, (period, dress, buildings, objects, palette) in novels.items():
        events = []
        monkeypatch.setattr("sys.argv", [str(script), "--db", str(db), "--novel", novel, "--chapters", "1", "--sheet-only"])
        read.main()
        assert events[:3] == ["world_profile", "world_profile", "unload"]
        path = style_sheet.sheet_path(tmp_path, novel)
        sheet = style_sheet.load(path)
        assert (sheet["period"], sheet["dress"], sheet["buildings"], sheet["objects"]) == (period, dress, buildings, objects)
        assert sheet["look"]["palette"] == palette
        picture = {"blocks": [1], "picture": "Tansy waits.", "who": ["Tansy"], "view": "waist"}
        prompt = comic.compose(picture, contract()["scenes"][0], BLOCKS, people=TANSY, groups={}, facts=[],
                               style=style_sheet.look_text(sheet), world=style_sheet.world_line(sheet),
                               dress=sheet["dress"], buildings=sheet["buildings"], count=len, limit=1000)["prompt"]
        assert all(phrase in prompt for phrase in (period, dress, buildings, palette))
        prompts[novel] = prompt
        original = path.read_text()
        path.unlink()
        events.clear()
        read.main()
        assert "world_profile" not in events and path.read_text() == original
        edited = original.replace(period, period + " (edited)")
        path.write_text(edited)
        read.main()
        assert "world_profile" not in events and path.read_text() == edited

    assert prompts["old"].startswith("Gouache, ochre.") and prompts["old"] != prompts["future"]


def test_no_sheet_or_world_stops_before_drawing(tmp_path):
    from echotales.core.store import Store
    from echotales.pipeline.storyboard import style_sheet

    path = style_sheet.sheet_path(tmp_path, "invented")
    with Store(tmp_path / "empty.db") as store, pytest.raises(SystemExit, match=re.escape(str(path))):
        style_sheet.ensure(path, store, "invented", None)
    with pytest.raises(SystemExit, match=re.escape(str(path))):
        _run_script().main(["--root", str(tmp_path), "--db", str(tmp_path / "missing.db"), "--novel", "invented",
                            "--chapter", "1", "--out-suffix", "test"])
    assert not (tmp_path / "missing.db").exists()


def test_handwritten_style_sheet(tmp_path):
    from echotales.pipeline.storyboard import style_sheet

    path = tmp_path / "style_sheet.json"
    original = '{"look": "Use painted ink.", "period": "Bronze Age Aegean"}'
    path.write_text(original)
    sheet = style_sheet.load(path)
    assert style_sheet.look_text(sheet) == "Use painted ink."
    assert sheet["dress"] == sheet["buildings"] == sheet["objects"] == ""
    assert path.read_text() == original

    path.write_text(json.dumps(dict(json.loads(original), dress=1)))
    with pytest.raises(SystemExit, match=rf"Invalid style sheet {re.escape(str(path))}: dress"):
        style_sheet.load(path)


@pytest.mark.parametrize("script", ["comic_pictures_run", "chapter_setup_run"])
def test_empty_sheet_look_requires_a_style_file(tmp_path, monkeypatch, script):
    from echotales.pipeline.storyboard import style_sheet

    spec = importlib.util.spec_from_file_location(script, REPO / "scripts" / f"{script}.py")
    run = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(run)
    path = style_sheet.sheet_path(tmp_path, "n")
    path.parent.mkdir(parents=True)
    path.write_text('{"period": "Bronze Age Aegean"}')
    override = tmp_path / "look.txt"
    override.write_text("Painted ink.")

    class ReachedStore(Exception):
        pass

    def stop_at_store(db):
        raise ReachedStore

    monkeypatch.setattr(run, "Store", stop_at_store)
    argv = ["--root", str(tmp_path), "--db", str(tmp_path / "n.db"), "--novel", "n", "--chapter", "1"]
    if script == "comic_pictures_run":
        argv += ["--out-suffix", "test"]
    monkeypatch.setattr("sys.argv", [script, *argv])
    with pytest.raises(SystemExit, match=rf"Invalid style sheet {re.escape(str(path))}: .*--style-file"):
        run.main()
    monkeypatch.setattr("sys.argv", [script, *argv, "--style-file", str(override)])
    with pytest.raises(ReachedStore):
        run.main()


@pytest.mark.parametrize("written", [False, True])
def test_period_outlasts_dress_place_and_camera(written):
    from echotales.core.loss_audit import loss_collector

    picture = {"blocks": [1], "picture": "Tansy waits.", "who": ["Tansy"], "view": "waist",
               "written": written, "camera": "Seen from the left."}
    scene = contract()["scenes"][0]
    world = "Bronze Age Aegean setting."

    def prompt(limit, **changes):
        return comic.compose(picture | changes, scene, BLOCKS, people={}, groups={}, facts=[], style="Ink.",
                             world=world, dress="linen tunics", buildings="stone cottages",
                             count=lambda text: len(text.split()), limit=limit)["prompt"]

    full = prompt(1000)
    assert all(clause in full for clause in (world, "linen tunics", "stone cottages", picture["camera"]))
    clothing = "Typical dress: linen tunics."
    with loss_collector() as events:
        small = prompt(len(full.split()) - len(clothing.split()) - 1)
    assert world in small and picture["camera"] in small
    assert "linen tunics" not in small and "stone cottages" not in small
    assert events[0].dropped_clauses[0] == clothing
    assert "stone cottages" in events[0].dropped_clauses[1]
    room, _ = comic._place(scene, BLOCKS)
    with loss_collector() as events:
        smallest = prompt(len(small.split()) - len(room.split()) - len(picture["camera"].split()) - 1)
    assert world not in smallest and events[-1].dropped_clauses[-2:] == (picture["camera"], world)


@pytest.mark.parametrize("written", [False, True])
def test_empty_place_and_eyes_keep_the_period_without_dress(written):
    scene = contract()["scenes"][0]
    for view, who, text in [("quiet", [], "Mist rises."), ("eyes", ["Tansy"], "Two eyes fill the frame.")]:
        picture = {"blocks": [1], "picture": text, "who": who, "view": view, "written": written}
        prompt = comic.compose(picture, scene, BLOCKS, people=TANSY, groups={}, facts=[], style="Ink.",
                               world="Bronze Age Aegean setting.", dress="linen tunics", buildings="stone cottages",
                               count=len, limit=1000)["prompt"]
        assert "Bronze Age Aegean setting." in prompt and "linen tunics" not in prompt and "grey coat" not in prompt
        if view == "eyes":
            assert "stone cottages" not in prompt and "Mill loft" not in prompt


@pytest.mark.parametrize("written", [False, True])
def test_explicit_style_file_preserves_the_prompt_with_a_world_line(tmp_path, written):
    style_file = tmp_path / "look.txt"
    style_file.write_text("Ink style,  fine hatching. Tiled roofs.\n")
    story = contract()
    story["scenes"][0].update(set="the village", indoors=False, time_of_day="")
    picture = {"scene": 0, "blocks": [1], "picture": "A keeper waits.", "who": ["A keeper"],
               "view": "waist", "written": written}
    inp = ChapterInput("invented", 1.0, BLOCKS, [], [], [])
    made, = _run_script().requests_for([picture], inp, story, [({}, {})], [], style=style_file.read_text().strip(),
                                       world="Bronze Age Aegean setting.", faces={}, count=len, limit=1000)
    assert made["prompt"] == (
        "Ink style,  fine hatching. Tiled roofs. Bronze Age Aegean setting. "
        "Medium shot from the waist up, three-quarter angle, one or two people fill the frame. "
        "A keeper waits. The village, outdoors. Cold slate-blue daylight and black shadow, "
        "one warm red accent, hard rim light."
    )
