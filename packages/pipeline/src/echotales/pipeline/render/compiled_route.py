"""Send a compiled prompt through the worker that matches `render.image_model`, so nothing is cut at 77 tokens.

Why: stage A's compiler wrote whole prompts, but `render_panels` still handed them to the legacy diffusers engine, which
clips at CLIP's 77 tokens; only the workers encode the whole prompt (chunked compel for NoobAI, Qwen3 for Z-Image and Anima).
Workers are kept for the life of the process because loading them costs 24-74 s (Z-Image measured 2026-11-16), and are
replaceable by tests through `set_worker`.
"""

from __future__ import annotations

import base64
import contextlib
import logging
from typing import Any

from echotales.pipeline.render.compiler import model_profile

log = logging.getLogger(__name__)

_WORKERS: dict[str, Any] = {}
_INJECTED_WORKERS: set[str] = set()


def set_worker(model_key: str, worker: Any | None) -> None:
    """Install (or with `None` remove) the worker for `model_key`; the test seam."""
    if worker is None:
        _WORKERS.pop(model_key, None)
        _INJECTED_WORKERS.discard(model_profile(model_key).key)
    else:
        _WORKERS[model_key] = worker
        _INJECTED_WORKERS.add(model_profile(model_key).key)


def worker_for(model_key: str) -> Any:
    profile = model_profile(model_key)
    if profile.key not in _WORKERS:
        if profile.key == "z-image-turbo":
            from echotales.pipeline.workers_zimage import LocalZImageWorker as W
        elif profile.key == "anima":
            from echotales.pipeline.workers_anima import LocalAnimaWorker as W
        else:
            from echotales.pipeline.workers_local import LocalNoobAIWorker as W
        _WORKERS[profile.key] = W()
    return _WORKERS[profile.key]


_DEFAULT_WORKER_FACTORY = worker_for


def release_worker(model_key: str) -> None:
    """Free the card held by `model_key`'s worker (a no-op when it was never loaded or has nothing to free).

    The Z-Image worker keeps its transformer resident between batches. The vision check (ollama) loads next and got a 500
    from ollama on every panel of the first M1 render (EVOLUTION M1.6): all 13 panels came back unchecked. The worker
    reloads itself on its next batch."""
    worker = _WORKERS.get(model_profile(model_key).key)
    close = getattr(worker, "close", None)
    if close is not None:
        close()


def generate_compiled(
    request: Any, sections: list[tuple[str, str]], model_key: str, *, greyscale: bool
) -> None:
    """Render one `PanelImageRequest` with the worker for `model_key`, writing `request.out_path`."""
    generate_compiled_batch([request], [sections], model_key, greyscale=greyscale)


def generate_compiled_batch(
    requests: list[Any],
    sections_list: list[list[tuple[str, str]]],
    model_key: str,
    *,
    greyscale: bool,
) -> list[Any]:
    """Render a batch of `PanelImageRequest`s with the worker for `model_key`, writing each `request.out_path`.

    Returns the requests that produced no file. One call for the whole batch is the fast path (one model load); if it
    raises, each request is retried alone, because a chapter-wide failure (an out-of-memory on the largest panel, one bad
    prompt) used to lose every panel the worker could have drawn. A request that fails alone is logged by its path and
    skipped, so the chapter finishes with the panels that worked rather than none."""
    if not requests:
        return []
    if len(requests) != len(sections_list):
        raise ValueError("requests and section lists must have equal length")

    # Explicitly injected workers are used by tests and offline harnesses. Real
    # production workers run in a child because admission violations must never
    # terminate the long-lived Studio/CLI server process.
    if (
        model_profile(model_key).key in _INJECTED_WORKERS
        or worker_for is not _DEFAULT_WORKER_FACTORY
    ):
        return _generate_compiled_batch_inline(
            requests, sections_list, model_key, greyscale=greyscale
        )

    from echotales.pipeline.runtime.gpu_worker import run_compiled_batch

    failed_indexes, stats, metadata, _measurements = run_compiled_batch(
        requests, sections_list, model_key, greyscale=greyscale
    )
    worker = worker_for(model_key)
    if hasattr(worker, "stats"):
        worker.stats.extend(stats)
    failed_set = set(failed_indexes)
    for request, details in zip(requests, metadata, strict=True):
        if hasattr(request, "last_conditioned"):
            request.last_conditioned = bool(details.get("last_conditioned", False))
        if hasattr(request, "last_conditioning_source"):
            request.last_conditioning_source = str(
                details.get("last_conditioning_source", "") or ""
            )
    return [request for index, request in enumerate(requests) if index in failed_set]


