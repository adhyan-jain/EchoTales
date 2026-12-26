"""Read chapters as scenes with speakers and write the planning contract next to the database."""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from echotales.core.store import Store
from echotales.pipeline.llm.ollama import PatientOllama
from echotales.pipeline.storyboard.chapter_read import Shot, read_chapter_scenes, write_contract


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--novel", required=True)
    parser.add_argument("--model", default="qwen3:8b")
    parser.add_argument("--chapters", type=int, nargs="+", required=True)
    args = parser.parse_args()
    store, client = Store(args.db), PatientOllama(args.model, num_ctx=8192, timeout=300)
    # The image steps need the whole card, and ollama keeps a model resident for minutes after its last call.
    try:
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
