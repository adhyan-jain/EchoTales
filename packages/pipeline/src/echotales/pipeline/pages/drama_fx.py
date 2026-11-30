"""Drama FX layer: speed lines, impact bursts, per-layer contrast grade, screentone and brush-style SFX, drawn over panels.

Why (owner, 2026-11-28): even a relevant Z-Image panel read as flat next to real manhwa, whose drama is partly drawn on top of
the picture, not in it: radial speed lines at a shout, a white burst behind the sound effect, a darker vignette on a peak, halftone
screentone on a memory. The model cannot be trusted to paint these (Z-Image has no CFG, EVOLUTION 4.171), and they are
arithmetic, so they are a post layer keyed by the same schema enums (`Purpose`, `Layer`, `Shape`) as the prompt table in
`render/drama.py`, switchable per call so the bake-off can show it on and off. Nothing here names a work or a person; the
grades reuse `render/palette.py` (the S-curve) and `render/lightgrade.py`'s notion of low-key light.

No font is downloaded: the brush SFX is the existing display font drawn with a rough edge (noise-eroded alpha), a dry-brush
stroke look from the glyph outline."""

from __future__ import annotations

import math
import random

import numpy as np
from echotales.pipeline.pages import grammar_lettering as gl
from echotales.pipeline.render.drama import is_peak
from echotales.pipeline.storyboard.schema import Layer, Panel, Purpose, Shape
from PIL import Image, ImageDraw, ImageFilter

#: Purposes that get focus lines (converging on the face) rather than speed lines (a direction of travel).
_FOCUS = frozenset({Purpose.EXTREME_CLOSE, Purpose.REACTION, Purpose.CROWD_INDIVIDUAL, Purpose.COLD_OPEN})
_SCREENTONE = frozenset({Layer.MEMORY, Layer.LORE})
#: Per layer (vignette strength, contrast). A peak adds to both; a calm beat keeps the layer's base so the peak reads as a peak.
_LAYER_GRADE = {
    Layer.PRESENT: (0.30, 1.06), Layer.PAST: (0.38, 1.12), Layer.MEMORY: (0.22, 1.02),
    Layer.LORE: (0.25, 1.15), Layer.IMAGINED: (0.35, 1.08), Layer.DREAM: (0.28, 1.04),
}
#: Emotion -> (saturation scale, RGB shadow tint, extra vignette, extra contrast).
_EMOTION_GRADE = {
    "dread": (0.58, (0.86, 0.88, 1.06), 0.16, 0.08),
    "fear": (0.62, (0.86, 0.90, 1.08), 0.14, 0.06),
    "menace": (0.55, (0.88, 0.85, 1.02), 0.18, 0.10),
    "tense": (0.76, (0.94, 0.96, 1.04), 0.08, 0.05),
    "fury": (0.88, (1.12, 0.88, 0.84), 0.14, 0.12),
    "rage": (0.88, (1.14, 0.86, 0.82), 0.16, 0.14),
    "bloodlust": (0.78, (1.16, 0.82, 0.82), 0.18, 0.14),
    "sorrow": (0.52, (0.86, 0.88, 1.12), 0.14, 0.04),
    "despair": (0.45, (0.84, 0.86, 1.14), 0.18, 0.08),
    "shock": (0.72, (0.96, 0.96, 1.02), 0.12, 0.10),
    "cold": (0.65, (0.88, 0.94, 1.08), 0.08, 0.06),
}
_SHIVER_EMOTIONS = frozenset({"fear", "shock", "cold", "tremble", "dread", "terror"})
_GLOOM_EMOTIONS = frozenset({"dread", "despair", "sorrow", "grim", "menace", "fear"})
_BLOOD_EMOTIONS = frozenset({"fury", "rage", "bloodlust", "violent", "hostile"})


def _arr(img: Image.Image) -> np.ndarray:
    return np.asarray(img.convert("RGB"), dtype=np.float32)


def _img(a: np.ndarray) -> Image.Image:
    return Image.fromarray(np.clip(a, 0, 255).astype(np.uint8))


