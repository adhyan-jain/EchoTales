from __future__ import annotations

from pathlib import Path

import b3_page_compare
from echotales.pipeline.storyboard.schema import (
    Layer,
    Letter,
    LetterKind,
    Panel,
    Purpose,
    Storyboard,
)
from PIL import Image


def test_b3_page_compare_builds_blind_packet_and_flags_under_30(tmp_path: Path) -> None:
    img_dir = tmp_path / "imgs"
    img_dir.mkdir()
    panels = []
    images = {}
    for i in range(6):
        pid = f"p{i}"
        p_path = img_dir / f"{i:04d}.png"
        Image.new("RGB", (256, 384), (40 + i * 20, 90, 140)).save(p_path)
        images[pid] = p_path
        panels.append(
            Panel(
                panel_id=pid,
                segment_id="s1",
                layer=Layer.PRESENT,
                purpose=Purpose.HERO if i == 3 else Purpose.BEAT,
                is_hero_beat=(i == 3),
                beat="foreshadow" if i == 2 else "",
                letters=[Letter(kind=LetterKind.NARRATION, text=f"Beat {i}.", source_span_id=f"sp{i}")],
            )
        )
    board = Storyboard(novel_id="synthetic-b3", chapter=1, panels=panels)
    report = b3_page_compare.run_b3_comparison(board, images, tmp_path / "b3_out")
    assert report["status"] == "unverified"
    assert "pages_under_30" in report["flags"]
    assert report["hero_openings"] == 1
    assert report["blind_pair_count"] >= 1
    assert (tmp_path / "b3_out" / "sealed" / "key_SEALED.json").is_file()
    groups = report['comparison_groups']
    assert [pid for group in groups for pid in group['panel_ids']] == [p.panel_id for p in board.panels]
    assert [i for group in groups for i in group['page_first_pages']] == list(range(report['page_first_pages']))
    assert [i for group in groups for i in group['flat_baseline_pages']] == list(range(report['flat_baseline_pages']))
