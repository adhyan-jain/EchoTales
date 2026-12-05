"""Score the Wan 2.2 tier-3 clips against the LTX clips on the same two hero shots. Diagnostic only, CPU.

Per clip: CCIP drift to the keyframe face (k=5 like Part F, and k=9 for a finer sample), the Part F flicker
metrics, and colour drift (mean-RGB step between frames and the residual after removing a linear trend, which
separates a slow exposure ramp from frame-to-frame flicker). Also writes a frame strip per clip to scratch.
Raw numbers go to data/diagnostic/F_wan_results.json.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
from PIL import Image

from scripts.diagnostic import part_f as pf
from scripts.diagnostic import part_f_lib as lib
from scripts.diagnostic.common import OUT, ROOT

WAN_DIR = ROOT / "data/scratch/diagnostic/F/wan"
LTX_DIR = ROOT / "data/scratch/diagnostic/F/ltx"
TMP = WAN_DIR / "tmp_frame.png"


def colour_drift(frames: list[np.ndarray]) -> dict[str, float]:
    m = np.stack([f.reshape(-1, 3).mean(0) for f in frames]) / 255.0  # (n, 3)
    step = float(np.linalg.norm(np.diff(m, axis=0), axis=1).mean())
    t = np.arange(len(m))
    resid = np.stack([m[:, c] - np.polyval(np.polyfit(t, m[:, c], 1), t) for c in range(3)], axis=1)
    return {"mean_rgb_step": round(step, 5), "detrended_rgb_std": round(float(resid.std(axis=0).mean()), 5),
            "total_rgb_shift": round(float(np.linalg.norm(m[-1] - m[0])), 4)}


def strip(frames: list[np.ndarray], out: Path, n: int = 8, width: int = 240) -> None:
    idx = lib.sample_indices(len(frames), n)
    tiles = []
    for i in idx:
        im = Image.fromarray(frames[i])
        tiles.append(im.resize((width, round(im.height * width / im.width))))
    sheet = Image.new("RGB", (width * len(tiles), tiles[0].height))
    for j, t in enumerate(tiles):
        sheet.paste(t, (j * width, 0))
    sheet.save(out, quality=90)


def score(path: Path, sid: str, emb, kface) -> dict:
    frames = pf.read_frames(path)
    return {"file": path.name, "n_frames": len(frames), "h_w": list(frames[0].shape[:2]),
            "flicker": lib.flicker_metrics(frames), "colour": colour_drift(frames),
            "ccip_k5": pf.ccip_track(frames, emb, kface, TMP, k=5), "ccip_k9": pf.ccip_track(frames, emb, kface, TMP, k=9)}, frames


def main() -> int:
    res: dict = {}
    for sid in ("ri_a", "lotm_c"):
        sl = pf.ShotLayers(sid)
        emb, kface = pf.key_face_emb(sl)
        ltx = LTX_DIR / f"{sid}_t3.mp4"
        r, fr = score(ltx, sid, emb, kface)
        res[f"{sid}_ltx"] = r
        strip(fr, WAN_DIR / f"{sid}_ltx_strip.jpg")
        t1 = WAN_DIR.parent / "clips" / f"{sid}_t1.mp4"
        if t1.exists():
            r, fr = score(t1, sid, emb, kface)
            res[f"{sid}_tier1"] = r
        for p in sorted(WAN_DIR.glob(f"{sid}_wan_s*.mp4")):
            r, fr = score(p, sid, emb, kface)
            res[f"{sid}_{p.stem.split('_')[-1]}_wan"] = r
            strip(fr, WAN_DIR / f"{p.stem}_strip.jpg")
        print(sid, "done", flush=True)
    (OUT / "F_wan_results.json").write_text(json.dumps(res, indent=1))
    for k, v in res.items():
        print(k, v["n_frames"], v["ccip_k5"]["sim_mean"], v["ccip_k5"]["sim_min"], v["ccip_k9"]["sim_min"],
              v["flicker"]["global_lum_delta"], v["flicker"]["warp_err"], v["colour"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
