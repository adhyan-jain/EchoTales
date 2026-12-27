"""Story test harness. All text here is invented."""

import json
import re
import sys
from http.client import HTTPResponse
from io import BytesIO
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import director
import layout
import passages
import pick
import sketch
import viewer
from PIL import Image

BLOCKS = {i: f"The keeper carried lantern number {i} across the silent courtyard." for i in range(20)}


@pytest.fixture(autouse=True)
def here(tmp_path, monkeypatch):
    monkeypatch.setattr(passages, "HERE", tmp_path)
    for folder in ("plans", "composed"):
        (tmp_path / folder).mkdir()
    return tmp_path


@pytest.mark.parametrize("count", [3, 8, 20])
def test_eight_pictures_keep_every_block_once_in_order(count):
    size = 20 // count
    made = [{"scene": 0 if i < count // 2 else 1, "blocks": list(range(i * size, (i + 1) * size))} for i in range(count)]
    out = passages.to_eight(made, BLOCKS)
    assert len(out) == 8
    assert [b for p in out for b in p["blocks"]] == [b for p in made for b in p["blocks"]]


def fake_ask(bad_draw=False):
    def ask(system, prompt, schema, seed):
        fields = schema.model_fields
        if "moments" in fields:
            made = {"moments": [{"blocks": [i], "what": "keeper carries a lantern"} for i in range(9)]}
        elif "question" in fields:
            made = {"question": "Who knocked?"}
        elif "moment" in fields:
            made = {"moment": 2}
        elif "order" in fields:
            made = {"order": [1, 1, 1, 99]}
        elif "pattern" in fields:
            k = (seed - 500) // 10
            made = {"pattern": "words_on_black" if k == 8 else "eyes", "size": "huge" if k == 1 else "small",
                    "pause_after": "long"}
        else:
            made = {"draw": "" if bad_draw else "The keeper lifts a lantern.", "people": ["Keeper"],
                    "letters": [{"kind": "narration", "text": "The silent courtyard.", "at": "top"}]}
        return schema.model_validate(made).model_dump()

    return ask


LATER = {"people": {"Keeper": "an old man in a grey coat"}, "later": ["The gate opens."]}


def test_director_plan_and_its_checks():
    plan = director.run("ri47", fake_ask(), LATER, BLOCKS)
    first, last = plan["pictures"][0], plan["pictures"][-1]
    assert len(plan["pictures"]) == 8 and first["shape"] == "strip" and first["gap_after"] == "long"
    assert (last["card"], last["draw"], last["people"]) == ("black", "", [])
    assert plan["order"] == [1, 1, 2, 3, 4, 5, 6, 7]  # bad order: one repeat kept, the rest filled
    assert plan["faults"] == ["order: not 8 valid moment numbers"]
    rows = plan["pages"][0]["rows"]
    assert rows[0] == {"height": 1.6, "cells": [{"n": 1, "width": 1.0}]}
    assert [c["width"] for c in rows[1]["cells"]] == [0.7, 0.7]
    assert sorted(c["n"] for p in plan["pages"] for r in p["rows"] for c in r["cells"]) == list(range(1, 9))


def test_director_records_a_fault_it_cannot_fix():
    plan = director.run("ri1", fake_ask(bad_draw=True), LATER, BLOCKS)
    assert "drawing 1: empty drawing sentence" in plan["faults"] and "pages" not in plan
    known = {"silent", "courtyard"}
    assert director._letter_fault([{"text": "The dragon devoured everything"}], known)
    assert not director._letter_fault([{"text": "A silent courtyard"}], known)


def test_director_size_changes_the_shape_in_vertical_only():
    def shapes(scene):
        return [(p["size"], p["shape"]) for p in director.run(scene, fake_ask(), LATER, BLOCKS)["pictures"]]

    assert shapes("ri1")[:2] == [("huge", "tall"), ("small", "strip")]
    assert shapes("ri1")[-1] == ("small", "wide")  # a word card keeps its shape
    assert shapes("ri47")[0] == ("huge", "strip")


def picture(n, shape="square", text="Wait here.", card=None, gap="short", gap_text=""):
    return {"n": n, "shape": shape, "card": card, "draw": "A door.", "people": [], "view": "face", "gap_after": gap,
            "gap_color": "black", "gap_text": gap_text, "letters": [{"kind": "speech", "text": text, "at": "top"}]}


def test_layout_sizes_and_no_overflow():
    pictures = [picture(1, "wide"), picture(2, "tall", gap="none"), picture(3, card="black", gap="none")]
    out = layout.compose({"format": "vertical", "pictures": pictures}, {})
    assert out.size == (800, round(800 * 704 / 1216) + 60 + round(800 * 1216 / 832) + 500)
    pages = director.pages_of([{"n": n, "small": False} for n in range(1, 9)], {1})
    plan = {"format": "page", "pictures": [picture(n) for n in range(1, 9)], "pages": pages}
    assert layout.compose(plan, {}).size == (1200, 1700 * 2 + 80)
    with pytest.raises(ValueError, match="does not fit"):
        layout.letter(Image.new("RGB", (300, 120)), [{"kind": "speech", "text": "knock " * 60, "at": "top"}], 30)


def test_prompt_is_built_and_an_over_long_one_stops():
    plan = {"scene": "ri1", "version": "best", "people": LATER["people"],
            "pictures": [{**picture(1), "people": ["Keeper"]}, picture(2, card="white")]}
    made = sketch.requests_for(plan, 1, None, len, 10_000)
    assert len(made) == 1 and "old man" in made[0]["prompt"] and "Keeper" not in made[0]["prompt"]
    with pytest.raises(SystemExit):
        sketch.requests_for(plan, 1, None, len, 10)


def test_redraw_jobs_skip_picks_rejections_and_drawn_tries(here):
    for scene in ("invented", "another"):
        plan = {"scene": scene, "version": "text", "people": {}, "pictures": [picture(n) for n in (1, 2, 3, 4)]}
        (here / "plans" / f"{scene}.text.json").write_text(json.dumps(plan))
    (here / "redraws.json").write_text(json.dumps({
        "invented.text": {"1": [1], "2": [1, 3], "3": [2]}, "another.text": {"1": [1]},
    }))
    (here / "picks.json").write_text(json.dumps({"invented.text": {"1": 2}}))
    images = here / "images" / "invented.text"
    images.mkdir(parents=True)
    (images / "p2_t2.png").touch()
    (images / "p3_t3.png").touch()

    made = [r["panel_id"] for plan, attempt, n in sketch.redraw_jobs()
            for r in sketch.requests_for(plan, attempt, n, len, 10_000)]
    assert made == ["invented.text-p3-t1", "another.text-p1-t2", "another.text-p1-t3",
                    "invented.text-p2-t4", "invented.text-p3-t4", "another.text-p1-t4"]


@pytest.mark.parametrize("extra", [["invented.text"], ["--only", "invented.text:1"], ["--try", "1"]])
def test_redraws_rejects_other_selection_flags(extra, capsys):
    with pytest.raises(SystemExit) as error:
        sketch.main(["--redraws", *extra])
    assert error.value.code == 2
    assert "--redraws cannot be combined" in capsys.readouterr().err


def test_redraws_requires_a_redraw_file():
    with pytest.raises(SystemExit, match=r"missing .*redraws\.json"):
        sketch.main(["--redraws"])


def _request(handler, path, data=b""):
    # Exercise the actual HTTP handler without opening a listening socket.
    class Connection:
        def __init__(self, data):
            self.data, self.sent = data, b""

        def makefile(self, *args):
            return BytesIO(self.data)

        def sendall(self, data):
            self.sent += data

    method = "POST" if data else "GET"
    wire = Connection(f"{method} {path} HTTP/1.0\r\nContent-Length: {len(data)}\r\n\r\n".encode() + data)
    handler(wire, ("127.0.0.1", 0), None)
    with HTTPResponse(Connection(wire.sent)) as response:
        response.begin()
        return response.status, str(response.headers), response.read()


def test_viewer_hides_versions_and_resumes(here):
    for version in ("text", "director", "best"):
        Image.new("RGB", (8, 8)).save(here / "composed" / f"ri1.{version}.png")

    def call(path, body=None):
        status, headers, response = _request(viewer.Handler, path, json.dumps(body).encode() if body else b"")
        assert status == 200
        return headers, response

    page = call("/")[1].decode()
    head, raw = call("/start", {"name": "Ada"})
    trials = json.loads(raw)["trials"]
    assert len(trials) == 3 and all(t["side"] is None for t in trials)
    image_head, _ = call(trials[0]["left"])
    for seen in (raw.decode(), head, image_head):
        assert not any(word in seen.replace("text/plain", "") for word in ("director", "best", '"text', "ri1"))
    assert not any(word in page for word in ("director", "best", "ri1"))
    call("/pick", {"name": "Ada", "trial": 0, "side": 1, "why": "tense", "seconds": 4})
    again = json.loads(call("/start", {"name": "ada"})[1])["trials"]
    assert (again[0]["side"], again[0]["why"], again[1]["side"]) == (1, "tense", None)
    assert "text/best" in viewer.tally() and " 1" in viewer.tally()


def test_sketch_picker_hides_names_shuffles_and_resumes(here, monkeypatch):
    monkeypatch.setattr(passages, "SCENES", {"invented": ()})
    names = ("invented.text", "invented.director", "invented.best")
    for name in names:
        (here / "plans" / f"{name}.json").write_text(json.dumps({"pictures": [picture(1), picture(2, card="black")]}))
        folder = here / "images" / name
        folder.mkdir(parents=True)
        for k in (1, 2, 3):
            Image.new("RGB", (8, 8), (k, 0, 0)).save(folder / f"p1_t{k}.png")

    review = pick.Picker("sketches")
    order = [row.group for row in review.rows]
    assert order != list(names) and set(order) == set(names)
    assert review.rows == pick.Picker("sketches").rows
    first, second, third = review.rows
    plan = {"scene": "invented", "version": first.group.split(".")[1], "pictures": [picture(1)]}
    handler = pick.handler(review)

    def call(path, data=b""):
        status, headers, response = _request(handler, path, data)
        assert status == (303 if data else 200)
        return headers, response

    page = call("/")[1].decode()
    assert "A door." in page and "None, redraw" in page
    urls = re.findall(r'src="(/img/[a-f0-9]+\.png)"', page)
    assert len(set(urls)) == 3
    assert "invented" not in page
    for url, path in zip(urls, first.drawn().values(), strict=True):
        headers, image = call(url)
        assert "invented" not in headers and image == path.read_bytes()
    action = re.search(r'action="([^"]+)"', page)[1]
    call(action, b"choice=2")
    assert layout.images_of(plan)[1] == first.images[2]
    page = call("/")[1].decode()
    action = re.search(r'action="([^"]+)"', page)[1]
    call(action, b"choice=0")

    assert json.loads(review.picks.read_text()) == {first.group: {"1": 2}}
    assert json.loads(review.redraws.read_text()) == {second.group: {"1": [1, 2, 3]}}
    assert [row for row, _ in pick.Picker("sketches").pending()] == [third]


def test_sketch_redraw_commands_stop_at_four(here, monkeypatch, capsys):
    monkeypatch.setattr(passages, "SCENES", {"invented": ()})
    (here / "plans" / "invented.text.json").write_text(json.dumps({"pictures": [picture(1)]}))
    review = pick.Picker("sketches")
    row = review.rows[0]
    row.images[1].parent.mkdir(parents=True)
    row.images[1].touch()
    row.images[3].touch()
    review.save(row, row.drawn(), 0)
    pick.main(["sketches", "--redraws"])
    assert capsys.readouterr().out.split() == [pick.PYTHON, "scripts/story_test/sketch.py", "--only",
                                              "invented.text:1", "--try", "2"]
    assert not review.picks.exists()
    row.images[2].touch()
    assert list(pick.redraw_commands(review)) == []
    assert next(pick.Picker("sketches").pending()) == (row, row.drawn())
    review.save(row, row.drawn(), 0)
    assert next(pick.redraw_commands(review)).endswith("--try 4")
    row.images[4].touch()
    review.save(row, row.drawn(), 0)
    assert list(pick.redraw_commands(review)) == []
    assert list(review.pending()) == []
