"""Stage 2: four tries per shot, one of three ways. Try k of a shot has the same seed in all three.

words: Z-Image from words. people: klein with the shot's character pictures. all: Z-Image with the depth guide only, then one
klein pass with the character pictures and last the place's background (SPEC.md, Change 1).
"""

from __future__ import annotations

import argparse
import base64
import io
from pathlib import Path
from typing import TYPE_CHECKING

import common

if TYPE_CHECKING:
    from PIL import Image

WAYS = ("words", "people", "all")
# Words only. ri1 1 and 7 are seen from above and the guide knows only an eye-level camera; in orv1 9 the face is
# larger than the frame, so its guide is a flat grey block.
NO_GUIDE = {("ri1", 1), ("ri1", 7), ("orv1", 9)}


def path_of(way: str, scene: str, n: int, k: int) -> Path:
    return common.HERE / "images" / way / f"{scene}_{n}_t{k}.png"


def words_prompt(data: dict, shot: dict) -> str:
    looks = [data["people"][name] for name in shot["people"]]
    setting = f"Setting: {data['places'][shot['place']]}" if shot["place"] else ""
    return common.text_of(common.STYLE, shot["draw"], *looks, setting, common.CLOSING)


def people_prompt(data: dict, shot: dict) -> str:
    looks = [f"Reference image {i} shows {data['people'][name]}" for i, name in enumerate(shot["people"], 1)]
    if not looks:
        return words_prompt(data, shot)
    setting = f"Setting: {data['places'][shot['place']]}" if shot["place"] else ""
    return common.text_of(common.STYLE, shot["draw"], *looks, "Keep each face, hair and clothing", setting,
                          common.CLOSING)


def pass_prompt(data: dict, shot: dict) -> str:
    people, place = shot["people"], shot["place"]
    looks = [f"Image {i} shows {data['people'][name]}" for i, name in enumerate(people, 2)]
    # With a background picture to follow, "keep the background" of Image 1 would contradict it.
    keep = "same composition, camera, poses" + (" and light" if place else ", light and background")
    wear = "Give its people the face, hair and clothing of the character pictures" if people else ""
    scenery = (f"Image {len(people) + 2} shows the place: take the background from it, seen from the camera of Image 1"
               if place else "")
    return common.text_of(common.STYLE, f"Image 1 is the drawing to keep: {keep}", wear, *looks, scenery,
                          shot["draw"], common.CLOSING)


def _b64(image: Image.Image) -> str:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return base64.b64encode(buffer.getvalue()).decode("ascii")


def stages(way: str, shots: list[tuple[str, dict, dict]]) -> list[tuple[str, list[dict]]]:
    """The pictures still to be drawn, in the order the models load."""
    import depth

    first, second = [], []
    for scene, data, shot in shots:
        n, people = shot["n"], shot["people"]
        for k in common.TRIES:
            final, seed = path_of(way, scene, n, k), common.seed_of(scene, n, k)
            if final.is_file():
                continue
            if way == "words":
                first.append(common.request(final, words_prompt(data, shot), seed, shot["shape"]))
            elif way == "people":
                refs = [str(common.picked(scene, name)) for name in people]
                first.append(common.request(final, people_prompt(data, shot), seed, shot["shape"], references=refs))
            else:
                # The klein pass keeps this order, which pass_prompt numbers: base, people, then the place.
                refs = [str(common.picked(scene, name)) for name in [*people, *filter(None, [shot["place"]])]]
                # Before a klein pass the Z-Image picture is only its base and is kept beside the finals.
                base = final.parent / "base" / final.name if refs else final
                if not base.is_file():
                    extra = {}
                    if shot["boxes"] and (scene, n) not in NO_GUIDE:
                        extra = {"control_image_b64": _b64(depth.guide(shot)), "control_scale": 0.65}
                    first.append(common.request(base, words_prompt(data, shot), seed, shot["shape"], **extra))
                if refs:
                    second.append(common.request(final, pass_prompt(data, shot), seed, shot["shape"],
                                                 references=[str(base), *refs]))
    if way == "people":
        return [("klein", first)]
    return [("zimage", first), ("klein", second)]


def shots_for(scene: str | None, shot: int | None) -> list[tuple[str, dict, dict]]:
    return [(s, data, x) for s in ([scene] if scene else common.SCENES) for data in [common.load(s)]
            for x in data["shots"] if shot is None or x["n"] == shot]


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--way", required=True, choices=WAYS)
    parser.add_argument("--scene", choices=common.SCENES)
    parser.add_argument("--shot", type=int)
    args = parser.parse_args(argv)
    todo = stages(args.way, shots_for(args.scene, args.shot))
    print(", ".join(f"{len(requests)} {backend}" for backend, requests in todo) + " pictures to draw", flush=True)
    common.check(todo)
    for backend, requests in todo:
        common.draw(backend, requests)


if __name__ == "__main__":
    main()
