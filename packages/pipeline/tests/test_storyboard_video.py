"""Unit tests for storyboard-to-video compilation (T6)."""

from __future__ import annotations

import argparse
import json
import tempfile
from pathlib import Path
from unittest.mock import patch

from echotales.pipeline.commands import cmd_anime
from echotales.pipeline.compositor.engine import RenderedEpisodeOutput
from echotales.pipeline.render.storyboard_video import (
    _resolve_dialogue_audio,
    _resolve_panel_keyframe,
    compose_storyboard_video,
    shot_to_camera_move,
)
from echotales.pipeline.screenplay.schema import CameraMove
from echotales.pipeline.storyboard.schema import Purpose, Shot
from PIL import Image


def test_shot_to_camera_move_grammar() -> None:
    """Verify camera motion mapping adheres to directing grammar."""
    # Transitions
    assert shot_to_camera_move(Shot.MEDIUM, Purpose.TRANSITION) == CameraMove.SLOW_PUSH_IN
    assert shot_to_camera_move("medium", "transition") == CameraMove.SLOW_PUSH_IN

    # Wides -> Pan
    assert shot_to_camera_move(Shot.EXTREME_WIDE, Purpose.ESTABLISHING) == CameraMove.PAN_RIGHT
    assert shot_to_camera_move(Shot.WIDE, Purpose.BEAT) == CameraMove.PAN_RIGHT
    assert shot_to_camera_move("wide", "cold_open") == CameraMove.PAN_RIGHT

    # Mediums -> Push In
    assert shot_to_camera_move(Shot.MEDIUM, Purpose.DIALOGUE) == CameraMove.SLOW_PUSH_IN
    assert shot_to_camera_move(Shot.MEDIUM_CLOSE, Purpose.BEAT) == CameraMove.SLOW_PUSH_IN

    # Vertical Angles -> Tilt
    assert shot_to_camera_move(Shot.OVERHEAD, Purpose.BEAT) == CameraMove.TILT_DOWN
    assert shot_to_camera_move(Shot.LOW_ANGLE, Purpose.HERO) == CameraMove.TILT_UP

    # Close / Reaction
    assert shot_to_camera_move(Shot.CLOSE, Purpose.REACTION) == CameraMove.SLOW_PUSH_IN
    assert shot_to_camera_move(Shot.EXTREME_CLOSE, Purpose.REACTION) == CameraMove.SLOW_PUSH_IN
    assert shot_to_camera_move(Shot.CLOSE, Purpose.DIALOGUE) == CameraMove.STATIC
    assert shot_to_camera_move(Shot.EXTREME_CLOSE, Purpose.NAME_CARD) == CameraMove.STATIC

    # Insert
    assert shot_to_camera_move(Shot.INSERT, Purpose.INSERT) == CameraMove.SLOW_PUSH_IN


def test_resolve_panel_keyframe_found_and_fallback() -> None:
    """Verify keyframe resolution with found art and fallback canvas generation."""
    with tempfile.TemporaryDirectory() as td:
        tmp_dir = Path(td)
        sb_file = tmp_dir / "storyboard.json"
        sb_file.write_text("{}")
        art_dir = tmp_dir / "art"
        art_dir.mkdir()
        prep_dir = tmp_dir / "prepared"
        prep_dir.mkdir()

        # 1. Existing panel art
        art_img = Image.new("RGB", (800, 600), color=(100, 150, 200))
        art_path = art_dir / "test_p001.png"
        art_img.save(art_path)

        panel_found = {"panel_id": "test_p001", "shot": "medium", "purpose": "dialogue"}
        res_found = _resolve_panel_keyframe(panel_found, sb_file, prep_dir, target_w=540, target_h=960)
        assert Path(res_found).exists()
        with Image.open(res_found) as img:
            assert img.size == (540, 960)

        # 2. Missing panel art -> fallback canvas
        panel_missing = {
            "panel_id": "test_missing",
            "shot": "extreme_wide",
            "purpose": "cold_open",
            "visual": "Distant mountains at dusk",
        }
        res_missing = _resolve_panel_keyframe(panel_missing, sb_file, prep_dir, target_w=540, target_h=960)
        assert Path(res_missing).exists()
        with Image.open(res_missing) as img:
            assert img.size == (540, 960)


