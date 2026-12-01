"""Phase 6b Live2D-Style Character Micro-Motion Milestone (blink, TTS lip-sync, subtle sway).

Computes per-frame audio envelope openness from dialogue WAVs, synthesizes eye-blink and
open-mouth keyframe micro-variants inside the detected facial ROI (via `face_eval` bounding box
or upper-center portrait box), and applies gentle breathing/hair-robe sinusoidal parallax warp.
"""

from __future__ import annotations

import math
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFilter


@dataclass(slots=True)
class Live2DMicroState:
    frame_idx: int
    mouth_open: float  # 0.0 closed .. 1.0 open
    eye_blink: float   # 0.0 open .. 1.0 closed
    sway_px: float
    breath_scale: float


def wav_mouth_envelope(wav_path: str | Path | None, total_frames: int, fps: int = 30) -> list[float]:
    """Extract normalized [0.0, 1.0] per-frame speech RMS envelope from a dialogue WAV file."""
    if total_frames <= 0:
        return []
    if not wav_path or not Path(wav_path).exists():
        return [0.0] * total_frames
    try:
        with wave.open(str(wav_path), "rb") as wf:
            n_ch = wf.getnchannels()
            sw = wf.getsampwidth()
            fr = wf.getframerate()
            raw = wf.readframes(wf.getnframes())
        if sw != 2 or not raw:
            return [0.0] * total_frames
        samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
        if n_ch > 1:
            samples = samples.reshape(-1, n_ch).mean(axis=1)
        spf = max(1, int(fr / max(1, fps)))
        rms_vals = []
        for f in range(total_frames):
            seg = samples[f * spf : (f + 1) * spf]
            rms_vals.append(float(np.sqrt(np.mean(seg * seg))) if seg.size else 0.0)
        peak = max(rms_vals) if rms_vals else 1.0
        if peak < 1e-4:
            return [0.0] * total_frames
        return [round(min(1.0, max(0.0, (v / peak - 0.08) / 0.65)), 3) for v in rms_vals]
    except Exception:
        return [0.0] * total_frames


def compute_micro_motion_timeline(
    total_frames: int,
    *,
    fps: int = 30,
    wav_path: str | Path | None = None,
    blink_interval_s: float = 3.2,
    sway_amp_px: float = 3.5,
) -> list[Live2DMicroState]:
    """Build smooth per-frame Live2D micro-motion curve (mouth RMS + natural blinks + gentle sway)."""
    env = wav_mouth_envelope(wav_path, total_frames, fps=fps)
    out: list[Live2DMicroState] = []
    blink_period = max(20, int(round(blink_interval_s * fps)))
    for i in range(total_frames):
        phase = (i % blink_period)
        # 4-frame crisp blink curve around end of interval
        if phase in (blink_period - 4, blink_period - 1):
            blink = 0.55
        elif phase in (blink_period - 3, blink_period - 2):
            blink = 1.0
        else:
            blink = 0.0
        t = i / max(1, fps)
        sway = math.sin(t * 1.4) * sway_amp_px
        breath = 1.0 + 0.004 * math.sin(t * 1.6)
        out.append(Live2DMicroState(
            frame_idx=i,
            mouth_open=env[i] if i < len(env) else 0.0,
            eye_blink=blink,
            sway_px=round(sway, 3),
            breath_scale=round(breath, 6),
        ))
    return out


def apply_live2d_micro_motion(
    subject_rgba: Image.Image,
    state: Live2DMicroState,
    *,
    face_bbox_xyxy: tuple[int, int, int, int] | None = None,
) -> Image.Image:
    """Apply subtle mesh breathing/sway plus localized mouth/eye delta overlays on a subject RGBA plane."""
    w, h = subject_rgba.size
    out = subject_rgba.copy()

    # 1. Gentle vertical breathing scale & upper/hair horizontal micro-sway shear
    if abs(state.sway_px) > 0.1 or abs(state.breath_scale - 1.0) > 1e-4:
        arr = np.asarray(out, dtype=np.uint8)
        yy = np.arange(h, dtype=np.float32)
        # Subtle sway peaking around mid/hair height while pinning feet near bottom
        pin = 1.0 - (yy / max(1.0, float(h - 1))) ** 1.5
        shifts = (state.sway_px * pin).astype(np.int32)
        warped = np.zeros_like(arr)
        for row_i, dx in enumerate(shifts):
            if dx == 0:
                warped[row_i] = arr[row_i]
            elif dx > 0 and dx < w:
                warped[row_i, dx:] = arr[row_i, :-dx]
            elif dx < 0 and -dx < w:
                warped[row_i, : w + dx] = arr[row_i, -dx:]
        out = Image.fromarray(warped, mode="RGBA")

    if face_bbox_xyxy is None or (state.mouth_open <= 0.12 and state.eye_blink <= 0.1):
        return out

    fx0, fy0, fx1, fy1 = face_bbox_xyxy
    fw, fh = max(12, fx1 - fx0), max(12, fy1 - fy0)
    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    # 2. Subtle eyelid lower shadow/lid curve during blink frames
    if state.eye_blink > 0.2:
        ey = int(fy0 + fh * 0.42)
        eh = max(2, int(fh * 0.08 * state.eye_blink))
        for ex_frac in (0.33, 0.67):
            ex = int(fx0 + fw * ex_frac)
            ew = max(4, int(fw * 0.12))
            draw.arc([(ex - ew, ey - eh), (ex + ew, ey + eh)], start=0, end=180, fill=(28, 22, 24, int(190 * state.eye_blink)), width=max(2, fh // 28))

    # 3. Subtle speech mouth aperture driven by TTS RMS
    if state.mouth_open > 0.12:
        mx = int(fx0 + fw * 0.50)
        my = int(fy0 + fh * 0.76)
        mw = max(3, int(fw * 0.09))
        mh = max(1, int(fh * 0.045 * state.mouth_open))
        draw.ellipse([(mx - mw, my - mh), (mx + mw, my + mh)], fill=(45, 22, 24, int(165 * state.mouth_open)))

    out.alpha_composite(overlay.filter(ImageFilter.GaussianBlur(radius=0.8)))
    return out
