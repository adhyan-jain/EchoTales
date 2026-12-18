"""Immutable model and hardware policy inventory (`config.models.lock.json`)."""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from importlib.metadata import PackageNotFoundError, version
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

LOCK_VERSION = 2
REQUIRED_FILES = {
    "narrator_default": {"ve.safetensors", "t3_cfg.safetensors", "s3gen.safetensors", "tokenizer.json"},
    "narrator_turbo": {"ve.safetensors", "t3_turbo_v1.safetensors", "s3gen_meanflow.safetensors"},
    "asr_guard": {"config.json", "model.safetensors", "preprocessor_config.json", "tokenizer.json"},
    "visual_embedding": {"config.json", "model.safetensors", "preprocessor_config.json", "tokenizer.json"},
    "foreground_matte": {"isnetis.onnx"},
}


def _canonical_digest(payload: dict[str, Any]) -> str:
    body = {k: v for k, v in payload.items() if k != "lock_digest"}
    return hashlib.sha256(
        json.dumps(body, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()


def build_model_lock(*, include_disk_status: bool = False) -> dict[str, Any]:
    """Build a deterministic, digest-protected model & hardware lock manifest."""
    from echotales.pipeline.storyboard.production import DIGEST

    payload: dict[str, Any] = {
        "version": LOCK_VERSION,
        "runtime_versions": _runtime_versions(),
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
                "content_digest": DIGEST,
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
    payload["artifacts"] = {}
    if include_disk_status:
        payload["disk_verification"] = verify_models()
        if payload["disk_verification"].get("ok") is not True:
            raise ValueError("local model disk verification failed; existing lock preserved")
        hub = Path(os.environ.get("HF_HUB_CACHE", "~/.cache/huggingface/hub")).expanduser()
        for role, repo in {
            "narrator_default": "ResembleAI/chatterbox",
            "narrator_turbo": "ResembleAI/chatterbox-turbo",
            "asr_guard": "openai/whisper-base.en",
            "visual_embedding": "openai/clip-vit-large-patch14",
        }.items():
            cache = hub / ("models--" + repo.replace("/", "--"))
            ref = cache / "refs/main"
            if ref.is_file():
                revision = ref.read_text().strip()
                root = cache / "snapshots" / revision
                if root.is_dir() and root.parent == cache / "snapshots" and len(revision) == 40:
                    payload["artifacts"][role] = {
                        "repo": repo, "revision": revision, "root": str(root),
                        "files": {str(p.relative_to(root)): _file_hash(p)
                                  for p in sorted(root.rglob("*")) if p.is_file()},
                    }
        payload["unavailable_artifact_roles"] = {}
        matte_root = Path(os.environ.get(
            "ECHOTALES_MATTE_DIR", str(Path(__file__).resolve().parents[6] / "data/scratch/diagnostic/F/models")
        )).expanduser()
        if (matte_root / "isnetis.onnx").is_file():
            payload["artifacts"]["foreground_matte"] = {
                "model_id": "skytnt/anime-seg/isnetis", "backend": "CPUExecutionProvider",
                "root": str(matte_root.resolve()),
                "files": {str(p.relative_to(matte_root)): _file_hash(p)
                          for p in sorted(matte_root.rglob("*")) if p.is_file()},
            }
        for role, artifact in list(payload["artifacts"].items()):
            missing = REQUIRED_FILES[role] - artifact["files"].keys()
            if missing or any(not re.fullmatch(r"[0-9a-f]{64}", digest) for digest in artifact["files"].values()):
                payload["unavailable_artifact_roles"][role] = {"missing_files": sorted(missing)}
                del payload["artifacts"][role]
        klein = payload["disk_verification"]["models"]["flux2-klein-4b-q4km"]
        if klein.get("root"):
            payload["klein_manifest_sha256"] = _file_hash(Path(klein["root"]) / "manifest.json")
    payload["lock_digest"] = _canonical_digest(payload)
    return payload


def write_model_lock(path: Path, *, include_disk_status: bool = False) -> dict[str, Any]:
    """Write `config.models.lock.json` atomically."""
    lock = build_model_lock(include_disk_status=include_disk_status)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=path.name + ".", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(json.dumps(lock, indent=2, ensure_ascii=False) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    return lock


def _verify_model_lock(lock_or_path: dict[str, Any] | Path | str, *, verify_disk: bool = False, required_roles: tuple[str, ...] = ()) -> dict[str, Any]:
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
    if hw.get("max_vram_mib") != MAX_VRAM_MIB or hw.get("no_cpu_offload") is not True or hw.get("no_swap") is not True:
        errors.append("hardware_policy violates runtime admission bounds")

    img = lock.get("image_models", {})
    if img.get("zimage", {}).get("pinned_hashes") != dict(Z_HASHES):
        errors.append("zimage pinned_hashes mismatch")
    klein = img.get("klein", {})
    if klein.get("revisions") != dict(KLEIN_REVISIONS) or klein.get("pinned_encoder_hashes") != dict(KLEIN_ENCODER_HASHES):
        errors.append("klein pins mismatch")

    from echotales.pipeline.storyboard.production import DIGEST

    if lock.get("text_models", {}).get("production_director", {}).get("content_digest") != DIGEST:
        errors.append("director content digest mismatch")
    if lock.get("disk_verification", {}).get("ok") is False:
        errors.append("recorded disk verification failed")
    if hw.get("max_baseline_mib") != MAX_BASELINE_MIB or hw.get("network_disabled_production") is not True:
        errors.append("hardware policy mismatch")
    if (required_roles or verify_disk) and lock.get("runtime_versions") != _runtime_versions():
        errors.append("installed runtime versions differ from frozen inventory")
    roles = set(required_roles)
    if verify_disk:
        roles.update(lock.get("artifacts", {}))
        if lock.get("klein_manifest_sha256"):
            roles.add("klein")
    for role in sorted(roles):
        if role in ("zimage", "production_director"):
            continue
        if role == "klein":
            report = lock.get("disk_verification", {}).get("models", {}).get("flux2-klein-4b-q4km", {})
            root = Path(report.get("root", "/nonexistent"))
            active_root = Path(os.environ.get("ECHOTALES_KLEIN_DIR", "~/.cache/echotales/flux2-klein-4b")).expanduser()
            if root.resolve() != active_root.resolve():
                errors.append("active Klein directory differs from frozen inventory")
            if not lock.get("klein_manifest_sha256") or _file_hash(root / "manifest.json") != lock["klein_manifest_sha256"]:
                errors.append("Klein manifest differs from frozen inventory")
            continue
        artifact = lock.get("artifacts", {}).get(role, {})
        root = Path(artifact.get("root", "/nonexistent"))
        if role == "foreground_matte":
            active_root = Path(os.environ.get(
                "ECHOTALES_MATTE_DIR", str(Path(__file__).resolve().parents[6] / "data/scratch/diagnostic/F/models")
            )).expanduser()
            if root.resolve() != active_root.resolve():
                errors.append("active foreground matte directory differs from frozen inventory")
        files = artifact.get("files", {})
        actual = {str(p.relative_to(root)) for p in root.rglob("*") if p.is_file()} if root.is_dir() else set()
        if (not files or not REQUIRED_FILES.get(role, {"unknown-role"}).issubset(files)
                or actual != set(files) or any(
            Path(name).is_absolute() or ".." in Path(name).parts
            or not isinstance(digest, str) or re.fullmatch(r"[0-9a-f]{64}", digest) is None
            or _file_hash(root / name) != digest for name, digest in files.items()
        )):
            errors.append(f"missing or changed model artifacts: {role}")

    disk_report = None
    if verify_disk:
        disk_report = verify_models()
        if not disk_report.get("ok"):
            errors.append("local model disk verification failed")

    return {"ok": not errors, "errors": errors, "disk_verification": disk_report,
            "release_inventory_complete": not errors and all(
                REQUIRED_FILES[role].issubset(lock.get("artifacts", {}).get(role, {}).get("files", {}))
                for role in ("narrator_default", "asr_guard", "visual_embedding")
            ) and bool(lock.get("klein_manifest_sha256"))}


__all__ = ["LOCK_VERSION", "build_model_lock", "verify_model_lock", "write_model_lock"]


def _file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
    except OSError:
        return ""
    return digest.hexdigest()


def require_model_lock(role: str, path: Path | None = None) -> dict[str, Any]:
    """Check the frozen configuration before starting a production model."""
    target = path or Path(os.environ.get(
        "ECHOTALES_MODEL_LOCK", str(Path(__file__).resolve().parents[6] / "config.models.lock.json")
    ))
    try:
        lock = json.loads(target.read_text(encoding="utf-8"))
        result = verify_model_lock(lock, required_roles=(role,))
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        raise ValueError(f"invalid production model lock: {exc}") from exc
    if not result["ok"]:
        raise ValueError("production model lock refused: " + "; ".join(result["errors"]))
    return lock.get("artifacts", {}).get(role, {})


def verify_model_lock(lock_or_path: dict[str, Any] | Path | str, *, verify_disk: bool = False,
                      required_roles: tuple[str, ...] = ()) -> dict[str, Any]:
    """Malformed inventories fail closed without crashing the CLI."""
    try:
        return _verify_model_lock(lock_or_path, verify_disk=verify_disk, required_roles=required_roles)
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        return {"ok": False, "errors": [f"invalid model lock: {exc}"],
                "disk_verification": None, "release_inventory_complete": False}


def _runtime_versions() -> dict[str, str | None]:
    result = {}
    for package in ("torch", "diffusers", "transformers", "accelerate", "gguf", "chatterbox-tts", "onnxruntime", "pillow"):
        try:
            result[package] = version(package)
        except PackageNotFoundError:
            result[package] = None
    return result