def test_resolve_dialogue_audio() -> None:
    """Verify dialogue audio matching from source_span_id."""
    with tempfile.TemporaryDirectory() as td:
        audio_dir = Path(td)
        wav_file = audio_dir / "novel_1_0_0.wav"
        wav_file.write_bytes(b"dummy wav data")

        panel_with_audio = {
            "panel_id": "p1",
            "letters": [
                {"kind": "speech", "text": "Hello", "source_span_id": "novel:1:0:0"},
            ],
        }
        matched = _resolve_dialogue_audio(panel_with_audio, [audio_dir])
        assert matched == str(wav_file)

        panel_without_audio = {
            "panel_id": "p2",
            "letters": [
                {"kind": "sfx", "text": "BOOM"},
            ],
        }
        assert _resolve_dialogue_audio(panel_without_audio, [audio_dir]) is None


def test_compose_storyboard_video_assembly() -> None:
    """Verify storyboard JSON loading and shot spec assembly."""
    storyboard_data = {
        "novel_id": "test_novel",
        "chapter": 1.0,
        "panels": [
            {
                "panel_id": "p001",
                "shot": "extreme_wide",
                "purpose": "cold_open",
                "duration_s": 2.5,
                "letters": [{"kind": "sfx", "text": "THUNDER"}],
            },
            {
                "panel_id": "p002",
                "shot": "medium",
                "purpose": "dialogue",
                "duration_s": 3.0,
                "letters": [{"kind": "speech", "text": "Speak!", "source_span_id": "test:1:0:0"}],
            },
            {
                "panel_id": "p003",
                "shot": "close",
                "purpose": "reaction",
                "duration_s": 1.8,
                "letters": [],
            },
        ],
    }

    with tempfile.TemporaryDirectory() as td:
        tmp_dir = Path(td)
        sb_path = tmp_dir / "storyboard.json"
        sb_path.write_text(json.dumps(storyboard_data))
        out_mp4 = tmp_dir / "out" / "episode.mp4"

        fake_output = RenderedEpisodeOutput(
            output_video_path=str(out_mp4),
            duration_s=7.3,
            width=540,
            height=960,
            fps=30,
            num_shots=3,
        )

        with patch("echotales.pipeline.render.storyboard_video.compose_episode", return_value=fake_output) as mock_compose:
            result = compose_storyboard_video(
                sb_path,
                out_dir=out_mp4,
                width=540,
                height=960,
                max_panels=2,
            )

            assert mock_compose.called
            shots_arg = mock_compose.call_args[0][0]
            # max_panels=2 was passed
            assert len(shots_arg) == 2
            assert shots_arg[0].shot_index == 1
            assert shots_arg[0].camera_move == CameraMove.PAN_RIGHT
            assert shots_arg[0].onomatopoeia == "THUNDER"
            assert shots_arg[1].shot_index == 2
            assert shots_arg[1].camera_move == CameraMove.SLOW_PUSH_IN

            assert result.num_shots == 3


def test_cmd_anime_storyboard_cli() -> None:
    """Verify CLI routing via cmd_anime with --storyboard."""
    args = argparse.Namespace(
        storyboard="dummy/path/sb.json",
        out="dummy/out.mp4",
        audio_dir=None,
        max_clips=2,
        json=False,
    )

    fake_output = RenderedEpisodeOutput(
        output_video_path="dummy/out.mp4",
        duration_s=5.0,
        width=1080,
        height=1920,
        fps=30,
        num_shots=2,
    )

    with patch("echotales.pipeline.render.storyboard_video.compose_storyboard_video", return_value=fake_output):
        code = cmd_anime(args)
        assert code == 0
