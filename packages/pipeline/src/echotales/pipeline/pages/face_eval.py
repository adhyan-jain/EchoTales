"""Phase 3 Character Face Identity Benchmark & Verification (`CLIP ViT-L` vs `CCIP ONNX`, `YOLO` vs `Cascade`).

Benchmarks face detectors and identity embedders on the exact same 100 hand-labeled RI+LotM pairs BEFORE selecting
a metric or gating LoRA renders (`ROC AUC >= 0.85`). All models are registered in `engines/registry.py`.
"""

from __future__ import annotations

import csv
import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import numpy as np
from PIL import Image

log = logging.getLogger(__name__)

DetectorKind = Literal["yolo_onnx", "cascade"]
EmbedderKind = Literal["ccip", "clip"]

_YOLO_REPO = "deepghs/anime_face_detection"
_YOLO_FILE = "face_detect_v1.4_s/model.onnx"
_YOLO_THRESHOLD = 0.307

_CCIP_REPO = "deepghs/ccip_onnx"
_CCIP_FEAT_FILE = "ccip-v2-caformer_s36-10/model_feat.onnx"
_CCIP_METRICS_FILE = "ccip-v2-caformer_s36-10/model_metrics.onnx"
_CCIP_DEFAULT_DIST_THRESHOLD = 0.207757

_CLIP_REPO = "openai/clip-vit-large-patch14"
_IMAGENET_MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32)
_IMAGENET_STD = np.array([0.229, 0.224, 0.225], dtype=np.float32)

_CASCADE_CANDIDATES = (
    "/usr/share/opencv5/lbpcascades/lbpcascade_frontalface_improved.xml",
    "/usr/share/opencv4/lbpcascades/lbpcascade_frontalface_improved.xml",
    "/usr/share/opencv5/haarcascades/haarcascade_frontalface_default.xml",
    "/usr/share/opencv4/haarcascades/haarcascade_frontalface_default.xml",
)

_SESS_CACHE: dict[str, Any] = {}


@dataclass(slots=True)
class FaceCropResult:
    crop: Image.Image
    detected: bool
    confidence: float
    bbox_xyxy: tuple[int, int, int, int]
    raw_bbox_xyxy: tuple[int, int, int, int] | None = None