def _generate_compiled_batch_inline(
    requests: list[Any],
    sections_list: list[list[tuple[str, str]]],
    model_key: str,
    *,
    greyscale: bool,
) -> list[Any]:
    """Implementation run by the admitted child or an explicitly injected test worker."""
    if not requests:
        return []
    if len(requests) != len(sections_list):
        raise ValueError("requests and section lists must have equal length")
    from pathlib import Path

    from echotales.pipeline.workers_contract import ImageWorkerRequest

    def _one(r: Any) -> ImageWorkerRequest:
        refs_b64: list[str] = []
        for p in getattr(r, "reference_images", ()) or ():
            pp = Path(p)
            if not pp.is_file():
                raise FileNotFoundError(f"requested character reference is missing: {pp}")
            refs_b64.append(base64.b64encode(pp.read_bytes()).decode("ascii"))
        loras = []
        for alias, path, weight in getattr(r, "lora_adapters", ()) or ():
            lora_path = Path(path)
            if not lora_path.is_file():
                raise FileNotFoundError(f"requested LoRA adapter is missing: {lora_path}")
            loras.append((str(alias), str(lora_path), float(weight)))
        loc_b64 = None
        if (lp := getattr(r, "location_plate", None)) is not None:
            if not Path(lp).is_file():
                raise FileNotFoundError(f"requested location plate is missing: {lp}")
            loc_b64 = base64.b64encode(Path(lp).read_bytes()).decode("ascii")
        ctrl_b64 = None
        if (cp := getattr(r, "control_image", None)) is not None:
            if not Path(cp).is_file():
                raise FileNotFoundError(f"requested control image is missing: {cp}")
            ctrl_b64 = base64.b64encode(Path(cp).read_bytes()).decode("ascii")
        return ImageWorkerRequest(
            prompt=r.prompt,
            negative_prompt=r.negative_prompt,
            width=r.width,
            height=r.height,
            reference_images_b64=refs_b64,
            lora_adapters=loras,
            location_plate_b64=loc_b64,
            location_strength=float(getattr(r, "location_strength", 0.78)),
            control_image_b64=ctrl_b64,
            control_scale=float(getattr(r, "control_scale", 0.65)),
            seed=r.seed,
            steps=getattr(r, "steps", 25),
            guidance_scale=getattr(r, "guidance_scale", 6.0),
        )

    def _write(r: Any, resp: Any) -> None:
        import os
        import tempfile

        r.out_path.parent.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(
            prefix=f".{r.out_path.name}.", suffix=".tmp", dir=r.out_path.parent
        )
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(base64.b64decode(resp.image_b64))
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp_name, r.out_path)
        except BaseException:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(temp_name)
            raise
        if hasattr(r, "last_conditioned"):
            r.last_conditioned = bool(getattr(resp, "conditioned", False))
        if hasattr(r, "last_conditioning_source"):
            r.last_conditioning_source = str(getattr(resp, "conditioning_source", "") or "")

    worker = worker_for(model_key)
    try:
        responses = worker.generate_many(
            [_one(r) for r in requests], sections_list, greyscale=greyscale
        )
        for r, resp in zip(requests, responses, strict=True):
            _write(r, resp)
        return []
    except Exception as exc:
        log.warning(
            "batch of %d panels failed (%s: %s); generating them one by one",
            len(requests),
            type(exc).__name__,
            exc,
        )

    failed: list[Any] = []
    for r, secs in zip(requests, sections_list, strict=True):
        if r.out_path.exists():
            continue  # written before the batch raised
        try:
            _write(r, worker.generate_many([_one(r)], [secs], greyscale=greyscale)[0])
        except Exception as exc:
            log.warning(
                "panel %s failed alone (%s: %s); skipped", r.out_path, type(exc).__name__, exc
            )
            failed.append(r)
    return failed
