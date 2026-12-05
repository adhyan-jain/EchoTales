"""Part I: two black-and-white manga pages from the RI s1 keyframes (diagnostic, no pipeline code edited).

Right-to-left panel layout engine (pure functions, tested in `test_manga_pages.py`), the existing screentone conversion
(`echotales.pipeline.pages.bwlook.to_manga_bw`, called not edited), and speech or thought bubbles from the gold utterances of
`data/gold/breakdowns/ri_ch01_s1.json`. Lettering is short excerpts only (at most `MAX_WORDS` words per bubble, ellipsis when cut),
never the full novel line.

  python -m scripts.diagnostic.manga_pages build     # pages -> data/diagnostic/I_manga/page_N.png + timings
  python -m scripts.diagnostic.manga_pages sheet     # downscaled contact sheet (< 300 KB) -> data/diagnostic/I_manga_sheet.png
Run from the repo root. CPU only apart from the optional face detector (run after any GPU job has finished).
"""

from __future__ import annotations

import argparse
import json
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

Rect = tuple[int, int, int, int]
ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "data" / "diagnostic" / "I_manga"
ESCR = ROOT / "data" / "scratch" / "diagnostic" / "E"
GOLD = ROOT / "data" / "gold" / "breakdowns" / "ri_ch01_s1.json"
FONT = ROOT / "packages/pipeline/src/echotales/pipeline/pages/fonts/LiberationSans-Bold.ttf"

PAGE_W, PAGE_H = 1100, 1600
MARGIN, GUTTER, BORDER = 60, 22, 7
MAX_WORDS = 9

# (row height weight, [column weights left to right]) per panel count. Why fixed templates: a manga page is a handful of
# row-based layouts; every template here reads right to left within a row and top to bottom across rows.
TEMPLATES: dict[int, list[tuple[float, list[float]]]] = {
    4: [(1.0, [1, 1]), (1.35, [1]), (1.0, [1])],
    5: [(1.0, [1, 1.25]), (1.25, [1]), (1.0, [1, 1])],
    6: [(1.0, [1, 1]), (1.1, [1, 1.35]), (1.0, [1, 1])],
}


def page_layout(n: int, page: tuple[int, int] = (PAGE_W, PAGE_H), margin: int = MARGIN, gutter: int = GUTTER,
                templates: dict[int, list[tuple[float, list[float]]]] | None = None) -> list[Rect]:
    """Panel rectangles in READING order (right to left within a row, rows top to bottom) for `n` panels (pure).

    Integer widths take the rounding remainder on the last cell so every gutter is exactly `gutter` pixels."""
    rows = (templates or TEMPLATES)[n]
    w, h = page
    avail_h = h - 2 * margin - (len(rows) - 1) * gutter
    heights = _split(avail_h, [r[0] for r in rows])
    out: list[Rect] = []
    y = margin
    for (_, cols), rh in zip(rows, heights, strict=True):
        widths = _split(w - 2 * margin - (len(cols) - 1) * gutter, cols)
        x = margin
        row: list[Rect] = []
        for cw in widths:
            row.append((x, y, x + cw, y + rh))
            x += cw + gutter
        out.extend(sorted(row, key=lambda r: -r[0]))  # rightmost panel is read first
        y += rh + gutter
    return out


def _split(total: int, weights: list[float]) -> list[int]:
    s = sum(weights)
    parts = [int(total * w / s) for w in weights]
    parts[-1] += total - sum(parts)
    return parts


def cover_crop_box(src: tuple[int, int], dst: tuple[int, int], fx: float = 0.5, fy: float = 0.4) -> tuple[int, int, int, int]:
    """Crop box of the source that fills a `dst`-aspect panel, centred on focus (fx, fy) in 0..1, clamped inside the source (pure).

    Why fy defaults to 0.4: every keyframe of this scene has the face in the upper half, so a centred crop of a portrait
    image into a wide panel would cut at the chin."""
    sw, sh = src
    dw, dh = dst
    if sw * dh >= dw * sh:  # source is wider than the panel: crop width
        cw, ch = round(sh * dw / dh), sh
    else:
        cw, ch = sw, round(sw * dh / dw)
    x0 = min(max(round(fx * sw - cw / 2), 0), sw - cw)
    y0 = min(max(round(fy * sh - ch / 2), 0), sh - ch)
    return x0, y0, x0 + cw, y0 + ch


def map_point(pt: tuple[float, float], crop: tuple[int, int, int, int], panel: Rect) -> tuple[int, int]:
    """Source-image point to page coordinates for a panel filled from `crop`, clamped to the panel (pure)."""
    cx0, cy0, cx1, cy1 = crop
    x = panel[0] + (pt[0] - cx0) / (cx1 - cx0) * (panel[2] - panel[0])
    y = panel[1] + (pt[1] - cy0) / (cy1 - cy0) * (panel[3] - panel[1])
    return round(min(max(x, panel[0]), panel[2])), round(min(max(y, panel[1]), panel[3]))


