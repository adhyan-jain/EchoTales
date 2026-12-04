"""Part B audio proxies: measurable checks over a voice-stage manifest (no listening, no GPU, no ASR).

Why proxies: the owner cannot be replaced by metrics, so each check is tagged MEASURED only where a number exists.
Output feeds provenance.py via a labels JSON.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
NONVERBAL = re.compile(r"\b(laugh\w*|chuckl\w*|giggl\w*|gasp\w*|sigh\w*|sob\w*|cried|scream\w*|cough\w*|groan\w*|sniff\w*)\b", re.I)
LAUGH_TOK = re.compile(r"(ha\s*ha|haha|hehe|hmph|ah+!)", re.I)


def dur_and_lufs(wav: Path) -> dict[str, float | None]:
    r = subprocess.run(["ffmpeg", "-nostats", "-i", str(wav), "-af", "ebur128=peak=true", "-f", "null", "-"],
                       capture_output=True, text=True, check=False)
    t = r.stderr
    lufs = re.findall(r"I:\s+(-?\d+\.\d+) LUFS", t)
    peak = re.findall(r"Peak:\s+(-?\d+\.\d+) dBFS", t)
    d = re.findall(r"Duration: (\d+):(\d+):(\d+\.\d+)", t)
    sec = int(d[0][0]) * 3600 + int(d[0][1]) * 60 + float(d[0][2]) if d else None
    return {"sec": sec, "lufs": float(lufs[-1]) if lufs else None, "peak_db": float(peak[-1]) if peak else None}


def measure(manifest: Path, chapter: int = 1) -> list[dict[str, Any]]:
    manifest = manifest.resolve()
    rows = [json.loads(x) for x in manifest.read_text(encoding="utf-8").splitlines() if x.strip()]
    rows = [r for r in rows if int(r["chapter"]) == chapter]
    voices_by_spk: dict[str, set[str]] = defaultdict(set)
    spk_by_voice: dict[str, set[str]] = defaultdict(set)
    for r in rows:
        if r["speaker_label"] != "narrator":
            voices_by_spk[r["speaker_label"]].add(r["voice"])
            spk_by_voice[r["voice"]].add(r["speaker_label"])
    out = []
    for r in rows:
        wav = ROOT / r["audio_path"]
        if not wav.exists():
            # Older manifests store a path from before data/ was reorganised; the chapter folder next to the manifest still holds the file.
            wav = manifest.parent / f"ch{chapter}" / Path(r["audio_path"]).name
        m = dur_and_lufs(wav) if wav.exists() else {"sec": None, "lufs": None, "peak_db": None}
        words = len(r["text"].split())
        wpm = round(words / m["sec"] * 60, 1) if m["sec"] else None
        out.append({
            "span_id": r["span_id"], "type": r["span_type"], "speaker": r["speaker_label"], "voice": r["voice"],
            "emotion": r.get("emotion"), "rationale": r.get("rationale"), "words": words, "wav": str(wav.relative_to(ROOT)) if wav.exists() else None,
            "text_cue": bool(NONVERBAL.search(r["text"]) or LAUGH_TOK.search(r["text"])),
            "speaker_unknown": r["speaker_label"].lower().startswith("unknown") or "unconfirmed" in r["speaker_label"].lower(),
            "same_speaker_multi_voice": len(voices_by_spk.get(r["speaker_label"], ())) > 1,
            "voice_shared_by_speakers": len(spk_by_voice.get(r["voice"], ())) > 1,
            "wpm": wpm, **m,
        })
    return out


def main(argv: list[str] | None = None) -> int:
    a = argv or sys.argv[1:]
    manifest, outp = Path(a[0]).resolve(), Path(a[1])
    rows = measure(manifest)
    outp.write_text(json.dumps(rows, indent=1), encoding="utf-8")
    print(len(rows), "lines ->", outp)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
