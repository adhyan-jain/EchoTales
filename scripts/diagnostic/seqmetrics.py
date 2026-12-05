"""Sequence-test metrics (master plan Step 4): how consistent is a run of consecutive panels?

Generic: nothing here knows a novel, a character name or a genre. A sequence is a list of image paths in reading order.

  colour_variance      per-panel mean Lab (L, a, b) -> std across the sequence (lighting = the L channel alone). Lab units, 8-bit scale of
                       OpenCV (L 0-255, a/b offset 128), so numbers compare across runs but not with textbook CIELAB.
  embedding_spread     mean pairwise cosine distance of CLIP image embeddings (openai/clip-vit-large-patch14, MIT, ~304M-param vision tower, run on
                       CPU here). CLIP encodes content as well as style, so this is a "does the sequence look like one thing" number, not a pure style
                       number; it rises when the subject changes. Report it next to a same-content control, never alone.
  costume_spread       clothing-region histograms: the region under the largest detected face (a torso box scaled from the face box), an HSV
                       histogram, mean pairwise Bhattacharyya distance. Needs a face, so a panel without one is skipped, not scored as zero.
  per_character        costume_spread per character label supplied by the caller (a label -> paths map; labels come from the plan, not from here).

Run: PYTHONPATH=. python -m scripts.diagnostic.seqmetrics --paths a.png b.png ...   (prints the three numbers)
"""

from __future__ import annotations

import argparse
import itertools
import json
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import cv2
import numpy as np

Box = tuple[int, int, int, int]
CLIP_ID = "openai/clip-vit-large-patch14"


