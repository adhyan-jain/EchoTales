"""The six passages of story test 1, and the `text` version's pictures made by the shipped picture route."""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

_TREE = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(_TREE / p) for p in ("packages/core/src", "packages/pipeline/src", "scripts")]

from checkout_paths import data_dir  # noqa: E402

DATA = data_dir()
HERE = DATA / "scratch" / "story_test"
SCENES = {  # from SPEC.md: database, chapter, first block, last block, format
    "ri1": ("reverend-insanity", 1, 0, 16, "vertical"),
    "ri47": ("reverend-insanity", 47, 50, 90, "page"),
    "orv1": ("omniscient-readers-viewpoint", 1, 1, 54, "vertical"),
    "orv3": ("omniscient-readers-viewpoint", 3, 17, 44, "page"),
    "lotm3": ("lord-of-the-mysteries", 3, 21, 45, "page"),
    "lotm5": ("lord-of-the-mysteries", 5, 59, 101, "vertical"),
}
PICTURES = 8


def blocks_of(scene: str) -> dict[int, str]:
    novel, chapter, first, last, _ = SCENES[scene]
    db = sqlite3.connect(f"file:{DATA / 'db' / novel}.db?mode=ro", uri=True)
    try:
        (raw,) = db.execute("select blocks_json from chapter where novel_id=? and number=?", (novel, chapter)).fetchone()
    finally:
        db.close()
    return {b["index"]: b["text"] for b in json.loads(raw) if first <= b["index"] <= last}


def contract_of(scene: str) -> dict:
    """The chapter's reviewed contract where one exists, cut to the passage; else the one written for this test."""
    novel, chapter, first, last, _ = SCENES[scene]
    path = HERE / "contracts" / f"{scene}.json"
    if not path.is_file():
        path = DATA / "scratch" / "sprint" / "RI" / "story_contracts" / novel / f"ch{chapter}.json"
    contract = json.loads(path.read_text())
    contract["scenes"] = [{**s, "start": max(s["start"], first), "end": min(s["end"], last)}
                          for s in contract["scenes"] if s["start"] <= last and s["end"] >= first]
    return contract


def _words(picture: dict, blocks: dict[int, str]) -> int:
    return len(picture["text"].split()) if picture.get("text") else sum(len(blocks[i].split()) for i in picture["blocks"])


def to_eight(pictures: list[dict], blocks: dict[int, str]) -> list[dict]:
    """Exactly eight: join the neighbours with the fewest words, or split the longest at a block border."""
    out = [{**p, "beats": 1} for p in pictures]
    while len(out) > PICTURES:
        pairs = [i for i in range(len(out) - 1) if out[i]["scene"] == out[i + 1]["scene"]] or range(len(out) - 1)
        i = min(pairs, key=lambda i: _words(out[i], blocks) + _words(out[i + 1], blocks))
        a, b = out[i], out[i + 1]
        joined = {"scene": a["scene"], "blocks": list(dict.fromkeys(a["blocks"] + b["blocks"])),
                  "beats": a["beats"] + b["beats"]}
        if action := a.get("action") or b.get("action"):
            joined["action"] = action
        out[i:i + 2] = [joined]
    while len(out) < PICTURES:
        splittable = [i for i, p in enumerate(out) if len(p["blocks"]) > 1]
        if not splittable:
            raise ValueError("fewer than eight blocks: nothing left to split")
        i = max(splittable, key=lambda i: _words(out[i], blocks))
        ids = out[i]["blocks"]
        total, seen, cut = _words(out[i], blocks), 0, 1
        for cut, block in enumerate(ids[:-1], 1):  # noqa: B007, the block border nearest half of the words
            seen += len(blocks[block].split())
            if seen * 2 >= total:
                break
        out[i:i + 1] = [{**out[i], "blocks": ids[:cut]}, {**out[i], "blocks": ids[cut:]}]
    return out


def skeleton(scene: str, blocks: dict[int, str], contract: dict) -> dict:
    from echotales.pipeline.storyboard import comic

    made = comic.beats(blocks, contract)
    pictures = to_eight(made, blocks)
    for picture, view in zip(pictures, comic._views(pictures, blocks), strict=True):
        picture["view"] = view
    big = comic.big_moments(pictures, blocks)
    form = SCENES[scene][4]
    page_of = {}
    if form == "page":
        for k, members in enumerate(comic.pages([" ".join(blocks[i] for i in p["blocks"]) for p in pictures])):
            page_of.update(dict.fromkeys(members, k))
    return {"scene": scene, "version": "text", "format": form, "beats_before_merging": len(made),
            "pictures": [{"n": n + 1, "blocks": p["blocks"], "view": p["view"], "big": n in big,
                          "page": page_of.get(n), "beats": p["beats"],
                          "words": "\n".join(blocks[i] for i in p["blocks"])} for n, p in enumerate(pictures)]}


def main() -> None:
    from echotales.pipeline.storyboard import comic

    assert "EchoTales-sprint" in comic.__file__, comic.__file__
    (HERE / "plans").mkdir(parents=True, exist_ok=True)
    for scene in SCENES:
        made = skeleton(scene, blocks_of(scene), contract_of(scene))
        (HERE / "plans" / f"{scene}.text.skeleton.json").write_text(json.dumps(made, ensure_ascii=False, indent=1))
        print(f"{scene}: {made['beats_before_merging']} beats, {len(made['pictures'])} pictures")


if __name__ == "__main__":
    main()
