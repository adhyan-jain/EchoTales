"""A plan and its chosen pictures into one PNG. Every word is set here, by the same code for every version."""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

import passages
from echotales.pipeline.pages.lettering import _draw_body, _font, _wrap
from PIL import Image, ImageDraw, ImageOps
from sketch import SIZES, plan_files

STRIP_W, PAGE_W, PAGE_H, GUTTER, BREAK = 800, 1200, 1700, 14, 80
GAPS = {"none": 0, "short": 60, "normal": 160, "long": 500, "huge": 1100}
INK, PAPER, BLACK = (20, 20, 20), (255, 255, 255), (8, 8, 8)
FLOOR, MARGIN = 20, 14
# How much larger than its words each balloon is, so the words stay inside the outline.
_INFLATE = {"narration": 1.0, "speech": 1.36, "thought": 1.36, "shout": 1.45, "sfx": 1.0, "title": 1.0, "plain": 1.0}
_SCALE = {"sfx": 1.8, "title": 4.0}


def _measure(letter: dict, size: int, max_w: float) -> dict:
    """The box one letter needs at a base size, and its wrapped lines."""
    kind = letter["kind"]
    scale = letter.get("scale", _SCALE.get(kind, 1.0))
    bold, px = kind in ("shout", "sfx", "title") or scale > 1, round(size * scale)
    font, infl, pad = _font(bold, px), _INFLATE[kind], px * 0.6
    text = letter["text"]
    lines = _wrap(text, font, max_w / infl - 2 * pad)
    broken = " ".join(lines).split() != text.split()  # a word wider than the box was cut by character
    w = max(font.getlength(line) for line in lines) + 2 * pad
    h = len(lines) * px * 1.2 + 2 * pad
    return {"kind": kind, "lines": lines, "px": px, "font": font, "broken": broken,
            "w": math.ceil(w * infl), "h": math.ceil(h * infl)}


def _place(letters: list[dict], size: int, width: int, height: int) -> list[tuple[dict, tuple]] | None:
    """Every letter's box at this size, or None when one leaves the picture or covers another."""
    groups: dict[str, list[dict]] = {}
    for letter in letters:
        at = letter.get("at", "center")
        share = 0.46 if at in ("left", "right") else 0.9
        groups.setdefault(at, []).append(_measure(letter, size, width * share))
    out = []
    for at, made in groups.items():
        total = sum(m["h"] for m in made) + MARGIN * (len(made) - 1)
        y = MARGIN if at == "top" else height - MARGIN - total if at == "bottom" else (height - total) // 2
        for m in made:
            x = MARGIN if at == "left" else width - MARGIN - m["w"] if at == "right" else (width - m["w"]) // 2
            box = (x, y, x + m["w"], y + m["h"])
            y += m["h"] + MARGIN
            if m["broken"] or box[0] < 0 or box[1] < 0 or box[2] > width or box[3] > height:
                return None
            if any(box[0] < b[2] and b[0] < box[2] and box[1] < b[3] and b[1] < box[3] for _, b in out):
                return None
            out.append((m, box))
    return out


