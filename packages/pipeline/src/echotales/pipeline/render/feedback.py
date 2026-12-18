"""Measurements of rendered panels and a conservative correction policy.

These measurements describe pixels, not story content. They are deliberately local
and deterministic so a saved observation can be compared after a resumed run.
"""
from __future__ import annotations

import base64
import hashlib
import io
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError

_DESCRIPTOR_SIZE = 8
_THUMBNAIL_SIZE = 128


def observe_panel(path: Path, panel_id: str, history: list[dict]) -> dict:
    """Observe an image and compare its compact visual descriptor with history."""
    result = {
        "panel_id": panel_id,
        "thumbnail": None,
        "descriptor": None,
        "observed": {},
        "duplicates": [],
        "hard_defects": [],
        "ambiguities": [
            "Character identity, action, emotion, story fidelity and intentional repetition are not measured."
        ],
    }
    try:
        raw = Path(path).read_bytes()
        with Image.open(io.BytesIO(raw)) as source:
            source.load()
            image = ImageOps.exif_transpose(source).convert("RGBA")
    except (OSError, ValueError, UnidentifiedImageError) as exc:
        result["hard_defects"].append("unreadable_image")
        result["observed"] = {"readable": False, "error": type(exc).__name__}
        return result

    width, height = image.size
    alpha = image.getchannel("A")
    alpha_min, alpha_max = alpha.getextrema()
    rgb = Image.new("RGB", image.size, "white")
    rgb.paste(image, mask=alpha)
    sample = rgb.resize((_DESCRIPTOR_SIZE, _DESCRIPTOR_SIZE), Image.Resampling.LANCZOS)
    flattened_data = getattr(sample, "get_flattened_data", None)
    pixels = list(flattened_data() if flattened_data is not None else sample.getdata())
    values = [channel for pixel in pixels for channel in pixel]
    average = [round(sum(pixel[c] for pixel in pixels) / len(pixels)) for c in range(3)]
    thumb = rgb.copy()
    thumb.thumbnail((_THUMBNAIL_SIZE, _THUMBNAIL_SIZE), Image.Resampling.LANCZOS)
    buffer = io.BytesIO()
    thumb.save(buffer, format="PNG")
    descriptor = {"version": 1, "rgb_8x8": values, "sha256": hashlib.sha256(raw).hexdigest()}
    result["thumbnail"] = {"format": "png", "base64": base64.b64encode(buffer.getvalue()).decode("ascii"),
                           "width": thumb.width, "height": thumb.height}
    result["descriptor"] = descriptor
    result["observed"] = {"readable": True, "width": width, "height": height,
                          "mean_rgb": average, "alpha_min": alpha_min, "alpha_max": alpha_max}
    if alpha_max == 0:
        result["hard_defects"].append("fully_transparent")
    for previous in history:
        other = previous.get("descriptor")
        if not isinstance(other, dict) or other.get("version") != 1:
            continue
        other_values = other.get("rgb_8x8")
        if not isinstance(other_values, list) or len(other_values) != len(values):
            continue
        if not all(isinstance(v, int) and 0 <= v <= 255 for v in other_values):
            continue
        distance = sum(abs(a - b) for a, b in zip(values, other_values, strict=True)) / len(values)
        exact = descriptor["sha256"] == other.get("sha256")
        if exact or distance <= 6:
            result["duplicates"].append({"panel_id": previous.get("panel_id"),
                                         "kind": "exact" if exact else "near",
                                         "mean_rgb_distance": round(distance, 3)})
    return result


def correction_decision(
    observation: dict, *, intentional_repetition: bool = False, attempts: int = 0, max_attempts: int = 1
) -> dict:
    """Recommend a bounded rerender for measured defects or unintended repetition.

    Callers must provide narrative intent explicitly; pixel similarity cannot infer it.
    The caller owns the attempt counter and execution of any rerender.
    """
    if attempts < 0 or max_attempts < 0:
        raise ValueError("attempt counts must be nonnegative")
    defects = observation.get("hard_defects") or []
    duplicates = observation.get("duplicates") or []
    reason = "hard_defect" if defects else "unintentional_duplicate" if duplicates and not intentional_repetition else None
    if reason is None:
        return {"action": "accept", "reason": "intentional_repetition" if duplicates else "no_measured_issue"}
    if attempts >= max_attempts:
        return {"action": "accept", "reason": reason, "exhausted": True}
    return {"action": "rerender", "reason": reason, "exhausted": False}