def _box_iou_xyxy(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> float:
    ix0, iy0 = max(a[0], b[0]), max(a[1], b[1])
    ix1, iy1 = min(a[2], b[2]), min(a[3], b[3])
    iw, ih = max(0, ix1 - ix0), max(0, iy1 - iy0)
    inter = iw * ih
    if inter <= 0:
        return 0.0
    union = max(1, (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter)
    return inter / union


def detect_face_boxes(
    image_path: str | Path,
    detector: DetectorKind = "yolo_onnx",
    *,
    score_threshold: float = _YOLO_THRESHOLD,
    pad_ratio: float = 0.18,
    iou_threshold: float = 0.45,
    max_faces: int = 8,
    local_only: bool = False,
) -> list[FaceCropResult]:
    """Detect all faces above `score_threshold` with greedy NMS; returns empty list when none are detected."""
    with Image.open(image_path) as im_raw:
        img = im_raw.convert("RGB")
    w, h = img.size
    candidates: list[tuple[float, tuple[int, int, int, int], tuple[int, int, int, int]]] = []

    if detector == "yolo_onnx":
        sess = _get_ort_session(_YOLO_REPO, _YOLO_FILE, local_only=local_only)
        resized = img.resize((640, 640), Image.Resampling.BILINEAR)
        arr = (np.asarray(resized, dtype=np.float32) / 255.0).transpose(2, 0, 1)[None]
        out = sess.run(None, {"images": arr})[0][0]
        preds = out if out.shape[0] == 5 else out.T
        confs = preds[4]
        sx, sy = w / 640.0, h / 640.0
        for idx in np.where(confs >= score_threshold)[0]:
            conf = float(confs[idx])
            cx, cy, bw, bh = [float(v) for v in preds[:4, idx]]
            rx0 = max(0, int((cx - bw * 0.5) * sx))
            ry0 = max(0, int((cy - bh * 0.5) * sy))
            rx1 = min(w, int((cx + bw * 0.5) * sx))
            ry1 = min(h, int((cy + bh * 0.5) * sy))
            x0 = max(0, int((cx - bw * (0.5 + pad_ratio)) * sx))
            y0 = max(0, int((cy - bh * (0.5 + pad_ratio)) * sy))
            x1 = min(w, int((cx + bw * (0.5 + pad_ratio)) * sx))
            y1 = min(h, int((cy + bh * (0.5 + pad_ratio)) * sy))
            if x1 > x0 + 16 and y1 > y0 + 16 and rx1 > rx0 + 8 and ry1 > ry0 + 8:
                candidates.append((conf, (x0, y0, x1, y1), (rx0, ry0, rx1, ry1)))
    elif detector == "cascade":
        cas = _get_cascade()
        if cas is not None:
            cv2 = _get_cv2()
            gray = cv2.cvtColor(np.asarray(img), cv2.COLOR_RGB2GRAY)
            gray = cv2.equalizeHist(gray)
            rects = cas.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=3, minSize=(32, 32))
            for bx, by, bw, bh in rects:
                px, py = int(bw * pad_ratio), int(bh * pad_ratio)
                raw_b = (int(bx), int(by), int(bx + bw), int(by + bh))
                pad_b = (max(0, raw_b[0] - px), max(0, raw_b[1] - py), min(w, raw_b[2] + px), min(h, raw_b[3] + py))
                candidates.append((0.5, pad_b, raw_b))

    candidates.sort(key=lambda item: -item[0])
    kept: list[FaceCropResult] = []
    for conf, pad_b, raw_b in candidates:
        if any(_box_iou_xyxy(raw_b, k.raw_bbox_xyxy or k.bbox_xyxy) >= iou_threshold for k in kept):
            continue
        kept.append(FaceCropResult(img.crop(pad_b), True, conf, pad_b, raw_b))
        if len(kept) >= max_faces:
            break
    return kept


def _get_ort_session(repo_id: str, filename: str, *, local_only: bool = False):
    import onnxruntime as ort
    from huggingface_hub import hf_hub_download

    key = f"{repo_id}/{filename}"
    if key not in _SESS_CACHE:
        path = hf_hub_download(repo_id, filename, local_files_only=local_only)
        _SESS_CACHE[key] = ort.InferenceSession(path, providers=["CPUExecutionProvider"])
    return _SESS_CACHE[key]


def _get_clip_components(*, device: str = "cpu"):
    key = f"clip:{device}"
    if key not in _SESS_CACHE:
        import torch
        from transformers import CLIPImageProcessor, CLIPVisionModelWithProjection

        try:
            proc = CLIPImageProcessor.from_pretrained(_CLIP_REPO, local_files_only=True)
            mod = CLIPVisionModelWithProjection.from_pretrained(_CLIP_REPO, local_files_only=True)
        except Exception:
            proc = CLIPImageProcessor.from_pretrained(_CLIP_REPO)
            mod = CLIPVisionModelWithProjection.from_pretrained(_CLIP_REPO)
        mod.eval().to(torch.device(device))
        _SESS_CACHE[key] = (proc, mod, device)
    return _SESS_CACHE[key]


def _get_cascade():
    if "cascade" not in _SESS_CACHE:
        cv2 = _get_cv2()
        cc_cls = getattr(cv2, "CascadeClassifier", None)
        if cc_cls is not None:
            for p in _CASCADE_CANDIDATES:
                if Path(p).exists():
                    cls = cc_cls(p)
                    if not cls.empty():
                        _SESS_CACHE["cascade"] = cls
                        break
        if "cascade" not in _SESS_CACHE:
            _SESS_CACHE["cascade"] = None
    return _SESS_CACHE["cascade"]


def detect_face_crop(
    image_path: str | Path,
    detector: DetectorKind = "yolo_onnx",
    *,
    pad_ratio: float = 0.18,
    local_only: bool = False,
) -> FaceCropResult:
    """Detect the highest-confidence face crop (`yolo_onnx` or OpenCV `cascade`); falls back to upper-center portrait crop."""
    with Image.open(image_path) as im_raw:
        img = im_raw.convert("RGB")
    w, h = img.size

    if detector == "yolo_onnx":
        sess = _get_ort_session(_YOLO_REPO, _YOLO_FILE, local_only=local_only)
        resized = img.resize((640, 640), Image.Resampling.BILINEAR)
        arr = (np.asarray(resized, dtype=np.float32) / 255.0).transpose(2, 0, 1)[None]
        out = sess.run(None, {"images": arr})[0][0]
        # Shape can be (5, N) or (N, 5)
        preds = out if out.shape[0] == 5 else out.T
        confs = preds[4]
        best_i = int(np.argmax(confs))
        best_c = float(confs[best_i])
        if best_c >= _YOLO_THRESHOLD:
            cx, cy, bw, bh = [float(v) for v in preds[:4, best_i]]
            sx, sy = w / 640.0, h / 640.0
            x0 = max(0, int((cx - bw * (0.5 + pad_ratio)) * sx))
            y0 = max(0, int((cy - bh * (0.5 + pad_ratio)) * sy))
            x1 = min(w, int((cx + bw * (0.5 + pad_ratio)) * sx))
            y1 = min(h, int((cy + bh * (0.5 + pad_ratio)) * sy))
            if x1 > x0 + 16 and y1 > y0 + 16:
                return FaceCropResult(img.crop((x0, y0, x1, y1)), True, best_c, (x0, y0, x1, y1))

    elif detector == "cascade":
        cas = _get_cascade()
        if cas is not None:
            cv2 = _get_cv2()
            gray = cv2.cvtColor(np.asarray(img), cv2.COLOR_RGB2GRAY)
            gray = cv2.equalizeHist(gray)
            rects = cas.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=3, minSize=(32, 32))
            if len(rects) > 0:
                bx, by, bw, bh = max(rects, key=lambda r: int(r[2]) * int(r[3]))
                px, py = int(bw * pad_ratio), int(bh * pad_ratio)
                x0, y0 = max(0, int(bx) - px), max(0, int(by) - py)
                x1, y1 = min(w, int(bx + bw) + px), min(h, int(by + bh) + py)
                return FaceCropResult(img.crop((x0, y0, x1, y1)), True, 0.5, (x0, y0, x1, y1))

    # Deterministic upper-center portrait fallback so metric pipeline always emits a numeric score
    x0, x1 = int(w * 0.2), int(w * 0.8)
    y0, y1 = 0, int(h * 0.65)
    return FaceCropResult(img.crop((x0, y0, x1, y1)), False, 0.0, (x0, y0, x1, y1))


