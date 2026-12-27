"""Read chapters as scenes with speakers and write the planning contract next to the database."""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from echotales.core.store import Store
from echotales.pipeline.llm.ollama import PatientOllama
from echotales.pipeline.storyboard import style_sheet
from echotales.pipeline.storyboard.chapter_read import Shot, read_chapter_scenes, write_contract


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--root", type=Path, help="data root for the novel style sheet, defaults to the database folder")
    parser.add_argument("--novel", required=True)
    parser.add_argument("--model", default="qwen3:8b")
    parser.add_argument("--chapters", type=int, nargs="+", required=True)
    parser.add_argument("--sheet-only", action="store_true", help="make the style sheet when the contract is already current")
    args = parser.parse_args()
    store, client = Store(args.db), PatientOllama(args.model, num_ctx=4096, timeout=300)
    # The image steps need the whole card, and ollama keeps a model resident for minutes after its last call.
    try:
        style_sheet.ensure(style_sheet.sheet_path(args.root or args.db.parent, args.novel), store, args.novel, client)
        if args.sheet_only:
            return
        # The scene reader needs its larger context for chapter-length requests.
        client.num_ctx = 8192
        for number in args.chapters:
            started = time.monotonic()
            before = args.db.parent / "story_contracts" / args.novel / f"ch{number - 1}.json"
            last = Shot(**json.loads(before.read_text())["ends"]) if before.exists() else None
            contract = read_chapter_scenes(client, store, args.novel, float(number), last=last)
            path = write_contract(contract, args.db.parent)
            print(f"chapter {number}: {len(contract['scenes'])} scenes, {time.monotonic() - started:.0f} s, {path}", flush=True)
    finally:
        client.unload()


if __name__ == "__main__":
    main()