def embed_batch(paths: list[str]) -> list[dict]:
    """Embed images with cached CLIP on CUDA inside an already admitted GPU worker.

    The caller must arrange GPU admission and ensure rendering workers have exited.
    No model download or CPU fallback is permitted. The cache revision and image
    hash make each result independently cacheable.
    """
    if not paths:
        return []

    import numpy as np
    import torch
    from echotales.pipeline.runtime.admission import AdmissionError, verify_placement
    from echotales.pipeline.video.clip_gate import CLIP_MODEL, MIN_FREE_BYTES, ClipImageEmbedder
    from huggingface_hub import try_to_load_from_cache
    from transformers import CLIPModel, CLIPProcessor

    if not torch.cuda.is_available() or torch.cuda.device_count() != 1:
        raise AdmissionError("CLIP requires exactly one CUDA device")
    if torch.cuda.mem_get_info()[0] < MIN_FREE_BYTES:
        raise AdmissionError("insufficient CUDA memory for CLIP")
    config = try_to_load_from_cache(CLIP_MODEL, "config.json")
    if not isinstance(config, str):
        raise RuntimeError("CLIP config is not available in the local cache")
    config_path = Path(config)
    if config_path.parent.parent.name != "snapshots":
        raise RuntimeError("cannot determine the cached CLIP revision")
    from echotales.pipeline.runtime.model_lock import require_model_lock

    artifact = require_model_lock("visual_embedding")
    if config_path.parent.resolve() != Path(artifact["root"]).resolve():
        raise RuntimeError("CLIP cache differs from frozen model inventory")
    revision = config_path.parent.name
    if len(revision) != 40 or any(c not in "0123456789abcdef" for c in revision):
        raise RuntimeError("invalid cached CLIP revision")

    class CudaEmbedder(ClipImageEmbedder):
        def _load(self):
            self.device = "cuda:0"
            self._proc = CLIPProcessor.from_pretrained(CLIP_MODEL, revision=revision, local_files_only=True)
            self._model = CLIPModel.from_pretrained(
                CLIP_MODEL, revision=revision, local_files_only=True, torch_dtype=torch.float16,
                device_map={"": "cuda:0"},
            ).eval()
            verify_placement(self._model)

    images = []
    hashes = []
    for name in paths:
        raw = Path(name).read_bytes()
        hashes.append(hashlib.sha256(raw).hexdigest())
        with Image.open(io.BytesIO(raw)) as source:
            images.append(ImageOps.exif_transpose(source).convert("RGB"))
    embedder = CudaEmbedder()
    try:
        vectors = np.asarray(embedder(images), dtype=np.float64)
    finally:
        embedder.close()
    if vectors.ndim != 2 or vectors.shape[0] != len(paths) or vectors.shape[1] == 0:
        raise ValueError("CLIP returned an invalid embedding shape")
    norms = np.linalg.norm(vectors, axis=1)
    if not np.isfinite(vectors).all() or not np.isfinite(norms).all() or (norms <= 0).any():
        raise ValueError("CLIP returned a non-finite or zero embedding")
    vectors = vectors / norms[:, None]
    return [{"model": CLIP_MODEL, "revision": revision, "image_sha256": digest, "vector": vector.tolist()}
            for digest, vector in zip(hashes, vectors, strict=True)]


def visual_neighbors(feature: dict, history: list[dict]) -> dict:
    """Return the nearest compatible prior embedding by cosine similarity.

    Similarity is visual proximity, not evidence of identity or narrative intent.
    """
    import math

    def vector_of(item):
        vector = item.get("vector")
        if not isinstance(vector, list) or not vector:
            return None
        if not all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in vector):
            return None
        norm = math.hypot(*vector)
        return [v / norm for v in vector] if math.isfinite(norm) and norm > 0 else None

    current = vector_of(feature)
    best, index = None, None
    if current is not None and feature.get("model") and feature.get("revision"):
        for i, prior in enumerate(history):
            if not isinstance(prior, dict) or any(prior.get(k) != feature.get(k) for k in ("model", "revision")):
                continue
            vector = vector_of(prior)
            if vector is None or len(vector) != len(current):
                continue
            similarity = max(-1.0, min(1.0, sum(a * b for a, b in zip(current, vector, strict=True))))
            if best is None or similarity > best:
                best, index = similarity, i
    return {"similarity": best, "previous_index": index}
