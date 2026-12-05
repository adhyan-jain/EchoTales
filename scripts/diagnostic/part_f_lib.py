"""Part F pure helpers: camera/affine math, layer heuristics, flicker and mask metrics.

Everything here is numpy/cv2 only (no torch, no model weights) so it unit-tests without a GPU.
The measurement definitions live here, not in part_f.py, so the test pins what "flicker" means:
- global_lum_delta: mean |mean(Y_t) - mean(Y_{t-1})| / 255. True exposure flicker; a pan or zoom leaves it near 0.
- pixel_lum_delta: mean |Y_t - Y_{t-1}| / 255. The brief's "mean abs inter-frame luminance delta"; motion inflates it,
  so it is NOT read as flicker on its own.
- warp_err: mean |Y_t - warp(Y_{t-1}, flow)| / 255 with Farneback flow. Motion-compensated residual, so a clean pan
  scores low and a shimmer, pop or morph scores high.
"""

from __future__ import annotations

import itertools
import math

import cv2
import numpy as np


def ease_in_out(t: float) -> float:
    t = min(1.0, max(0.0, t))
    return t * t * (3.0 - 2.0 * t)


def cover_crop_box(src_w: int, src_h: int, dst_w: int, dst_h: int, y_bias: float = 0.5) -> tuple[int, int, int, int]:
    """Crop box (x0, y0, x1, y1) of the source with the destination aspect; y_bias 0=top 1=bottom (heads sit high)."""
    src_ar, dst_ar = src_w / src_h, dst_w / dst_h
    if src_ar > dst_ar:  # source wider: crop columns
        cw = round(src_h * dst_ar)
        x0 = (src_w - cw) // 2
        return x0, 0, x0 + cw, src_h
    ch = round(src_w / dst_ar)
    y0 = round((src_h - ch) * min(1.0, max(0.0, y_bias)))
    return 0, y0, src_w, y0 + ch


def layer_z(depth_median: float) -> float:
    """Parallax z (compositor convention: z<1 moves faster than the subject, z>1 slower) from a normalised depth
    median in [0, 1] where 1 = nearest. Maps far -> 2.0, near -> 0.6, the compositor's own default bg/subject/fg."""
    d = min(1.0, max(0.0, depth_median))
    return 2.0 - 1.4 * d


def affine_matrix(zoom: float, tx: float, ty: float, w: int, h: int, pivot: tuple[float, float] | None = None) -> np.ndarray:
    """2x3 matrix scaling by `zoom` about `pivot` (default frame centre) then translating by (tx, ty) pixels."""
    px, py = pivot if pivot is not None else (w / 2.0, h / 2.0)
    return np.array([[zoom, 0.0, (1.0 - zoom) * px + tx], [0.0, zoom, (1.0 - zoom) * py + ty]], dtype=np.float32)


def compose_affine(outer: np.ndarray, inner: np.ndarray) -> np.ndarray:
    """Apply `inner` first, then `outer` (both 2x3)."""
    o = np.vstack([outer, [0, 0, 1]])
    i = np.vstack([inner, [0, 0, 1]])
    return (o @ i)[:2].astype(np.float32)


def smooth_noise(t: float, seed: int = 0) -> float:
    """Deterministic smooth pseudo-noise in [-1, 1] (three incommensurate sines): candle/lantern flicker gain."""
    a = math.sin(2 * math.pi * 1.7 * t + seed * 1.3)
    b = math.sin(2 * math.pi * 3.1 * t + seed * 2.1 + 1.0)
    c = math.sin(2 * math.pi * 5.3 * t + seed * 0.7 + 2.0)
    return (0.5 * a + 0.3 * b + 0.2 * c)


def shake_offset(t: float, t0: float, amp_px: float, decay: float = 7.0, hz: float = 14.0) -> tuple[float, float]:
    """Decaying camera shake that starts at t0 (0 before). Same family as the compositor's IMPACT_SHAKE."""
    if t < t0:
        return 0.0, 0.0
    k = math.exp(-decay * (t - t0))
    return amp_px * k * math.sin(2 * math.pi * hz * (t - t0)), amp_px * 0.7 * k * math.cos(2 * math.pi * (hz * 0.83) * (t - t0))


def blink_squash_map(h: int, w: int, y0: int, y1: int, x0: int, x1: int, blink: float) -> tuple[np.ndarray, np.ndarray]:
    """cv2.remap maps that vertically squash the eye band [y0, y1) by `blink` in [0, 1] (1 = 85% closed) about the band's
    centre, replicating the band's edge rows into the freed space. Identity outside the band; identity when blink == 0."""
    mx, my = np.meshgrid(np.arange(w, dtype=np.float32), np.arange(h, dtype=np.float32))
    s = 1.0 - 0.85 * min(1.0, max(0.0, blink))
    yc = (y0 + y1) / 2.0
    band = (my >= y0) & (my < y1) & (mx >= x0) & (mx < x1)
    src = yc + (my - yc) / s
    my = np.where(band, np.clip(src, y0, y1 - 1), my).astype(np.float32)
    return mx, my


