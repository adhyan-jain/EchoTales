"""Estimate comic panel boxes from full-length, uniform gutters.

Boxes are normalized to the original page; gutters themselves are excluded.
This heuristic has not been calibrated on real pages.
"""

import argparse
import json
import math
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps


def count_panels(image: Image.Image, *, min_panel_fraction: float = 0.1,
                 min_gutter_fraction: float = 0.01) -> dict:
    """Return panel geometry and flags; fractions are relative to the page."""
    if not 0 < min_panel_fraction < 0.5 or not 0 < min_gutter_fraction < 1:
        raise ValueError("Invalid panel or gutter fraction")
    gray = ImageOps.exif_transpose(image).convert("L")
    gray.thumbnail((800, 800), Image.Resampling.LANCZOS)
    pixels = np.asarray(gray)
    height, width = pixels.shape
    min_w = max(1, math.ceil(width * min_panel_fraction))
    min_h = max(1, math.ceil(height * min_panel_fraction))
    boxes = []

    def split(x0: int, y0: int, x1: int, y1: int) -> None:
        region = pixels[y0:y1, x0:x1]
        candidates = []
        for axis in (0, 1):
            # A gutter must span the entire current region, not just a balloon.
            mean = region.mean(axis=1 if axis == 0 else 0)
            spread = region.std(axis=1 if axis == 0 else 0)
            mask = (spread <= 12) & ((mean >= 235) | (mean <= 20))
            edges = np.flatnonzero(np.diff(np.r_[False, mask, False]))
            dimension = height if axis == 0 else width
            origin = y0 if axis == 0 else x0
            end = y1 if axis == 0 else x1
            minimum = min_h if axis == 0 else min_w
            gutter = max(1, math.ceil(dimension * min_gutter_fraction))
            for start, stop in zip(edges[::2], edges[1::2], strict=True):
                start, stop = int(start) + origin, int(stop) + origin
                if stop - start >= gutter and start - origin >= minimum and end - stop >= minimum:
                    candidates.append(((stop - start) / dimension, axis, start, stop))
        if not candidates:
            boxes.append((x0 / width, y0 / height, x1 / width, y1 / height))
            return
        _, axis, start, stop = max(candidates)
        if axis == 0:
            split(x0, y0, x1, start)
            split(x0, stop, x1, y1)
        else:
            split(x0, y0, start, y1)
            split(stop, y0, x1, y1)

    split(0, 0, width, height)
    areas = [(x1 - x0) * (y1 - y0) for x0, y0, x1, y1 in boxes]
    return {
        "count": len(boxes),
        "boxes": boxes,
        "largest_panel_area_share": max(areas),
        "large_panel": any(x1 - x0 > 0.6 or y1 - y0 > 0.6 for x0, y0, x1, y1 in boxes),
        "method_confident": len(boxes) > 1,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image_or_dir", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--min-gutter", type=float, default=0.002, help="gutter width as a fraction of the page side; real ChatGPT pages have about 0.005")
    args = parser.parse_args()
    extensions = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}
    paths = (sorted(p for p in args.image_or_dir.iterdir() if p.is_file()
                    and p.suffix.lower() in extensions)
             if args.image_or_dir.is_dir() else [args.image_or_dir])
    results = {}
    for path in paths:
        with Image.open(path) as image:
            results[str(path)] = count_panels(image, min_gutter_fraction=args.min_gutter)
    output = json.dumps(results, indent=2) + "\n"
    if args.out:
        args.out.write_text(output, encoding="utf-8")
    else:
        print(output, end="")


if __name__ == "__main__":
    main()
