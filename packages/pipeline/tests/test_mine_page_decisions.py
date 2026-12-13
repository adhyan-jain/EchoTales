"""Exercise the transcript miner with invented text only."""

import json
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[3] / "scripts/eval/mine_page_decisions.py"


def test_cli_mines_and_filters_without_text(tmp_path):
    turns = [
        {"role": "assistant", "ch": 0, "text": "Chapter 4 — Page 1/2. Panels 1–9."},
        {"role": "assistant", "ch": "4", "images": [1, 2], "text": (
            'ChatGPT said:\n\nChapter 4 — Page 1/2. Panels 7–9.\n'
            'Caption: Purple otters dance.\n"Hello there"\nWide shot.'
        )},
        {"role": "assistant", "ch": 4, "text": (
            'Chapter 4 - Page 2/2. Panels 10-11.\nNarration: A cloud drifts.'
        )},
        {"role": "assistant", "ch": 5, "text": "Chapter 5 — Page 1/1.\nCAPTION: Quiet."},
        {"role": "assistant", "ch": 6, "text": "Chapter 6 — Page 1/1.\nPanels 1-2.\nSplash."},
        {"role": "user", "ch": 4, "text": "Chapter 4 — Page 2/2. Panels 1-8."},
    ]
    source = tmp_path / "input.jsonl"
    output = tmp_path / "output.json"
    source.write_text("\n".join(json.dumps(turn) for turn in turns), encoding="utf-8")
    subprocess.run([sys.executable, str(SCRIPT), str(source), "--out", str(output),
                    "--chapters", "4-5"], check=True)
    raw = output.read_text(encoding="utf-8")
    result = json.loads(raw)
    assert "Purple otters dance" not in raw
    assert [page["panels"] for page in result["pages"]] == [3, 2, None]
    first = result["pages"][0]
    assert first["lettering_words"] == 8
    assert first["dialogue_spans"] == 1
    assert first["caption_lines"] == 1
    assert first["shot_keywords"]["wide"] is True
    assert first["images"] == 2
    assert result["chapters"]["4"]["mean_panels_per_page"] == 2.5
    assert result["chapters"]["5"]["mean_lettering_words_per_panel"] is None


def test_of_style_header_uses_turn_chapter(tmp_path):
    turn = {"role": "assistant", "ch": "3", "images": [],
            "text": "ChatGPT said:\nPage 2 of 7 \u2014 Invented Title\n\nQuiet scene."}
    source, output = tmp_path / "in.jsonl", tmp_path / "out.json"
    source.write_text(json.dumps(turn), encoding="utf-8")
    subprocess.run([sys.executable, str(SCRIPT), str(source), "--out", str(output)], check=True)
    page = json.loads(output.read_text(encoding="utf-8"))["pages"][0]
    assert (page["chapter"], page["page"], page["total_pages"]) == (3, 2, 7)
