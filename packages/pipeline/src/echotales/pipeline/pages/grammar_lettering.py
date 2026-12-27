"""Lettering taxonomy for the storyboard webtoon renderer (one drawing routine per `LetterKind`).

Why a second lettering module: `lettering.py` knows four kinds (speech, narration, thought, SFX overlay) and sets
them from span rows. The storyboard contract carries eleven (docs/results/MANHWA_DIRECTING_PATTERNS.md rule 8),
and real adapters give each its own silhouette: spiky shout, dashed whisper, fuzzy-black dread, glowing-ring
memory, a card for time and place, a name card, a poem on a pale wash, SFX drawn into the art. Placement here is
a grid search over a cost map (faces and salient cells are expensive, other balloons are forbidden) because the
v57 pages showed balloons landing on faces whenever placement was a fixed corner.

Every shape is painted on a 3x supersampled layer and reduced, because PIL's polygons and ellipses have no
antialiasing and a webtoon is read at phone size where stair-steps are the first thing the eye sees.
"""

from __future__ import annotations

import math
import re
import zlib
from collections import deque
from collections.abc import Collection, Sequence
from dataclasses import dataclass, replace
from functools import cache, lru_cache
from pathlib import Path

import numpy as np
from echotales.pipeline.pages.storyboard_style import LayerStyle, StyleTable
from echotales.pipeline.storyboard.schema import Letter, LetterKind
from PIL import Image, ImageDraw, ImageFilter, ImageFont

FONT_DIR = Path(__file__).parent / "fonts"
_BOLD = FONT_DIR / "ComicNeue-Bold.pfb"
_REG = FONT_DIR / "ComicNeue-Regular.pfb"
_DISPLAY = FONT_DIR / "Lato-Black.ttf"
_FALLBACK = FONT_DIR / "LiberationSans-Bold.ttf"
INK = (18, 18, 22)
SS = 3
_FACE_SHARE = 0.12  # a face shorter than this part of the picture is one of a crowd, and may be covered

#: Kinds that grow a tail toward a speaker.
TAILED = {LetterKind.SPEECH, LetterKind.SHOUT, LetterKind.WHISPER, LetterKind.DREAD, LetterKind.THOUGHT}
#: Kinds placed on the panel's centre line rather than searched left/right.
CENTRED = {LetterKind.TIME_PLACE, LetterKind.POEM}


