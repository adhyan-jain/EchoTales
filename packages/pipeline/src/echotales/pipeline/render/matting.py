"""Native CPU anime foreground extraction using an existing pinned checkpoint.

This model is not GPU inference offloaded to CPU. It is an independently
executed CPU ONNX model, with no cloud request or download. A matte can miss
hands, hair, or props: it does not establish semantic correctness.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

import numpy as np
from PIL import Image, ImageChops


def _alpha(image: Image.Image, path: Path) -> Image.Image:
    import onnxruntime as ort

    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    options.inter_op_num_threads = 1
    session = ort.InferenceSession(str(path), sess_options=options, providers=["CPUExecutionProvider"])
    width, height = image.size
    scale = 1024 / max(width, height)
    resized = (round(width * scale), round(height * scale))
    x, y = (1024 - resized[0]) // 2, (1024 - resized[1]) // 2
    canvas = np.zeros((1024, 1024, 3), dtype=np.float32)
    canvas[y:y + resized[1], x:x + resized[0]] = np.asarray(
        image.convert("RGB").resize(resized, Image.Resampling.BILINEAR), dtype=np.float32) / 255
    result = session.run(None, {"img": canvas.transpose(2, 0, 1)[None]})[0]
    if result.shape != (1, 1, 1024, 1024) or not np.isfinite(result).all():
        raise ValueError("invalid foreground extraction output")
    alpha = result[0, 0, y:y + resized[1], x:x + resized[0]]
    return Image.fromarray(np.uint8(np.clip(alpha, 0, 1) * 255)).resize(
        (width, height), Image.Resampling.BILINEAR)


def extract_foreground(image: Image.Image, editable_mask: Image.Image) -> tuple[Image.Image, dict]:
    from echotales.pipeline.runtime.model_lock import require_model_lock

    artifact = require_model_lock("foreground_matte")
    # The declared actor region supplies scale/context; full-frame inference can
    # miss a small figure beside a large window. Preserve that crop transform.
    box = editable_mask.getbbox()
    if box is None:
        raise ValueError("foreground extraction requires an editable region")
    crop_alpha = _alpha(image.crop(box), Path(artifact["root"]) / "isnetis.onnx")
    alpha = Image.new("L", image.size, 0)
    alpha.paste(crop_alpha, box[:2])
    pixels = np.asarray(alpha)
    allowed = np.asarray(editable_mask) == 255
    foreground = pixels >= 128
    count = int(foreground.sum())
    if count < image.width * image.height * 0.003:
        raise ValueError("foreground extraction found no substantial subject")
    clipped = int((foreground & ~allowed).sum())
    if clipped / count > 0.02:
        raise ValueError("foreground extends outside the declared editable region")
    # Remove sub-1% matte haze so unrelated background pixels remain exact.
    alpha = alpha.point(lambda value: 0 if value < 3 else value)
    alpha = ImageChops.multiply(alpha, editable_mask)
    return alpha, {"model_id": artifact["model_id"], "backend": "CPUExecutionProvider",
                   "checkpoint_sha256": artifact["files"]["isnetis.onnx"],
                   "alpha_sha256": hashlib.sha256(alpha.tobytes()).hexdigest(),
                   "inference_crop": list(box),
                   "foreground_pixels": count, "clipped_foreground_pixels": clipped,
                   "semantic_verification": "unverified"}