def truncate_words(text: str, n: int = MAX_WORDS) -> str:
    """First `n` words with a trailing ellipsis when cut, so a bubble quotes only a short excerpt of a gold line (pure)."""
    words = text.split()
    return text.strip() if len(words) <= n else " ".join(words[:n]).rstrip(",;:.") + "..."


def wrap_text(text: str, max_w: int, measure: Callable[[str], int]) -> list[str]:
    """Greedy word wrap to `max_w` pixels using the injected `measure`; a single over-long word stays on its own line (pure)."""
    lines: list[str] = []
    cur = ""
    for word in text.split():
        trial = f"{cur} {word}".strip()
        if cur and measure(trial) > max_w:
            lines.append(cur)
            cur = word
        else:
            cur = trial
    if cur:
        lines.append(cur)
    return lines


def _overlap_area(a: Rect, b: Rect) -> int:
    return max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(0, min(a[3], b[3]) - max(a[1], b[1]))


def _stack(panel: Rect, sizes: list[tuple[int, int]], right: bool, top: bool, pad: int, gap: int) -> list[Rect]:
    total = sum(h for _, h in sizes) + gap * (len(sizes) - 1)
    y = panel[1] + pad if top else panel[3] - pad - total
    out: list[Rect] = []
    for i, (bw, bh) in enumerate(sizes):
        shift = i * min(bw * 0.35, 120)  # later bubbles step toward the opposite side, as lettering follows reading order
        x0 = round(panel[2] - pad - shift - bw) if right else round(panel[0] + pad + shift)
        x0 = min(max(x0, panel[0] + pad), panel[2] - pad - bw)
        yy = min(max(y, panel[1] + pad), panel[3] - pad - bh)
        out.append((x0, yy, x0 + bw, yy + bh))
        y = yy + bh + gap
    return out


def place_bubbles(panel: Rect, sizes: list[tuple[int, int]], avoid: Rect | None = None, pad: int = 16, gap: int = 12) -> list[Rect]:
    """Bubble rects for one panel, stacked in the first corner (top-right, top-left, bottom-right, bottom-left) that keeps clear of `avoid` (pure).

    Why avoid: the first build put a bubble over the speaker's face in 3 of 9 lettered panels; lettering belongs on the empty
    part of the panel. When no corner is clear, the corner with the least overlap is used. Bubbles never leave the panel inset."""
    best: tuple[int, list[Rect]] | None = None
    for right, top in ((True, True), (False, True), (True, False), (False, False)):
        rects = _stack(panel, sizes, right, top, pad, gap)
        ov = sum(_overlap_area(r, avoid) for r in rects) if avoid else 0
        if best is None or ov < best[0]:
            best = (ov, rects)
        if ov == 0:
            break
    assert best is not None
    return best[1]


def tail_tip(centre: tuple[float, float], target: tuple[int, int], stop: float) -> tuple[int, int]:
    """Point on the centre-to-target line `stop` pixels short of the target (pure); the tail should point at the speaker, not sit on the mouth."""
    dx, dy = target[0] - centre[0], target[1] - centre[1]
    dist = (dx * dx + dy * dy) ** 0.5
    if dist <= stop or dist == 0:
        return round(centre[0] + dx * 0.5), round(centre[1] + dy * 0.5)
    k = (dist - stop) / dist
    return round(centre[0] + dx * k), round(centre[1] + dy * k)


def segment_hits_rect(a: tuple[float, float], b: tuple[float, float], rect: Rect, steps: int = 40) -> bool:
    """True if the segment a-b passes through rect (pure, sampled).

    Why: a stacked second bubble's tail ran straight through the first bubble's lettering on page 2 panel 3; such a bubble drops its tail."""
    return any(
        rect[0] < a[0] + (b[0] - a[0]) * i / steps < rect[2] and rect[1] < a[1] + (b[1] - a[1]) * i / steps < rect[3]
        for i in range(steps + 1)
    )


def lift_levels(img: Image.Image, gamma: float = 0.55, cutoff: float = 1.0) -> Image.Image:
    """Stretch and brighten a dark painterly panel so `to_manga_bw` has midtones to screen (mode L out).

    Why: bwlook crushes everything under luminance 0.20 to solid ink, which suits the bright colour webtoon look; these keyframes are
    dark crimson-and-ink (median luminance about 0.15), so the raw conversion turned most of each panel into a black slab."""
    g = ImageOps.autocontrast(img.convert("L"), cutoff=cutoff)
    lut = [round(255 * (v / 255) ** gamma) for v in range(256)]
    return g.point(lut)


