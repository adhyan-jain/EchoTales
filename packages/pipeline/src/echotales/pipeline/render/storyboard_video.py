"""Direct Storyboard-to-Video compilation using 2.5D Parallax & Manga Grammar.

Transforms director storyboard JSON outputs directly into animated vertical episodes
with automated camera moves, dialogue synchronization, onomatopoeia overlays, and SFX.
"""

from __future__ import annotations

import json
import logging
import textwrap
import wave
from pathlib import Path
from typing import Any

from echotales.pipeline.compositor.engine import (
    CompositionShotSpec,
    RenderedEpisodeOutput,
    compose_episode,
)
from echotales.pipeline.render.anime import fit_image
from echotales.pipeline.screenplay.schema import CameraMove
from echotales.pipeline.storyboard.schema import Purpose, Shot
from PIL import Image, ImageDraw

log = logging.getLogger(__name__)


def shot_to_camera_move(shot: str | Shot, purpose: str | Purpose) -> CameraMove:
    """Map storyboard panel shot framing and dramatic purpose to a 2.5D camera move.

    Directing grammar:
    - Purpose.TRANSITION -> CameraMove.SLOW_PUSH_IN
    - Shot.EXTREME_WIDE / Shot.WIDE -> CameraMove.PAN_RIGHT
    - Shot.MEDIUM / Shot.MEDIUM_CLOSE -> CameraMove.SLOW_PUSH_IN
    - Shot.OVERHEAD -> CameraMove.TILT_DOWN
    - Shot.LOW_ANGLE -> CameraMove.TILT_UP
    - Shot.CLOSE / Shot.EXTREME_CLOSE -> CameraMove.SLOW_PUSH_IN (for reaction) / CameraMove.STATIC
    - Shot.INSERT -> CameraMove.SLOW_PUSH_IN
    """
    shot_str = shot.value if isinstance(shot, Shot) else str(shot).lower()
    purpose_str = purpose.value if isinstance(purpose, Purpose) else str(purpose).lower()

    if purpose_str == Purpose.TRANSITION:
        return CameraMove.SLOW_PUSH_IN

    if shot_str in (Shot.EXTREME_WIDE, Shot.WIDE):
        return CameraMove.PAN_RIGHT

    if shot_str in (Shot.MEDIUM, Shot.MEDIUM_CLOSE):
        return CameraMove.SLOW_PUSH_IN

    if shot_str == Shot.OVERHEAD:
        return CameraMove.TILT_DOWN

    if shot_str == Shot.LOW_ANGLE:
        return CameraMove.TILT_UP

    if shot_str in (Shot.CLOSE, Shot.EXTREME_CLOSE):
        if purpose_str == Purpose.REACTION:
            return CameraMove.SLOW_PUSH_IN
        return CameraMove.STATIC

    if shot_str == Shot.INSERT:
        return CameraMove.SLOW_PUSH_IN

    return CameraMove.STATIC


def _find_panel_art(panel_id: str, sb_path: Path, chapter: float = 1.0) -> Path | None:
    """Locate on-disk panel art across storyboard directories and sibling runs."""
    safe_id = panel_id.replace(":", "_")
    ch_dir = f"ch{int(chapter)}_storyboard"
    candidates = [
        sb_path.parent / ch_dir / "art" / f"{panel_id}.png",
        sb_path.parent / "art" / f"{panel_id}.png",
        sb_path.parent / f"{panel_id}.png",
        sb_path.parent / f"{safe_id}.png",
    ]
    for c in candidates:
        if c.exists():
            return c

    # Search in sibling version directories under the chapter root
    parent_dir = sb_path.parent.parent
    if parent_dir.exists():
        for sib in sorted(parent_dir.glob("v*"), reverse=True):
            sib_candidates = [
                sib / ch_dir / "art" / f"{panel_id}.png",
                sib / "art" / f"{panel_id}.png",
                sib / f"{panel_id}.png",
                sib / f"{safe_id}.png",
            ]
            for sc in sib_candidates:
                if sc.exists():
                    return sc

    return None


