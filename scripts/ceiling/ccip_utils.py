"""Standalone YOLO + CCIP face detection and identity similarity helpers (zero storyboard imports)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from huggingface_hub import hf_hub_download
from PIL import Image

_YOLO_REPO = "deepghs/anime_face_detection"
_YOLO_FILE = "face_detect_v1.4_s/model.onnx"
_YOLO_THRESHOLD = 0.307

_PERSON_REPO = "deepghs/anime_person_detection"
_PERSON_FILE = "person_detect_v1.3_s/model.onnx"
_PERSON_THRESHOLD = 0.35

_CCIP_REPO = "deepghs/ccip_onnx"
_CCIP_FEAT_FILE = "ccip-v2-caformer_s36-10/model_feat.onnx"
_CCIP_METRICS_FILE = "ccip-v2-caformer_s36-10/model_metrics.onnx"

_IMAGENET_MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32)
_IMAGENET_STD = np.array([0.229, 0.224, 0.225], dtype=np.float32)
_SESS_CACHE: dict[str, Any] = {}


@dataclass(slots=True)
class FaceBox:
    crop: Image.Image
    detected: bool
    confidence: float
    pad_box: tuple[int, int, int, int]
    raw_box: tuple[int, int, int, int]


@dataclass(slots=True)
class PersonBox:
    confidence: float
    box: tuple[int, int, int, int]


def _ort(repo_id: str, filename: str, *, local_only: bool = True):
    import onnxruntime as ort

    key = f"{repo_id}/{filename}"
    if key not in _SESS_CACHE:
        try:
            path = hf_hub_download(repo_id, filename, local_files_only=local_only)
        except Exception:
            path = hf_hub_download(repo_id, filename, local_files_only=False)
        _SESS_CACHE[key] = ort.InferenceSession(path, providers=["CPUExecutionProvider"])
    return _SESS_CACHE[key]


def _iou(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> float:
    ix0, iy0 = max(a[0], b[0]), max(a[1], b[1])
    ix1, iy1 = min(a[2], b[2]), min(a[3], b[3])
    iw, ih = max(0, ix1 - ix0), max(0, iy1 - iy0)
    inter = iw * ih
    if inter <= 0:
        return 0.0
    return inter / max(1, (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter)


def detect_faces(
    image_path: str | Path,
    *,
    score_threshold: float = _YOLO_THRESHOLD,
    pad_ratio: float = 0.18,
    max_faces: int = 8,
) -> list[FaceBox]:
    with Image.open(image_path) as im_raw:
        img = im_raw.convert("RGB")
    w, h = img.size
    sess = _ort(_YOLO_REPO, _YOLO_FILE)
    resized = img.resize((640, 640), Image.Resampling.BILINEAR)
    arr = (np.asarray(resized, dtype=np.float32) / 255.0).transpose(2, 0, 1)[None]
    out = sess.run(None, {"images": arr})[0][0]
    preds = out if out.shape[0] == 5 else out.T
    confs = preds[4]
    sx, sy = w / 640.0, h / 640.0
    cands: list[tuple[float, tuple[int, int, int, int], tuple[int, int, int, int]]] = []
    for idx in np.where(confs >= score_threshold)[0]:
        conf = float(confs[idx])
        cx, cy, bw, bh = [float(v) for v in preds[:4, idx]]
        raw_b = (
            max(0, int((cx - bw * 0.5) * sx)),
            max(0, int((cy - bh * 0.5) * sy)),
            min(w, int((cx + bw * 0.5) * sx)),
            min(h, int((cy + bh * 0.5) * sy)),
        )
        pad_b = (
            max(0, int((cx - bw * (0.5 + pad_ratio)) * sx)),
            max(0, int((cy - bh * (0.5 + pad_ratio)) * sy)),
            min(w, int((cx + bw * (0.5 + pad_ratio)) * sx)),
            min(h, int((cy + bh * (0.5 + pad_ratio)) * sy)),
        )
        if pad_b[2] > pad_b[0] + 16 and pad_b[3] > pad_b[1] + 16:
            cands.append((conf, pad_b, raw_b))
    cands.sort(key=lambda item: -item[0])
    kept: list[FaceBox] = []
    for conf, pad_b, raw_b in cands:
        if any(_iou(raw_b, k.raw_box) >= 0.45 for k in kept):
            continue
        kept.append(FaceBox(img.crop(pad_b), True, conf, pad_b, raw_b))
        if len(kept) >= max_faces:
            break
    return kept


def detect_persons(
    image_path: str | Path,
    *,
    score_threshold: float = _PERSON_THRESHOLD,
    max_persons: int = 24,
) -> list[PersonBox]:
    """Detect person bounding boxes via local ONNX YOLOv8 (`deepghs/anime_person_detection`)."""
    with Image.open(image_path) as im_raw:
        img = im_raw.convert("RGB")
    w, h = img.size
    sess = _ort(_PERSON_REPO, _PERSON_FILE)
    resized = img.resize((640, 640), Image.Resampling.BILINEAR)
    arr = (np.asarray(resized, dtype=np.float32) / 255.0).transpose(2, 0, 1)[None]
    out = sess.run(None, {"images": arr})[0][0]
    preds = out if out.shape[0] == 5 else out.T
    confs = preds[4]
    sx, sy = w / 640.0, h / 640.0
    cands: list[tuple[float, tuple[int, int, int, int]]] = []
    for idx in np.where(confs >= score_threshold)[0]:
        conf = float(confs[idx])
        cx, cy, bw, bh = [float(v) for v in preds[:4, idx]]
        box = (
            max(0, int((cx - bw * 0.5) * sx)),
            max(0, int((cy - bh * 0.5) * sy)),
            min(w, int((cx + bw * 0.5) * sx)),
            min(h, int((cy + bh * 0.5) * sy)),
        )
        if box[2] > box[0] + 16 and box[3] > box[1] + 16:
            cands.append((conf, box))
    cands.sort(key=lambda item: -item[0])
    kept: list[PersonBox] = []
    for conf, box in cands:
        if any(_iou(box, k.box) >= 0.45 for k in kept):
            continue
        kept.append(PersonBox(conf, box))
        if len(kept) >= max_persons:
            break
    return kept


def embed_ccip(crop: Image.Image) -> np.ndarray:
    sess = _ort(_CCIP_REPO, _CCIP_FEAT_FILE)
    arr = (np.asarray(crop.resize((384, 384), Image.Resampling.BILINEAR), dtype=np.float32) / 255.0 - _IMAGENET_MEAN) / _IMAGENET_STD
    feat = sess.run(None, {"input": arr.transpose(2, 0, 1)[None]})[0][0]
    return feat.astype(np.float32)


def ccip_sim(emb_a: np.ndarray, emb_b: np.ndarray) -> float:
    met = _ort(_CCIP_REPO, _CCIP_METRICS_FILE)
    mat = np.stack([emb_a, emb_b], axis=0).astype(np.float32)
    dist = float(met.run(None, {"input": mat})[0][0, 1])
    return round(float(max(0.0, 1.0 - dist)), 6)