def emphasise_lines(img: Image.Image, strength: float = 0.7) -> Image.Image:
    """Darken the pixels on strong luminance edges so contours survive the dot screen as ink lines (mode L in and out)."""
    g = img.convert("L")
    edges = g.filter(ImageFilter.FIND_EDGES).point(lambda v: 255 if v > 28 else 0).filter(ImageFilter.MaxFilter(3))
    dark = ImageOps.invert(edges).point(lambda v: round(255 - strength * (255 - v)))
    return Image.composite(g, Image.new("L", g.size, 0), dark.point(lambda v: v))


# --- scene content -----------------------------------------------------------------------------------------------

# image = <arm>/<shot id> under data/scratch/diagnostic/E/<arm>/det; lines = gold line_ids lettered in that panel; focus = (fx, fy)
# of the crop; tail = (x, y) of the speaker's face in SOURCE pixels (None = detector or panel centre).
PAGES: list[list[dict[str, Any]]] = [
    [
        {"image": "grammar/G01", "lines": ["0.0"], "focus": (0.6, 0.45)},
        {"image": "grammar/G02", "lines": ["1.0"], "focus": (0.5, 0.35)},
        {"image": "grammar/G03", "lines": ["3.0"], "focus": (0.5, 0.4)},
        {"image": "grammar/G04", "lines": [], "focus": (0.5, 0.5)},
        {"image": "grammar/G05", "lines": [], "focus": (0.5, 0.5)},
    ],
    [
        {"image": "grammar/G06", "lines": [], "focus": (0.5, 0.4)},
        {"image": "grammar/G08", "lines": ["18.0"], "focus": (0.5, 0.4)},
        {"image": "grammar/G09", "lines": ["22.0", "25.0"], "focus": (0.5, 0.45)},
        {"image": "grammar/G10", "lines": ["26.0", "27.0"], "focus": (0.5, 0.4)},
        {"image": "grammar/G11", "lines": ["28.0"], "focus": (0.5, 0.45)},
        {"image": "grammar/G12", "lines": [], "focus": (0.5, 0.4)},
    ],
]


def load_lines() -> dict[str, dict[str, Any]]:
    return {u["line_id"]: u for u in json.loads(GOLD.read_text())["utterances"]}


def face_point(img_path: Path) -> tuple[float, float] | None:
    """Centre of the largest detected anime face in a keyframe, or None (used as the bubble tail target)."""
    try:
        from scripts.ceiling.ccip_utils import detect_faces

        fs = detect_faces(img_path)
    except Exception:  # detector missing or GPU busy: tails fall back to the panel centre, noted in I_manga_notes.md
        return None
    if not fs:
        return None
    b = max(fs, key=lambda f: (f.raw_box[2] - f.raw_box[0]) * (f.raw_box[3] - f.raw_box[1])).raw_box
    return (b[0] + b[2]) / 2, (b[1] + b[3]) / 2


def _font(size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONT), size)


def draw_bubble(draw: ImageDraw.ImageDraw, rect: Rect, text: str, thought: bool, target: tuple[int, int] | None, font: ImageFont.FreeTypeFont) -> None:
    """Ellipse bubble with lettering; a pointed tail for speech, a trail of small circles for thought. Black on white, never screened."""
    x0, y0, x1, y1 = rect
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    if target is None:
        pass
    elif thought:
        for t, r in ((0.55, 9), (0.8, 6)):
            tx, ty = cx + (target[0] - cx) * t, y1 + (target[1] - y1) * t if target[1] > y1 else cy
            draw.ellipse((tx - r, ty - r, tx + r, ty + r), fill="white", outline="black", width=3)
    else:
        # Tail root sits on the bubble edge nearest the target; the fill pass below hides the join.
        dx, dy = target[0] - cx, target[1] - cy
        norm = max((dx * dx + dy * dy) ** 0.5, 1.0)
        ux, uy = dx / norm, dy / norm
        bx, by = cx + ux * (x1 - x0) * 0.42, cy + uy * (y1 - y0) * 0.42
        px, py = -uy * 16, ux * 16
        draw.polygon([(bx + px, by + py), (bx - px, by - py), (target[0], target[1])], fill="white", outline="black", width=3)
    draw.ellipse(rect, fill="white", outline="black", width=4, )
    if not thought:
        draw.ellipse((x0 + 3, y0 + 3, x1 - 3, y1 - 3), fill="white")
    lines = text.split("\n")
    lh = font.size + 4
    ty = cy - lh * len(lines) / 2
    for ln in lines:
        w = draw.textlength(ln, font=font)
        draw.text((cx - w / 2, ty), ln, fill="black", font=font)
        ty += lh


