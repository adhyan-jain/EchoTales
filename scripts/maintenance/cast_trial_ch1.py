"""Cast RI chapter 1 speaking characters from data/voice/catalogue.json and render 2 lines per character."""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
from pathlib import Path
from typing import Any

from echotales.pipeline.voice.engine import PocketEngine, SynthesisRequest, release_engine
from echotales.pipeline.voice.levels import normalise_file

_SAFE_DIR_RE = re.compile(r"[^A-Za-z0-9._-]+")


def _safe_name(name: str) -> str:
    return _SAFE_DIR_RE.sub("_", name).strip("_") or "speaker"


def load_ch1_speakers(db_path: Path) -> list[dict[str, Any]]:
    """Return RI chapter 1 speaking characters with resolved gender and up to 2 lines."""
    conn = sqlite3.connect(str(db_path))
    cur = conn.cursor()

    # Map canonical_label -> gender from attribute table
    attr_gender: dict[str, str] = {}
    for label, val in cur.execute(
        """
        SELECT se.canonical_label, lower(a.value)
        FROM self_entity se
        JOIN attribute a ON a.target_id LIKE se.id || '%'
        WHERE lower(a.key) IN ('gender', 'sex')
          AND lower(a.value) IN ('male', 'female')
        """
    ).fetchall():
        attr_gender[label] = val

    rows = cur.execute(
        """
        SELECT speaker_self_id, text
        FROM span
        WHERE chapter = 1
          AND speaker_self_id IS NOT NULL
          AND speaker_self_id != ''
        ORDER BY block_index, start
        """
    ).fetchall()
    conn.close()

    by_speaker: dict[str, list[str]] = {}
    for spk, txt in rows:
        by_speaker.setdefault(spk, []).append(txt)

    # Known chapter 1 male speakers where DB attribute is 'unknown' or alias
    fallback_gender = {
        "Fang Yuan": "male",
        "Gu Yue Fang Yuan": "male",
        "Fang Zhi": "male",
        "Gu Yue Bo": "male",
        "The clan head": "male",
    }

    out: list[dict[str, Any]] = []
    for spk, lines in by_speaker.items():
        gender = attr_gender.get(spk) or fallback_gender.get(spk, "male")
        # Pick up to 2 longest/most expressive lines
        picked = sorted(lines, key=len, reverse=True)[:2]
        out.append({"character": spk, "gender": gender, "lines": picked})
    return out


def cast_characters(
    speakers: list[dict[str, Any]],
    catalogue: list[dict[str, Any]],
) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """Cast each speaker from commercial_ok=yes voices, matching gender, highest acting_range, no reuse."""
    commercial = [v for v in catalogue if v.get("commercial_ok") is True]
    commercial.sort(key=lambda v: float(v.get("acting_range", 0.0)), reverse=True)

    used_ids: set[str] = set()
    assignments: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for spk in speakers:
        gender = spk["gender"]
        cand = next(
            (v for v in commercial if v["gender"] == gender and v["id"] not in used_ids),
            None,
        )
        if cand is None:
            raise RuntimeError(f"no unused commercial_ok voice for gender={gender!r} ({spk['character']})")
        used_ids.add(cand["id"])
        assignments.append((spk, cand))
    return assignments


def write_cast_sheet(assignments: list[tuple[dict[str, Any], dict[str, Any]]], out_path: Path) -> None:
    lines = [
        "# RI Chapter 1 Cast Sheet",
        "",
        "| character | voice id | source | accent | age_band | licence |",
        "|---|---|---|---|---|---|",
    ]
    for spk, voice in assignments:
        lines.append(
            f"| {spk['character']} | {voice['id']} | {voice['source']} | "
            f"{voice['accent']} | {voice['age_band']} | {voice['licence']} |"
        )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def run_cast_trial(db_path: Path, catalogue_path: Path, out_dir: Path) -> None:
    catalogue = json.loads(catalogue_path.read_text(encoding="utf-8"))
    speakers = load_ch1_speakers(db_path)
    assignments = cast_characters(speakers, catalogue)
    write_cast_sheet(assignments, out_dir / "CAST.md")

    engine = PocketEngine(consent_self=True)
    try:
        for spk, voice in assignments:
            char_dir = out_dir / _safe_name(spk["character"])
            char_dir.mkdir(parents=True, exist_ok=True)
            ref = Path(voice["ref_path"])
            for idx, text in enumerate(spk["lines"], start=1):
                wav_path = char_dir / f"line_{idx:02d}.wav"
                engine.synthesize(SynthesisRequest(text=text, out_path=wav_path, reference_clip=ref))
                normalise_file(wav_path, target_lufs=-16.0)
                print(f"wrote {wav_path} ({spk['character']} -> {voice['id']})")
    finally:
        release_engine(engine)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--db", type=Path, default=Path("data/db/reverend-insanity.db"))
    parser.add_argument("--catalogue", type=Path, default=Path("data/voice/catalogue.json"))
    parser.add_argument("--out", type=Path, default=Path("data/novels/RI/audio/cast_trial_ch1"))
    args = parser.parse_args()
    run_cast_trial(args.db, args.catalogue, args.out)


if __name__ == "__main__":
    main()