def _get_cv2():
    """Load OpenCV only for cascade detection; score-only consumers do not need the optional wheel."""
    import cv2

    return cv2


def embed_face(
    crop: Image.Image,
    embedder: EmbedderKind = "ccip",
    *,
    device: str = "cpu",
    local_only: bool = False,
) -> np.ndarray:
    """Compute a 1D embedding vector for a cropped character face (`ccip` 768-d or L2-normalized `clip` 768-d)."""
    if embedder == "ccip":
        sess = _get_ort_session(_CCIP_REPO, _CCIP_FEAT_FILE, local_only=local_only)
        arr = (np.asarray(crop.resize((384, 384), Image.Resampling.BILINEAR), dtype=np.float32) / 255.0 - _IMAGENET_MEAN) / _IMAGENET_STD
        feat = sess.run(None, {"input": arr.transpose(2, 0, 1)[None]})[0][0]
        return feat.astype(np.float32)
    import torch

    proc, mod, dev = _get_clip_components(device=device)
    inputs = proc(images=crop, return_tensors="pt")
    pix = inputs["pixel_values"].to(torch.device(dev))
    with torch.no_grad():
        emb = mod(pixel_values=pix).image_embeds[0].detach().cpu().numpy().astype(np.float32)
    norm = float(np.linalg.norm(emb)) or 1.0
    return emb / norm