def read_bgr(path: str | Path) -> np.ndarray:
    img = cv2.imdecode(np.fromfile(str(path), dtype=np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError(f"cannot read image {path}")
    return img


def lab_mean(img_bgr: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(img_bgr, cv2.COLOR_BGR2LAB).reshape(-1, 3).astype(np.float64).mean(axis=0)


def colour_variance(paths: Sequence[str | Path]) -> dict[str, float]:
    """Std across panels of the per-panel mean Lab; 'colour' averages the three channel stds, 'lighting' is the L channel alone."""
    means = np.stack([lab_mean(read_bgr(p)) for p in paths])
    sd = means.std(axis=0)
    return {"colour_std": round(float(sd.mean()), 3), "lighting_std": round(float(sd[0]), 3), "L_a_b_std": [round(float(x), 3) for x in sd]}


def embedding_spread(emb: np.ndarray) -> float:
    """Mean pairwise cosine distance of row vectors (0 = identical direction)."""
    e = emb / np.clip(np.linalg.norm(emb, axis=1, keepdims=True), 1e-9, None)
    n = len(e)
    if n < 2:
        return 0.0
    sims = e @ e.T
    iu = np.triu_indices(n, 1)
    return float(1.0 - sims[iu].mean())


_CLIP: dict[str, Any] = {}


def clip_embed(paths: Sequence[str | Path], device: str = "cpu") -> np.ndarray:
    """CLIP ViT-L/14 image embeddings from the local HF cache (no network). CPU by default so a running GPU job is never disturbed."""
    import torch
    from PIL import Image
    from transformers import CLIPImageProcessor, CLIPModel

    if "m" not in _CLIP:
        _CLIP["p"] = CLIPImageProcessor.from_pretrained(CLIP_ID, local_files_only=True)
        _CLIP["m"] = CLIPModel.from_pretrained(CLIP_ID, local_files_only=True).eval().to(device)
    imgs = []
    for p in paths:
        with Image.open(p) as im:
            imgs.append(im.convert("RGB"))
    with torch.no_grad():
        x = _CLIP["p"](images=imgs, return_tensors="pt")["pixel_values"].to(device)
        feats = _CLIP["m"].get_image_features(pixel_values=x)
        if not isinstance(feats, torch.Tensor):  # recent transformers return the vision tower's output object, not the projected tensor
            feats = feats.pooler_output
            proj = _CLIP["m"].visual_projection
            if feats.shape[-1] == proj.in_features:  # this transformers build may already return the projected 768-d vector
                feats = proj(feats)
        return feats.float().cpu().numpy()


def torso_region(face: Box, size: tuple[int, int]) -> Box | None:
    """Clothing box under a face: starts 0.4 face-heights below the chin, 2 face-heights tall, 2.4 face-widths wide, clipped to the image.
    None when under half of it survives the clip (a face at the bottom edge has no clothing in frame)."""
    w, h = size
    x0, y0, x1, y1 = face
    fw, fh = x1 - x0, y1 - y0
    cx = (x0 + x1) / 2
    box = (cx - 1.2 * fw, y1 + 0.4 * fh, cx + 1.2 * fw, y1 + 2.4 * fh)
    full = (box[2] - box[0]) * (box[3] - box[1])
    cx0, cy0, cx1, cy1 = max(0, box[0]), max(0, box[1]), min(w, box[2]), min(h, box[3])
    if cx1 <= cx0 or cy1 <= cy0 or (cx1 - cx0) * (cy1 - cy0) < 0.5 * full:
        return None
    return int(cx0), int(cy0), int(cx1), int(cy1)


def region_hist(img_bgr: np.ndarray, box: Box, bins: tuple[int, int, int] = (12, 4, 4)) -> np.ndarray:
    x0, y0, x1, y1 = box
    hsv = cv2.cvtColor(img_bgr[y0:y1, x0:x1], cv2.COLOR_BGR2HSV)
    hist = cv2.calcHist([hsv], [0, 1, 2], None, list(bins), [0, 180, 0, 256, 0, 256]).astype(np.float32)
    hist /= max(float(hist.sum()), 1e-9)
    return hist


def hist_distance(a: np.ndarray, b: np.ndarray) -> float:
    """Bhattacharyya distance: 0 identical, 1 disjoint."""
    return float(cv2.compareHist(a.astype(np.float32), b.astype(np.float32), cv2.HISTCMP_BHATTACHARYYA))


def largest_face(path: str | Path) -> Box | None:
    from scripts.ceiling.ccip_utils import detect_faces

    fs = detect_faces(path)
    if not fs:
        return None
    best = max(fs, key=lambda f: (f.raw_box[2] - f.raw_box[0]) * (f.raw_box[3] - f.raw_box[1]))
    return tuple(best.raw_box)  # type: ignore[return-value]


def costume_spread(paths: Sequence[str | Path], face_fn: Callable[[str | Path], Box | None] = largest_face) -> float | None:
    """Mean pairwise clothing-histogram distance over the panels where a face and a clothing region are found; None if fewer than two."""
    hists = []
    for p in paths:
        img = read_bgr(p)
        face = face_fn(p)
        box = torso_region(face, (img.shape[1], img.shape[0])) if face else None
        if box:
            hists.append(region_hist(img, box))
    if len(hists) < 2:
        return None
    return round(float(np.mean([hist_distance(a, b) for a, b in itertools.combinations(hists, 2)])), 4)


def per_character(by_char: dict[str, Sequence[str | Path]], face_fn: Callable[[str | Path], Box | None] = largest_face) -> dict[str, float | None]:
    return {c: costume_spread(ps, face_fn) for c, ps in by_char.items()}


def sequence_report(paths: Sequence[str | Path], by_char: dict[str, Sequence[str | Path]] | None = None, embed: bool = True) -> dict[str, Any]:
    out: dict[str, Any] = {"n_panels": len(paths), **colour_variance(paths)}
    if embed:
        out["clip_spread"] = round(embedding_spread(clip_embed(paths)), 4)
    out["costume_spread_largest_face"] = costume_spread(paths)
    if by_char:
        out["per_character"] = per_character(by_char)
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--paths", nargs="+", required=True)
    ap.add_argument("--no-embed", action="store_true")
    a = ap.parse_args()
    print(json.dumps(sequence_report(a.paths, embed=not a.no_embed), indent=1))


if __name__ == "__main__":
    main()
