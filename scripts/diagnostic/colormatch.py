"""Step 2b: deterministic colour match of each panel to its scene's reference grade frame (the scene's first panel).

Pure CPU, no model besides the face detector already used by the gate. Reinhard-style transfer in Lab (per-channel mean/std), with the
statistics taken from the background only (a "person column" under every detected face is excluded, so a subject's skin and robe do not
drag the grade) and a partial strength so the scene's own lighting is not flattened. Generic: no per-novel numbers.

  transfer(src, ref, strength)       the grade transfer on two BGR arrays (face boxes optional)
  flat_damage(before, after)         what the transfer did to anime flats and line art (the adoption guard)
Run (2b measurement): PYTHONPATH=. python -m scripts.diagnostic.colormatch run   -> data/diagnostic/Step2b_report.md / Step2b_scores.json
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import cv2
import numpy as np

Box = tuple[int, int, int, int]
STD_RATIO_CLIP = (0.75, 1.33)  # a near-flat reference or source would otherwise blow the contrast up or down


def background_mask(shape: tuple[int, int], faces: Sequence[Box]) -> np.ndarray:
    """True where a pixel is background: everything outside a column 3.2 face-widths wide that starts half a face above each face and runs
    to the bottom of the frame (a standing or seated person's body). No faces -> the whole frame."""
    h, w = shape
    m = np.ones((h, w), bool)
    for x0, y0, x1, y1 in faces:
        fw, fh = x1 - x0, y1 - y0
        cx = (x0 + x1) / 2
        m[max(0, int(y0 - 0.5 * fh)):, max(0, int(cx - 1.6 * fw)):min(w, int(cx + 1.6 * fw))] = False
    if m.mean() < 0.15:  # a frame that is nearly all subject: fall back to the whole frame rather than to a few stray pixels
        m[:] = True
    return m


def _lab(img_bgr: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(img_bgr.astype(np.float32) / 255.0, cv2.COLOR_BGR2LAB)


def _bgr(lab: np.ndarray) -> np.ndarray:
    return np.clip(cv2.cvtColor(lab.astype(np.float32), cv2.COLOR_LAB2BGR) * 255.0 + 0.5, 0, 255).astype(np.uint8)


def transfer(src: np.ndarray, ref: np.ndarray, strength: float = 1.0, src_faces: Sequence[Box] = (), ref_faces: Sequence[Box] = (),
             match_std: bool = True) -> np.ndarray:
    """Move src's background Lab mean (and, with match_std, std) toward ref's. strength 0 = untouched, 1 = full transfer.
    match_std=False is a pure per-channel shift: a bijection on levels, so line-art contrast and flat colour counts cannot change except at the clip."""
    ls, lr = _lab(src), _lab(ref)
    ms = background_mask(src.shape[:2], src_faces)
    mr = background_mask(ref.shape[:2], ref_faces)
    out = ls.copy()
    for c in range(3):
        mu_s, sd_s = float(ls[..., c][ms].mean()), float(ls[..., c][ms].std())
        mu_r, sd_r = float(lr[..., c][mr].mean()), float(lr[..., c][mr].std())
        ratio = float(np.clip(sd_r / sd_s, *STD_RATIO_CLIP)) if (match_std and sd_s > 1e-6) else 1.0
        full = (ls[..., c] - mu_s) * ratio + mu_r
        out[..., c] = ls[..., c] + strength * (full - ls[..., c])
    out[..., 0] = np.clip(out[..., 0], 0, 100)
    return _bgr(out)


# --- the guard: did the transfer hurt flats or line art? --------------------------------------------------------------------

def _local_std(gray: np.ndarray, k: int = 5) -> np.ndarray:
    g = gray.astype(np.float32)
    m = cv2.blur(g, (k, k))
    return np.sqrt(np.maximum(cv2.blur(g * g, (k, k)) - m * m, 0))


def flat_damage(before: np.ndarray, after: np.ndarray) -> dict[str, float]:
    """Compare the same pixels before and after:
    flat_colours_ratio    distinct BGR triples inside flat pixels (local std < 2), after/before; a drop means posterising (banding)
    flat_std_ratio        mean local std inside the flat pixels, after/before; ~1 means the flats stayed flat and unwobbled
    L_levels_ratio        distinct L levels over the non-edge pixels, after/before; a stretch opens holes in the histogram (banding)
    edge_contrast_ratio   mean Sobel magnitude on the before-edge pixels (top 3 percent), after/before; line art must keep its contrast
    edge_dE               mean CIE76 colour change on those edge pixels (how far the lines moved), for scale against all_dE
    all_dE                mean CIE76 change over every pixel (how much the grade moved)"""
    g0 = cv2.cvtColor(before, cv2.COLOR_BGR2GRAY)
    g1 = cv2.cvtColor(after, cv2.COLOR_BGR2GRAY)
    flat = _local_std(g0) < 2.0
    mag0 = np.hypot(cv2.Sobel(g0, cv2.CV_32F, 1, 0), cv2.Sobel(g0, cv2.CV_32F, 0, 1))
    mag1 = np.hypot(cv2.Sobel(g1, cv2.CV_32F, 1, 0), cv2.Sobel(g1, cv2.CV_32F, 0, 1))
    edge = mag0 >= np.percentile(mag0, 97)

    def n_colours(img: np.ndarray, m: np.ndarray) -> int:
        px = img[m].astype(np.uint32)
        return int(np.unique((px[:, 0] << 16) | (px[:, 1] << 8) | px[:, 2]).size)

    def n_levels(img: np.ndarray, m: np.ndarray) -> int:
        return int(np.unique(cv2.cvtColor(img, cv2.COLOR_BGR2LAB)[..., 0][m]).size)

    l0, l1 = _lab(before), _lab(after)
    de = np.sqrt(((l0 - l1) ** 2).sum(-1))
    s0, s1 = _local_std(g0)[flat], _local_std(g1)[flat]
    out = {
        "flat_fraction": round(float(flat.mean()), 3),
        "flat_colours_ratio": round(n_colours(after, flat) / max(1, n_colours(before, flat)), 3) if flat.any() else 1.0,
        "flat_std_ratio": round(float(s1.mean() / max(s0.mean(), 1e-6)), 3) if flat.any() else 1.0,
        "L_levels_ratio": round(n_levels(after, ~edge) / max(1, n_levels(before, ~edge)), 3),
        "edge_contrast_ratio": round(float(mag1[edge].mean() / max(mag0[edge].mean(), 1e-6)), 3),
        "edge_dE": round(float(de[edge].mean()), 3),
        "all_dE": round(float(de.mean()), 3),
    }
    return out


# --- measurement on the Step 2a frames --------------------------------------------------------------------------------------

SCENES = {"s1": ["s01_accuser1", "s02_accuser4_female", "s03_fy_cliff_calm", "s04_fy_laughing", "s05_crowd_reaction_laugh", "s06_energy_surge_boom"],
          "s2": ["s07_clan_head_prayer", "s08_elders_kowtow", "s09_corridor_elder", "s10_bai_ning_bing_inset", "s11_clan_head_window"],
          "s3": ["s12_reborn_eyes_match_cut", "s13_young_palms_fist", "s14_reborn_window"]}  # from part_c4 PANEL_MAP / EXTRA_SCENE: same plan scenes


def match_scene(paths: Sequence[Path], strength: float, match_std: bool = True) -> list[np.ndarray]:
    """Panels of one scene -> colour-matched panels; the first panel is the reference and is returned unchanged."""
    from scripts.diagnostic.seqmetrics import largest_face, read_bgr

    imgs = [read_bgr(p) for p in paths]
    faces = []
    for p in paths:
        f = largest_face(p)
        faces.append([f] if f else [])
    out = [imgs[0]]
    for im, fs in zip(imgs[1:], faces[1:], strict=True):
        out.append(transfer(im, imgs[0], strength, fs, faces[0], match_std))
    return out


def run(a: argparse.Namespace) -> None:
    from scripts.diagnostic import bakeoff as b
    from scripts.diagnostic import seqmetrics as sm
    from scripts.diagnostic.common import OUT, ROOT

    default = ROOT / ("data/scratch/diagnostic/step2/ledger_off" if a.use_off else "data/scratch/diagnostic/bakeoff")
    src_root = Path(a.root) if a.root else default
    out_root = ROOT / "data/scratch/diagnostic/step2" / ("colormatch_shift" if a.shift_only else "colormatch")
    res: dict[str, Any] = {"source": str(src_root.relative_to(ROOT)), "strengths": a.strengths, "rows": []}
    for k in b.SEEDS:
        for scene, sids in SCENES.items():
            paths = [src_root / "raw/AD" / f"{sid}_s{k}.png" for sid in sids]
            if not all(p.exists() for p in paths):
                continue
            row: dict[str, Any] = {"seed_k": k, "scene": scene, "n": len(paths), "before": sm.colour_variance(paths), "strengths": {}}
            for s in a.strengths:
                matched = match_scene(paths, s, not a.shift_only)
                outs = []
                dmg = []
                for sid, p, im in zip(sids, paths, matched, strict=True):
                    q = out_root / f"s{s}" / f"{sid}_s{k}.png"
                    q.parent.mkdir(parents=True, exist_ok=True)
                    cv2.imwrite(str(q), im)
                    outs.append(q)
                    if p != paths[0]:
                        dmg.append(flat_damage(sm.read_bgr(p), im))
                keys = dmg[0].keys() if dmg else []
                row["strengths"][str(s)] = {"after": sm.colour_variance(outs), "damage_mean": {key: round(float(np.mean([d_[key] for d_ in dmg])), 3) for key in keys}}
            res["rows"].append(row)
    (OUT / ("Step2b_shift_scores.json" if a.shift_only else "Step2b_scores.json")).write_text(json.dumps(res, indent=1))
    lines = ["| scene | seed | strength | colour std before | after | lighting std before | after | flat colours x | flat std x | L levels x | edge contrast x | edge dE | all dE |", "|" + "---|" * 13]
    agg: dict[str, list[tuple[float, float, float, float]]] = {}
    for r in res["rows"]:
        for s, v in r["strengths"].items():
            dm = v["damage_mean"]
            lines.append(f"| {r['scene']} | {r['seed_k']} | {s} | {r['before']['colour_std']} | {v['after']['colour_std']} | {r['before']['lighting_std']} | {v['after']['lighting_std']} | "
                         f"{dm.get('flat_colours_ratio')} | {dm.get('flat_std_ratio')} | {dm.get('L_levels_ratio')} | {dm.get('edge_contrast_ratio')} | {dm.get('edge_dE')} | {dm.get('all_dE')} |")
            agg.setdefault(s, []).append((r["before"]["colour_std"], v["after"]["colour_std"], r["before"]["lighting_std"], v["after"]["lighting_std"]))
    lines += ["", "| strength | mean colour std before | after | mean lighting std before | after | rows where colour std dropped |", "|---|---|---|---|---|---|"]
    for s, rows in agg.items():
        arr = np.array(rows)
        lines.append(f"| {s} | {arr[:, 0].mean():.3f} | {arr[:, 1].mean():.3f} | {arr[:, 2].mean():.3f} | {arr[:, 3].mean():.3f} | {int((arr[:, 1] < arr[:, 0]).sum())}/{len(rows)} |")
    (OUT / ("Step2b_shift_report.md" if a.shift_only else "Step2b_report.md")).write_text("\n".join(lines) + "\n")
    print("\n".join(lines))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--strengths", type=float, nargs="+", default=[0.5, 1.0])
    r.add_argument("--root", default="")
    r.add_argument("--shift-only", action="store_true", help="mean shift only (no contrast match): the variant that cannot touch line-art contrast")
    r.add_argument("--use-off", action="store_true", help="use the ledger-off frames of Step 2a instead of the ledger-on (Step 1 AD) frames")
    a = ap.parse_args()
    run(a)


if __name__ == "__main__":
    main()
