"""Prepare a local source/plan review packet without changing canon or labels."""
from __future__ import annotations

import argparse
import hashlib
import html
import json
from pathlib import Path

from echotales.core.store import Store
from echotales.pipeline.adaptation import verify_source
from echotales.pipeline.persistence import atomic_write
from echotales.pipeline.review_gate import bible_status, speaker_queue
from echotales.pipeline.storyboard.inputs import load_chapter
from echotales.pipeline.storyboard.schema import Storyboard


def run(db: Path, run_dir: Path, out: Path):
    board = Storyboard.model_validate_json((run_dir / "storyboard.json").read_text())
    metadata = json.loads((run_dir / "storyboard.meta.json").read_text())
    with Store(db) as store:
        source_key = verify_source(board, store, run_dir, source_metadata=metadata)
        chapter = store.get_chapter(board.novel_id, board.chapter)
        story = load_chapter(store, board.novel_id, board.chapter)
        queue = speaker_queue(store, board.novel_id, chapter=board.chapter, limit=10000, include_guesses=True)
        status = bible_status(store, board.novel_id)
    coverage = {index: [] for index in story.blocks}
    for panel in board.panels:
        for index in panel.source_blocks:
            coverage.setdefault(index, []).append(panel.panel_id)
    report = {"novel_id": board.novel_id, "chapter": board.chapter, "db": str(db.resolve()),
              "db_sha256": hashlib.sha256(db.read_bytes()).hexdigest(), "run_dir": str(run_dir.resolve()),
              "source_key": source_key, "panels": len(board.panels), "source_blocks": len(story.blocks),
              "raw_blocks": len(chapter.blocks), "source_coordinate_system": "director story blocks",
              "block_panel_links": coverage, "speaker_queue": queue, "bible_status": status,
              "visual_acceptance": "unverified", "human_review": "pending",
              "note": "No reviewer labels, corrections or canon locks are created by this packet."}
    out.mkdir(parents=True, exist_ok=False)
    atomic_write(out / "review.json", json.dumps(report, indent=2, ensure_ascii=False))
    escape = lambda value: html.escape(str(value))  # noqa: E731
    rows = ["<!doctype html><meta charset=utf-8><title>Full chapter acceptance review</title>",
            "<style>body{font:17px system-ui;max-width:1100px;margin:30px auto;padding:20px}"
            "section{border-top:1px solid #aaa;padding:12px}code{overflow-wrap:anywhere}</style>",
            f"<h1>{escape(board.novel_id)} — chapter {board.chapter:g}</h1>",
            "<p>Local source and plan review. No images have been accepted by this packet. "
            "This page cannot approve or lock canon. Apply corrections and review/lock the current scratch DB in Studio.</p>",
            f"<p>{len(story.blocks)} story blocks ({len(chapter.blocks)} raw blocks before filtering non-story material); {len(board.panels)} planned panels; "
            f"{queue['total']} speaker decisions flagged for review.</p>",
            "<h2>Flagged speaker assignments</h2>"]
    for item in queue["items"]:
        rows.append(f"<section><b>Block {item['block_index']}</b><p>{escape(item['text'])}</p>"
                    f"<p>Assigned: {escape(item.get('speaker_label') or item.get('speaker_id') or 'unknown')}"
                    f"; reason: {escape(item['reason'])}</p><code>{escape(item['span_id'])}</code></section>")
    rows.append("<h2>Complete source and panel coverage</h2>")
    for index, text in story.blocks.items():
        rows.append(f"<section><b>Story block {index}</b><p>{escape(text)}</p>"
                    f"<p>Panel links: {escape(', '.join(coverage[index]) or 'none; inspect documented omissions')}</p></section>")
    rows.append("<h2>Complete panel plan</h2>")
    for panel in board.panels:
        rows.append(f"<section><b>{escape(panel.panel_id)}</b> — {escape(panel.shot.value)}"
                    f"<p>{escape(panel.visual)}</p><p>Cast: {escape(', '.join(member.name for member in panel.cast))}</p>"
                    f"<p>Source blocks: {escape(panel.source_blocks)}</p></section>")
    atomic_write(out / "index.html", "\n".join(rows))
    return {key: report[key] for key in ("novel_id", "chapter", "panels", "source_blocks", "human_review")}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(run(args.db, args.run_dir, args.out)))
