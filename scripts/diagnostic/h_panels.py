"""Part H prep: CPU panel detection + RapidOCR text boxes on Pepper&Carrot pages (diagnostic, no GPU, no pipeline edit).

Source art: Pepper&Carrot by David Revoy, CC-BY 4.0 (https://www.peppercarrot.com/, license page
https://www.peppercarrot.com/en/license/index.html). Pages live under data/scratch/diagnostic/H_src (gitignored); only the
JSON result is committed (data/diagnostic/H_prep/h_prep.json), never an image.

Panel detection is a recursive XY-cut on the non-gutter mask. Why not contours: P&C panels are separated by clean white
gutters, and a speech balloon or white sky inside a panel breaks contour tracing but not a gutter-run cut. The cut only
fires on a run of near-empty rows or columns at least MIN_GUTTER wide, so bleeding art is left as one panel (reported,
not forced into a split). Text boxes come from RapidOCR; lines are merged into bubbles when they are vertically adjacent
and horizontally overlapping, then assigned to the panel holding their centre.

  python -m scripts.diagnostic.h_panels --select 10
"""

from __future__ import annotations

import argparse
import json
import re
import time
from pathlib import Path
from typing import Any

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "data" / "scratch" / "diagnostic" / "H_src"
OUT = ROOT / "data" / "diagnostic" / "H_prep" / "h_prep.json"
URLS = SRC / "urls.txt"

LICENSE = {
    "work": "Pepper&Carrot",
    "author": "David Revoy",
    "attribution": "Pepper&Carrot, by David Revoy (www.peppercarrot.com), CC BY 4.0",
    "license": "Creative Commons Attribution 4.0 International",
    "license_url": "https://creativecommons.org/licenses/by/4.0/",
    "site_license_page": "https://www.peppercarrot.com/en/license/index.html",
}

WHITE = 235  # gray level at or above which a pixel counts as gutter
EMPTY_FRAC = 0.01  # a row/col is "gutter" when under this fraction of it is non-white
MIN_GUTTER = 6
MIN_PANEL = 90
Box = tuple[int, int, int, int]  # x0, y0, x1, y1


def _runs(flags: np.ndarray, min_len: int) -> list[tuple[int, int]]:
    out, start = [], None
    for i, f in enumerate(flags):
        if f and start is None:
            start = i
        elif not f and start is not None:
            if i - start >= min_len:
                out.append((start, i))
            start = None
    if start is not None and len(flags) - start >= min_len:
        out.append((start, len(flags)))
    return out


def _trim(mask: np.ndarray, box: Box) -> Box | None:
    x0, y0, x1, y1 = box
    sub = mask[y0:y1, x0:x1]
    rows, cols = np.where(sub.any(axis=1))[0], np.where(sub.any(axis=0))[0]
    if len(rows) == 0 or len(cols) == 0:
        return None
    return (x0 + int(cols[0]), y0 + int(rows[0]), x0 + int(cols[-1]) + 1, y0 + int(rows[-1]) + 1)


def xy_cut(mask: np.ndarray, box: Box, depth: int = 0) -> list[Box]:
    """Split on the widest-first gutter; recurse. mask is True where there is art or ink."""
    t = _trim(mask, box)
    if t is None or (t[2] - t[0]) < MIN_PANEL or (t[3] - t[1]) < MIN_PANEL:
        return []
    x0, y0, x1, y1 = t
    sub = mask[y0:y1, x0:x1]
    if depth < 6:
        # horizontal cuts first (page rows), then vertical; this matches how a webtoon/western page reads
        for axis in (0, 1):
            frac = sub.mean(axis=1 - axis) if axis == 0 else sub.mean(axis=0)
            gut = _runs(frac < EMPTY_FRAC, MIN_GUTTER)
            gut = [g for g in gut if g[0] > 0 and g[1] < len(frac)]  # interior gutters only
            if gut:
                cuts, prev = [], 0
                for a, b in gut:
                    cuts.append((prev, a))
                    prev = b
                cuts.append((prev, len(frac)))
                kids: list[Box] = []
                for a, b in cuts:
                    kb = (x0, y0 + a, x1, y0 + b) if axis == 0 else (x0 + a, y0, x0 + b, y1)
                    kids += xy_cut(mask, kb, depth + 1)
                if len(kids) > 1:
                    return kids
    return [t]


def detect_panels(img_bgr: np.ndarray) -> list[Box]:
    gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)
    mask = gray < WHITE
    mask = cv2.morphologyEx(mask.astype(np.uint8), cv2.MORPH_OPEN, np.ones((3, 3), np.uint8)).astype(bool)
    boxes = xy_cut(mask, (0, 0, mask.shape[1], mask.shape[0]))
    h, w = gray.shape
    # a "panel" covering under 4 percent of the page is a title strip, signature or stray mark
    return [b for b in boxes if (b[2] - b[0]) * (b[3] - b[1]) >= 0.04 * w * h]


def reading_order(boxes: list[Box]) -> list[Box]:
    """Rows by vertical overlap, left to right within a row (Western order; P&C is not RTL)."""
    rows: list[list[Box]] = []
    for b in sorted(boxes, key=lambda b: b[1]):
        for r in rows:
            top, bot = min(x[1] for x in r), max(x[3] for x in r)
            if min(bot, b[3]) - max(top, b[1]) > 0.4 * min(bot - top, b[3] - b[1]):
                r.append(b)
                break
        else:
            rows.append([b])
    return [b for r in rows for b in sorted(r, key=lambda b: b[0])]


def _ocr_engine():
    from rapidocr_onnxruntime import RapidOCR  # CPU onnxruntime only

    return RapidOCR()


