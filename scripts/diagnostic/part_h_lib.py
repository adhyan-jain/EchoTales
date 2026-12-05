"""Part H pure helpers (numpy/cv2 only, no model weights): balloon masks, canvas fitting, identity clustering, timing.

Source art in Part H is Pepper&Carrot by David Revoy, CC BY 4.0 (https://www.peppercarrot.com/).
Definitions that the notes quote live here so the tests pin them:
- balloon_mask: grow the balloon fill colour outward from a ring around the OCR box; accept it only when the grown
  region is a plausible balloon (1.3-8 x the text box area, filling most of its own bounding box); otherwise the text is
  treated as painted-on SFX and only its dilated box is masked.
- cluster_by_distance: average-linkage agglomeration cut at a distance (CCIP distance = 1 - ccip_sim).
- purity: sum over clusters of the majority true-label count, divided by the number of clustered items.
"""

from __future__ import annotations

import cv2
import numpy as np

Box = tuple[int, int, int, int]  # x0, y0, x1, y1


def pad_box(box: Box, pad: int, w: int, h: int) -> Box:
    x0, y0, x1, y1 = box
    return max(0, x0 - pad), max(0, y0 - pad), min(w, x1 + pad), min(h, y1 + pad)


def balloon_mask(img_rgb: np.ndarray, box: Box, tol: float = 22.0) -> tuple[np.ndarray, bool]:
    """(mask uint8 0/255 of the same HxW, is_balloon). The seed colour is the median of the light pixels in the box
    (ink is dark, the fill is the lightest large cluster), and the region grows by CIE-Lab distance <= tol."""
    h, w = img_rgb.shape[:2]
    x0, y0, x1, y1 = box
    sub = img_rgb[y0:y1, x0:x1]
    if sub.size == 0:
        return np.zeros((h, w), np.uint8), False
    lab = cv2.cvtColor(img_rgb, cv2.COLOR_RGB2LAB).astype(np.float32)
    sub_l = lab[y0:y1, x0:x1, 0]
    light = sub_l >= np.quantile(sub_l, 0.5)
    seed = np.median(lab[y0:y1, x0:x1][light], axis=0)
    close = (np.linalg.norm(lab - seed, axis=2) <= tol).astype(np.uint8)
    # text and its anti-aliased edge are not close to the fill; close them off so the region is the balloon, not the gaps
    close = cv2.morphologyEx(close, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    _, lab_cc = cv2.connectedComponents(close, connectivity=4)
    ring = pad_box(box, 3, w, h)
    ids = np.unique(lab_cc[ring[1]:ring[3], ring[0]:ring[2]])
    ids = ids[ids > 0]
    if len(ids) == 0:
        return np.zeros((h, w), np.uint8), False
    counts = [(int((lab_cc == i).sum()), int(i)) for i in ids]
    _, best = max(counts)
    region = (lab_cc == best).astype(np.uint8)
    cnts, _ = cv2.findContours(region, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not cnts:
        return np.zeros((h, w), np.uint8), False
    filled = np.zeros_like(region)
    cv2.drawContours(filled, cnts, -1, 1, thickness=cv2.FILLED)  # fills the text holes inside the balloon
    ys, xs = np.where(filled)
    box_area = max(1, (x1 - x0) * (y1 - y0))
    area = int(filled.sum())
    bbox_area = max(1, (xs.max() - xs.min() + 1) * (ys.max() - ys.min() + 1))
    # 8x: measured on the 21 P&C panels, real balloons grew to 1.8-4.6x the box and the false ones (region leaked into
    # the window glow or a plain backdrop, one erased a whole panel at 27.7x) to 10.5x and above. Tuned on this set.
    ok = 1.3 * box_area <= area <= 8 * box_area and area / bbox_area >= 0.35
    if not ok:
        return np.zeros((h, w), np.uint8), False
    return (filled * 255).astype(np.uint8), True


def text_mask(img_rgb: np.ndarray, boxes: list[Box], dilate_px: int = 6) -> tuple[np.ndarray, list[bool]]:
    """Union mask for all text boxes of one panel (255 = inpaint) and, per box, whether it was treated as a balloon."""
    h, w = img_rgb.shape[:2]
    out = np.zeros((h, w), np.uint8)
    kinds = []
    k = np.ones((2 * dilate_px + 1,) * 2, np.uint8)
    for b in boxes:
        m, is_b = balloon_mask(img_rgb, b)
        if is_b:
            out = np.maximum(out, cv2.dilate(m, k))
        else:
            x0, y0, x1, y1 = pad_box(b, dilate_px, w, h)
            out[y0:y1, x0:x1] = 255
        kinds.append(is_b)
    return out, kinds


def fit_canvas(src_w: int, src_h: int, dst_w: int, dst_h: int) -> tuple[Box, float]:
    """Place the whole source inside a dst canvas at 'contain' scale, centred. Returns (placed box, scale). The area
    outside the box is what an outpaint has to invent; 0 area means the source already has the canvas aspect."""
    s = min(dst_w / src_w, dst_h / src_h)
    pw, ph = round(src_w * s), round(src_h * s)
    x0, y0 = (dst_w - pw) // 2, (dst_h - ph) // 2
    return (x0, y0, x0 + pw, y0 + ph), s


def new_area_fraction(placed: Box, dst_w: int, dst_h: int) -> float:
    x0, y0, x1, y1 = placed
    return round(1.0 - (x1 - x0) * (y1 - y0) / (dst_w * dst_h), 4)


def outpaint_canvas(img_rgb: np.ndarray, dst_w: int, dst_h: int, feather: int = 12) -> tuple[np.ndarray, np.ndarray, Box]:
    """(init canvas, mask 0-255 where new content is wanted, placed box). The init fills the new area with an
    edge-replicated, blurred copy of the source so the diffusion model starts from plausible colours, not grey. The mask
    is eroded `feather` px into the source so the seam is repainted and not just butted."""
    h, w = img_rgb.shape[:2]
    placed, _ = fit_canvas(w, h, dst_w, dst_h)
    x0, y0, x1, y1 = placed
    pw, ph = x1 - x0, y1 - y0
    small = cv2.resize(img_rgb, (pw, ph), interpolation=cv2.INTER_AREA if pw < w else cv2.INTER_CUBIC)
    canvas = cv2.copyMakeBorder(small, y0, dst_h - y1, x0, dst_w - x1, cv2.BORDER_REPLICATE)
    canvas = cv2.GaussianBlur(canvas, (0, 0), 14)
    canvas[y0:y1, x0:x1] = small
    mask = np.full((dst_h, dst_w), 255, np.uint8)
    mask[y0:y1, x0:x1] = 0
    if y1 - y0 < dst_h or x1 - x0 < dst_w:
        inner = np.zeros_like(mask)
        inner[y0:y1, x0:x1] = 255
        grow = cv2.erode(inner, np.ones((2 * feather + 1,) * 2, np.uint8))
        keep = inner.copy()
        keep[grow > 0] = 0
        # only erode into the source on sides that actually touch new area
        edge = np.zeros_like(mask)
        if y0 > 0:
            edge[y0:y0 + feather, x0:x1] = 255
        if y1 < dst_h:
            edge[y1 - feather:y1, x0:x1] = 255
        if x0 > 0:
            edge[y0:y1, x0:x0 + feather] = 255
        if x1 < dst_w:
            edge[y0:y1, x1 - feather:x1] = 255
        mask = np.maximum(mask, edge)
    return canvas, mask, placed


def cluster_by_distance(dist: np.ndarray, thr: float) -> list[int]:
    """Average-linkage agglomerative clustering of a symmetric distance matrix, cut at `thr`. Cluster ids are 0..k-1 in
    order of first appearance. Empty input gives []."""
    n = len(dist)
    if n == 0:
        return []
    groups = [[i] for i in range(n)]
    while len(groups) > 1:
        best, bi, bj = 1e9, -1, -1
        for i in range(len(groups)):
            for j in range(i + 1, len(groups)):
                d = float(np.mean([dist[a, b] for a in groups[i] for b in groups[j]]))
                if d < best:
                    best, bi, bj = d, i, j
        if best > thr:
            break
        groups[bi] += groups.pop(bj)
    lab = [0] * n
    for gi, g in enumerate(sorted(groups, key=min)):
        for m in g:
            lab[m] = gi
    return lab


def purity(true_labels: list[str], clusters: list[int]) -> tuple[int, int]:
    """(correct, total): items whose true label is their cluster's majority label, over all items. (0, 0) when empty."""
    total = len(clusters)
    ok = 0
    for c in set(clusters):
        members = [t for t, k in zip(true_labels, clusters, strict=True) if k == c]
        ok += max(members.count(t) for t in set(members))
    return ok, total


def pairwise_agreement(true_labels: list[str], clusters: list[int]) -> tuple[int, int]:
    """(pairs on which 'same cluster' agrees with 'same true label', all pairs)."""
    n = len(clusters)
    ok = tot = 0
    for i in range(n):
        for j in range(i + 1, n):
            tot += 1
            ok += int((true_labels[i] == true_labels[j]) == (clusters[i] == clusters[j]))
    return ok, tot


def shot_duration(line_s: float, min_s: float = 3.0, lead: float = 0.35, tail: float = 0.7) -> float:
    """Seconds a shot is held: a voiced line starts `lead` after the cut and the shot waits `tail` after it ends."""
    return round(max(min_s, lead + line_s + tail), 2)


def wer(ref: str, hyp: str) -> tuple[int, int]:
    """(word edit distance, reference words) after lowercasing and stripping punctuation."""
    import re

    r = re.sub(r"[^a-z0-9' ]+", " ", ref.lower()).split()
    h = re.sub(r"[^a-z0-9' ]+", " ", hyp.lower()).split()
    d = list(range(len(h) + 1))
    for i, rw in enumerate(r, 1):
        prev, d[0] = d[0], i
        for j, hw in enumerate(h, 1):
            cur = min(d[j] + 1, d[j - 1] + 1, prev + (rw != hw))
            prev, d[j] = d[j], cur
    return d[len(h)], len(r)
