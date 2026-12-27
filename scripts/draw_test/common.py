"""Drawing test 2 (data/scratch/draw_test/SPEC.md): shot files, prompt parts, picks and the one guarded draw call."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
# The venv's editable install points at the main checkout; this branch's code must be the code that draws.
sys.path[:0] = [str(ROOT / p) for p in ("packages/core/src", "packages/pipeline/src", "scripts", "scripts/story_test")]

from checkout_paths import data_dir  # noqa: E402
from sketch import CLOSING, SIZES, seed_of  # noqa: E402, F401

HERE = data_dir() / "scratch" / "draw_test"
STYLE = "Full colour Korean webtoon illustration, clean line art, painted cel shading, dramatic light."
SCENES = ("ri1", "orv1")
TRIES = (1, 2, 3, 4)


def load(scene: str) -> dict:
    return json.loads((HERE / f"{scene}.json").read_text())


def text_of(*parts: str) -> str:
    out = (p.strip() for p in parts)
    return " ".join(p[0].upper() + p[1:] + ("" if p.endswith((".", "!", "?")) else ".") for p in out if p)


def ref_path(scene: str, name: str, k: int) -> Path:
    return HERE / "refs" / scene / f"{name}_c{k}.png"


def picked(scene: str, name: str) -> Path:
    file = HERE / "refs" / "picks.json"
    k = json.loads(file.read_text()).get(scene, {}).get(name) if file.is_file() else None
    if k is None:
        raise SystemExit(f'no pick for {scene} {name}: add {{"{scene}": {{"{name}": 1-4}}}} to {file}')
    if not (path := ref_path(scene, name, k)).is_file():
        raise SystemExit(f"picked picture {path} does not exist; run refs.py")
    return path


def request(path: Path, prompt: str, seed: int, shape: str, **extra) -> dict:
    width, height = SIZES[shape]
    return {"panel_id": str(path.relative_to(HERE)), "prompt": prompt, "protected": {}, "seed": seed,
            "width": width, "height": height, "references": [], "anchor": False, "output_path": str(path)} | extra


def limits() -> dict:
    """Each tool's own token counter and limit. Tokenizers only: nothing here touches the GPU."""
    from echotales.pipeline import adaptation
    from echotales.pipeline.render.coverage import chat_template_tokens
    from echotales.pipeline.workers_klein import LocalKleinWorker
    from transformers import AutoTokenizer

    tokenizer = AutoTokenizer.from_pretrained(str(LocalKleinWorker().root / "base/tokenizer"), local_files_only=True)
    return {"zimage": (adaptation._zimage_token_counter(), adaptation._prompt_token_limit("zimage")),
            "klein": (lambda p: chat_template_tokens(tokenizer, p, thinking=False),
                      adaptation._prompt_token_limit("klein"))}


def check(stages: list[tuple[str, list[dict]]]) -> None:
    """Every prompt is checked before the first picture is drawn; a long one stops the run and is never cut."""
    tools = limits()
    for backend, requests in stages:
        count, limit = tools[backend]
        for r in requests:
            if (tokens := count(r["prompt"])) > limit:
                raise SystemExit(f"{r['panel_id']}: prompt is {tokens} tokens, {backend} limit {limit}")


def draw(backend: str, requests: list[dict], chunk: int = 16) -> None:
    """One model at a time: each chunk gets its own worker, which the admission guard holds under 7,680 MiB."""
    if not requests:
        return
    from comic_pictures_run import when_gpu_free
    from echotales.pipeline.runtime import render_pool

    for start in range(0, len(requests), chunk):
        part = requests[start:start + chunk]
        for r in part:
            Path(r["output_path"]).parent.mkdir(parents=True, exist_ok=True)

        def once(part=part):
            # The prompts let the klein worker encode them all and then free its encoder before drawing.
            with render_pool.render_stage([r["prompt"] for r in part] if backend == "klein" else []):
                return render_pool.render(part, backend)

        receipts, measured = when_gpu_free(once)
        with (HERE / "log.jsonl").open("a") as log:
            for r, receipt in zip(part, receipts, strict=True):
                log.write(json.dumps({"picture": r["panel_id"], "backend": backend, "prompt": r["prompt"],
                                      "seed": r["seed"], "seconds": receipt["execution"]["generation_seconds"],
                                      # The guard samples the whole session, so this is the chunk's peak so far.
                                      "chunk_peak_mib": measured.get("peak_vram_mib")}) + "\n")
        print(f"{backend}: {start + len(part)} of {len(requests)}", flush=True)