def letter(image: Image.Image, letters: list[dict], base: int, *, ink=INK) -> None:
    """Balloons on `image`, shrunk together to the floor; a letter that still does not fit stops the run."""
    if not letters:
        return
    for size in range(base, FLOOR - 1, -1):
        if (placed := _place(letters, size, *image.size)) is not None:
            break
    else:
        raise ValueError(f"text does not fit a {image.size[0]}x{image.size[1]} picture at {FLOOR} px: "
                         + " | ".join(x["text"] for x in letters))
    draw = ImageDraw.Draw(image)
    for m, box in placed:
        kind, colour, stroke = m["kind"], INK, 0
        if kind == "narration":
            draw.rectangle(box, fill=(240, 237, 228), outline=INK, width=2)
        elif kind == "speech":
            draw.ellipse(box, fill=PAPER, outline=INK, width=2)
        elif kind == "thought":  # a broken oval; the shipped cloud fell apart around a wide short line
            draw.ellipse(box, fill=PAPER)
            for a in range(0, 360, 10):
                draw.arc(box, a, a + 6, fill=INK, width=3)
        elif kind == "shout":
            _draw_body(draw, kind, box, m["px"])
        elif kind == "plain":  # words on a card or in a gap
            colour = ink
        else:  # sfx and title stand on the picture itself
            stroke = max(2, m["px"] // 12)
        lh = m["px"] * 1.2
        y = (box[1] + box[3]) / 2 - len(m["lines"]) * lh / 2
        for k, line in enumerate(m["lines"]):
            x = (box[0] + box[2]) / 2 - m["font"].getlength(line) / 2
            draw.text((x, y + k * lh), line, font=m["font"], fill=colour, stroke_width=stroke, stroke_fill=PAPER)


def _panel(picture: dict, path: Path | None, width: int, height: int) -> Image.Image:
    """One picture at its final size, cropped to fill from the centre, with its words."""
    base = 30 if width > 600 else 26
    if card := picture.get("card"):
        back, ink = (BLACK, PAPER) if card == "black" else (PAPER, INK)
        image = Image.new("RGB", (width, height), back)
        words = [{**x, "kind": "plain", "at": "center", "scale": _SCALE["title"] if x["kind"] == "title" else 1.0}
                 for x in picture["letters"]]
        letter(image, words, base + 10, ink=ink)
        return image
    if path and path.is_file():
        image = ImageOps.fit(Image.open(path).convert("RGB"), (width, height))
    else:
        image = Image.new("RGB", (width, height), (150, 150, 150))
        ImageDraw.Draw(image).text((width / 2, height / 2), f"picture {picture['n']} not drawn", anchor="mm",
                                   font=_font(False, 24), fill=(60, 60, 60))
    letter(image, picture["letters"], base)
    return image


def vertical(plan: dict, images: dict[int, Path]) -> Image.Image:
    parts = []
    for picture in plan["pictures"]:
        w, h = SIZES[picture["shape"]]
        height = 500 if picture.get("card") else round(STRIP_W * h / w)
        parts.append(_panel(picture, images.get(picture["n"]), STRIP_W, height))
        gap, text = GAPS[picture.get("gap_after", "none")], picture.get("gap_text", "")
        black = picture.get("gap_color") == "black"
        if text:
            words = [{"kind": "plain", "text": text, "at": "center"}]
            gap = max(gap, _measure(words[0], 30, STRIP_W * 0.9)["h"] + 2 * MARGIN)
        if gap:
            space = Image.new("RGB", (STRIP_W, gap), BLACK if black else PAPER)
            if text:
                letter(space, words, 30, ink=PAPER if black else INK)
            parts.append(space)
    out = Image.new("RGB", (STRIP_W, sum(p.height for p in parts)), PAPER)
    y = 0
    for part in parts:
        out.paste(part, (0, y))
        y += part.height
    return out


def _spans(total: int, weights: list[float]) -> list[tuple[int, int]]:
    """(start, length) for each share of `total`, with a gutter before, between and after."""
    room, at, out = total - GUTTER * (len(weights) + 1), GUTTER, []
    for k in range(len(weights)):
        end = GUTTER * (k + 1) + round(room * sum(weights[:k + 1]) / sum(weights))
        out.append((at, end - at))
        at = end + GUTTER
    return out


def paged(plan: dict, images: dict[int, Path]) -> Image.Image:
    by_n = {p["n"]: p for p in plan["pictures"]}
    out = Image.new("RGB", (PAGE_W, len(plan["pages"]) * (PAGE_H + BREAK) - BREAK), (70, 70, 74))
    for number, page in enumerate(plan["pages"]):
        sheet = Image.new("RGB", (PAGE_W, PAGE_H), BLACK if page["gutter"] == "black" else PAPER)
        rows = page["rows"]
        for row, (y, h) in zip(rows, _spans(PAGE_H, [r["height"] for r in rows]), strict=True):
            for cell, (x, w) in zip(row["cells"], _spans(PAGE_W, [c["width"] for c in row["cells"]]), strict=True):
                sheet.paste(_panel(by_n[cell["n"]], images.get(cell["n"]), w, h), (x, y))
        out.paste(sheet, (0, number * (PAGE_H + BREAK)))
    return out


def compose(plan: dict, images: dict[int, Path]) -> Image.Image:
    return (paged if plan["format"] == "page" else vertical)(plan, images)


def images_of(plan: dict) -> dict[int, Path]:
    """The chosen try of each picture: picks.json is {"scene.version": {"n": try}}, the first try by default."""
    name, path = f"{plan['scene']}.{plan['version']}", passages.HERE / "picks.json"
    picks = json.loads(path.read_text()).get(name, {}) if path.is_file() else {}
    return {p["n"]: passages.HERE / "images" / name / f"p{p['n']}_t{picks.get(str(p['n']), 1)}.png"
            for p in plan["pictures"]}


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plans", nargs="*", help="scene.version; default: every plan")
    parser.add_argument("--out", type=Path, help="folder, default composed/")
    args = parser.parse_args(argv)
    folder = args.out or passages.HERE / "composed"
    folder.mkdir(parents=True, exist_ok=True)
    failed = []
    for path in plan_files(args.plans):
        plan = json.loads(path.read_text())
        target = folder / f"{path.stem}.png"
        try:
            compose(plan, images_of(plan)).save(target)
        except ValueError as exc:
            target.unlink(missing_ok=True)  # an older picture must not be judged in its place
            failed.append(f"{path.stem}: {exc}")
            continue
        missing = sum(not p.is_file() for n, p in images_of(plan).items()
                      if not plan["pictures"][[q["n"] for q in plan["pictures"]].index(n)].get("card"))
        print(f"{target}  ({missing} pictures not drawn)")
    if failed:
        raise SystemExit("not composed:\n" + "\n".join(failed))


if __name__ == "__main__":
    main()