def _resolve_panel_keyframe(
    panel: dict[str, Any],
    sb_path: Path,
    prepared_dir: Path,
    target_w: int = 1080,
    target_h: int = 1920,
    chapter: float = 1.0,
) -> str:
    """Resolve panel art or generate a stylized 9:16 fallback keyframe."""
    panel_id = str(panel.get("panel_id", "unknown_panel"))
    safe_id = panel_id.replace(":", "_")
    out_keyframe = prepared_dir / f"kf_{safe_id}.png"
    if out_keyframe.exists():
        return str(out_keyframe)

    art_file = _find_panel_art(panel_id, sb_path, chapter=chapter)
    if art_file and art_file.exists():
        with Image.open(art_file) as img:
            fitted = fit_image(img, target_w, target_h)
            fitted.save(out_keyframe, "PNG")
            return str(out_keyframe)

    # Stylized 9:16 fallback canvas
    bg_canvas = Image.new("RGB", (target_w, target_h), color=(18, 20, 28))
    draw = ImageDraw.Draw(bg_canvas)

    # Frame border
    draw.rectangle(
        [(40, 40), (target_w - 40, target_h - 40)],
        outline=(60, 68, 90),
        width=4,
    )

    shot = panel.get("shot", "shot")
    purpose = panel.get("purpose", "purpose")
    visual = panel.get("visual", "")
    info_text = f"[{panel_id}]\n{shot.upper()} • {purpose.upper()}"
    if visual:
        info_text += "\n\n" + textwrap.fill(visual[:180], width=42)

    draw.text(
        (target_w // 2, target_h // 2),
        info_text,
        fill=(180, 190, 210),
        anchor="mm",
    )

    bg_canvas.save(out_keyframe, "PNG")
    return str(out_keyframe)


def _resolve_dialogue_audio(
    panel: dict[str, Any],
    audio_dirs: list[Path],
) -> str | None:
    """Find dialogue audio file matching any letters with source_span_id."""
    letters = panel.get("letters", [])
    for let in letters:
        span_id = let.get("source_span_id")
        if not span_id:
            continue
        wav_name = f"{span_id.replace(':', '_')}.wav"
        for ad in audio_dirs:
            cand = ad / wav_name
            if cand.exists():
                return str(cand)
    return None


def compose_storyboard_video(
    storyboard_path: str | Path,
    out_dir: str | Path | None = None,
    audio_dir: str | Path | None = None,
    bgm_path: str | Path | None = None,
    fps: int = 30,
    width: int = 1080,
    height: int = 1920,
    max_panels: int | None = None,
) -> RenderedEpisodeOutput:
    """Compose a full animated 2.5D video episode from a storyboard JSON."""
    sb_path = Path(storyboard_path)
    if not sb_path.exists():
        for parent in Path.cwd().parents:
            cand = parent / storyboard_path
            if cand.exists():
                sb_path = cand
                break
        else:
            raise FileNotFoundError(f"Storyboard file not found: {sb_path}")

    with sb_path.open() as f:
        sb_data = json.load(f)

    panels = sb_data.get("panels", [])
    if not panels:
        raise ValueError(f"Storyboard has no panels: {sb_path}")

    if max_panels is not None:
        panels = panels[:max(0, max_panels)]
    if not panels:
        raise ValueError(f"No panels selected to render from {sb_path}")

    # Resolve output directory & destination MP4
    if out_dir is not None:
        target_path = Path(out_dir)
        if target_path.suffix.lower() == ".mp4":
            final_mp4 = target_path
            work_dir = target_path.parent
        else:
            final_mp4 = target_path / "storyboard_episode.mp4"
            work_dir = target_path
    else:
        work_dir = sb_path.parent / "video"
        final_mp4 = work_dir / "storyboard_episode.mp4"

    work_dir.mkdir(parents=True, exist_ok=True)
    prepared_dir = work_dir / "prepared_keyframes"
    prepared_dir.mkdir(parents=True, exist_ok=True)

    # Candidate audio search directories
    audio_dirs: list[Path] = []
    if audio_dir is not None:
        p_ad = Path(audio_dir)
        if not p_ad.is_absolute() and not p_ad.exists():
            for parent in Path.cwd().parents:
                cand = parent / audio_dir
                if cand.exists():
                    p_ad = cand
                    break
        audio_dirs.append(p_ad)
        ch = sb_data.get("chapter", 1)
        audio_dirs.append(p_ad / f"ch{int(ch)}")

    # Novel-specific audio directory fallback
    parts = sb_path.parts
    if "novels" in parts:
        try:
            n_idx = parts.index("novels")
            ch = sb_data.get("chapter", 1)
            novel_dir = Path(*parts[: n_idx + 2])
            audio_dirs.append(novel_dir / "audio" / f"ch{int(ch)}")
            audio_dirs.append(novel_dir / "audio")
        except (IndexError, ValueError):
            pass

    shots: list[CompositionShotSpec] = []
    for idx, panel in enumerate(panels):
        shot_idx = idx + 1
        shot_framing = panel.get("shot", Shot.MEDIUM)
        purpose = panel.get("purpose", Purpose.BEAT)
        camera_move = shot_to_camera_move(shot_framing, purpose)

        keyframe_path = _resolve_panel_keyframe(
            panel,
            sb_path,
            prepared_dir,
            target_w=width,
            target_h=height,
            chapter=float(sb_data.get("chapter", 1.0)),
        )

        dialogue_path = _resolve_dialogue_audio(panel, audio_dirs)

        duration_s = float(panel.get("duration_s", 2.0))
        if dialogue_path and Path(dialogue_path).exists():
            try:
                with wave.open(dialogue_path, "rb") as wf:
                    wav_dur = wf.getnframes() / float(wf.getframerate())
                    duration_s = max(duration_s, round(wav_dur + 0.2, 2))
            except Exception as e:
                log.warning("Could not read WAV duration from %s: %s", dialogue_path, e)

        duration_s = max(duration_s, 0.5)

        # SFX & Onomatopoeia
        onomatopoeia: str | None = None
        for let in panel.get("letters", []):
            if let.get("kind") == "sfx":
                onomatopoeia = let.get("text")
                break

        audio_peaks: list[float] = []
        if onomatopoeia:
            audio_peaks = [min(0.5, round(duration_s * 0.5, 2))]

        from echotales.pipeline.compositor.particles import infer_particle_kind

        pk = infer_particle_kind(panel.get("visual", ""), emotion=panel.get("emotion", ""))
        face_box = None
        if panel.get("cast"):
            try:
                from echotales.pipeline.pages.face_eval import detect_face_crop

                cr = detect_face_crop(keyframe_path, detector="yolo_onnx", local_only=True)
                if cr.detected:
                    face_box = cr.bbox_xyxy
            except Exception:
                face_box = None

        shots.append(
            CompositionShotSpec(
                shot_index=shot_idx,
                duration_s=duration_s,
                keyframe_path=keyframe_path,
                dialogue_audio_path=dialogue_path,
                onomatopoeia=onomatopoeia,
                camera_move=camera_move,
                audio_peaks=audio_peaks,
                particle_kind=pk,
                live2d_micro_motion=bool(panel.get("cast")),
                face_bbox_xyxy=face_box,
            )
        )

    return compose_episode(
        shots,
        final_mp4,
        bgm_path=str(bgm_path) if bgm_path else None,
        fps=fps,
        width=width,
        height=height,
    )
