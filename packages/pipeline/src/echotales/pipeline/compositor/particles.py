"""Phase 6a Deterministic Atmospheric Particle & Lighting VFX Overlays for 2.5D Composition.

Zero external weights required — renders crisp RGBA particle passes (`rain`, `blood_mist`,
`embers`, `cicada_glow`, `light_shafts`) deterministically per frame index for seamless looping.
"""

from __future__ import annotations

import math
import random
from typing import Literal

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

ParticleKind = Literal["rain", "blood_mist", "embers", "cicada_glow", "light_shafts"]


def infer_particle_kind(visual: str, *, place: str = "", emotion: str = "") -> ParticleKind | None:
    """Infer atmospheric VFX pass from panel visuals and scene mood (no hardcoded chapter IDs)."""
    blob = f"{visual} {place} {emotion}".lower()
    if any(k in blob for k in ("rain", "drizzle", "downpour", "storm", "wet window")):
        return "rain"
    if any(k in blob for k in ("blood", "wound", "crimson", "slaughter", "carnage")):
        return "blood_mist"
    if any(k in blob for k in ("cicada", "spring autumn", "bioluminescent", "green glow")):
        return "cicada_glow"
    if any(k in blob for k in ("fire", "ember", "explosion", "boom", "flame", "torch", "burn")):
        return "embers"
    if any(k in blob for k in ("sunlight", "sunset", "moonlight", "shafts", "lantern", "hall")):
        return "light_shafts"
    return None


def render_particle_frame(
    kind: ParticleKind,
    width: int,
    height: int,
    frame_idx: int,
    total_frames: int,
    *,
    seed: int = 1337,
) -> Image.Image:
    """Render one transparent RGBA atmospheric VFX overlay at `(width, height)`."""
    t = frame_idx / max(1, total_frames)
    layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    rng = random.Random(seed)

    if kind == "rain":
        n_drops = max(40, width // 14)
        for _ in range(n_drops):
            x0 = rng.randint(0, width - 1)
            y0 = rng.randint(0, height - 1)
            speed = rng.uniform(1.6, 2.8)
            length = rng.randint(max(18, height // 40), max(36, height // 20))
            dx = -int(length * 0.18)
            y = int((y0 + t * height * speed) % height)
            x = int((x0 + dx * (t * 6.0)) % width)
            alpha = rng.randint(45, 110)
            draw.line([(x, y), (x + dx, y + length)], fill=(205, 225, 245, alpha), width=max(1, width // 540))
        return layer

    if kind == "blood_mist":
        y_grid, x_grid = np.mgrid[0:height:4, 0:width:4].astype(np.float32)
        phase = t * 2.0 * math.pi
        wave = (
            np.sin(x_grid / max(32.0, width * 0.25) + phase)
            + np.cos(y_grid / max(32.0, height * 0.22) - phase * 0.7)
        ) * 0.25 + 0.5
        edge = np.clip((y_grid / max(1.0, float(height))) ** 1.4, 0.05, 0.9)
        alpha = np.clip(wave * edge * 58.0, 0, 75).astype(np.uint8)
        small = np.zeros((alpha.shape[0], alpha.shape[1], 4), dtype=np.uint8)
        small[..., 0] = 135
        small[..., 1] = 18
        small[..., 2] = 24
        small[..., 3] = alpha
        return Image.fromarray(small, mode="RGBA").resize((width, height), Image.Resampling.BILINEAR)

    if kind in ("embers", "cicada_glow"):
        n_pts = 38 if kind == "embers" else 28
        color = (255, 155, 55) if kind == "embers" else (140, 235, 165)
        for i in range(n_pts):
            bx = rng.uniform(0.05, 0.95) * width
            by = rng.uniform(0.1, 0.95) * height
            drift = math.sin(t * 2.0 * math.pi + i) * width * 0.03
            rise = t * height * rng.uniform(0.35, 0.75)
            px = int((bx + drift) % width)
            py = int((by - rise) % height)
            rad = rng.randint(max(2, width // 360), max(5, width // 160))
            alpha = int(110 + 95 * (0.5 + 0.5 * math.sin(t * 4.0 * math.pi + i)))
            draw.ellipse([(px - rad * 2, py - rad * 2), (px + rad * 2, py + rad * 2)], fill=(*color, alpha // 3))
            draw.ellipse([(px - rad, py - rad), (px + rad, py + rad)], fill=(*color, min(230, alpha)))
        return layer.filter(ImageFilter.GaussianBlur(radius=max(1, width // 540)))

    # light_shafts
    cx = int(width * (0.32 + 0.12 * math.sin(t * math.pi)))
    for i in range(4):
        sx = int(cx + (i - 1.5) * width * 0.14)
        sw = max(24, width // 9)
        poly = [(sx, 0), (sx + sw, 0), (sx + int(sw * 2.2), height), (sx + int(sw * 0.7), height)]
        draw.polygon(poly, fill=(255, 240, 200, 18))
    return layer.filter(ImageFilter.GaussianBlur(radius=max(4, width // 120)))
