"""Render the 8 narrator emotion check lines with Pocket voice `michael` normalised to -16 LUFS."""

from __future__ import annotations

import argparse
from pathlib import Path

from echotales.pipeline.voice.engine import PocketEngine, SynthesisRequest, release_engine
from echotales.pipeline.voice.levels import normalise_file

EMOTION_LINES: tuple[tuple[str, str], ...] = (
    ("01_anger", "You swore to protect them! You stood there and watched them burn!"),
    ("02_grief", "She was only nine... I promised her I'd come back. I promised."),
    ("03_fear_whisper", "Don't move. Something is breathing on the other side of the door."),
    ("04_cold_mockery", "Heh... heh heh. You call this justice? Then let me die laughing at it."),
    ("05_joy", "We made it! Do you hear me? We actually made it home!"),
    ("06_shout_command", "Archers, hold the line! Nobody retreats until I say so!"),
    ("07_exhausted", "Six hours... six hours of this. My hands won't stop shaking."),
    ("08_calm_narration", "The rain had stopped by morning, and the village woke as if nothing had happened."),
)


def run_emotion_trial(out_dir: Path, *, voice: str = "michael", target_lufs: float = -16.0) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    engine = PocketEngine(voice=voice)
    written: list[Path] = []
    try:
        for stem, text in EMOTION_LINES:
            out_path = out_dir / f"{stem}.wav"
            engine.synthesize(SynthesisRequest(text=text, out_path=out_path))
            normalise_file(out_path, target_lufs=target_lufs)
            written.append(out_path)
            print(f"wrote {out_path}")
    finally:
        release_engine(engine)
    return written


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--out", type=Path, default=Path("data/novels/RI/audio/emotion_trial/michael"))
    parser.add_argument("--voice", default="michael")
    parser.add_argument("--lufs", type=float, default=-16.0)
    args = parser.parse_args()
    run_emotion_trial(args.out, voice=args.voice, target_lufs=args.lufs)


if __name__ == "__main__":
    main()
