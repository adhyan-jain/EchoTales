"""Read a novel's chapters into world card facts (resumable JSON lines)."""
import argparse
import json
import sqlite3
import subprocess
import time
from collections import Counter
from contextlib import closing
from pathlib import Path

from echotales.core.store import Store
from echotales.pipeline.knowledge import world_cards
from echotales.pipeline.knowledge.common import parse_range
from echotales.pipeline.llm.ollama import PatientOllama


def gpu_in_use_by_others() -> bool:
    """Whether a program other than ollama holds the GPU."""
    names = subprocess.run(["nvidia-smi", "--query-compute-apps=process_name", "--format=csv,noheader"],
                           capture_output=True, text=True, check=True).stdout.splitlines()
    return any(name.strip() and "ollama" not in name and "llama" not in name for name in names)


def low_on_memory(loaded: bool) -> bool:
    """Whether the owner's own sessions need the RAM. The model takes about 3 GiB of it, so starting asks for more room
    than going on: with one limit for both, the loaded model itself looked like low memory and was reloaded in a loop.
    """
    fields = dict(line.split(":") for line in Path("/proc/meminfo").read_text().splitlines())
    return int(fields["MemAvailable"].split()[0]) < (2 if loaded else 4.5) * 1024 * 1024


def yielding(chapters, client):
    """Hand out chapters only while the GPU is ours: with 5.5 GB taken the model would spill into system RAM.

    Another program's sweep leaves short gaps between its runs. Starting in one would take the memory its next run
    needs, so the GPU must stay quiet for five minutes first.
    """
    quiet, loaded = 0, False
    for item in chapters:
        while (busy := gpu_in_use_by_others() or low_on_memory(loaded)) or quiet < 5:
            if busy:
                client.unload()
                quiet, loaded = 0, False
            else:
                quiet += 1
            time.sleep(60)
        loaded = True
        yield item


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--model", default="qwen3:8b")
    parser.add_argument("--chapters")
    args = parser.parse_args()
    with closing(sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)) as db:
        novels = db.execute("select distinct novel_id from chapter").fetchall()
        if len(novels) != 1:
            parser.error("--db must contain chapters for exactly one novel")
        novel_id = novels[0][0]
        rows = db.execute("select number, blocks_json from chapter where novel_id=?", (novel_id,))
        chapters = {n: {b["index"]: b["text"] for b in json.loads(blocks) if b["text"].strip()}
                    for n, blocks in rows}
    selected = parse_range(args.chapters, list(chapters))
    started = time.monotonic()
    done = world_cards.chapters_read(args.out, chapters)
    pending = [(n, chapters[n]) for n in selected if n not in done]
    if pending:
        client = PatientOllama(args.model, num_ctx=8192, timeout=300)
        try:
            world_cards.read_novel(client, yielding(pending, client), args.out, current=chapters)
        finally:
            client.unload()
        done = world_cards.chapters_read(args.out, chapters)
    if args.out.exists():
        with Store(args.db) as store:
            report = Counter()
            cards = world_cards.build_cards(store, novel_id, args.out, report=report)
            if report["matched_chapters"]:
                world_cards.save_cards(store, novel_id, cards)
    left = set(selected) - done
    print(f"{len(selected) - len(left)} of {len(selected)} chapters, {time.monotonic() - started:.0f} s")
    if left:
        raise SystemExit(f"not read, a rerun tries them again: {sorted(left)}")


if __name__ == "__main__":
    main()
