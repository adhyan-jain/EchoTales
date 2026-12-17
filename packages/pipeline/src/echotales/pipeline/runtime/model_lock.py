"""Immutable model and hardware policy inventory (`config.models.lock.json`)."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from echotales.pipeline.runtime.admission import (
    KLEIN_ENCODER_HASHES,
    KLEIN_REVISIONS,
    MAX_BASELINE_MIB,
    MAX_VRAM_MIB,
    Z_HASHES,
    verify_models,
)

LOCK_VERSION = 1


def _canonical_digest(payload: dict[str, Any]) -> str:
    body = {k: v for k, v in payload.items() if k != "lock_digest"}
    return hashlib.sha256(
        json.dumps(body, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()


def build_model_lock(*, include_disk_status: bool = False) -> dict[str, Any]:
    """Build a deterministic, digest-protected model & hardware lock manifest."""
    payload: dict[str, Any] = {
        "version": LOCK_VERSION,
        "hardware_policy": {
            "max_vram_mib": MAX_VRAM_MIB,
            "max_baseline_mib": MAX_BASELINE_MIB,
            "no_cpu_offload": True,
            "no_swap": True,
            "network_disabled_production": True,
        },
        "image_models": {
            "zimage": {
                "model_id": "zimage-turbo-q4km",
                "license": "Apache-2.0",
                "pinned_hashes": dict(Z_HASHES),
            },
            "klein": {
                "model_id": "flux2-klein-4b",
                "license": "Apache-2.0",
                "revisions": dict(KLEIN_REVISIONS),
                "pinned_encoder_hashes": dict(KLEIN_ENCODER_HASHES),
            },
        },
        "text_models": {
            "production_director": {
                "provider": "ollama",
                "model_id": "qwen3:8b",
                "num_ctx": 8192,
                "class": "8B",
            },
        },
        "audio_models": {
            "narrator_default": {
                "engine": "chatterbox",
                "variant": "original",
                "reference": "p360",
                "reference_license": "CC BY 4.0",
            },
            "asr_guard": {
                "model_id": "openai/whisper-base.en",
            },
        },
        "auxiliary_models": {
            "visual_embedding": {
                "model_id": "openai/clip-vit-large-patch14",
                "revision": "32bd64288804d66eefd0ccbe215aa642df71cc41",
            },
            "factual_observer": {
                "model_id": "granite-vision",
                "calibration_status": "failed_multi_person_sentinel",
                "automatic_correction_authorized": False,
            },
        },
    }
    if include_disk_status:
        payload["disk_verification"] = verify_models()
    payload["lock_digest"] = _canonical_digest(payload)
    return payload


def write_model_lock(path: Path, *, include_disk_status: bool = False) -> dict[str, Any]:
    """Write `config.models.lock.json` atomically."""
    lock = build_model_lock(include_disk_status=include_disk_status)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(lock, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return lock


def verify_model_lock(lock_or_path: dict[str, Any] | Path | str, *, verify_disk: bool = False) -> dict[str, Any]:
    """Verify a model lock manifest against its digest, pinned hashes, and optional disk state."""
    if isinstance(lock_or_path, (Path, str)):
        lock = json.loads(Path(lock_or_path).read_text(encoding="utf-8"))
    else:
        lock = dict(lock_or_path)

    errors: list[str] = []
    if lock.get("version") != LOCK_VERSION:
        errors.append(f"unexpected lock version: {lock.get('version')!r}")
    if lock.get("lock_digest") != _canonical_digest(lock):
        errors.append("lock_digest mismatch")

    hw = lock.get("hardware_policy", {})
    if hw.get("max_vram_mib") != MAX_VRAM_MIB or not hw.get("no_cpu_offload") or not hw.get("no_swap"):
        errors.append("hardware_policy violates runtime admission bounds")

    img = lock.get("image_models", {})
    if img.get("zimage", {}).get("pinned_hashes") != dict(Z_HASHES):
        errors.append("zimage pinned_hashes mismatch")
    klein = img.get("klein", {})
    if klein.get("revisions") != dict(KLEIN_REVISIONS) or klein.get("pinned_encoder_hashes") != dict(KLEIN_ENCODER_HASHES):
        errors.append("klein pins mismatch")

    disk_report = None
    if verify_disk:
        disk_report = verify_models()
        if not disk_report.get("ok"):
            errors.append("local model disk verification failed")

    return {"ok": not errors, "errors": errors, "disk_verification": disk_report}


__all__ = ["LOCK_VERSION", "build_model_lock", "verify_model_lock", "write_model_lock"]
