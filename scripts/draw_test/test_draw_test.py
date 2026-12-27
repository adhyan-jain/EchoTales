"""Drawing test harness. All text here is invented; no model is loaded."""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import common
import depth
import draw
import numpy as np
import pick as picker
import refs
from PIL import Image

BOX = {"who": "A", "box": [0.3, 0.2, 0.7, 0.9], "facing": "viewer", "pose": "standing"}


def shot(n, people=(), place=None, boxes=()):
    return {"n": n, "draw": "A keeper lifts a lantern", "shape": "square", "must": ["lantern"], "feel": "calm",
            "people": list(people), "place": place, "boxes": list(boxes)}


@pytest.fixture(autouse=True)
def here(tmp_path, monkeypatch):
    monkeypatch.setattr(common, "HERE", tmp_path)
    data = {"people": {"A": "a tall keeper"}, "places": {"yard": "a stone yard"},
            "shots": [shot(1, ["A"], None, [BOX]), shot(2, place="yard"), shot(3, ["A"], "yard", [BOX])]}
    for scene in common.SCENES:
        (tmp_path / f"{scene}.json").write_text(json.dumps(data))
    return tmp_path


def picture(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (64, 64), "grey").save(path)


def pick(here):
    for name in ("A", "yard"):
        picture(common.ref_path("ri1", name, 2))
    (here / "refs" / "picks.json").write_text(json.dumps({"ri1": {"A": 2, "yard": 2}}))


def seeds(stages):
    return {Path(r["output_path"]).name: r["seed"] for _, requests in stages for r in requests}


def test_try_k_has_one_seed_in_all_three_ways(here):
    pick(here)
    shots = draw.shots_for("ri1", 1)
    words, people, everything = (seeds(draw.stages(way, shots)) for way in draw.WAYS)
    assert words == people == everything
    assert len(set(words.values())) == 4


def test_existing_pictures_are_skipped(here):
    for k in common.TRIES:
        picture(draw.path_of("words", "ri1", 1, k))
    picture(draw.path_of("words", "ri1", 2, 1))
    (_, requests), _ = draw.stages("words", draw.shots_for("ri1", None))
    assert [r["panel_id"] for r in requests[:3]] == [f"images/words/ri1_2_t{k}.png" for k in (2, 3, 4)]
    assert len(requests) == 7
    picture(common.ref_path("ri1", "A", 1))
    assert sum(len(r) for _, r in refs.stages()) == 2 * 2 * 4 - 1


@pytest.mark.parametrize("way", ["people", "all"])
def test_missing_pick_stops_and_names_the_file(way):
    with pytest.raises(SystemExit, match=r"no pick for ri1 A: .*picks\.json"):
        draw.stages(way, draw.shots_for("ri1", 1))
    assert draw.stages("words", draw.shots_for("ri1", 1))


@pytest.fixture
def plans(here, monkeypatch):
    """Twenty-four invented shots, with stand-ins for reference pictures."""
    monkeypatch.setattr(common, "picked", lambda scene, name: Path(f"/picks/{scene}/{name}.png"))
    for scene in common.SCENES:
        data = {"people": {"A": "a tall keeper", "B": "a short guard"}, "places": {"yard": "a stone yard"},
                "shots": [shot(n, ["A"], "yard", [BOX]) for n in range(1, 13)]}
        if scene == "ri1":
            data["shots"][6] = shot(7, place="yard", boxes=[BOX])
        else:
            data["shots"][6] = shot(7)
            data["shots"][7] = shot(8, ["A", "B"], "yard", [BOX, BOX | {"who": "B"}])
        (here / f"{scene}.json").write_text(json.dumps(data))
    return draw.shots_for(None, None)

def by_shot(plans, scene, n):
    (_, zimage), (_, klein) = draw.stages("all", [s for s in plans if s[0] == scene and s[2]["n"] == n])
    return next(s[2] for s in plans if s[0] == scene and s[2]["n"] == n), zimage, klein


def test_all_way_draws_every_shot(plans):
    (_, zimage), (_, klein) = draw.stages("all", plans)
    assert len(plans) == 24 and len(zimage) == 96
    assert len(klein) == 4 * sum(bool(x["people"] or x["place"]) for _, _, x in plans)
    assert not any("location_plate_b64" in r for r in zimage)


