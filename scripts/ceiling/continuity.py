"""Per-epoch face and outfit continuity ledger (Re-plan item 6)."""

from __future__ import annotations

import math
import os
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image
from scipy.optimize import linear_sum_assignment

Box = tuple[int, int, int, int]
CastKey = tuple[str, str]


def continuity_enabled() -> bool:
    """Return True when ECHOTALES_CONTINUITY is enabled (default off)."""
    return os.environ.get("ECHOTALES_CONTINUITY", "0").strip().lower() in ("1", "true", "on", "yes")


@dataclass(slots=True)
class ContinuityEntry:
    """Locked reference embedding and coarse HSV outfit swatch for one (entity_id, epoch)."""

    entity_id: str
    epoch: str
    face_emb: np.ndarray
    outfit_hist: np.ndarray | None
    ref_source: str = ""


@dataclass(slots=True)
class EntityScore:
    """Per-cast continuity score on a single frame."""

    entity_id: str
    epoch: str
    matched: bool
    own_sim: float | None
    best_other_sim: float | None
    margin: float | None
    outfit_dist: float | None
    face_box: Box | None


def _load_rgb(image: str | Path | Image.Image) -> Image.Image:
    if isinstance(image, Image.Image):
        return image.convert("RGB")
    with Image.open(image) as im:
        return im.convert("RGB")


def torso_region(face: Box, size: tuple[int, int]) -> Box | None:
    """Clothing box below a face: 0.4 fh below chin, 2.0 fh tall, 2.4 fw wide, clipped to frame."""
    w, h = size
    x0, y0, x1, y1 = face
    fw, fh = x1 - x0, y1 - y0
    if fw <= 0 or fh <= 0:
        return None
    cx = (x0 + x1) * 0.5
    raw = (cx - 1.2 * fw, y1 + 0.4 * fh, cx + 1.2 * fw, y1 + 2.4 * fh)
    full = (raw[2] - raw[0]) * (raw[3] - raw[1])
    cx0, cy0 = max(0, int(raw[0])), max(0, int(raw[1]))
    cx1, cy1 = min(w, int(raw[2])), min(h, int(raw[3]))
    if cx1 <= cx0 or cy1 <= cy0 or (cx1 - cx0) * (cy1 - cy0) < 0.5 * full:
        return None
    return cx0, cy0, cx1, cy1


def compute_outfit_hist(
    image: str | Path | Image.Image,
    face_box: Box,
    bins: tuple[int, int, int] = (12, 4, 4),
) -> np.ndarray | None:
    """Compute normalized coarse HSV histogram of the torso region below face_box."""
    rgb = _load_rgb(image)
    region = torso_region(face_box, rgb.size)
    if region is None:
        return None
    x0, y0, x1, y1 = region
    patch = np.asarray(rgb.crop((x0, y0, x1, y1)), dtype=np.uint8)
    hsv = cv2.cvtColor(patch, cv2.COLOR_RGB2HSV)
    hist = cv2.calcHist([hsv], [0, 1, 2], None, list(bins), [0, 180, 0, 256, 0, 256]).astype(np.float32)
    hist /= max(float(hist.sum()), 1e-9)
    return hist


def hist_distance(a: np.ndarray, b: np.ndarray) -> float:
    """Bhattacharyya distance between two normalized histograms (0 identical, 1 disjoint)."""
    return float(cv2.compareHist(a.astype(np.float32), b.astype(np.float32), cv2.HISTCMP_BHATTACHARYYA))


def _default_detect(image: Any) -> list[Any]:
    from scripts.ceiling.ccip_utils import detect_faces

    return detect_faces(image)


def _default_embed(crop: Image.Image) -> np.ndarray:
    from scripts.ceiling.ccip_utils import embed_ccip

    return embed_ccip(crop)


def _default_sim(emb_a: np.ndarray, emb_b: np.ndarray) -> float:
    from scripts.ceiling.ccip_utils import ccip_sim

    return ccip_sim(emb_a, emb_b)


