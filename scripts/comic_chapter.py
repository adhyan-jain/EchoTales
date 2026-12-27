"""One chapter from the novel database to finished colour pages: read, setup, pictures."""

# ruff: noqa: E402  (the echotales imports must follow the sys.path lines below)

from __future__ import annotations

import argparse
import contextlib
import json
import os
import signal
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SOURCES = [str(REPO / p) for p in ("packages/core/src", "packages/pipeline/src", "scripts/eval")]
# The venv's editable install points at another checkout; without this the staleness check judges with its code.
sys.path[:0] = SOURCES

from echotales.pipeline.runtime.admission import MAX_BASELINE_MIB
from echotales.pipeline.storyboard.style_sheet import sheet_path
from ri_reviewed_plan import NOVELS, chapter_paths

#: The planner and the image model refuse to start in a cgroup that may swap. The limit is there for the file cache: with
#: none, a draw grew to 8.3 GB of a 16 GB laptop, most of it cached model files, and was stopped (2026-12-24).
NO_SWAP = ["systemd-run", "--user", "--scope", "-q", "-p", "MemorySwapMax=0", "-p", "MemoryMax=5632M"]


def whole_json(path: Path) -> bool:
    """A run stopped while writing leaves half a file, which every later run would take for a finished read."""
    try:
        json.loads(path.read_text())
    except (OSError, ValueError):
        return False
    return True


def wait_gpu(limit: float = 120) -> None:
    """An unloaded model leaves the card a few seconds later. Past the limit the step's own guard decides, since a
    setup with no face to draw never touches the GPU."""
    deadline = time.monotonic() + limit
    query = ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"]
    while int(subprocess.check_output(query, text=True).split()[0]) > MAX_BASELINE_MIB:
        if time.monotonic() > deadline:
            print(f"GPU still busy after {limit:.0f} s", flush=True)
            return
        time.sleep(2)


@contextlib.contextmanager
def private_ollama(log: Path):
    """A server of our own, stopped afterwards: llama-server kept 8 GB of old prompts in RAM and filled swap."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        host = f"http://127.0.0.1:{sock.getsockname()[1]}"
    # ECHOTALES_LLM_LOCAL_HOST too: a value in .env would otherwise win over OLLAMA_HOST.
    env = dict(os.environ, OLLAMA_HOST=host, ECHOTALES_LLM_LOCAL_HOST=host, LLAMA_ARG_CACHE_RAM="0",
               PYTHONPATH=os.pathsep.join(SOURCES))
    with log.open("w") as out:
        server = subprocess.Popen(["ollama", "serve"], env=env, stdout=out, stderr=out, start_new_session=True)
        try:
            for _ in range(60):
                if server.poll() is not None:
                    raise RuntimeError(f"ollama exited at startup, see {log}")
                with contextlib.suppress(OSError):
                    urllib.request.urlopen(f"{host}/api/version", timeout=1).close()
                    break
                time.sleep(0.5)
            else:
                raise RuntimeError(f"ollama did not answer, see {log}")
            yield env
        finally:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(server.pid, signal.SIGTERM)
            try:
                server.wait(timeout=20)
            except subprocess.TimeoutExpired:
                os.killpg(server.pid, signal.SIGKILL)
                server.wait()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--novel", default="RI", help="novel id or an existing short alias")
    parser.add_argument("--chapter", type=int, required=True)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--style-file", type=Path)
    parser.add_argument("--out-suffix", required=True)
    parser.add_argument("--stop-after", choices=("read", "setup"))
    parser.add_argument("--only-scene", type=int, help="draw one scene first; the full run reuses its pictures")
    args = parser.parse_args(argv)
    root, novel_id, db = (chapter_paths(args.novel, root=args.root) if args.novel in NOVELS else
                          (args.root, args.novel, args.root / f"{args.novel}.db"))
    chapter = ["--chapter", str(args.chapter)]
    style = ["--style-file", str(args.style_file)] if args.style_file else []
    contract = db.parent / "story_contracts" / novel_id / f"ch{args.chapter}.json"
    current = whole_json(contract)
    steps = [
        ("read", lambda: current and sheet_path(root, novel_id).is_file(), False, "chapter_read_run.py",
         ["--db", str(db), "--root", str(root), "--novel", novel_id, "--model", "qwen3:8b",
          "--chapters", str(args.chapter), *(["--sheet-only"] if current else [])]),
        ("setup", lambda: False, True, "chapter_setup_run.py",
         ["--root", str(root), "--db", str(db), "--novel", novel_id, *chapter, *style]),
        # It skips what an earlier run of the same suffix finished, so it is never skipped as a whole.
        ("pictures", lambda: False, True, "comic_pictures_run.py",
         ["--root", str(root), "--db", str(db), "--novel", novel_id, *chapter, *style,
          "--out-suffix", args.out_suffix,
          *(["--only-scene", str(args.only_scene)] if args.only_scene is not None else [])]),
    ]
    with private_ollama(root / "ollama_server.log") as env:
        for name, done, uses_gpu_guard, script, options in steps:
            if done():
                print(f"{name}: skipped, already current", flush=True)
            else:
                # The read has no guard of its own: started on a busy card, the model would not fit.
                wait_gpu(120 if uses_gpu_guard else float("inf"))
                started = time.monotonic()
                command = [*(NO_SWAP if uses_gpu_guard else []), sys.executable, str(REPO / "scripts" / script)]
                code = subprocess.run([*command, *options], env=env).returncode
                state = f"failed with exit {code}" if code else "done"
                print(f"{name}: {state} in {time.monotonic() - started:.0f} s", flush=True)
                if code:
                    return code if code > 0 else 128 - code
            if name == args.stop_after:
                break
    return 0


if __name__ == "__main__":
    # Without this a plain kill skips the `finally` that stops the server.
    for number in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(number, lambda number, _: sys.exit(128 + number))
    sys.exit(main())
