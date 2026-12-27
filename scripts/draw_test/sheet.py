"""Stage 3: one PNG per shot, the three ways as rows and the four tries as columns, the `must` list above."""

from __future__ import annotations

import textwrap

import common
import draw
from PIL import Image, ImageDraw, ImageFont

_CELL, _LEFT = 420, 90


def sheet(scene: str, shot: dict) -> Image.Image:
    font = ImageFont.load_default(size=22)
    head = textwrap.wrap(f"{scene} shot {shot['n']}: {shot['draw']}", 130)
    head += textwrap.wrap("MUST: " + " | ".join(shot["must"]) + f"   FEEL: {shot['feel']}", 130)
    top = 30 * len(head) + 20
    out = Image.new("RGB", (_LEFT + _CELL * len(common.TRIES), top + _CELL * len(draw.WAYS)), "white")
    pen = ImageDraw.Draw(out)
    for i, line in enumerate(head):
        pen.text((10, 10 + 30 * i), line, fill="black", font=font)
    for row, way in enumerate(draw.WAYS):
        y = top + _CELL * row
        pen.text((10, y + _CELL // 2), way, fill="black", font=font)
        for col, k in enumerate(common.TRIES):
            x, path = _LEFT + _CELL * col, draw.path_of(way, scene, shot["n"], k)
            if not path.is_file():
                pen.text((x + 20, y + _CELL // 2), f"t{k}: not drawn", fill="grey", font=font)
                continue
            picture = Image.open(path).convert("RGB")
            picture.thumbnail((_CELL - 8, _CELL - 8))
            out.paste(picture, (x + (_CELL - picture.width) // 2, y + (_CELL - picture.height) // 2))
    return out


def main() -> None:
    made = 0
    for scene, _, shot in draw.shots_for(None, None):
        target = common.HERE / "sheets" / f"{scene}_{shot['n']}.png"
        pictures = [p for way in draw.WAYS for k in common.TRIES
                    if (p := draw.path_of(way, scene, shot["n"], k)).is_file()]
        # A sheet made before every way was drawn must not be kept once newer pictures exist.
        if target.is_file() and all(p.stat().st_mtime <= target.stat().st_mtime for p in pictures):
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        sheet(scene, shot).save(target)
        made += 1
    print(f"{made} sheets written to {common.HERE / 'sheets'}")


if __name__ == "__main__":
    main()