@lru_cache(maxsize=128)
def font(name: str, px: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    path = {"bold": _BOLD, "reg": _REG, "display": _DISPLAY}[name]
    for p in (path, _FALLBACK):
        try:
            return ImageFont.truetype(str(p), px)
        except OSError:
            continue
    return ImageFont.load_default()


# --------------------------------------------------------------------------- measuring

#: kind -> (font, upper, max width share of the strip, pad x, pad y, inflate, size factor); lengths at 1600 px.
_SPEC = {
    LetterKind.SPEECH: ("bold", True, 0.40, 42, 30, 1.0, 1.0),
    LetterKind.SHOUT: ("bold", True, 0.44, 30, 24, 1.42, 1.08),
    LetterKind.WHISPER: ("reg", True, 0.34, 38, 28, 1.0, 0.92),
    LetterKind.DREAD: ("bold", True, 0.40, 44, 32, 1.0, 1.0),
    LetterKind.THOUGHT: ("bold", True, 0.36, 34, 26, 1.34, 0.96),
    LetterKind.MEMORY: ("reg", False, 0.44, 30, 24, 1.34, 1.0),
    LetterKind.NARRATION: ("reg", False, 0.48, 30, 22, 1.0, 0.86),
    LetterKind.TIME_PLACE: ("bold", True, 0.70, 80, 56, 1.0, 1.28),
    LetterKind.NAME_CARD: ("bold", False, 0.42, 40, 28, 1.0, 1.0),
    LetterKind.POEM: ("reg", False, 0.46, 46, 34, 1.0, 1.0),
    # on-screen text is set like a plain caption until a phone-UI treatment exists; without an entry the lettering pass
    # raises on the new kind
    LetterKind.SCREEN: ("reg", False, 0.46, 34, 26, 1.0, 1.0),
}


def _wrap(text: str, f, max_w: float) -> list[str]:
    lines: list[str] = []
    for para in text.split("\n"):
        cur = ""
        for word in para.split():
            trial = f"{cur} {word}".strip()
            if cur and f.getlength(trial) > max_w:
                lines.append(cur)
                cur = word
            else:
                cur = trial
        lines.append(cur)
    return lines or [""]


def _balanced(text: str, f, max_w: float) -> list[str]:
    """Wrap, then narrow the measure while the line count holds, so a balloon is a block, not a ragged stub."""
    lines = _wrap(text, f, max_w)
    n = len(lines)
    if n < 2:
        return lines
    w = max_w
    while w > max_w * 0.5:
        w2 = w * 0.93
        trial = _wrap(text, f, w2)
        if len(trial) != n or max(f.getlength(t) for t in trial) > max_w:
            break
        lines, w = trial, w2
    return lines


@dataclass
class Measured:
    idx: int
    letter: Letter
    kind: LetterKind
    lines: list[str]
    font_px: int
    #: Outer balloon size (w, h) in strip px, tail not included.
    size: tuple[int, int]
    sub_lines: list[str] | None = None  # name card subtitle
    sfx: Image.Image | None = None
    #: Words that did not fit. Verbatim source case when `carried` (the carry-forward path), else the legacy
    #: upper-cased tail that was replaced by "...".
    lost: str = ""
    #: `lost` is a carry-forward remainder to be set in a following balloon, not a clipped-away tail.
    carried: bool = False
    #: A balloon that continues an earlier one: it keeps the speaker's text but never grows a second tail.
    continued: bool = False
    #: The strip width this was measured against, so a continuation is set at the same measure.
    panel_w: int = 0


_FOOTNOTE_MARK = re.compile(r"\s*\[\d{1,3}\]")


def letter_display_text(letter: Letter) -> str:
    """What is drawn. `Letter.text` stays the evidence (receipts, source_span_id links); a rewrite for the page
    lives in `display_text`, which only newer storyboards carry. A translator's footnote number ("driver [1]", LotM)
    points at a note the page does not print, so it is not drawn either."""
    shown = getattr(letter, "display_text", None) or letter.text
    return _FOOTNOTE_MARK.sub("", shown).strip() or shown


def measure(
    idx: int, letter: Letter, style: StyleTable, layer: LayerStyle, *, panel_w: int, panel_h: int,
    scale_down: float = 1.0, max_h: int | None = None, big_sfx: bool = False, carry_overflow: bool = False,
    page_w: int | None = None, width_share: float | None = None,
) -> Measured:
    """Fit `letter`; legacy clipping ends in "...", carry-forward keeps the unread words in `lost` (zero-drop)."""
    kind = letter.kind
    s = style.s
    shown = letter_display_text(letter)
    if kind == LetterKind.SFX:
        target_w = panel_w * (0.45 if big_sfx else 0.28)
        px = int(max(s(80), min(s(430), target_w / max(len(shown), 1) / 0.62)) * scale_down)
        px = min(px, int(panel_h * 0.5))
        img = render_sfx(shown, px, layer.sfx_fill, layer.sfx_edge, seed=zlib.crc32(shown.encode()))
        return Measured(idx, letter, kind, [shown], px, img.size, sfx=img, panel_w=panel_w)
    fname, upper, share, padx, pady, inflate, fk = _SPEC[kind]
    eff_share = share if width_share is None else width_share
    padx, pady = s(padx), s(pady)
    text = shown.upper() if upper else shown
    sub = None
    if kind == LetterKind.NAME_CARD:
        name, _, rest = text.replace(" | ", "\n").partition("\n")
        text, sub = name.upper(), rest or None
    max_outer_w = max(1, panel_w - 2 * s(18))
    max_w = min(panel_w * eff_share - 2 * padx, (max_outer_w - 2 * padx) / inflate)
    max_w = max(max_w, 1.0)
    max_h = max_h or int(panel_h * 0.8)
    base = int(style.s(style.font_px) * fk * scale_down)
    # The old floor dropped to 8 px for any panel under s(480), which is below legible on a phone-width page; a
    # page-relative floor (2% of the page width) keeps lettering readable whatever shape the panel is.
    floor = max(16, round((page_w or style.width) * 0.02))
    if s(style.min_font_px) <= max(base, floor):
        floor = max(floor, s(style.min_font_px))
    px = max(base, floor)
    while True:
        f = font(fname, px)
        lines = _balanced(text, f, max_w / inflate)
        sub_lines = _balanced(sub, font("reg", int(px * 0.78)), max_w / inflate) if sub else None
        lh = int(px * 1.14)
        th = lh * len(lines) + (int(px * 0.8 * 1.14) * len(sub_lines) + s(8) if sub_lines else 0)
        if th * inflate + 2 * pady <= max_h or px <= floor:
            break
        px = max(px - 2, floor)
    lost = ""
    carried = False
    if th * inflate + 2 * pady > max_h:
        keep = max(1, int((max_h - 2 * pady) / inflate // lh))
        if not carry_overflow:
            lost = " ".join(lines[keep:])
            lines = lines[:keep]
            lines[-1] = lines[-1].rstrip(" ,.;") + "..."
            th = lh * len(lines)
        elif kind != LetterKind.NAME_CARD:
            # Q1's 21% clipped-balloon audit: the opt-in path must not turn the tail of a beat into an ellipsis, and
            # growing without bound made balloons that no panel could hold. Cut at the line and hand the remaining
            # words on verbatim (source case, taken from the text, not the upper-cased lines).
            keep = max(keep, next((i for i, ln in enumerate(lines) if ln.strip()), 0) + 1)
            consumed = sum(len(ln.split()) for ln in lines[:keep])
            rest = shown.split()[consumed:]
            if rest:
                lost, carried = " ".join(rest), True
                lines = lines[:keep]
                th = lh * len(lines)
    tw = max(f.getlength(t) for t in lines)
    if sub_lines:
        tw = max(tw, max(font("reg", int(px * 0.78)).getlength(t) for t in sub_lines))
    w = int(tw * inflate + 2 * padx)
    h = int(th * inflate + 2 * pady)
    if kind == LetterKind.NAME_CARD:
        w += s(24)
    result = Measured(idx, letter, kind, lines, px, (w, h), sub_lines=sub_lines, lost=lost, carried=carried, panel_w=panel_w)
    # In narrow two-column panels the default width share produces tall skinny balloons that land on faces;
    # widen within the panel before letting height grow or splitting.
    if (
        width_share is None
        and kind in TAILED
        and panel_w < (page_w or style.width) * 0.65
        and (h > w * 0.72 or result.lost)
    ):
        best = result
        for wide in (0.58, 0.72, 0.86):
            if wide <= eff_share:
                continue
            cand = measure(
                idx, letter, style, layer, panel_w=panel_w, panel_h=panel_h,
                scale_down=scale_down, max_h=max_h, big_sfx=big_sfx,
                carry_overflow=carry_overflow, page_w=page_w, width_share=wide,
            )
            if cand.size[0] > panel_w:
                break
            if (bool(best.lost) and not cand.lost) or (
                bool(best.lost) == bool(cand.lost) and cand.size[1] < best.size[1]
            ):
                best = cand
            if not best.lost and best.size[1] <= best.size[0] * 0.72:
                break
        return best
    return result


def _continuation_letter(letter: Letter, words: str) -> Letter:
    """A copy carrying only `words`; evidence `text` is untouched when a separate `display_text` exists."""
    field = "display_text" if hasattr(letter, "display_text") else "text"
    return letter.model_copy(update={field: words})


def split_measured(
    m: Measured, style: StyleTable, layer: LayerStyle, *, panel_w: int, panel_h: int,
    page_w: int | None = None, max_h: int | None = None,
) -> list[Measured]:
    """Chunks of `m` whose words, joined, are the whole letter; only the final chunk could still carry `lost`, and
    it never does. Each continuation keeps the speaker and `source_span_id` so evidence links survive."""
    chunks = []
    while m.lost:
        words = letter_display_text(m.letter).split()
        own = " ".join(words[:-len(m.lost.split())])
        chunks.append(replace(m, letter=_continuation_letter(m.letter, own), lost="", carried=False))
        m = measure(m.idx, _continuation_letter(m.letter, m.lost), style, layer, panel_w=panel_w, panel_h=panel_h,
                    max_h=max_h, carry_overflow=True, page_w=page_w)
        m.continued = True
    return [*chunks, m]


def split_oversized_balloon(
    m: Measured, style: StyleTable, layer: LayerStyle, *, art_w: int, art_h: int,
    max_h: int | None = None,
) -> list[Measured]:
    """Widen first, then split at sentence ends before a tall balloon can cover a face or overflow."""
    budget_h = int(art_h * 0.45) if max_h is None else max(1, min(int(art_h * 0.45), max_h))
    max_area = art_w * art_h * 0.30
    measure_w = min(m.panel_w or art_w, art_w)

    def fits(chunk: Measured) -> bool:
        width, height = chunk.size
        return not chunk.lost and width <= art_w and height <= budget_h and width * height <= max_area

    if m.kind not in {LetterKind.SPEECH, LetterKind.THOUGHT} or fits(m):
        return [m]
    for wide in (0.58, 0.72, 0.86):
        widened = measure(
            m.idx, m.letter, style, layer, panel_w=measure_w, panel_h=art_h,
            max_h=budget_h, carry_overflow=True, page_w=style.width, width_share=wide,
        )
        if fits(widened):
            return [replace(widened, continued=m.continued)]
    words = letter_display_text(m.letter).split()
    end = len(words)
    if end < 2:
        return [m]

    @cache
    def chunk(start: int, stop: int) -> Measured:
        part = _continuation_letter(m.letter, " ".join(words[start:stop]))
        sized = measure(
            m.idx, part, style, layer, panel_w=measure_w, panel_h=art_h,
            max_h=budget_h, carry_overflow=True, page_w=style.width, width_share=0.86,
        )
        return replace(sized, continued=m.continued or start != 0)

    # A prefix that already overflows the height budget can only get more text at later cuts.
    @cache
    def last_cut(start: int) -> int:
        lo, hi = start, end + 1
        while hi - lo > 1:
            mid = (lo + hi) // 2
            if chunk(start, mid).lost:
                hi = mid
            else:
                lo = mid
        return lo

    ends = [word.rstrip("\"'”’»)]}") for word in words[:-1]]
    sentences = [i for i, word in enumerate(ends, 1) if word.endswith((".", "!", "?", "…", "。", "！", "？"))]
    clauses = [i for i, word in enumerate(ends, 1) if word.endswith((",", ";", ":", "—"))]

    def partition(start: int, count: int, boundaries: Sequence[int]) -> list[Measured]:
        if count == 1:
            last = chunk(start, end)
            return [last] if fits(last) else []
        target = start + (end - start) / count
        stop = last_cut(start)
        cuts = (cut for cut in boundaries if start < cut <= stop)
        for cut in sorted(cuts, key=lambda cut: abs(cut - target)):
            first = chunk(start, cut)
            if not fits(first):
                continue
            rest = partition(cut, count - 1, boundaries)
            if rest:
                return [first, *rest]
        return []

    for boundaries in (sentences, sorted(sentences + clauses), range(1, end)):
        if boundaries:
            for count in (2, 3, 4, 5, 6):
                if parts := partition(0, count, boundaries):
                    return parts
    # Dense text still uses the normal overflow path when six balloons cannot hold it at the font floor.
    return [m]


# --------------------------------------------------------------------------- SFX


def render_sfx(text: str, px: int, fill, edge, *, seed: int = 0) -> Image.Image:
    """Stylised lettering for drawing into art: per-glyph size and baseline wobble, white keyline, shear and a
    tilt, because real SFX are hand-lettered and a straight sans word reads as a caption, not a sound."""
    text = text.upper()
    f_base = px
    pad = int(px * 0.5)
    glyphs = []
    x = pad
    for i, ch in enumerate(text):
        k = 1.0 + 0.14 * math.sin(seed % 97 + i * 1.7)
        f = font("display", max(int(f_base * k), 8))
        adv = f.getlength(ch) + px * 0.03
        glyphs.append((ch, f, x, int(px * 0.09 * math.sin(i * 0.9 + seed % 13))))
        x += adv
    w = int(x + pad)
    h = int(px * 1.9)
    stroke = max(3, int(px * 0.085))
    layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    shadow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d, ds = ImageDraw.Draw(layer), ImageDraw.Draw(shadow)
    for ch, f, gx, dy in glyphs:
        pos = (gx, h // 2 + dy)
        ds.text((pos[0] + stroke, pos[1] + stroke), ch, font=f, fill=(0, 0, 0, 170), anchor="lm", stroke_width=stroke * 2)
        d.text(pos, ch, font=f, fill=(*edge, 255), anchor="lm", stroke_width=stroke)
        d.text(pos, ch, font=f, fill=(*fill, 255), anchor="lm")
    shadow = shadow.filter(ImageFilter.GaussianBlur(stroke))
    out = Image.alpha_composite(shadow, layer)
    shear = 0.22 if seed % 2 else -0.22
    out = out.transform(
        (w + int(abs(shear) * h), h), Image.Transform.AFFINE,
        (1, shear, -shear * h / 2 if shear > 0 else 0, 0, 1, 0), resample=Image.Resampling.BICUBIC,
    )
    angle = ((seed >> 3) % 25) - 12
    out = out.rotate(angle, expand=True, resample=Image.Resampling.BICUBIC)
    bbox = out.getbbox()
    return out.crop(bbox) if bbox else out


# --------------------------------------------------------------------------- drawing


class _Layer:
    """A supersampled RGBA scratch region over the strip; shapes are drawn in strip coordinates."""

    def __init__(self, strip: Image.Image, box: tuple[int, int, int, int]):
        x0, y0, x1, y1 = box
        self.x0, self.y0 = max(x0, 0), max(y0, 0)
        self.x1, self.y1 = min(x1, strip.width), min(y1, strip.height)
        self.strip = strip
        self.w, self.h = self.x1 - self.x0, self.y1 - self.y0
        self.img = Image.new("RGBA", (self.w * SS, self.h * SS), (0, 0, 0, 0))
        self.d = ImageDraw.Draw(self.img)

    def p(self, x: float, y: float) -> tuple[float, float]:
        return ((x - self.x0) * SS, (y - self.y0) * SS)

    def bx(self, b, grow: float = 0.0) -> tuple[float, float, float, float]:
        a = self.p(b[0] - grow, b[1] - grow)
        c = self.p(b[2] + grow, b[3] + grow)
        return (*a, *c)

    def commit(self) -> None:
        small = self.img.resize((self.w, self.h), Image.Resampling.LANCZOS)
        region = self.strip.crop((self.x0, self.y0, self.x1, self.y1)).convert("RGBA")
        region.alpha_composite(small)
        self.strip.paste(region.convert("RGB"), (self.x0, self.y0))


def _rr_points(box, r: float, step: float) -> list[tuple[float, float]]:
    x0, y0, x1, y1 = box
    r = min(r, (x1 - x0) / 2, (y1 - y0) / 2)
    pts: list[tuple[float, float]] = []
    corners = [(x1 - r, y0 + r, -90), (x1 - r, y1 - r, 0), (x0 + r, y1 - r, 90), (x0 + r, y0 + r, 180)]
    for cx, cy, a0 in corners:
        n = max(4, int(r * math.pi / 2 / step))
        for i in range(n + 1):
            a = math.radians(a0 + 90 * i / n)
            pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    return pts


def _wavy_rr_points(box, r: float, amp: float, step: float) -> list[tuple[float, float]]:
    """Wavy/trembling rounded-rectangle outline for weakened, trembling, or anguished dialogue."""
    pts = _rr_points(box, r, step)
    cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    out: list[tuple[float, float]] = []
    for i, (px, py) in enumerate(pts):
        dx, dy = px - cx, py - cy
        d = math.hypot(dx, dy) or 1.0
        wob = amp * math.sin(i * 1.15)
        out.append((px + (dx / d) * wob, py + (dy / d) * wob))
    return out


def _tail_geometry(box, tip, half_w: float, max_len: float):
    """Base centre on the balloon edge along the ray to `tip`; tip clipped to `max_len` beyond the edge."""
    cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    a, b = (box[2] - box[0]) / 2, (box[3] - box[1]) / 2
    dx, dy = tip[0] - cx, tip[1] - cy
    dist = math.hypot(dx, dy) or 1.0
    ux, uy = dx / dist, dy / dist
    t = 1.0 / math.sqrt((ux / a) ** 2 + (uy / b) ** 2)
    edge = (cx + ux * t, cy + uy * t)
    length = min(max(dist - t, 0), max_len)
    base = (cx + ux * t * 0.82, cy + uy * t * 0.82)
    tipp = (edge[0] + ux * length, edge[1] + uy * length)
    nx, ny = -uy, ux
    return base, tipp, (nx * half_w, ny * half_w), length


def _draw_text(draw: ImageDraw.ImageDraw, m: Measured, box, ink, *, inflate_center: bool = True) -> None:
    f = font("bold" if _SPEC[m.kind][0] == "bold" else "reg", m.font_px)
    lh = int(m.font_px * 1.14)
    cx = (box[0] + box[2]) / 2
    sub_h = (int(m.font_px * 0.8 * 1.14) * len(m.sub_lines) + 8) if m.sub_lines else 0
    total = lh * len(m.lines) + sub_h
    y = (box[1] + box[3]) / 2 - total / 2 + lh / 2
    tx = cx + (12 if m.kind == LetterKind.NAME_CARD else 0)
    for line in m.lines:
        draw.text((tx, y), line, font=f, fill=ink, anchor="mm")
        y += lh
    if m.sub_lines:
        sf = font("reg", int(m.font_px * 0.78))
        y += 4
        for line in m.sub_lines:
            draw.text((tx, y), line, font=sf, fill=(235, 235, 240), anchor="mm")
            y += int(m.font_px * 0.8 * 1.14)


def _spiky(box, seed: int, scale: float = 1.0):
    cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    a, b = (box[2] - box[0]) / 2 * scale, (box[3] - box[1]) / 2 * scale
    n = max(14, int((a + b) / 26))
    pts = []
    for i in range(2 * n):
        ang = math.pi * i / n
        j = ((zlib.crc32(f"{seed}{i}".encode()) % 100) / 100.0)
        rad = (1.0 + 0.08 * j) if i % 2 == 0 else (0.80 + 0.06 * j)
        pts.append((cx + a * rad * math.cos(ang), cy + b * rad * math.sin(ang)))
    return pts


def draw_letter(
    strip: Image.Image, m: Measured, box: tuple[int, int, int, int], tip: tuple[int, int] | None,
    *, style: StyleTable, layer: LayerStyle, on_dark: bool, emotion: str = "",
) -> tuple[int, int, int, int]:
    """Paint one placed letter; return its full extent (balloon + tail + glow) for collision and cut checks."""
    s = style.s
    kind = m.kind
    o = max(3, s(5))
    extent = list(box)
    tail = None
    if tip is not None and kind in TAILED:
        tail = _tail_geometry(box, tip, half_w=s(16) if kind != LetterKind.THOUGHT else 0, max_len=s(210))
        if tail[3] > s(24):
            extent = [min(extent[0], tail[1][0]), min(extent[1], tail[1][1]),
                      max(extent[2], tail[1][0]), max(extent[3], tail[1][1])]
        else:
            tail = None
    glow = {LetterKind.MEMORY: s(46), LetterKind.DREAD: s(26), LetterKind.POEM: s(70)}.get(kind, o + 2)
    pad = (glow if kind in (LetterKind.MEMORY, LetterKind.DREAD, LetterKind.POEM) else o) + s(10)
    region = (int(extent[0] - pad), int(extent[1] - pad), int(extent[2] + pad), int(extent[3] + pad))
    lay = _Layer(strip, region)
    d = lay.d
    fill = (255, 255, 255, 255)
    black = (*INK, 255)

    def tail_poly(color, shrink: float = 0.0):
        if not tail:
            return
        base, tipp, nrm, _ = tail
        k = max(1.0 - shrink / max(s(16), 1), 0.25)
        tp = (tipp[0] - (tipp[0] - base[0]) * (shrink * 0.06), tipp[1] - (tipp[1] - base[1]) * (shrink * 0.06))
        d.polygon([lay.p(base[0] + nrm[0] * k, base[1] + nrm[1] * k), lay.p(base[0] - nrm[0] * k, base[1] - nrm[1] * k),
                   lay.p(*tp)], fill=color)

    if kind in (LetterKind.SPEECH, LetterKind.WHISPER, LetterKind.DREAD, LetterKind.POEM):
        r = min((box[3] - box[1]) * 0.46, s(76)) * SS
        if kind == LetterKind.DREAD:
            fz = Image.new("L", lay.img.size, 0)
            ImageDraw.Draw(fz).rounded_rectangle(lay.bx(box, s(13)), r + s(13) * SS, fill=255)
            fz = fz.filter(ImageFilter.GaussianBlur(s(7) * SS)).point(lambda v: min(255, int(v * 1.9)))
            lay.img.paste(Image.new("RGBA", lay.img.size, black), (0, 0), fz)
            d.rounded_rectangle(lay.bx(box, -o * 0.4), r, fill=(236, 236, 238, 255))
            tail_poly(black)
            tail_poly((236, 236, 238, 255), shrink=o * 1.2)
        elif kind == LetterKind.WHISPER:
            d.rounded_rectangle(lay.bx(box), r, fill=fill)
            tail_poly(fill)
            pts = _rr_points(lay.bx(box), r, 14 * SS)
            dash, gap = 16 * SS * style.scale, 11 * SS * style.scale
            acc, on = 0.0, True
            for (x0, y0), (x1, y1) in zip(pts, [*pts[1:], pts[0]], strict=True):
                seg = math.hypot(x1 - x0, y1 - y0)
                acc += seg
                if on:
                    d.line([(x0, y0), (x1, y1)], fill=black, width=max(2, int(s(4) * SS * 0.8)))
                if acc > (dash if on else gap):
                    acc, on = 0.0, not on
            if tail:
                base, tipp, nrm, _ = tail
                d.line([lay.p(base[0] + nrm[0], base[1] + nrm[1]), lay.p(*tipp), lay.p(base[0] - nrm[0], base[1] - nrm[1])],
                       fill=black, width=max(2, int(s(3) * SS)))
        elif kind == LetterKind.POEM:
            d.rounded_rectangle(lay.bx(box), r, fill=(252, 250, 244, 245), outline=(150, 146, 138, 255), width=s(3) * SS)
        elif (emotion or "").strip().lower() in ("weak", "pain", "pained", "fear", "shock", "tremble", "despair", "anguish"):
            pts_out = _wavy_rr_points(lay.bx(box), r, amp=s(4.5) * SS, step=10 * SS)
            pts_in = _wavy_rr_points(lay.bx(box, -o), max(r - o * SS, 2), amp=s(4.0) * SS, step=10 * SS)
            d.polygon(pts_out, fill=black)
            tail_poly(black)
            d.polygon(pts_in, fill=fill)
            tail_poly(fill, shrink=o * 1.2)
        else:
            d.rounded_rectangle(lay.bx(box), r, fill=black)
            tail_poly(black)
            d.rounded_rectangle(lay.bx(box, -o), max(r - o * SS, 2), fill=fill)
            tail_poly(fill, shrink=o * 1.2)
    elif kind == LetterKind.SHOUT:
        seed = zlib.crc32(letter_display_text(m.letter).encode())
        pts = _spiky(box, seed)
        pts_in = _spiky(box, seed, 0.965)
        d.polygon([lay.p(*p) for p in pts], fill=black)
        tail_poly(black)
        d.polygon([lay.p(*p) for p in pts_in], fill=fill)
        tail_poly(fill, shrink=o * 1.2)
    elif kind == LetterKind.THOUGHT:
        cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
        a, b = (box[2] - box[0]) / 2, (box[3] - box[1]) / 2
        rb = min(a, b) * 0.34
        n = max(10, int(2 * math.pi * math.sqrt((a * a + b * b) / 2) / (rb * 1.5)))
        centres = [(cx + (a - rb * 0.55) * math.cos(2 * math.pi * i / n), cy + (b - rb * 0.55) * math.sin(2 * math.pi * i / n))
                   for i in range(n)]
        for grow, col in ((o, black), (0, fill)):
            d.ellipse(lay.bx((box[0] + rb * 0.4, box[1] + rb * 0.4, box[2] - rb * 0.4, box[3] - rb * 0.4), grow), fill=col)
            for x, y in centres:
                d.ellipse(lay.bx((x - rb, y - rb, x + rb, y + rb), grow), fill=col)
        if tip is not None:
            dx, dy = tip[0] - cx, tip[1] - cy
            dist = math.hypot(dx, dy) or 1.0
            ux, uy = dx / dist, dy / dist
            t = 1.0 / math.sqrt((ux / a) ** 2 + (uy / b) ** 2)
            ln = min(max(dist - t, 0), s(170))
            if ln > s(24):
                for frac, rad in ((0.25, 0.36), (0.58, 0.25), (0.9, 0.16)):
                    px_, py_ = cx + ux * (t + ln * frac), cy + uy * (t + ln * frac)
                    rr = rb * rad * 2
                    for grow, col in ((o, black), (0, fill)):
                        d.ellipse(lay.bx((px_ - rr, py_ - rr, px_ + rr, py_ + rr), grow), fill=col)
                extent = [min(extent[0], cx + ux * (t + ln)), min(extent[1], cy + uy * (t + ln)),
                          max(extent[2], cx + ux * (t + ln)), max(extent[3], cy + uy * (t + ln))]
    elif kind == LetterKind.MEMORY:
        ell = lay.bx(box)
        halo = Image.new("L", lay.img.size, 0)
        hd = ImageDraw.Draw(halo)
        hd.ellipse(ell, outline=255, width=s(14) * SS)
        halo = halo.filter(ImageFilter.GaussianBlur(s(12) * SS))
        lay.img.paste(Image.new("RGBA", lay.img.size, (255, 206, 80, 255)), (0, 0), halo)
        d.ellipse(ell, fill=(255, 255, 255, 235))
        d.ellipse(ell, outline=(255, 214, 96, 255), width=s(7) * SS)
        d.ellipse(lay.bx(box, -s(9)), outline=(255, 240, 190, 200), width=s(3) * SS)
    elif kind == LetterKind.NARRATION:
        d.rectangle(lay.bx(box), fill=(*layer.caption_edge, 190))
        d.rectangle(lay.bx(box, -s(1)), fill=(*layer.caption_fill, 246))
    elif kind == LetterKind.TIME_PLACE:
        card, ink = ((255, 255, 255, 255), black) if on_dark else ((22, 22, 26, 255), (255, 255, 255, 255))
        d.rectangle(lay.bx(box), fill=ink)
        d.rectangle(lay.bx(box, -s(4)), fill=card)
        d.rectangle(lay.bx(box, -s(12)), outline=ink, width=s(2) * SS)
    elif kind == LetterKind.NAME_CARD:
        d.rectangle(lay.bx(box), fill=(18, 22, 40, 245))
        d.rectangle(lay.bx((box[0], box[1], box[0] + s(14), box[3])), fill=(232, 190, 90, 255))
        d.rectangle(lay.bx(box), outline=(232, 190, 90, 255), width=s(3) * SS)
    if kind == LetterKind.POEM:
        wash = Image.new("L", lay.img.size, 0)
        ImageDraw.Draw(wash).rounded_rectangle(lay.bx(box, s(34)), s(60) * SS, fill=170)
        wash = wash.filter(ImageFilter.GaussianBlur(s(26) * SS))
        under = Image.new("RGBA", lay.img.size, (250, 246, 234, 255))
        under.putalpha(wash)
        lay.img = Image.alpha_composite(under, lay.img)
        lay.d = ImageDraw.Draw(lay.img)
    lay.commit()
    td = ImageDraw.Draw(strip)
    ink: tuple[int, int, int]
    if kind == LetterKind.NARRATION:
        ink = layer.caption_ink
    elif kind == LetterKind.TIME_PLACE:
        ink = INK if on_dark else (255, 255, 255)
    elif kind == LetterKind.NAME_CARD:
        ink = (240, 206, 120)
    elif kind in (LetterKind.MEMORY, LetterKind.POEM):
        ink = (70, 52, 20) if kind == LetterKind.MEMORY else (60, 58, 66)
    else:
        ink = INK
    _draw_text(td, m, box, ink)
    return (int(extent[0] - o), int(extent[1] - o), int(extent[2] + o), int(extent[3] + o))


def draw_sfx(strip: Image.Image, m: Measured, xy: tuple[int, int]) -> tuple[int, int, int, int]:
    assert m.sfx is not None
    region = strip.crop((xy[0], xy[1], xy[0] + m.sfx.width, xy[1] + m.sfx.height)).convert("RGBA")
    region.alpha_composite(m.sfx)
    strip.paste(region.convert("RGB"), xy)
    return (xy[0], xy[1], xy[0] + m.sfx.width, xy[1] + m.sfx.height)


# --------------------------------------------------------------------------- placement

Box = tuple[int, int, int, int]


@dataclass
class Placed:
    panel_id: str
    idx: int
    kind: str
    box: Box
    extent: Box
    tail_tip: tuple[int, int] | None
    text: str
    font_px: int


@dataclass
class Overflow:
    panel_id: str
    idx: int
    kind: str
    lost_text: str
    reason: str  # truncated | unplaced | carry_next_panel (nothing lost, set in a later panel) | continued (info)


def _integral(a: np.ndarray) -> np.ndarray:
    ii = np.zeros((a.shape[0] + 1, a.shape[1] + 1), dtype=np.float64)
    ii[1:, 1:] = a.cumsum(0).cumsum(1)
    return ii


def _sums(ii: np.ndarray, ch: int, cw: int) -> np.ndarray:
    return ii[ch:, cw:] - ii[:-ch, cw:] - ii[ch:, :-cw] + ii[:-ch, :-cw]


class CostMap:
    """Per-cell cost over a panel: salient and skin cells (from `estimate_subject`) plus padded face boxes."""

    def __init__(self, rect: Box, cell: int, weight: np.ndarray | None, faces: list[Box], obstacles: list[Box]):
        self.rect, self.cell = rect, cell
        self.faces = faces
        self.cols = max((rect[2] - rect[0]) // cell, 1)
        self.rows = max((rect[3] - rect[1]) // cell, 1)
        cost = np.zeros((self.rows, self.cols), dtype=np.float32)
        if weight is not None and weight.size:
            im = Image.fromarray((np.clip(weight / 3.0, 0, 1) * 255).astype(np.uint8))
            cost += np.asarray(im.resize((self.cols, self.rows), Image.Resampling.BILINEAR), dtype=np.float32) / 255.0
        for f in faces:
            r0, r1, c0, c1 = self._cells(f, cell * 1.5)
            cost[r0:r1, c0:c1] += 24.0
        self.cost = cost
        self.occ = np.zeros((self.rows, self.cols), dtype=np.float32)
        for ob in obstacles:
            self.block(ob, 0)

    def _cells(self, b: Box, pad: float) -> tuple[int, int, int, int]:
        x0, y0, x1, y1 = b[0] - self.rect[0] - pad, b[1] - self.rect[1] - pad, b[2] - self.rect[0] + pad, b[3] - self.rect[1] + pad
        c = self.cell
        return (max(math.floor(y0 / c), 0), min(math.ceil(y1 / c), self.rows),
                max(math.floor(x0 / c), 0), min(math.ceil(x1 / c), self.cols))

    def block(self, b: Box, clearance: int) -> None:
        r0, r1, c0, c1 = self._cells(b, clearance)
        self.occ[r0:r1, c0:c1] = 1.0

    def block_segment(self, p0: tuple[float, float], p1: tuple[float, float], half_width: int) -> None:
        """Reserve the band a tail occupies; blocking only the box left later balloons free to cover an earlier tail."""
        n = max(math.ceil(math.hypot(p1[0] - p0[0], p1[1] - p0[1]) / (self.cell / 2)), 1)
        for i in range(n + 1):
            x, y = p0[0] + (p1[0] - p0[0]) * i / n, p0[1] + (p1[1] - p0[1]) * i / n
            self.block((x, y, x, y), half_width)

    def best(
        self, size: tuple[int, int], align: str | None, margin: int, prev_row: int,
        after: Box | None = None, top_caption: bool = False, following: int = 0,
    ) -> tuple[int, int] | None:
        c = self.cell
        cw, ch = max(math.ceil(size[0] / c), 1), max(math.ceil(size[1] / c), 1)
        m = max(margin // c, 1)
        if cw + 2 * m > self.cols or ch + 2 * m > self.rows:
            return None
        mean = _sums(_integral(self.cost), ch, cw) / (cw * ch)
        busy = _sums(_integral(self.occ), ch, cw)
        total = mean.copy()
        rows, cols = total.shape
        rr = np.arange(rows)[:, None]
        cc = np.arange(cols)[None, :]
        # Each letter still to come needs room below this one, so the earlier ones sit higher.
        total += (0.9 + 2.0 * following) * rr / max(rows, 1)
        total += np.where(rr < prev_row - 1, 3.0, 0.0)
        if top_caption:
            # Prefer the top band while letting faces and occupied space move a caption down.
            total += np.where(rr + ch > self.rows / 3, 2.0, 0.0)
        if after is not None:
            # Read next means below the last box, or beside it and no higher. This was only a preference, and a speech's
            # middle line was set above its opening to keep clear of a face (chapter 1, 2026-12-24).
            top, left = rr * c + self.rect[1], cc * c + self.rect[0]
            total[~((top >= after[3]) | ((top >= after[1]) & (left >= after[2])))] = np.inf
        total[busy > 0] = np.inf
        total[:m] = np.inf
        total[max(rows - m, 0):] = np.inf
        total[:, :m] = np.inf
        total[:, max(cols - m, 0):] = np.inf
        if align == "center":
            total = np.where(np.abs(cc - (cols - 1) / 2) <= 1, total, np.inf)
        elif align == "left":
            total = np.where(cc <= m + 1, total, np.inf)
        x = self.rect[0] + cc * c
        y = self.rect[1] + rr * c
        if align == "center":
            x = self.rect[0] + (self.rect[2] - self.rect[0] - size[0]) // 2
        # Grid rounding can push a box's right or bottom edge past the panel rect; reject any out-of-bounds spot.
        out_of_bounds = (
            (x < self.rect[0])
            | (x + size[0] > self.rect[2])
            | (y < self.rect[1])
            | (y + size[1] > self.rect[3])
        )
        # A centred box has one x for every column, so the mask is a single column until broadcast.
        total[np.broadcast_to(out_of_bounds, total.shape)] = np.inf
        if self.faces:
            covered, crowd = np.zeros(total.shape, dtype=bool), np.zeros(total.shape, dtype=bool)
            for x0, y0, x1, y1 in self.faces:
                hit = (x < x1) & (x + size[0] > x0) & (y < y1) & (y + size[1] > y0)
                if y1 - y0 >= _FACE_SHARE * (self.rect[3] - self.rect[1]):
                    covered |= hit
                else:
                    crowd |= hit
            # Far worse than any clear spot, but finite: an infinite cost dropped the line when every spot met a face.
            total[covered] += 1e9
            total[crowd] += 5.0
        flat = int(np.argmin(total))
        r, col = divmod(flat, cols)
        if not np.isfinite(total[r, col]):
            return None
        x = self.rect[0] + col * c
        if align == "center":
            x = self.rect[0] + (self.rect[2] - self.rect[0] - size[0]) // 2
        return x, self.rect[1] + r * c


def _nearest_on_box(face: Box, frm: tuple[float, float]) -> tuple[float, float]:
    return (min(max(frm[0], face[0]), face[2]), min(max(frm[1], face[1]), face[3]))


def map_speakers_to_boxes(
    cast, face_boxes: list[Box] | None, person_boxes: list[Box] | None = None, spatial_blocking: dict | None = None,
) -> dict[str, Box]:
    """Name each detected face, or return {} when the mapping would be a guess.

    Unlabelled detector boxes used to be handed the speaker whenever a panel held exactly one face, so a tail
    pointed at a bystander whenever the speaker was off-panel. Only two sources are trusted: explicit left/right/centre
    blocking that covers every visible cast member with as many faces, or a single member with a single face."""
    if face_boxes is None:
        return {}
    anchors = list(face_boxes)
    if person_boxes:
        anchors = [f for f in anchors if any(
            p[0] <= (f[0] + f[2]) / 2 <= p[2] and p[1] <= (f[1] + f[3]) / 2 <= p[3] for p in person_boxes)]
    ids = [c.entity_id for c in cast if not getattr(c, "withheld", False)]
    if not ids or not anchors:
        return {}
    slots = {a.get("entity_id"): a.get("position") for a in (spatial_blocking or {}).get("actors", [])}
    from echotales.pipeline.render.spatial import order_explicit_slots

    ordered_ids = order_explicit_slots([(i, slots.get(i)) for i in ids])
    if ordered_ids and len(ordered_ids) == len(anchors):
        ordered = sorted(anchors, key=lambda b: b[0] + b[2])
        return dict(zip(ordered_ids, ordered, strict=True))
    if len(ids) == 1:
        # One person drawn large with onlookers far behind: the face four times any other is theirs.
        big, *rest = sorted(anchors, key=lambda b: (b[0] - b[2]) * (b[3] - b[1]))
        if all((big[2] - big[0]) * (big[3] - big[1]) >= 4 * (b[2] - b[0]) * (b[3] - b[1]) for b in rest):
            return {ids[0]: big}
    return {}


def _segment_hits_box(p0: tuple[float, float], p1: tuple[float, float], box: Box, pad: float = 0) -> bool:
    """Liang-Barsky: does the segment p0-p1 touch `box` grown by `pad`?"""
    dx, dy = p1[0] - p0[0], p1[1] - p0[1]
    lo, hi = 0.0, 1.0
    for d, q in ((-dx, p0[0] - (box[0] - pad)), (dx, (box[2] + pad) - p0[0]),
                 (-dy, p0[1] - (box[1] - pad)), (dy, (box[3] + pad) - p0[1])):
        if d == 0:
            if q < 0:
                return False
            continue
        t = q / d
        if d < 0:
            lo = max(lo, t)
        else:
            hi = min(hi, t)
        if lo > hi:
            return False
    return True


def _tail_segment(box: Box, tip: tuple[int, int], max_len: float) -> tuple[tuple[float, float], tuple[float, float]]:
    """Balloon-edge start and the end of the tail as `draw_letter` paints it (clipped to `max_len`)."""
    cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    _, end, _, length = _tail_geometry(box, tip, half_w=0, max_len=max_len)
    dist = math.hypot(end[0] - cx, end[1] - cy) or 1.0
    ux, uy = (end[0] - cx) / dist, (end[1] - cy) / dist
    return (end[0] - ux * length, end[1] - uy * length), end


def tail_target(
    box: Box, faces: dict[str, Box], speaker_id: str | None, all_faces: list[Box], centroid: tuple[int, int] | None,
    gap: int,
) -> tuple[int, int] | None:
    """Where a tail points: the named speaker's face, else nowhere. The sole-face and centroid fallbacks pointed
    tails at bystanders (a speaker off-panel, a second person unlabelled); a letter with no tail is read as
    off-panel speech, a wrong tail is read as a wrong speaker. `all_faces`, `centroid` and `gap` stay in the
    signature for existing callers."""
    face = faces.get(speaker_id) if speaker_id else None
    if face is None:
        return None
    cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    px, py = _nearest_on_box(face, (cx, cy))
    fx, fy = (face[0] + face[2]) / 2, (face[1] + face[3]) / 2
    # Stop short of the face centre: the tip touches the head's edge, it does not enter the eyes.
    return int(px + (fx - px) * 0.12), int(py + (fy - py) * 0.12)


def place_panel(
    panel_id: str, rect: Box, measured: list[Measured], *, style: StyleTable, layer: LayerStyle,
    weight: np.ndarray | None, faces: dict[str, Box], obstacles: list[Box], centroid: tuple[int, int] | None,
    redo=None, allow_split: bool = True, carry_next_panel: bool = True,
    avoid_faces: Sequence[Box] = (), top_captions: Collection[int] = (),
) -> tuple[list[tuple[Measured, Box, tuple[int, int] | None]], list[Overflow]]:
    """Choose a box for each letter. `redo(m, scale_down)` re-measures a letter smaller when it finds no room.

    Nothing is dropped: a carry-forward remainder becomes continuation balloons placed right after it, and a letter
    (or continuation) with no room is reported as `carry_next_panel` for the caller to set on the next panel."""
    s = style.s
    cell = max(s(16), 6)
    all_faces = list(dict.fromkeys([*faces.values(), *avoid_faces]))
    cm = CostMap(rect, cell, weight, all_faces, obstacles)
    out: list[tuple[Measured, Box, tuple[int, int] | None]] = []
    over: list[Overflow] = []
    prev_row = 0
    last_box: Box | None = None
    letter_carried = False
    margin = s(40)
    taken: list[Box] = []
    pw, ph = rect[2] - rect[0], rect[3] - rect[1]

    def default_redo(m: Measured, att: float) -> Measured:
        return measure(m.idx, m.letter, style, layer, panel_w=m.panel_w or pw, panel_h=ph, scale_down=att,
                       carry_overflow=m.carried or m.continued, page_w=style.width)

    redo = redo or default_redo
    # Balloons first in reading order, SFX last: sound effects take whatever art the balloons left free.
    queue = deque([m for m in measured if m.kind != LetterKind.SFX] + [m for m in measured if m.kind == LetterKind.SFX])
    while queue:
        m = queue.popleft()
        if m.lost and not m.carried:
            over.append(Overflow(panel_id, m.idx, m.kind.value, m.lost, "truncated"))
        pos = None
        cur = m
        top_caption = m.idx in top_captions
        # Once a letter has to carry, every later one follows it to keep the reading order.
        attempts = () if letter_carried and m.kind != LetterKind.SFX else (1.0, 0.88, 0.78)
        for att in attempts:
            cur = m if att == 1.0 else replace(redo(m, att), continued=m.continued)
            align = "center" if cur.kind in CENTRED else ("left" if cur.kind == LetterKind.NAME_CARD else None)
            if cur.kind == LetterKind.SFX:
                pos = cm.best(cur.size, None, s(10), 0)
            else:
                pos = cm.best(cur.size, align, margin, 0 if top_caption else prev_row, last_box, top_caption,
                              sum(q.kind != LetterKind.SFX for q in queue))
            if pos:
                break
        on_face = pos is not None and any(
            pos[0] < f[2] and pos[0] + cur.size[0] > f[0] and pos[1] < f[3] and pos[1] + cur.size[1] > f[1]
            for f in cm.faces if f[3] - f[1] >= _FACE_SHARE * ph)
        if (pos is None or on_face) and allow_split and m.kind in {LetterKind.SPEECH, LetterKind.THOUGHT} \
                and all_faces and not m.continued:
            # Try splitting at sentence ends to fit inside the clear band above or below detected faces.
            top_band = min(f[1] for f in all_faces) - rect[1] - margin
            bot_band = rect[3] - max(f[3] for f in all_faces) - margin
            band_h = max(top_band, bot_band)
            if band_h >= s(60):
                parts = split_oversized_balloon(m, style, layer, art_w=pw, art_h=ph, max_h=band_h)
                if len(parts) > 1:
                    queue.extendleft(reversed(parts))
                    continue
        if on_face and carry_next_panel and m.kind != LetterKind.SFX:
            pos = None  # words under the picture are read; a covered face is lost
        if pos is None:
            if not carry_next_panel:
                over.append(Overflow(panel_id, m.idx, m.kind.value, m.letter.text, "unplaced"))
                continue
            letter_carried |= m.kind != LetterKind.SFX
            # A continuation that fails takes the rest of its letter with it, so the next panel reads in order.
            carried = [letter_display_text(m.letter)]
            while queue and queue[0].continued and queue[0].idx == m.idx:
                carried.append(letter_display_text(queue.popleft().letter))
            over.append(Overflow(panel_id, m.idx, m.kind.value, " ".join(carried), "carry_next_panel"))
            continue
        if cur.lost and cur.carried:
            if allow_split:
                over.append(Overflow(panel_id, cur.idx, cur.kind.value, cur.lost, "continued"))
                first, *rest = split_measured(cur, style, layer, panel_w=cur.panel_w or pw, panel_h=ph, page_w=style.width)
                queue.extendleft(reversed(rest))
                cur = first
            else:
                over.append(Overflow(panel_id, cur.idx, cur.kind.value, cur.lost, "carry_next_panel"))
        box = (pos[0], pos[1], pos[0] + cur.size[0], pos[1] + cur.size[1])
        if box[2] > rect[2] or box[3] > rect[3] or box[0] < rect[0] or box[1] < rect[1]:
            if carry_next_panel:
                over.append(Overflow(panel_id, cur.idx, cur.kind.value, letter_display_text(cur.letter), "carry_next_panel"))
            else:
                over.append(Overflow(panel_id, cur.idx, cur.kind.value, letter_display_text(cur.letter), "unplaced"))
            continue
        tip = None
        if cur.kind in TAILED and not cur.continued:
            tip = tail_target(box, faces, cur.letter.speaker_id, all_faces, centroid, s(24))
        if tip is not None:
            start, end = _tail_segment(box, tip, s(210))
            # Suppress the tail rather than stab a bystander's face or an earlier balloon: a missing tail reads as
            # off-panel speech, a tail through someone else reads as that person speaking.
            own_face = faces.get(cur.letter.speaker_id) if cur.letter.speaker_id else None
            rivals = [b for b in all_faces if b != own_face] + taken
            if any(_segment_hits_box(start, end, b) for b in rivals):
                tip = None
        pad = s(46) if cur.kind in TAILED else s(22)
        cm.block(box, pad)
        if tip is not None:
            cm.block_segment(_tail_segment(box, tip, s(210))[0], tip, s(18))
        taken.append(box)
        if cur.kind != LetterKind.SFX:
            prev_row = max(prev_row, (box[1] - rect[1]) // cell)
            last_box = box
        out.append((cur, box, tip))
    return out, over
