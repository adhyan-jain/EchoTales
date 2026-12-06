"""CPU unit tests for scripts/diagnostic/b6_bakeoff.py (scoring, aggregation, markdown report)."""

from __future__ import annotations

import json
from pathlib import Path

from scripts.diagnostic import b6_bakeoff as b6
from scripts.diagnostic.tts_bakeoff import FakeEngine, load_lines


def test_b6_run_with_fake_and_missing_engines(tmp_path: Path):
    lines = load_lines()[:4]
    adapters = {
        "fake": FakeEngine(fail_ids=frozenset({lines[2].id})),
        "missing": b6.make_b6_adapters()["indextts2"],
    }
    # Use a no-op/stub scorer so CPU test runs fast without loading Whisper or VoiceEncoder
    res = b6.run_b6(
        adapters=adapters,
        lines=lines,
        out_dir=tmp_path / "b6",
        ref_audio=None,
        asr_fn=lambda wav, line: (0.0 if not line.is_nonverbal_only else None, "stub_asr"),
        embed_fn=lambda wav: [1.0, 0.0],
    )
    assert res["engines"]["fake"]["ok"] == 3
    assert res["engines"]["fake"]["lines"] == 4
    assert res["engines"]["fake"]["lufs_n"] >= 0
    assert res["engines"]["fake"]["wer_n"] == 3
    assert res["engines"]["fake"]["speaker_consistency_mean"] == 1.0
    assert res["engines"]["missing"]["status"] == "NOT RUN"
    assert res["engines"]["missing"]["ok"] == 0


def test_b6_markdown_has_num_den_and_model_table(tmp_path: Path):
    summary = {
        "ref_audio": "none",
        "asr_backend": "NOT RUN (no local ASR)",
        "engines": {
            "chatterbox_turbo": {
                "status": "RAN",
                "lines": 30,
                "ok": 30,
                "rtf_median": 0.30,
                "lufs_n": 30,
                "lufs_median": -26.0,
                "peak_over_minus1db": 1,
                "clip_lines": 0,
                "wer_n": 0,
                "wer_mean": None,
                "speaker_sim_n": 30,
                "speaker_consistency_mean": 0.91,
                "ref_sim_mean": 0.87,
                "peak_vram_gb": 3.5,
            },
            "indextts2": {
                "status": "NOT RUN",
                "reason": "optional; not downloaded",
                "lines": 30,
                "ok": 0,
            },
        },
    }
    md = b6.render_markdown(summary)
    assert "30/30" in md
    assert "NOT RUN" in md
    assert "| model | params | VRAM | licence | local |" in md
    assert "| yes |" in md or "| yes" in md
    out_md = tmp_path / "B6_bakeoff.md"
    out_md.write_text(md, encoding="utf-8")
    assert out_md.is_file()