def pair_similarity(
    emb_a: np.ndarray,
    emb_b: np.ndarray,
    embedder: EmbedderKind = "ccip",
    *,
    local_only: bool = False,
) -> float:
    """Return bounded higher-is-more-similar score in ~[0, 1] (`1.0 - ccip_metric_distance` or CLIP cosine)."""
    if embedder == "ccip":
        met = _get_ort_session(_CCIP_REPO, _CCIP_METRICS_FILE, local_only=local_only)
        mat = np.stack([emb_a, emb_b], axis=0).astype(np.float32)
        dist = float(met.run(None, {"input": mat})[0][0, 1])
        return round(float(max(0.0, 1.0 - dist)), 6)
    na = float(np.linalg.norm(emb_a)) or 1.0
    nb = float(np.linalg.norm(emb_b)) or 1.0
    cos = float(np.dot(emb_a / na, emb_b / nb))
    return round(cos, 6)


def compute_roc_auc(y_true: list[int], y_score: list[float]) -> float:
    """Exact rank-based ROC AUC (`0.5` random, `1.0` perfect) with tie handling."""
    pairs = sorted(zip(y_score, y_true, strict=True), key=lambda x: x[0])
    n_pos = sum(1 for _, y in pairs if y == 1)
    n_neg = len(pairs) - n_pos
    if n_pos == 0 or n_neg == 0:
        return 0.5
    rank_sum = 0.0
    i = 0
    while i < len(pairs):
        j = i
        while j + 1 < len(pairs) and pairs[j + 1][0] == pairs[i][0]:
            j += 1
        avg_rank = (i + 1 + j + 1) / 2.0
        for k in range(i, j + 1):
            if pairs[k][1] == 1:
                rank_sum += avg_rank
        i = j + 1
    auc = (rank_sum - n_pos * (n_pos + 1) / 2.0) / (n_pos * n_neg)
    return round(float(auc), 4)


def best_youden_threshold(y_true: list[int], y_score: list[float]) -> tuple[float, float]:
    """Return `(threshold, accuracy)` maximizing TPR - FPR across candidate midpoints."""
    if not y_score:
        return 0.5, 0.0
    cands = sorted(set(y_score))
    best_j, best_t, best_acc = -2.0, cands[0], 0.0
    n_pos = max(1, sum(y_true))
    n_neg = max(1, len(y_true) - sum(y_true))
    for t in cands:
        tp = sum(1 for y, s in zip(y_true, y_score, strict=True) if y == 1 and s >= t)
        fp = sum(1 for y, s in zip(y_true, y_score, strict=True) if y == 0 and s >= t)
        j = (tp / n_pos) - (fp / n_neg)
        acc = (tp + (n_neg - fp)) / len(y_true)
        if j > best_j:
            best_j, best_t, best_acc = j, t, acc
    return round(float(best_t), 4), round(float(best_acc), 4)