def speed_lines(size: tuple[int, int], *, centre: tuple[float, float] = (0.5, 0.45), count: int = 110, seed: int = 0,
                inner: float = 0.28, colour: tuple[int, int, int] = (255, 255, 255), width: float = 1.0,
                opacity: float = 1.0) -> Image.Image:
    """RGBA radial lines from the frame edge toward `centre`, stopping at `inner` of the half-diagonal so the subject stays clear.
    Line width tapers to a point at the inner end, as drawn lines do. `width` scales the lines' angular width and `opacity` their
    alpha: round 1's peak lines (half-width 0.0015-0.006 rad, alpha 70-150) were barely visible on the sheets, so peaks now pass
    a width of 2.6 and a higher opacity."""
    w, h = size
    layer = Image.new("RGBA", size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    rng = random.Random(seed)
    cx, cy = centre[0] * w, centre[1] * h
    reach = math.hypot(w, h)
    for _ in range(count):
        ang = rng.uniform(0, math.tau)
        r0 = reach * rng.uniform(inner, inner + 0.22)
        r1 = reach * rng.uniform(0.62, 0.85)
        half = rng.uniform(0.0015, 0.006) * width
        p0 = (cx + math.cos(ang) * r0, cy + math.sin(ang) * r0)
        a1, a2 = ang - half, ang + half
        p1 = (cx + math.cos(a1) * r1, cy + math.sin(a1) * r1)
        p2 = (cx + math.cos(a2) * r1, cy + math.sin(a2) * r1)
        d.polygon([p0, p1, p2], fill=(*colour, min(int(rng.randint(70, 150) * opacity), 255)))
    return layer


def screentone(size: tuple[int, int], *, pitch: int = 9, angle_deg: float = 45.0) -> np.ndarray:
    """A 0..1 halftone-dot field (1 = ink dot) at `pitch` px on a 45 degree grid. A numpy field rather than a drawn grid so
    it is exact at any size and testable."""
    w, h = size
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    a = math.radians(angle_deg)
    u = (xx * math.cos(a) + yy * math.sin(a)) / pitch
    v = (-xx * math.sin(a) + yy * math.cos(a)) / pitch
    dist = np.sqrt((u - np.round(u)) ** 2 + (v - np.round(v)) ** 2)
    return (dist < 0.30).astype(np.float32)


def _emotion_key(emotion: str) -> str:
    low = (emotion or "").lower()
    for k in _EMOTION_GRADE:
        if k in low:
            return k
    return ""


def shiver_squiggles(
    size: tuple[int, int], *, centre: tuple[float, float] = (0.5, 0.45), seed: int = 0, count: int = 18
) -> Image.Image:
    """Deterministic vibrating/squiggly contour arcs around the subject perimeter for fear, cold, or shock."""
    w, h = size
    layer = Image.new("RGBA", size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    rng = random.Random(seed ^ 0x51A)
    cx, cy = w * centre[0], h * centre[1]
    rx, ry = w * 0.24, h * 0.26
    stroke = max(2, w // 360)
    for _ in range(count):
        base_ang = rng.uniform(-math.pi * 0.85, math.pi * 0.85)
        span = rng.uniform(0.22, 0.45)
        r_off = rng.uniform(0.92, 1.18)
        pts = []
        steps = 10
        for j in range(steps):
            t = j / (steps - 1)
            ang = base_ang + (t - 0.5) * span
            jit = math.sin(j * 2.7 + rng.uniform(0, 1.5)) * (w * 0.008)
            px = cx + math.cos(ang) * (rx * r_off + jit)
            py = cy + math.sin(ang) * (ry * r_off + jit)
            pts.append((px, py))
        alpha = rng.randint(120, 200)
        d.line(pts, fill=(16, 18, 26, alpha), width=stroke)
    return layer


def gloom_hatch(size: tuple[int, int], *, seed: int = 0, density: int = 90) -> Image.Image:
    """Fine vertical parallel ink hatching lines across the upper frame/brow for dread and despair."""
    w, h = size
    layer = Image.new("RGBA", size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    rng = random.Random(seed ^ 0x610)
    stroke = max(1, w // 550)
    top_band = int(h * 0.38)
    for _ in range(density):
        x = rng.randint(0, w - 1)
        y0 = rng.randint(0, int(h * 0.08))
        y1 = rng.randint(int(h * 0.16), top_band)
        alpha = rng.randint(55, 130)
        d.line([(x, y0), (x, y1)], fill=(12, 12, 18, alpha), width=stroke)
    return layer


def ink_slash_border(
    size: tuple[int, int], *, seed: int = 0, colour: tuple[int, int, int] = (14, 14, 18), count: int = 14
) -> Image.Image:
    """Dry-brush jagged edge slashes along frame borders for violent/climactic peaks."""
    w, h = size
    layer = Image.new("RGBA", size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    rng = random.Random(seed ^ 0xB40)
    for i in range(count):
        from_bottom = i % 2 == 0
        x0 = rng.uniform(0, w)
        y0 = h if from_bottom else 0
        dx = rng.uniform(-w * 0.18, w * 0.18)
        dy = -rng.uniform(h * 0.08, h * 0.24) if from_bottom else rng.uniform(h * 0.08, h * 0.24)
        hw = rng.uniform(w * 0.008, w * 0.025)
        pts = [(x0 - hw, y0), (x0 + hw, y0), (x0 + dx, y0 + dy)]
        d.polygon(pts, fill=(*colour, rng.randint(160, 235)))
    return layer


def apply_panel_fx(img: Image.Image, panel: Panel, *, seed: int = 0, centre: tuple[float, float] = (0.5, 0.45)) -> Image.Image:
    """Grade and decorate one panel picture by its purpose, emotion, and layer. Returns a new RGB image."""
    peak = is_peak(panel)
    w, h = img.size
    a = _arr(img)
    vig, con = _LAYER_GRADE[panel.layer]
    ekey = _emotion_key(panel.emotion)
    if ekey:
        sat, tint, evig, econ = _EMOTION_GRADE[ekey]
        vig += evig
        con += econ
        lum_px = (a @ np.array([0.299, 0.587, 0.114], dtype=np.float32))[..., None]
        a = lum_px + (a - lum_px) * sat
        a = a * np.array(tint, dtype=np.float32)[None, None, :]
    if peak:
        # Round 1 added 0.22 and the vignette was barely visible beside the reference peaks; 0.40 darkens the corners clearly.
        vig, con = vig + 0.40, con + 0.14
    a = np.clip((a - 128.0) * con + 128.0, 0, 255)
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    d = np.sqrt(((xx - w * centre[0]) / (w / 1.4)) ** 2 + ((yy - h * centre[1]) / (h / 1.4)) ** 2)
    v = (np.clip((d - 0.45) / 0.9, 0, 1) ** 1.5 * vig)[..., None]
    a = a * (1 - v)
    if panel.layer in _SCREENTONE:
        # Dots only in the dark half of the picture, as a printed tone: it keeps highlights clean and reads as print, not noise.
        lum = a @ np.array([0.299, 0.587, 0.114], dtype=np.float32)
        dark = np.clip((150.0 - lum) / 150.0, 0, 1)[..., None]
        dots = screentone((w, h), pitch=max(w // 110, 6))[..., None]
        a = a * (1 - 0.30 * dark * dots)
    out = _img(a).convert("RGBA")
    emo_low = (panel.emotion or "").lower()
    if panel.shape is not Shape.TEXT_ONLY:
        if any(tok in emo_low for tok in _GLOOM_EMOTIONS):
            out.alpha_composite(gloom_hatch(out.size, seed=seed))
        if any(tok in emo_low for tok in _SHIVER_EMOTIONS):
            out.alpha_composite(shiver_squiggles(out.size, centre=centre, seed=seed))
        is_kinetic = (
            panel.purpose in (Purpose.COLD_OPEN, Purpose.EXTREME_CLOSE, Purpose.CROWD_INDIVIDUAL)
            or any(k in emo_low for k in ("rage", "fury", "shock", "alarm", "terror", "bloodlust", "threaten", "chaotic", "destructive"))
            or any(k in (panel.visual or "").lower() for k in ("explod", "detonat", "shatter", "surge", "lunge", "slash", "scream", "roar", "charge"))
        ) and not any(k in emo_low for k in ("reverent", "devoted", "thoughtful", "polite", "deferential", "pensive", "peaceful"))
        if peak and is_kinetic:
            if panel.purpose in _FOCUS:
                out.alpha_composite(speed_lines(out.size, centre=centre, seed=seed, count=240, inner=0.30, width=2.6, opacity=1.6))
            elif panel.shape in (Shape.TALL, Shape.BLEED, Shape.DIAGONAL) or panel.purpose in (Purpose.HERO, Purpose.TRANSITION):
                out.alpha_composite(speed_lines(out.size, centre=centre, seed=seed, count=160, inner=0.38, width=2.6, opacity=1.6))
            if panel.layer is Layer.PAST or any(tok in emo_low for tok in _BLOOD_EMOTIONS):
                out.alpha_composite(ink_slash_border(out.size, seed=seed))
    return out.convert("RGB")


def burst(size: int, *, seed: int = 0, points: int = 18, fill: tuple[int, int, int] = (255, 255, 255),
          edge: tuple[int, int, int] = (0, 0, 0)) -> Image.Image:
    """An RGBA jagged impact star of `size` px, drawn behind SFX so a sound reads as an event."""
    rng = random.Random(seed)
    pad = size // 10
    img = Image.new("RGBA", (size + 2 * pad, size + 2 * pad), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    c = size / 2 + pad
    pts = []
    for i in range(points * 2):
        ang = math.tau * i / (points * 2) + rng.uniform(-0.04, 0.04)
        r = size / 2 * (1.0 if i % 2 == 0 else rng.uniform(0.55, 0.72)) * rng.uniform(0.9, 1.0)
        pts.append((c + math.cos(ang) * r, c + math.sin(ang) * r))
    d.polygon([(x + size * 0.015, y + size * 0.015) for x, y in pts], fill=(0, 0, 0, 120))
    d.polygon(pts, fill=(*fill, 235), outline=(*edge, 255), width=max(size // 90, 2))
    return img


def brush_sfx(text: str, px: int, fill: tuple[int, int, int], edge: tuple[int, int, int], *, seed: int = 0) -> Image.Image:
    """Hand-brushed SFX: the display font at a heavy stroke, edge eroded by noise and streaked in the stroke direction (dry brush)."""
    f = gl.font("display", max(px, 12))
    text = text.upper()
    pad = int(px * 0.4)
    w = int(sum(f.getlength(c) for c in text) + 2 * pad + px * 0.1 * len(text))
    h = int(px * 1.9)
    stroke = max(3, int(px * 0.11))
    base = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(base)
    x = pad
    rng = random.Random(seed)
    for ch in text:
        dy = int(rng.uniform(-0.08, 0.08) * px)
        d.text((x, h // 2 + dy), ch, font=f, fill=(*edge, 255), anchor="lm", stroke_width=stroke)
        d.text((x, h // 2 + dy), ch, font=f, fill=(*fill, 255), anchor="lm")
        x += f.getlength(ch) + px * 0.1
    alpha = np.asarray(base.getchannel("A"), dtype=np.float32) / 255.0
    nrng = np.random.default_rng(seed)
    # Streaks: noise stretched along x, so the erosion looks like bristle drag and not film grain.
    noise = nrng.random((h, w // 12 + 2)).astype(np.float32)
    streak = np.asarray(Image.fromarray((noise * 255).astype(np.uint8)).resize((w, h), Image.Resampling.BICUBIC), dtype=np.float32) / 255.0
    edge_zone = np.asarray(base.getchannel("A").filter(ImageFilter.GaussianBlur(max(stroke // 2, 2))), dtype=np.float32) / 255.0
    rough = np.where(edge_zone < 0.85, (streak > 0.38 + 0.25 * (1 - edge_zone)).astype(np.float32), 1.0)
    base.putalpha(Image.fromarray((alpha * rough * 255).astype(np.uint8)))
    angle = ((seed >> 3) % 21) - 10
    out = base.rotate(angle, expand=True, resample=Image.Resampling.BICUBIC)
    bbox = out.getbbox()
    return out.crop(bbox) if bbox else out


def draw_burst_and_brush(strip: Image.Image, m: gl.Measured, xy: tuple[int, int], fill, edge, *, seed: int = 0) -> tuple[int, int, int, int]:
    """Replace `gl.draw_sfx` when the FX layer is on: burst behind, brushed lettering on top, inside the measured SFX box."""
    assert m.sfx is not None
    bw, bh = m.sfx.size
    brush = brush_sfx(m.letter.text, m.font_px, fill, edge, seed=seed)
    k = min(bw / brush.width, bh / brush.height, 1.0)
    if k < 1.0:
        brush = brush.resize((max(int(brush.width * k), 1), max(int(brush.height * k), 1)), Image.Resampling.LANCZOS)
    star_size = int(min(max(bw, bh) * 1.15, strip.width * 0.55))
    star = burst(star_size, seed=seed)
    # Keep the burst subtle and translucent so it never hides the panel art under a giant opaque white cloud.
    star.putalpha(star.getchannel("A").point(lambda a: a // 4))
    cx, cy = xy[0] + bw // 2, xy[1] + bh // 2
    # Only the star's own window is composited: the strip is ~1600 x 30000 px and a full-strip alpha composite per SFX is slow.
    x0, y0 = max(cx - star.width // 2, 0), max(cy - star.height // 2, 0)
    box = (x0, y0, min(x0 + star.width, strip.width), min(y0 + star.height, strip.height))
    region = strip.crop(box).convert("RGBA")
    region.alpha_composite(star, (0, 0), (0, 0, box[2] - box[0], box[3] - box[1]))
    region.alpha_composite(brush, (max(cx - brush.width // 2 - x0, 0), max(cy - brush.height // 2 - y0, 0)))
    strip.paste(region.convert("RGB"), box[:2])
    return (xy[0], xy[1], xy[0] + bw, xy[1] + bh)
