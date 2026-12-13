import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

SCRIPT = Path(__file__).resolve().parents[3] / "scripts/eval/count_panels_cv.py"
spec = importlib.util.spec_from_file_location("count_panels_cv", SCRIPT)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def page(tmp_path, name, gutters, background=255):
    # Textured panels prevent uniform artwork from impersonating a gutter.
    rng = np.random.default_rng(42)
    pixels = rng.integers(35, 220, size=(300, 300), dtype=np.uint8)
    image = Image.fromarray(pixels)
    draw = ImageDraw.Draw(image)
    for box in gutters:
        draw.rectangle(box, fill=background)
    path = tmp_path / name
    image.save(path)
    with Image.open(path) as opened:
        return module.count_panels(opened)


def test_grid_and_cli(tmp_path):
    result = page(tmp_path, "grid.png", [(145, 0, 154, 299), (0, 145, 299, 154)])
    assert result["count"] == 4
    assert result["method_confident"]
    assert not result["large_panel"]
    assert len(result["boxes"]) == 4
    assert 0.2 < result["largest_panel_area_share"] < 0.25
    out = tmp_path / "result.json"
    subprocess.run([sys.executable, str(SCRIPT), str(tmp_path), "--out", str(out)], check=True)
    assert json.loads(out.read_text())[str(tmp_path / "grid.png")]["count"] == 4


def test_asymmetric_layout(tmp_path):
    result = page(tmp_path, "asymmetric.png", [(145, 0, 154, 299), (155, 145, 299, 154)])
    assert result["count"] == 3
    assert result["large_panel"]


def test_full_bleed(tmp_path):
    result = page(tmp_path, "bleed.png", [])
    assert result["count"] == 1
    assert not result["method_confident"]
    assert result["boxes"] == [(0.0, 0.0, 1.0, 1.0)]


def test_dark_gutters(tmp_path):
    assert page(tmp_path, "dark.png", [(145, 0, 154, 299), (0, 145, 299, 154)], 0)["count"] == 4


def test_balloon_does_not_split(tmp_path):
    path = tmp_path / "balloon.png"
    rng = np.random.default_rng(2)
    image = Image.fromarray(rng.integers(35, 220, (300, 300), dtype=np.uint8))
    ImageDraw.Draw(image).ellipse((70, 90, 230, 150), fill=255)
    image.save(path)
    with Image.open(path) as opened:
        assert module.count_panels(opened)["count"] == 1