def glow_mask(rgb: np.ndarray, top_fraction: float = 0.03, blur_frac: float = 0.04) -> np.ndarray:
    """Soft [0,1] mask of the brightest `top_fraction` pixels (lamp, candle, moon): where light flicker is applied."""
    y = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY).astype(np.float32)
    thr = np.quantile(y, 1.0 - top_fraction)
    m = (y >= thr).astype(np.float32)
    k = max(3, int(rgb.shape[1] * blur_frac) | 1)
    m = cv2.GaussianBlur(m, (k, k), 0)
    return m / max(1e-6, float(m.max()))


def fg_mask_from_depth(depth: np.ndarray, char_alpha: np.ndarray, near_quantile: float = 0.80,
                       min_area: float = 0.015, max_area: float = 0.30) -> np.ndarray | None:
    """Near-plane foreground (window frame, sill, desk edge) = nearest depth band that is not the character.
    depth/char_alpha are float [0,1]. Returns a uint8 0-255 feathered mask, or None when the surviving area is not a
    plausible foreground plane (under min_area or over max_area of the frame)."""
    free = char_alpha < 0.05
    if not free.any():
        return None
    thr = np.quantile(depth[free], near_quantile)
    m = ((depth >= thr) & free).astype(np.uint8)
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8))
    n, lab, stats, _ = cv2.connectedComponentsWithStats(m, connectivity=8)
    keep = np.zeros_like(m)
    for i in range(1, n):
        if stats[i, cv2.CC_STAT_AREA] >= 0.004 * m.size:  # drop specks; keep every sizeable plane
            keep[lab == i] = 1
    frac = float(keep.mean())
    if frac < min_area or frac > max_area:
        return None
    return cv2.GaussianBlur(keep.astype(np.float32) * 255.0, (7, 7), 0).astype(np.uint8)


def mask_stats(alpha: np.ndarray) -> dict[str, float]:
    """Coverage and fragmentation of a [0,1] alpha: area fraction, connected components >= 0.5% of frame, soft-edge share."""
    b = (alpha > 0.5).astype(np.uint8)
    n, _, stats, _ = cv2.connectedComponentsWithStats(b, connectivity=8)
    big = sum(1 for i in range(1, n) if stats[i, cv2.CC_STAT_AREA] >= 0.005 * b.size)
    soft = float(((alpha > 0.05) & (alpha < 0.95)).mean())
    return {"area": round(float(b.mean()), 4), "components": big, "soft_edge_share": round(soft, 4)}


def psnr_outside(a: np.ndarray, b: np.ndarray, mask: np.ndarray) -> float:
    """PSNR (dB) of two uint8 images over pixels where mask < 0.5 (the area the inpaint should leave alone)."""
    keep = mask < 0.5
    if not keep.any():
        return float("nan")
    d = (a.astype(np.float32) - b.astype(np.float32))[keep]
    mse = float((d * d).mean())
    return 99.0 if mse < 1e-9 else round(10.0 * math.log10(255.0**2 / mse), 2)


def _gray(frame_rgb: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(frame_rgb, cv2.COLOR_RGB2GRAY)


def flicker_metrics(frames_rgb: list[np.ndarray], flow_scale: float = 0.5) -> dict[str, float | int]:
    """See module docstring. Needs >= 2 frames; returns n_pairs so a caller can show the denominator."""
    if len(frames_rgb) < 2:
        return {"n_pairs": 0, "global_lum_delta": float("nan"), "pixel_lum_delta": float("nan"), "warp_err": float("nan")}
    grays = [_gray(f) for f in frames_rgb]
    g_d, p_d, w_e = [], [], []
    for prev, cur in itertools.pairwise(grays):
        g_d.append(abs(float(cur.mean()) - float(prev.mean())) / 255.0)
        p_d.append(float(np.abs(cur.astype(np.float32) - prev.astype(np.float32)).mean()) / 255.0)
        ps = cv2.resize(prev, None, fx=flow_scale, fy=flow_scale, interpolation=cv2.INTER_AREA)
        cs = cv2.resize(cur, None, fx=flow_scale, fy=flow_scale, interpolation=cv2.INTER_AREA)
        flow = cv2.calcOpticalFlowFarneback(cs, ps, None, 0.5, 3, 15, 3, 5, 1.2, 0)  # cur->prev sampling field
        hh, ww = cs.shape
        gx, gy = np.meshgrid(np.arange(ww, dtype=np.float32), np.arange(hh, dtype=np.float32))
        warped = cv2.remap(ps, gx + flow[..., 0], gy + flow[..., 1], cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        inner = (slice(4, hh - 4), slice(4, ww - 4))  # borders have no valid correspondence under a pan
        w_e.append(float(np.abs(cs.astype(np.float32)[inner] - warped.astype(np.float32)[inner]).mean()) / 255.0)
    return {"n_pairs": len(g_d), "global_lum_delta": round(float(np.mean(g_d)), 5),
            "pixel_lum_delta": round(float(np.mean(p_d)), 5), "warp_err": round(float(np.mean(w_e)), 5)}


def sample_indices(n: int, k: int) -> list[int]:
    """k indices spread evenly over range(n), always including the first and last."""
    if n <= 0:
        return []
    if k >= n:
        return list(range(n))
    return sorted({round(i * (n - 1) / (k - 1)) for i in range(k)}) if k > 1 else [0]