@dataclass
class ContinuityLedger:
    """Holds one locked CCIP embedding and outfit swatch per (entity_id, epoch)."""

    detect_fn: Callable[[Any], list[Any]] = _default_detect
    embed_fn: Callable[[Image.Image], np.ndarray] = _default_embed
    sim_fn: Callable[[np.ndarray, np.ndarray], float] = _default_sim
    hist_fn: Callable[[Any, Box], np.ndarray | None] = compute_outfit_hist
    entries: dict[CastKey, ContinuityEntry] = field(default_factory=dict)

    def has(self, entity_id: str, epoch: str) -> bool:
        return (entity_id, epoch) in self.entries

    def get(self, entity_id: str, epoch: str) -> ContinuityEntry | None:
        return self.entries.get((entity_id, epoch))

    def lock_embedding(
        self,
        entity_id: str,
        epoch: str,
        face_emb: np.ndarray,
        outfit_hist: np.ndarray | None = None,
        *,
        source: str = "direct",
        overwrite: bool = False,
    ) -> ContinuityEntry:
        key = (entity_id, epoch)
        if key in self.entries and not overwrite:
            return self.entries[key]
        entry = ContinuityEntry(
            entity_id=entity_id,
            epoch=epoch,
            face_emb=np.asarray(face_emb, dtype=np.float32),
            outfit_hist=outfit_hist,
            ref_source=source,
        )
        self.entries[key] = entry
        return entry

    def register_reference(
        self,
        entity_id: str,
        epoch: str,
        image: Any,
        *,
        face_index: int = 0,
        source: str = "reference",
        overwrite: bool = False,
    ) -> ContinuityEntry | None:
        key = (entity_id, epoch)
        if key in self.entries and not overwrite:
            return self.entries[key]
        faces = self.detect_fn(image)
        if not faces or face_index >= len(faces):
            return None
        face = faces[face_index]
        emb = self.embed_fn(face.crop)
        swatch = self.hist_fn(image, face.raw_box)
        return self.lock_embedding(entity_id, epoch, emb, swatch, source=source, overwrite=overwrite)

    def register_from_frame(
        self,
        entity_id: str,
        epoch: str,
        image: Any,
        *,
        face_index: int = 0,
        source: str = "first_accepted",
    ) -> ContinuityEntry | None:
        """Lock reference from the first accepted frame if not already registered."""
        return self.register_reference(entity_id, epoch, image, face_index=face_index, source=source, overwrite=False)

    def score_frame(self, image: Any, cast: Sequence[CastKey]) -> dict[CastKey, EntityScore]:
        """Assign detected faces to cast via Hungarian matching and score identity margin + outfit distance."""
        results: dict[CastKey, EntityScore] = {
            (eid, ep): EntityScore(
                entity_id=eid,
                epoch=ep,
                matched=False,
                own_sim=None,
                best_other_sim=None,
                margin=None,
                outfit_dist=None,
                face_box=None,
            )
            for eid, ep in cast
        }
        locked_keys = [k for k in cast if k in self.entries]
        if not locked_keys:
            return results

        faces = self.detect_fn(image)
        if not faces:
            return results

        face_embs = [self.embed_fn(f.crop) for f in faces]
        n_faces = len(faces)
        n_cast = len(locked_keys)
        sim_mat = np.zeros((n_faces, n_cast), dtype=np.float64)
        for i, f_emb in enumerate(face_embs):
            for j, key in enumerate(locked_keys):
                sim_mat[i, j] = float(self.sim_fn(f_emb, self.entries[key].face_emb))

        row_ind, col_ind = linear_sum_assignment(-sim_mat)
        for i, j in zip(row_ind, col_ind):
            key = locked_keys[j]
            entry = self.entries[key]
            own_sim = float(sim_mat[i, j])
            others = [float(sim_mat[i, k]) for k in range(n_cast) if k != j]
            best_other = max(others) if others else None
            margin = own_sim - best_other if best_other is not None else own_sim

            outfit_dist: float | None = None
            if entry.outfit_hist is not None:
                frame_hist = self.hist_fn(image, faces[i].raw_box)
                if frame_hist is not None:
                    outfit_dist = hist_distance(frame_hist, entry.outfit_hist)

            results[key] = EntityScore(
                entity_id=key[0],
                epoch=key[1],
                matched=True,
                own_sim=own_sim,
                best_other_sim=best_other,
                margin=margin,
                outfit_dist=outfit_dist,
                face_box=tuple(int(v) for v in faces[i].raw_box),
            )
        return results

    def select_best(
        self,
        candidates: Sequence[Any],
        cast: Sequence[CastKey],
    ) -> tuple[int, list[dict[CastKey, EntityScore]]]:
        """Return index of candidate with highest min-over-cast margin (ties broken by outfit distance) and all scores."""
        if not candidates:
            raise ValueError("candidates must be non-empty")

        all_scores = [self.score_frame(cand, cast) for cand in candidates]

        def _rank_key(frame_scores: dict[CastKey, EntityScore]) -> tuple[int, float, float]:
            matched = [s for s in frame_scores.values() if s.matched and s.margin is not None]
            matched_count = len(matched)
            min_margin = min((s.margin for s in matched if s.margin is not None), default=-math.inf)
            dists = [s.outfit_dist for s in matched if s.outfit_dist is not None]
            mean_dist = sum(dists) / len(dists) if dists else 0.0
            return (matched_count, round(min_margin, 6), -round(mean_dist, 6))

        best_idx = max(range(len(all_scores)), key=lambda idx: _rank_key(all_scores[idx]))
        return best_idx, all_scores

    def sequence_continuity(
        self,
        frames: Sequence[Any],
        cast: Sequence[CastKey],
    ) -> dict[CastKey, dict[str, Any]]:
        """Compute per-entity mean/min own-sim and 'face changed' count across a sequence of frames."""
        per_entity_sims: dict[CastKey, list[float]] = {k: [] for k in cast}
        per_entity_dists: dict[CastKey, list[float]] = {k: [] for k in cast}
        face_changed: dict[CastKey, int] = {k: 0 for k in cast}

        for frame in frames:
            scores = self.score_frame(frame, cast)
            for key in cast:
                sc = scores[key]
                if not sc.matched or sc.own_sim is None:
                    continue
                per_entity_sims[key].append(sc.own_sim)
                if sc.best_other_sim is not None and sc.own_sim < sc.best_other_sim:
                    face_changed[key] += 1
                if sc.outfit_dist is not None:
                    per_entity_dists[key].append(sc.outfit_dist)

        summary: dict[CastKey, dict[str, Any]] = {}
        n_frames = len(frames)
        for key in cast:
            sims = per_entity_sims[key]
            dists = per_entity_dists[key]
            summary[key] = {
                "n_frames": n_frames,
                "n_matched": len(sims),
                "mean_own_sim": round(sum(sims) / len(sims), 6) if sims else None,
                "min_own_sim": round(min(sims), 6) if sims else None,
                "face_changed_count": face_changed[key],
                "mean_outfit_dist": round(sum(dists) / len(dists), 6) if dists else None,
            }
        return summary