def test_no_guide_shots_start_from_words_and_others_keep_the_guide(plans):
    for scene, _, x in plans:
        _, zimage, _ = by_shot(plans, scene, x["n"])
        guided = bool(x["boxes"]) and (scene, x["n"]) not in {("ri1", 1), ("ri1", 7), ("orv1", 9)}
        assert all(("control_image_b64" in r) == guided for r in zimage)
        assert all(r.get("control_scale") == (0.65 if guided else None) for r in zimage)


def test_place_without_people(plans):
    x, zimage, klein = by_shot(plans, "ri1", 7)
    assert klein[0]["references"] == [zimage[0]["output_path"], f"/picks/ri1/{x['place']}.png"]
    assert "Image 2 shows the place" in klein[0]["prompt"]
    assert "character pictures" not in klein[0]["prompt"] and "Image 3" not in klein[0]["prompt"]


def test_two_people_and_a_place(plans):
    x, zimage, klein = by_shot(plans, "orv1", 8)
    names = [*x["people"], x["place"]]
    assert klein[0]["references"] == [zimage[0]["output_path"], *(f"/picks/orv1/{n}.png" for n in names)]
    prompt = klein[0]["prompt"]
    at = [prompt.index(f"Image {i} ") for i in (1, 2, 3, 4)]
    assert at == sorted(at) and "Image 4 shows the place" in prompt and "Image 5" not in prompt


def test_no_people_and_no_place_is_finished_by_zimage(plans, here):
    _, zimage, klein = by_shot(plans, "orv1", 7)
    assert klein == [] and [r["output_path"] for r in zimage] == [
        str(draw.path_of("all", "orv1", 7, k)) for k in common.TRIES]


@pytest.mark.parametrize("box", [[0.3, 0.2, 0.7, 0.9], [0.45, 0.45, 0.55, 0.57], [0.3, -1.5, 0.7, 0.8]])
def test_full_figure_guide_fills_its_box(box):
    image = np.asarray(depth.guide(shot(1, boxes=[BOX | {"box": box}])))[..., 0]
    rows, cols = np.nonzero(image > 90)
    size = image.shape[0]
    assert abs(rows.min() / size - max(0, box[1])) < 0.02 and abs(rows.max() / size - box[3]) < 0.02
    assert abs((cols.min() + cols.max()) / 2 / size - (box[0] + box[2]) / 2) < 0.02


def test_finals_are_blind_and_resume(here):
    review = picker.Picker("finals")
    order = [(row.group, row.number) for row in review.rows]
    assert order == [(row.group, row.number) for row in picker.Picker("finals").rows]
    assert order != [(way, f"{scene}_{x['n']}") for scene, _, x in draw.shots_for(None, None) for way in draw.WAYS]

    first, second = review.rows[:2]
    for row in (first, second):
        for path in row.images.values():
            picture(path)
    second.images[4].unlink()
    row, drawn = next(review.pending())
    assert row == first and list(drawn) == [1, 2, 3, 4]
    page = picker.page_for(row, dict.fromkeys(drawn, "opaque"), "token", review.mode, 1)
    assert "Must — lantern" in page and "Feel — calm" in page
    assert all(f'id="key-{key}"' in page for key in ("1", "2", "3", "4", "n"))
    assert not any(f"/{name}/" in page or f'"{name}"' in page for name in draw.WAYS)
    assert not any(scene in page for scene in common.SCENES)
    review.save(row, drawn, 0)
    assert json.loads((here / "final_picks.json").read_text()) == {row.group: {row.number: 0}}
    assert list(picker.Picker("finals").pending()) == []
    picture(second.images[4])
    assert next(picker.Picker("finals").pending())[0] == second


def test_finals_tally_counts_only_usable_shots(plans, capsys):
    review = picker.Picker("finals")
    picks = {"words": {row.number: 2 for row in review.rows if row.group == "words"}}
    rejected = list(picks["words"])[:3]
    for number in rejected:
        picks["words"][number] = 0
    picks["people"] = {rejected[0]: 3, rejected[1]: 0, "unknown": 1}
    review.picks.write_text(json.dumps(picks))
    picker.main(["finals", "--tally"])
    assert capsys.readouterr().out.splitlines() == ["words: 21/24", "people: 1/24", "all: 0/24", "fail"]

    picks["words"][rejected[0]] = 4
    review.picks.write_text(json.dumps(picks))
    picker.main(["finals", "--tally"])
    assert capsys.readouterr().out.splitlines() == ["words: 22/24", "people: 1/24", "all: 0/24", "pass"]