def bubble_size(text: str, font: ImageFont.FreeTypeFont, max_w: int = 300) -> tuple[tuple[int, int], str]:
    """(width, height) of an ellipse that holds the wrapped text, and the wrapped text (newline-joined)."""
    probe = ImageDraw.Draw(Image.new("L", (4, 4)))
    lines = wrap_text(text.upper(), max_w, lambda s: round(probe.textlength(s, font=font)))
    tw = max(round(probe.textlength(ln, font=font)) for ln in lines)
    th = (font.size + 4) * len(lines)
    return (round(tw * 1.38) + 26, round(th * 1.55) + 22), "\n".join(lines)


def build_page(spec: list[dict[str, Any]], lines: dict[str, dict[str, Any]], use_detector: bool) -> tuple[Image.Image, dict[str, Any]]:
    from echotales.pipeline.pages.bwlook import to_manga_bw

    t0 = time.perf_counter()
    page = Image.new("L", (PAGE_W, PAGE_H), 255)
    draw = ImageDraw.Draw(page)
    rects = page_layout(len(spec))
    font = _font(25)
    bubbles: list[tuple[Rect, str, bool, tuple[int, int] | None]] = []
    t_bw = 0.0
    for p, rect in zip(spec, rects, strict=True):
        arm, sid = p["image"].split("/")
        src_path = ESCR / arm / "det" / f"{sid}.png"
        src = Image.open(src_path).convert("RGB")
        pw, ph = rect[2] - rect[0], rect[3] - rect[1]
        crop = cover_crop_box(src.size, (pw, ph), *p["focus"])
        fitted = src.crop(crop).resize((pw, ph), Image.LANCZOS)
        t1 = time.perf_counter()
        toned = emphasise_lines(lift_levels(fitted)).convert("RGB")
        page.paste(to_manga_bw(toned), (rect[0], rect[1]))  # dots laid at print size, as bwlook documents
        t_bw += time.perf_counter() - t1
        draw.rectangle(rect, outline="black", width=BORDER)
        if not p["lines"]:
            continue
        fp = face_point(src_path) if use_detector else None
        target = map_point(fp, crop, rect) if fp else ((rect[0] + rect[2]) // 2, (rect[1] + rect[3]) // 2 + ph // 6)
        max_w = min(300, int((pw * 0.9 - 26) / 1.38))  # an ellipse wider than a narrow panel spilled over its border on page 2
        sized = [bubble_size(truncate_words(lines[lid]["text"]), font, max_w) for lid in p["lines"]]
        face_box = (target[0] - pw // 6, target[1] - ph // 5, target[0] + pw // 6, target[1] + ph // 5) if fp else None
        placed = place_bubbles(rect, [s[0] for s in sized], face_box)
        for (_, txt), r, lid in zip(sized, placed, p["lines"], strict=True):
            c = ((r[0] + r[2]) / 2, (r[1] + r[3]) / 2)
            tip = tail_tip(c, target, ph / 6) if fp else target
            blocked = any(segment_hits_rect(c, tip, o) for o in placed if o != r)
            bubbles.append((r, txt, lines[lid]["kind"] == "thought", None if blocked else tip))
    for r, txt, thought, target in bubbles:  # all lettering last so no screentone can overlap it
        draw_bubble(draw, r, txt, thought, target, font)
    return page, {"panels": len(spec), "seconds": round(time.perf_counter() - t0, 2), "screentone_seconds": round(t_bw, 2), "bubbles": len(bubbles)}


def cmd_build(a: argparse.Namespace) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    lines = load_lines()
    stats = []
    for i, spec in enumerate(PAGES, 1):
        page, st = build_page(spec, lines, not a.no_detector)
        page.save(OUT / f"page_{i}.png")
        stats.append({"page": i, **st})
        print(stats[-1])
    (OUT / "build_stats.json").write_text(json.dumps(stats, indent=1))


def cmd_sheet(a: argparse.Namespace) -> None:
    pages = [Image.open(OUT / f"page_{i}.png") for i in (1, 2)]
    w = 520
    h = round(pages[0].height * w / pages[0].width)
    sheet = Image.new("L", (w * 2 + 30, h + 20), 235)
    for i, p in enumerate(pages):
        sheet.paste(p.resize((w, h), Image.LANCZOS), (10 + i * (w + 10), 10))
    path = ROOT / "data" / "diagnostic" / "I_manga_sheet.png"
    sheet.save(path, optimize=True)
    # Palette quantisation keeps the committed copy under the 300 KB cap without changing what a reader sees at this size.
    if path.stat().st_size > 290_000:
        sheet.convert("P", palette=Image.ADAPTIVE, colors=16).save(path, optimize=True)
    print(path, path.stat().st_size, "bytes")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("build")
    p.add_argument("--no-detector", action="store_true")
    sub.add_parser("sheet")
    a = ap.parse_args()
    globals()["cmd_" + a.cmd](a)


if __name__ == "__main__":
    main()