def ocr_lines(engine, img_bgr: np.ndarray) -> list[dict[str, Any]]:
    res, _ = engine(img_bgr)
    out = []
    for quad, text, conf in res or []:
        xs, ys = [p[0] for p in quad], [p[1] for p in quad]
        out.append({"box": [int(min(xs)), int(min(ys)), int(max(xs)), int(max(ys))], "text": text.strip(), "conf": round(float(conf), 3)})
    return out


def merge_bubbles(lines: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Join OCR lines that stack inside one balloon: close vertically, overlapping horizontally."""
    used = [False] * len(lines)
    bubbles = []
    order = sorted(range(len(lines)), key=lambda k: (lines[k]["box"][1], lines[k]["box"][0]))
    for i in order:
        if used[i]:
            continue
        grp = [i]
        used[i] = True
        grew = True
        while grew:
            grew = False
            gx0 = min(lines[k]["box"][0] for k in grp)
            gy0 = min(lines[k]["box"][1] for k in grp)
            gx1 = max(lines[k]["box"][2] for k in grp)
            gy1 = max(lines[k]["box"][3] for k in grp)
            for j in order:
                if used[j]:
                    continue
                x0, y0, x1, y1 = lines[j]["box"]
                lh = max(8, y1 - y0)
                if y0 - gy1 <= 0.9 * lh and y1 >= gy0 - 0.9 * lh and min(x1, gx1) - max(x0, gx0) > 0:
                    grp.append(j)
                    used[j] = True
                    grew = True
        grp.sort(key=lambda k: (lines[k]["box"][1], lines[k]["box"][0]))
        text = re.sub(r"\s+", " ", " ".join(lines[k]["text"] for k in grp)).strip()
        bubbles.append({
            "box": [min(lines[k]["box"][0] for k in grp), min(lines[k]["box"][1] for k in grp),
                    max(lines[k]["box"][2] for k in grp), max(lines[k]["box"][3] for k in grp)],
            "text": text,
            "conf": round(sum(lines[k]["conf"] for k in grp) / len(grp), 3),
            "n_lines": len(grp),
        })
    return bubbles


def assign_to_panels(bubbles: list[dict[str, Any]], panels: list[Box]) -> None:
    for b in bubbles:
        cx, cy = (b["box"][0] + b["box"][2]) / 2, (b["box"][1] + b["box"][3]) / 2
        b["panel"] = next((i for i, p in enumerate(panels) if p[0] <= cx < p[2] and p[1] <= cy < p[3]), None)


def process_page(path: Path, engine) -> dict[str, Any]:
    img = cv2.imread(str(path))
    h, w = img.shape[:2]
    t0 = time.perf_counter()
    panels = reading_order(detect_panels(img))
    t1 = time.perf_counter()
    bubbles = merge_bubbles(ocr_lines(engine, img))
    t2 = time.perf_counter()
    assign_to_panels(bubbles, panels)
    return {
        "page": path.name,
        "size": [w, h],
        "panels": [{"order": i, "box": list(p), "area_frac": round((p[2] - p[0]) * (p[3] - p[1]) / (w * h), 3)} for i, p in enumerate(panels)],
        "bubbles": bubbles,
        "seconds": {"panels": round(t1 - t0, 3), "ocr": round(t2 - t1, 3)},
    }


def page_score(p: dict[str, Any]) -> float:
    """Clip suitability: wants several panels (shots) and a few spoken lines; a cover or a wall of text scores low."""
    n_pan, n_bub = len(p["panels"]), len(p["bubbles"])
    # title banners (E01P00, E02P00), the 24 px spacer and the licence strip are not story pages: page aspect rules them out
    if p["size"][1] < 0.8 * p["size"][0] or n_pan < 1:
        return 0.0
    spoken = sum(1 for b in p["bubbles"] if b["panel"] is not None and len(b["text"].split()) >= 2)
    return min(n_pan, 6) + min(spoken, 8) * 0.7 - (2.0 if n_bub > 14 else 0.0)


def select(pages: list[dict[str, Any]], k: int) -> list[str]:
    ranked = sorted(pages, key=lambda p: -page_score(p))
    chosen = [p["page"] for p in ranked if page_score(p) > 0][:k]
    return sorted(chosen)  # story order: E01P01..E02P0n


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--src", type=Path, default=SRC)
    ap.add_argument("--out", type=Path, default=OUT)
    ap.add_argument("--select", type=int, default=10, help="pages to keep for the 30-60 s clip (8-12)")
    args = ap.parse_args(argv)
    engine = _ocr_engine()
    pages = [process_page(p, engine) for p in sorted(args.src.glob("en_Pepper-and-Carrot*_E0*P*.jpg"))]
    urls = args.src.joinpath("urls.txt").read_text().split() if (args.src / "urls.txt").exists() else []
    for p in pages:
        p["score"] = round(page_score(p), 2)
        p["url"] = next((u for u in urls if u.endswith(p["page"])), "")
    chosen = select(pages, args.select)
    doc = {
        "license": LICENSE,
        "note": "images are not committed; re-download from the listed URLs",
        "selected_pages": chosen,
        "pages": pages,
        "summary": {
            "pages_total": len(pages),
            "pages_selected": len(chosen),
            "panels_selected": sum(len(p["panels"]) for p in pages if p["page"] in chosen),
            "bubbles_selected": sum(len(p["bubbles"]) for p in pages if p["page"] in chosen),
        },
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(doc, indent=1, ensure_ascii=False))
    print(json.dumps(doc["summary"], indent=1), chosen)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