def load_face_pairs(csv_path: str | Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with Path(csv_path).open(newline="", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            rows.append({
                "pair_id": r["pair_id"],
                "img_a": r["img_a"],
                "img_b": r["img_b"],
                "same_character": int(r["same_character"]),
                "pair_type": r.get("pair_type", "general"),
                "notes": r.get("notes", ""),
            })
    return rows


def benchmark_face_pairs(
    csv_path: str | Path,
    out_report_path: str | Path | None = None,
    *,
    detectors: tuple[DetectorKind, ...] = ("cascade", "yolo_onnx"),
    embedders: tuple[EmbedderKind, ...] = ("clip", "ccip"),
    device: str = "cpu",
    auc_gate: float = 0.85,
) -> dict[str, Any]:
    """Run all `(detector, embedder)` pairs over `csv_path`, select winner (`AUC >= auc_gate`), and write JSON report."""
    pairs = load_face_pairs(csv_path)
    results: list[dict[str, Any]] = []

    for det in detectors:
        crop_cache: dict[str, FaceCropResult] = {}
        det_hits = 0
        total_imgs = 0
        for row in pairs:
            for col in ("img_a", "img_b"):
                p = row[col]
                if p not in crop_cache:
                    crop_cache[p] = detect_face_crop(p, detector=det)
                total_imgs += 1
                if crop_cache[p].detected:
                    det_hits += 1
        det_rate = round(det_hits / max(1, total_imgs), 4)

        for emb_kind in embedders:
            emb_cache: dict[str, np.ndarray] = {
                p: embed_face(res.crop, embedder=emb_kind, device=device)
                for p, res in crop_cache.items()
            }
            scores = [
                pair_similarity(emb_cache[r["img_a"]], emb_cache[r["img_b"]], embedder=emb_kind)
                for r in pairs
            ]
            labels = [r["same_character"] for r in pairs]
            auc = compute_roc_auc(labels, scores)
            thr, acc = best_youden_threshold(labels, scores)

            # Separate lookalike hard negative slice if present
            lookalike_idx = [i for i, r in enumerate(pairs) if "lookalike" in r["pair_type"] or r["same_character"] == 1]
            auc_lookalike = (
                compute_roc_auc([labels[i] for i in lookalike_idx], [scores[i] for i in lookalike_idx])
                if any(pairs[i]["same_character"] == 0 for i in lookalike_idx)
                else auc
            )
            pos_scores = [s for s, y in zip(scores, labels, strict=True) if y == 1]
            neg_scores = [s for s, y in zip(scores, labels, strict=True) if y == 0]
            results.append({
                "detector": det,
                "embedder": emb_kind,
                "roc_auc": auc,
                "lookalike_auc": auc_lookalike,
                "accuracy_at_youden": acc,
                "youden_threshold": thr,
                "detection_rate": det_rate,
                "pos_mean": round(float(np.mean(pos_scores)), 4) if pos_scores else 0.0,
                "pos_p10": round(float(np.percentile(pos_scores, 10)), 4) if pos_scores else 0.0,
                "neg_mean": round(float(np.mean(neg_scores)), 4) if neg_scores else 0.0,
                "passes_auc_gate": auc >= auc_gate,
            })

    winner = max(results, key=lambda r: (r["passes_auc_gate"], r["roc_auc"], r["lookalike_auc"]))
    report = {
        "pair_count": len(pairs),
        "positive_count": sum(1 for r in pairs if r["same_character"] == 1),
        "negative_count": sum(1 for r in pairs if r["same_character"] == 0),
        "lookalike_negative_count": sum(1 for r in pairs if r["same_character"] == 0 and "lookalike" in r["pair_type"]),
        "auc_gate": auc_gate,
        "selected": winner if winner["passes_auc_gate"] else None,
        "best_candidate": winner,
        "combinations": results,
    }
    if out_report_path is not None:
        out_p = Path(out_report_path)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


def evaluate_panel_identity(
    ref_image: str | Path,
    panel_images: list[str | Path],
    *,
    detector: DetectorKind = "yolo_onnx",
    embedder: EmbedderKind = "ccip",
    threshold_mean: float = 0.85,
    threshold_min: float = 0.80,
    device: str = "cpu",
) -> dict[str, Any]:
    """Measure per-panel identity similarity against a reference portrait using the calibrated winner."""
    ref_crop = detect_face_crop(ref_image, detector=detector).crop
    ref_emb = embed_face(ref_crop, embedder=embedder, device=device)
    scores: list[dict[str, Any]] = []
    for p in panel_images:
        cr = detect_face_crop(p, detector=detector)
        em = embed_face(cr.crop, embedder=embedder, device=device)
        sim = pair_similarity(ref_emb, em, embedder=embedder)
        scores.append({"panel": str(p), "similarity": sim, "face_detected": cr.detected, "conf": round(cr.confidence, 3)})
    vals = [s["similarity"] for s in scores]
    mean_s = round(float(np.mean(vals)), 4) if vals else 0.0
    min_s = round(float(np.min(vals)), 4) if vals else 0.0
    return {
        "detector": detector,
        "embedder": embedder,
        "count": len(scores),
        "mean_similarity": mean_s,
        "min_similarity": min_s,
        "threshold_mean": threshold_mean,
        "threshold_min": threshold_min,
        "passes_gate": mean_s >= threshold_mean and min_s >= threshold_min,
        "panels": scores,
    }
