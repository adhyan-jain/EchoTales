import hashlib

import numpy as np
import pytest
from echotales.pipeline.render import matting
from PIL import Image, ImageDraw


def frozen_model(tmp_path, monkeypatch):
    from echotales.pipeline.runtime import model_lock

    weight = tmp_path / "isnetis.onnx"
    weight.write_bytes(b"fake model, inference mocked")
    artifact = {"model_id": "synthetic-matte", "root": str(tmp_path),
                "files": {"isnetis.onnx": hashlib.sha256(weight.read_bytes()).hexdigest()}}
    monkeypatch.setattr(model_lock, "require_model_lock", lambda role: artifact)
    return artifact


def test_matte_crop_transform_and_exact_background(tmp_path, monkeypatch):
    frozen_model(tmp_path, monkeypatch)
    image = Image.new("RGB", (120, 100), "blue")
    region = Image.new("L", image.size, 0)
    ImageDraw.Draw(region).rectangle((10, 20, 49, 89), fill=255)
    calls = []

    def infer(crop, path):
        calls.append(crop.size)
        alpha = Image.new("L", crop.size, 0)
        ImageDraw.Draw(alpha).rectangle((10, 10, 25, 55), fill=255)
        return alpha

    monkeypatch.setattr(matting, "_alpha", infer)
    alpha, receipt = matting.extract_foreground(image, region)
    assert calls == [(40, 70)]
    assert receipt["inference_crop"] == [10, 20, 50, 90]
    assert alpha.getbbox() == (20, 30, 36, 76)
    composed = Image.composite(image, Image.new("RGB", image.size, "red"), alpha)
    assert composed.getpixel((25, 35)) == (0, 0, 255)
    assert composed.getpixel((12, 25)) == (255, 0, 0)
    assert composed.getpixel((90, 35)) == (255, 0, 0)
    assert receipt["semantic_verification"] == "unverified"


def test_missing_subject_fails_instead_of_erasing_character(tmp_path, monkeypatch):
    frozen_model(tmp_path, monkeypatch)
    monkeypatch.setattr(matting, "_alpha", lambda image, path: Image.new("L", image.size, 0))
    with pytest.raises(ValueError, match="no substantial subject"):
        matting.extract_foreground(Image.new("RGB", (100, 100)), Image.new("L", (100, 100), 255))


def test_extraction_cannot_paint_a_protected_hole(tmp_path, monkeypatch):
    frozen_model(tmp_path, monkeypatch)
    mask = Image.new("L", (100, 100), 255)
    ImageDraw.Draw(mask).rectangle((30, 30, 70, 70), fill=0)
    monkeypatch.setattr(matting, "_alpha", lambda image, path: Image.new("L", image.size, 255))
    with pytest.raises(ValueError, match="outside the declared editable region"):
        matting.extract_foreground(Image.new("RGB", mask.size), mask)


def test_onnx_model_has_cpu_provider_and_exact_preprocessing(tmp_path, monkeypatch):
    import onnxruntime as ort

    class Session:
        def __init__(self, path, *, sess_options, providers):
            assert providers == ["CPUExecutionProvider"]

        def run(self, outputs, inputs):
            tensor = inputs["img"]
            assert tensor.shape == (1, 3, 1024, 1024)
            assert tensor.dtype == np.float32
            assert np.isfinite(tensor).all()
            assert tensor.min() >= 0 and tensor.max() <= 1
            return [np.ones((1, 1, 1024, 1024), dtype=np.float32)]

    monkeypatch.setattr(ort, "InferenceSession", Session)
    alpha = matting._alpha(Image.new("RGB", (50, 80), "white"), tmp_path / "model.onnx")
    assert alpha.size == (50, 80)
    assert alpha.getextrema() == (255, 255)
