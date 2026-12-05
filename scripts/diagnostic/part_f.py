"""Part F: layered keyframes and the motion ladder (tier 0 Ken-Burns, 1 parallax, 2 parallax + effects, 3 i2v).

DIAGNOSTIC ONLY. Calls the frozen Z-Image inpaint path and the existing compositor particle renderer; edits nothing in
packages/. Pure maths (affine, flicker, masks) lives in part_f_lib.py so it unit-tests without a GPU.

Subcommands (run in order):  layers | tiers | ltx | assemble | sheet
Everything heavy lands in data/scratch/diagnostic/F (ignored). Only notes/JSON/one small sheet are committed.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image

from scripts.ceiling.ccip_utils import ccip_sim, detect_faces, embed_ccip
from scripts.diagnostic import part_f_lib as lib
from scripts.diagnostic.common import OUT, ROOT

SCR = ROOT / "data" / "scratch" / "diagnostic" / "F"
RUN_LOG = OUT / "F_run_log.jsonl"
ISNET = SCR / "models" / "isnetis.onnx"
FPS = 24
DUR = 3.0  # seconds per shot per tier; every per-second figure is divided by this, so n_frames = 72
RI_DIR = ROOT / "data/scratch/diagnostic/D1/det"
LOTM_DIR = ROOT / "data/diagnostic/lotm_ch1/08_images/latest_suite"
RI_STYLE = "Dark moody crimson-and-ink painterly Korean dark-fantasy webtoon artwork, clean edge-to-edge full-bleed illustration. "
LOTM_STYLE = "Dark moody Victorian steampunk anime background painting, deep crimson and ink shadows, clean full-bleed illustration. "

# fx = the tier-2 recipe for the shot. pcls: particle kind and whether it is drawn in front of the character.
SHOTS: dict[str, dict[str, Any]] = {
    "ri_a": dict(scene="ri", src=RI_DIR / "s14_reborn_window_c5.png", out=(768, 896), y_bias=0.0, drift=1.0,
                 plate="Cool dark slate-blue rain-washed night light from an open wooden lattice window in a dark-timber room, "
                       "tiny warm village lantern lights far below, an empty room, nobody present.",
                 fx=dict(particles="rain", front=False, flicker=0.12, blink=True, breath=True, shake=None)),
    "ri_b": dict(scene="ri", src=RI_DIR / "s13_young_palms_fist_c0.png", out=(768, 896), y_bias=0.5, drift=-1.0,
                 plate="Cool dark slate-blue rain-washed night light from an open wooden lattice window in a dark-timber room, "
                       "tiled village roofs and lantern lights outside, an empty room, nobody present.",
                 fx=dict(particles="rain", front=False, flicker=0.12, blink=True, breath=True, shake=None)),
    "ri_c": dict(scene="ri", src=RI_DIR / "s12_reborn_eyes_match_cut_c0.png", out=(768, 896), y_bias=0.5, drift=1.0,
                 plate="Cool dark slate-blue rain-washed night light from a lattice window in a dark-timber room, "
                       "tiled village roofs and lantern lights outside, an empty room, nobody present.",
                 fx=dict(particles="rain", front=False, flicker=0.12, blink=True, breath=True, shake=None)),
    "ri_d": dict(scene="ri", src=RI_DIR / "s14_reborn_window_c0.png", out=(768, 896), y_bias=0.0, drift=-1.0,
                 plate="Cool dark slate-blue rain-washed night light from an open wooden lattice window in a dark-timber room, "
                       "tiny warm village lantern lights far below, an empty room, nobody present.",
                 fx=dict(particles="rain", front=False, flicker=0.12, blink=True, breath=True, shake=None)),
    "lotm_a": dict(scene="lotm", src=LOTM_DIR / "w01/detailed/001.png", out=(1024, 576), y_bias=0.5, drift=1.0,
                   plate=LOTM_STYLE + "A dim Victorian bedroom at night, a blood-red full moon in the window, an iron bed with a "
                         "pillow, a single lit candle on the bedside table, an empty room, nobody present.",
                   fx=dict(particles="embers", front=True, flicker=0.22, blink=False, breath=True, shake=None)),
    "lotm_b": dict(scene="lotm", src=LOTM_DIR / "w01/detailed/002.png", out=(1024, 576), y_bias=0.5, drift=-1.0,
                   plate=LOTM_STYLE + "A dim Victorian bedroom at night, a blood-red full moon on the wall, an iron bed with a "
                         "pillow and a lit candle, a steel pot on the floor, an empty room, nobody present.",
                   fx=dict(particles="embers", front=True, flicker=0.22, blink=False, breath=True, shake=None)),
    "lotm_c": dict(scene="lotm", src=LOTM_DIR / "w01/detailed/005.png", out=(1024, 576), y_bias=0.5, drift=1.0,
                   plate=LOTM_STYLE + "A dark Victorian room at night with a huge blood-red full moon on the wall, a lit candle "
                         "on a table, brass pipes, drifting smoke, an empty room, nobody present.",
                   fx=dict(particles="embers", front=True, flicker=0.22, blink=False, breath=True, shake=(1.0, 7.0))),
    "lotm_d": dict(scene="lotm", src=LOTM_DIR / "w02/detailed/003.png", out=(1024, 576), y_bias=0.5, drift=-1.0,
                   plate=LOTM_STYLE + "A dark Victorian study at night, a wooden desk with stacked books, a glowing pink potion "
                         "bottle, a blood-red full moon on the wall, an empty room, nobody present.",
                   fx=dict(particles="embers", front=True, flicker=0.2, blink=False, breath=True, shake=None)),
}
SCENES = {"ri": ["ri_a", "ri_b", "ri_c", "ri_d"], "lotm": ["lotm_a", "lotm_b", "lotm_c", "lotm_d"]}


# --- run log and sampling ---------------------------------------------------------------------------------


def log(rec: dict[str, Any]) -> None:
    RUN_LOG.parent.mkdir(parents=True, exist_ok=True)
    rec = {**rec, "t": time.strftime("%Y-%m-%d %H:%M:%S")}
    with RUN_LOG.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec) + "\n")
    print("[log]", rec, flush=True)


def gpu_step(label: str, fn, *a, **kw):
    """Wall time and peak torch VRAM of one GPU batch (same audit trail idea as D_run_log, kept separate)."""
    import torch

    torch.cuda.reset_peak_memory_stats()
    t0 = time.time()
    res = fn(*a, **kw)
    log({"label": label, "seconds": round(time.time() - t0, 1),
         "peak_alloc_gib": round(torch.cuda.max_memory_allocated() / 2**30, 2),
         "peak_reserved_gib": round(torch.cuda.max_memory_reserved() / 2**30, 2)})
    return res


class VramSampler:
    """nvidia-smi memory.used sampled in a thread: the only VRAM figure for non-torch work (NVENC, the LTX subprocess)."""

    def __init__(self) -> None:
        self.peak = 0
        self.base = self._read()
        self._stop = threading.Event()
        self._t = threading.Thread(target=self._run, daemon=True)

    @staticmethod
    def _read() -> int:
        try:
            r = subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                               capture_output=True, text=True, timeout=5, check=True)
            return int(r.stdout.strip().splitlines()[0])
        except Exception:
            return 0

    def _run(self) -> None:
        while not self._stop.is_set():
            self.peak = max(self.peak, self._read())
            self._stop.wait(0.25)

    def __enter__(self) -> VramSampler:
        self._t.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._stop.set()
        self._t.join()

    @property
    def peak_gib_over_base(self) -> float:
        return round(max(0, self.peak - self.base) / 1024, 2)


# --- layer extraction -------------------------------------------------------------------------------------


def load_keyframe(spec: dict[str, Any]) -> np.ndarray:
    im = Image.open(spec["src"]).convert("RGB")
    w, h = spec["out"]
    x0, y0, x1, y1 = lib.cover_crop_box(im.width, im.height, w, h, spec["y_bias"])
    im = im.crop((x0, y0, x1, y1))
    if im.size != (w, h):
        im = im.resize((w, h), Image.Resampling.LANCZOS)
    return np.asarray(im)


_ISNET: list[Any] = []


def isnet_alpha(rgb: np.ndarray) -> np.ndarray:
    """skytnt/anime-seg isnetis on CPU (onnxruntime has no CUDA provider here): letterboxed 1024, raw [0,1] mask."""
    import onnxruntime as ort

    if not _ISNET:
        _ISNET.append(ort.InferenceSession(str(ISNET), providers=["CPUExecutionProvider"]))
    h, w = rgb.shape[:2]
    sc = 1024 / max(h, w)
    nh, nw = round(h * sc), round(w * sc)
    canvas = np.zeros((1024, 1024, 3), np.float32)
    oy, ox = (1024 - nh) // 2, (1024 - nw) // 2
    canvas[oy:oy + nh, ox:ox + nw] = cv2.resize(rgb, (nw, nh)) / 255.0
    o = _ISNET[0].run(None, {"img": canvas.transpose(2, 0, 1)[None].astype(np.float32)})[0][0, 0]
    return cv2.resize(o[oy:oy + nh, ox:ox + nw], (w, h)).astype(np.float32)


def face_boxes(path: Path) -> list[tuple[int, int, int, int]]:
    return [fb.raw_box for fb in detect_faces(path) if fb.detected]


def clean_alpha(raw: np.ndarray, faces: list[tuple[int, int, int, int]]) -> np.ndarray:
    """Keep the connected pieces of the isnet mask that touch a detected face; with no face keep pieces >= 2% of the frame.
    Why: isnetis treats a figure that fills the frame (or the bed under it) as one salient object, and the face prior is
    the only cue that separates the character from the furniture it lies on."""
    b = (raw > 0.5).astype(np.uint8)
    n, lab, stats, _ = cv2.connectedComponentsWithStats(b, connectivity=8)
    keep = np.zeros_like(b)
    for i in range(1, n):
        area = stats[i, cv2.CC_STAT_AREA]
        if area < 0.003 * b.size:
            continue
        comp = lab == i
        if faces:
            hit = any(comp[y0:y1, x0:x1].any() for x0, y0, x1, y1 in faces)
        else:
            hit = area >= 0.02 * b.size
        if hit:
            keep[comp] = 1
    zone = cv2.dilate(keep, np.ones((9, 9), np.uint8))
    return raw * zone


def depth_float(png: Path) -> np.ndarray:
    return np.asarray(Image.open(png).convert("L"), dtype=np.float32) / 255.0


def inpaint_plates(jobs: list[dict[str, Any]]) -> None:
    """Z-Image inpaint with an arbitrary soft mask (frozen transformer/VAE, 9 steps, guidance 0). Strength 0.98 so the
    character is repainted from the scene prompt instead of being redrawn in place (part_d.inpaint_batch only did boxes)."""
    import gc

    import torch
    from diffusers import ZImageInpaintPipeline

    from scripts.ceiling import zimage_runner as zr

    pending = [j for j in jobs if not j["out"].exists()]
    if not pending:
        return
    root = zr.model_dir()
    embeds = zr.encode_prompts([j["prompt"] for j in pending], root=root)
    transformer, vae, scheduler = zr._load_transformer_and_vae(root)
    pipe = ZImageInpaintPipeline(scheduler=scheduler, vae=vae, text_encoder=None, tokenizer=None, transformer=transformer)
    for e, j in zip(embeds, pending, strict=True):
        img = Image.open(j["src"]).convert("RGB")
        w, h = img.size
        gen = torch.Generator("cuda").manual_seed(int(j["seed"]))
        t0 = time.time()
        res = pipe(prompt_embeds=[e.to("cuda")], image=img, mask_image=Image.open(j["mask"]).convert("L"),
                   strength=0.98, height=h, width=w, num_inference_steps=zr.STEPS, guidance_scale=zr.GUIDANCE,
                   generator=gen).images[0]
        res.save(j["out"])
        print("[inpaint]", j["out"].parent.name, round(time.time() - t0, 1), "s", flush=True)
    del pipe, transformer, vae
    gc.collect()
    torch.cuda.empty_cache()


def cmd_layers(_: argparse.Namespace) -> None:
    from scripts.ceiling import zimage_runner as zr

    # extract_depth_map silently falls back to a Canny edge map when Depth-Anything is not cached; a layer split built
    # on edges would be nonsense (first run of this script did exactly that), so refuse instead.
    if not list(Path.home().glob(".cache/huggingface/hub/models--depth-anything--Depth-Anything-V2-Small-hf/snapshots/*/config.json")):
        raise SystemExit("Depth-Anything-V2-Small-hf is not cached: refusing the Canny fallback")

    meta: dict[str, Any] = {}
    jobs = []
    t_seg = 0.0
    for sid, spec in SHOTS.items():
        d = SCR / "layers" / sid
        d.mkdir(parents=True, exist_ok=True)
        k = load_keyframe(spec)
        Image.fromarray(k).save(d / "K.png")
        faces = face_boxes(d / "K.png")
        t0 = time.time()
        raw = isnet_alpha(k)
        alpha = clean_alpha(raw, faces)
        t_seg += time.time() - t0
        Image.fromarray((alpha * 255).astype(np.uint8)).save(d / "alpha.png")
        zr.extract_depth_map(d / "K.png", d / "depth.png")
        depth = depth_float(d / "depth.png")
        fgm = lib.fg_mask_from_depth(depth, alpha)
        if fgm is not None:
            Image.fromarray(fgm).save(d / "fg_mask.png")
        mst = lib.mask_stats(alpha)
        covered = sum(1 for x0, y0, x1, y1 in faces if alpha[(y0 + y1) // 2, (x0 + x1) // 2] > 0.5)
        h, w = k.shape[:2]
        rpx = max(8, round(0.012 * max(h, w)))
        union = cv2.dilate((alpha > 0.4).astype(np.uint8), np.ones((2 * rpx + 1,) * 2, np.uint8))
        if fgm is not None:
            union = np.maximum(union, cv2.dilate((fgm > 128).astype(np.uint8), np.ones((9, 9), np.uint8)))
        pm = cv2.GaussianBlur(union.astype(np.float32) * 255.0, (0, 0), 5).clip(0, 255).astype(np.uint8)
        Image.fromarray(pm).save(d / "plate_mask.png")
        jobs.append(dict(src=d / "K.png", mask=d / "plate_mask.png", out=d / "plate_raw.png", prompt=spec["plate"],
                         seed=21000 + 37 * list(SHOTS).index(sid)))
        meta[sid] = dict(faces=len(faces), face_centres_inside_alpha=covered, **mst,
                         fg_found=fgm is not None, fg_area=round(float((fgm > 128).mean()), 4) if fgm is not None else 0.0,
                         depth_median_char=round(float(np.median(depth[alpha > 0.5])), 3) if (alpha > 0.5).any() else None)
    log({"label": "f layers isnet cpu", "seconds": round(t_seg, 1), "n_images": len(SHOTS)})
    gpu_step("f layers inpaint plates", inpaint_plates, jobs)
    for sid in SHOTS:
        d = SCR / "layers" / sid
        k = np.asarray(Image.open(d / "K.png").convert("RGB"))
        plate = np.asarray(Image.open(d / "plate_raw.png").convert("RGB"))
        alpha = np.asarray(Image.open(d / "alpha.png"), dtype=np.float32) / 255.0
        mask = np.asarray(Image.open(d / "plate_mask.png"), dtype=np.float32) / 255.0
        # Why re-composite: the inpaint VAE round trip softens untouched pixels too (measured below as PSNR outside the
        # mask), so paste the original back wherever the mask is 0 and keep the inpaint only where it was asked to paint.
        m3 = mask[..., None]
        bg = (plate.astype(np.float32) * m3 + k.astype(np.float32) * (1 - m3)).clip(0, 255).astype(np.uint8)
        Image.fromarray(bg).save(d / "bg.png")
        psnr_raw = lib.psnr_outside(k, plate, mask)
        # residual character in the plate: isnet area on the plate vs on the keyframe (the quantity that must fall)
        raw_p = isnet_alpha(bg)
        res_area = float((raw_p > 0.5).mean())
        faces_after = len(face_boxes(d / "bg.png"))
        depth = depth_float(d / "depth.png")
        fgp = d / "fg_mask.png"
        fg = np.asarray(Image.open(fgp), dtype=np.float32) / 255.0 if fgp.exists() else None
        bgmask = (alpha < 0.05) & ((fg < 0.05) if fg is not None else True)
        zs = dict(bg=lib.layer_z(float(np.median(depth[bgmask]))), char=lib.layer_z(float(np.median(depth[alpha > 0.5]))) if (alpha > 0.5).any() else 1.0)
        if fg is not None:
            zs["fg"] = lib.layer_z(float(np.median(depth[fg > 0.5])))
        meta[sid].update(psnr_outside_mask_raw_inpaint=psnr_raw, plate_residual_area=round(res_area, 4),
                         plate_faces_after=faces_after, z=zs)
        print("[layer]", sid, meta[sid], flush=True)
    (SCR / "layers_meta.json").write_text(json.dumps(meta, indent=1))


# --- tier renderers ---------------------------------------------------------------------------------------


def premult(rgb: np.ndarray, a: np.ndarray) -> np.ndarray:
    """uint8 RGBA with RGB premultiplied by alpha: makes warp interpolation blend edges against transparent, not black."""
    af = a.astype(np.float32)
    out = np.dstack([rgb.astype(np.float32) * af[..., None], af * 255.0])
    return out.clip(0, 255).astype(np.uint8)


class ShotLayers:
    """All layers of one shot at 2x output size (the supersampling that keeps sub-pixel parallax from shimmering)."""

    def __init__(self, sid: str):
        spec = SHOTS[sid]
        d = SCR / "layers" / sid
        self.sid, self.spec, self.d = sid, spec, d
        self.w, self.h = spec["out"]
        self.k = np.asarray(Image.open(d / "K.png").convert("RGB"))
        up = lambda a, interp=cv2.INTER_CUBIC: cv2.resize(a, (2 * self.w, 2 * self.h), interpolation=interp)  # noqa: E731
        self.k2 = up(self.k)
        self.bg2 = up(np.asarray(Image.open(d / "bg.png").convert("RGB")))
        alpha = np.asarray(Image.open(d / "alpha.png"), dtype=np.float32) / 255.0
        self.alpha = alpha
        # 0.60 cap: an alpha covering most of the frame means the segmenter took the furniture too (lotm_a, 69%), and a
        # layered render of that would parallax a whole room as if it were a person, so it falls back to the rigid image.
        self.has_char = 0.01 < float((alpha > 0.5).mean()) <= 0.60
        self.char2 = up(premult(self.k, alpha))
        fgp = d / "fg_mask.png"
        self.fg2 = up(premult(self.k, np.asarray(Image.open(fgp), dtype=np.float32) / 255.0)) if fgp.exists() else None
        meta = json.loads((SCR / "layers_meta.json").read_text())[sid]
        z = meta["z"]
        self.z = z  # measured depths, used as is; the draw order follows them (a "foreground" band can sit behind the person)
        self.z_measured_ordered = bool(z["bg"] > z["char"] > z.get("fg", 0.0))
        faces = face_boxes(d / "K.png")
        self.face = max(faces, key=lambda b: (b[2] - b[0]) * (b[3] - b[1])) if faces else None
        ys, xs = np.where(alpha > 0.5)
        self.feet = (float(xs.mean()), float(ys.max())) if len(xs) else (self.w / 2.0, float(self.h))
        self.glow2 = up(lib.glow_mask(np.asarray(Image.open(d / "bg.png").convert("RGB")), top_fraction=0.01), cv2.INTER_LINEAR)


def _warp(img: np.ndarray, m: np.ndarray, w2: int, h2: int, replicate: bool) -> np.ndarray:
    m2 = m.copy()
    m2[:, 2] *= 2.0  # layers live on the 2x canvas: translation doubles, the scale part is unchanged
    return cv2.warpAffine(img, m2, (w2, h2), flags=cv2.INTER_LINEAR,
                          borderMode=cv2.BORDER_REPLICATE if replicate else cv2.BORDER_CONSTANT)


def _over(base: np.ndarray, layer_premult: np.ndarray) -> np.ndarray:
    a = layer_premult[..., 3:4].astype(np.float32) / 255.0
    return (layer_premult[..., :3].astype(np.float32) + base.astype(np.float32) * (1.0 - a)).clip(0, 255).astype(np.uint8)


def camera_at(sl: ShotLayers, t: float, dur: float) -> tuple[float, float, float, float, tuple[float, float]]:
    """(zoom_amount, tx_px, ty_px, ease, pivot): the one camera move all three tiers share (push-in 10% + 3% lateral drift
    toward `drift` direction), so the tiers differ only in how layers react to it."""
    e = lib.ease_in_out(t / dur)
    pivot = ((sl.face[0] + sl.face[2]) / 2.0, (sl.face[1] + sl.face[3]) / 2.0) if sl.face else (sl.w / 2.0, sl.h / 2.0)
    return 0.10 * e, 0.03 * sl.w * e * sl.spec["drift"], 0.0, e, pivot


def render_frame(sl: ShotLayers, tier: int, i: int, n: int, fps: int = FPS) -> np.ndarray:
    t = i / fps
    dur = n / fps
    zoom, tx, ty, _, pivot = camera_at(sl, t, dur)
    w2, h2 = 2 * sl.w, 2 * sl.h
    fx = {**sl.spec["fx"], "blink": sl.spec["fx"]["blink"] and not NOBLINK}
    sx = sy = 0.0
    if tier >= 2 and fx["shake"]:
        sx, sy = lib.shake_offset(t, fx["shake"][0], fx["shake"][1])
    if tier == 0 or not sl.has_char:
        # tier 0, and the layer-split fallback: one rigid image (a failed split must not be shown as parallax)
        m = lib.affine_matrix(1.0 + zoom, tx + sx, ty + sy, sl.w, sl.h, pivot)
        out = _warp(sl.k2, m, w2, h2, True)
        return cv2.resize(out, (sl.w, sl.h), interpolation=cv2.INTER_AREA)

    def cam(gain: float) -> np.ndarray:  # layer reaction to the camera: nearer layers move more (gain = 1/z)
        return lib.affine_matrix(1.0 + zoom * gain, (tx + sx) * gain, (ty + sy) * gain, sl.w, sl.h, pivot)

    g = {k: 1.0 / v for k, v in sl.z.items()}
    bg = sl.bg2
    if tier >= 2 and fx["flicker"]:
        gain = 1.0 + fx["flicker"] * lib.smooth_noise(t, hash(sl.sid) % 7)
        bgf = bg.astype(np.float32) * (1.0 + (gain - 1.0) * sl.glow2[..., None])
        bg = bgf.clip(0, 255).astype(np.uint8)
    out = _warp(bg, cam(g["bg"]), w2, h2, True)
    particles = None
    if tier >= 2 and fx["particles"]:
        particles = np.asarray(lib_particles(fx["particles"], sl.w, sl.h, i, n).resize((w2, h2), Image.Resampling.BILINEAR))
        if not fx["front"]:
            out = _blend_rgba(out, particles)
    cm = cam(g["char"])
    if tier >= 2 and fx["breath"]:
        cm = lib.compose_affine(cm, _breath(sl, t))
    char = sl.char2
    if tier >= 2 and fx["blink"] and sl.face is not None:
        char = _blink(sl, char, t)
    mids = [(sl.z["char"], char, cm)]
    if sl.fg2 is not None:
        mids.append((sl.z["fg"], sl.fg2, cam(g["fg"])))
    for _, img, m in sorted(mids, key=lambda x: -x[0]):  # far to near
        out = _over(out, _warp(img, m, w2, h2, False))
    if particles is not None and fx["front"]:
        out = _blend_rgba(out, particles)
    return cv2.resize(out, (sl.w, sl.h), interpolation=cv2.INTER_AREA)


def _breath(sl: ShotLayers, t: float) -> np.ndarray:
    """Chest rise: +0.8% vertical scale about the feet plus a 1.2 px lateral sway, 0.3 Hz (18 breaths/min)."""
    sy = 1.0 + 0.008 * np.sin(2 * np.pi * 0.3 * t)
    return np.array([[1.0, 0.0, 1.2 * np.sin(2 * np.pi * 0.2 * t)], [0.0, sy, (1.0 - sy) * sl.feet[1]]], np.float32)


def lib_particles(kind: str, w: int, h: int, i: int, n: int) -> Image.Image:
    from echotales.pipeline.compositor.particles import render_particle_frame

    return render_particle_frame(kind, w, h, i, n, seed=1337)


def _blend_rgba(base: np.ndarray, rgba: np.ndarray) -> np.ndarray:
    a = rgba[..., 3:4].astype(np.float32) / 255.0
    return (rgba[..., :3].astype(np.float32) * a + base.astype(np.float32) * (1.0 - a)).clip(0, 255).astype(np.uint8)


NOBLINK = False  # set by `tiers --tiers 2nb`: tier 2 without the eye-band squash, which tore the face on 4/4 RI shots
BLINKS = (0.9, 2.1)  # blink start times (s); 0.25 s each, so 2 blinks in 3 s, ~ the human 15-20 per minute


def _blink(sl: ShotLayers, char2: np.ndarray, t: float) -> np.ndarray:
    """Eye-band vertical squash on the character layer during a blink; the face box comes from YOLO on the keyframe, and
    eyes are assumed at 33-55% of the face box height (anime proportion), so a profile or tilted head will smear."""
    b = 0.0
    for t0 in BLINKS:
        if t0 <= t < t0 + 0.25:
            b = 1.0 - abs((t - t0) / 0.125 - 1.0)  # triangle 0 -> 1 -> 0
    if b <= 0.0:
        return char2
    x0, y0, x1, y1 = sl.face
    fh, fw = y1 - y0, x1 - x0
    ex0, ex1 = round((x0 + 0.08 * fw) * 2), round((x1 - 0.08 * fw) * 2)
    ey0, ey1 = round((y0 + 0.33 * fh) * 2), round((y0 + 0.55 * fh) * 2)
    mx, my = lib.blink_squash_map(char2.shape[0], char2.shape[1], ey0, ey1, ex0, ex1, b)
    return cv2.remap(char2, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)


# --- encode, measure --------------------------------------------------------------------------------------


def encode_nvenc(frames: list[np.ndarray], path: Path, fps: int = FPS) -> float:
    """h264_nvenc via an ffmpeg stdin pipe (yuv420p, constant quality 19). Returns encode seconds."""
    path.parent.mkdir(parents=True, exist_ok=True)
    h, w = frames[0].shape[:2]
    t0 = time.time()
    p = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}",
                          "-r", str(fps), "-i", "-", "-c:v", "h264_nvenc", "-preset", "p5", "-rc", "vbr", "-cq", "19",
                          "-b:v", "0", "-pix_fmt", "yuv420p", str(path)], stdin=subprocess.PIPE)
    assert p.stdin is not None
    for f in frames:
        p.stdin.write(np.ascontiguousarray(f).tobytes())
    p.stdin.close()
    if p.wait() != 0:
        raise RuntimeError("ffmpeg nvenc failed")
    return time.time() - t0


def read_frames(path: Path) -> list[np.ndarray]:
    cap = cv2.VideoCapture(str(path))
    out = []
    while True:
        ok, f = cap.read()
        if not ok:
            break
        out.append(cv2.cvtColor(f, cv2.COLOR_BGR2RGB))
    cap.release()
    return out


def ccip_track(frames: list[np.ndarray], key_emb: np.ndarray | None, key_face: tuple[int, int, int, int] | None, tmp: Path,
               k: int = 5) -> dict[str, Any]:
    """CCIP similarity of the face in k sampled frames to the keyframe face (1.0 = identical). Detection failures are
    counted, not skipped silently: n_detected/n_sampled is the denominator."""
    if key_emb is None or key_face is None:
        return {"n_sampled": 0, "n_detected": 0, "sim_mean": None, "sim_min": None, "note": "no keyframe face (N/A)"}
    sims = []
    idx = lib.sample_indices(len(frames), k)
    kc = ((key_face[0] + key_face[2]) / 2.0, (key_face[1] + key_face[3]) / 2.0)
    for j in idx:
        Image.fromarray(frames[j]).save(tmp)
        fbs = [fb for fb in detect_faces(tmp) if fb.detected]
        if not fbs:
            continue
        fb = min(fbs, key=lambda b: abs((b.raw_box[0] + b.raw_box[2]) / 2 - kc[0]) + abs((b.raw_box[1] + b.raw_box[3]) / 2 - kc[1]))
        sims.append(ccip_sim(key_emb, embed_ccip(fb.crop)))
    return {"n_sampled": len(idx), "n_detected": len(sims), "sim_mean": round(float(np.mean(sims)), 4) if sims else None,
            "sim_min": round(float(np.min(sims)), 4) if sims else None}


def key_face_emb(sl: ShotLayers) -> tuple[np.ndarray | None, tuple[int, int, int, int] | None]:
    fbs = [fb for fb in detect_faces(sl.d / "K.png") if fb.detected]
    if not fbs:
        return None, None
    fb = max(fbs, key=lambda b: (b.raw_box[2] - b.raw_box[0]) * (b.raw_box[3] - b.raw_box[1]))
    return embed_ccip(fb.crop), fb.raw_box


def cmd_tiers(a: argparse.Namespace) -> None:
    res_path = SCR / "tiers_results.json"
    res: dict[str, Any] = json.loads(res_path.read_text()) if res_path.exists() else {}
    global NOBLINK
    tiers = a.tiers.split(",")
    n = round(DUR * FPS)
    tmp = SCR / "tmp_frame.png"
    for sid in (a.shots.split(",") if a.shots else SHOTS):
        sl = ShotLayers(sid)
        emb, kface = key_face_emb(sl)
        for tname in tiers:
            NOBLINK = tname == "2nb"
            tier = 2 if tname == "2nb" else int(tname)
            outp = SCR / "clips" / f"{sid}_t{tname}.mp4"
            with VramSampler() as vs:
                t0 = time.time()
                frames = [render_frame(sl, tier, i, n) for i in range(n)]
                synth = time.time() - t0
                enc = encode_nvenc(frames, outp)
            dec = read_frames(outp)
            rec = {"shot": sid, "tier": tier, "variant": tname, "frames": n, "fps": FPS, "dur_s": DUR,
                   "synth_s": round(synth, 2), "encode_s": round(enc, 2),
                   "time_per_video_s": round((synth + enc) / DUR, 2),
                   "peak_vram_gib_over_base": vs.peak_gib_over_base, "decoded_frames": len(dec),
                   "layer_split_used": bool(sl.has_char and tier > 0), "z": sl.z, "z_measured_ordered": sl.z_measured_ordered,
                   "flicker": lib.flicker_metrics(dec), "ccip": ccip_track(dec, emb, kface, tmp)}
            res[f"{sid}_t{tname}"] = rec
            res_path.write_text(json.dumps(res, indent=1))
            log({"label": f"f tier{tname} {sid}", **{k: rec[k] for k in ("synth_s", "encode_s", "time_per_video_s", "peak_vram_gib_over_base")}})
    print("[tiers] done", len(res), "records", flush=True)


HERO = {  # tier 3 shots: (width, height) multiples of 32 near the shot's own size, and a motion-only prompt
    "ri_a": ((640, 736), "A young man in a grey robe stands by a rain-soaked window at night, rain falling outside, his long black "
                         "hair and robe move slightly in the draught, he turns his head a little toward the camera, slow camera push-in."),
    "lotm_c": ((768, 448), "A young man in a pale shirt reaches out in a dim Victorian room lit by a blood-red moon and a candle, "
                           "the candle flame flickers, smoke drifts, slow camera push-in."),
}
LTX_FRAMES = 49  # 8k+1 as the worker demands; 49 / 24 fps = 2.04 s


def cmd_ltx(_: argparse.Namespace) -> None:
    """Tier 3: LTX-Video 2B 0.9.8 distilled I2V through the repo's own worker, using the main interpreter because the
    expected .venv-video does not exist (measured: ls .venv-video fails). A worker failure is recorded, not hidden."""
    import os
    import sys

    d = SCR / "ltx"
    d.mkdir(parents=True, exist_ok=True)
    clips = []
    for sid, ((w, h), prompt) in HERO.items():
        k = Image.open(SCR / "layers" / sid / "K.png").convert("RGB").resize((w, h), Image.Resampling.LANCZOS)
        k.save(d / f"{sid}_start.png")
        clips.append({"id": sid, "start_image": str(d / f"{sid}_start.png"), "frames": LTX_FRAMES, "fps": FPS, "width": w,
                      "height": h, "seed": 4242, "output": str(d / f"{sid}_t3.mp4"), "prompt": prompt})
    job = {"version": 1, "mode": "batched", "embed_cache_dir": str(d / "embeds"), "clips": clips}
    (d / "job.json").write_text(json.dumps(job, indent=1))
    worker = ROOT / "packages/pipeline/src/echotales/pipeline/video/ltx_worker.py"
    env = {**os.environ, "PYTHONPATH": str(SCR / "pylib"), "IMAGEIO_FFMPEG_EXE": "/usr/bin/ffmpeg"}
    with VramSampler() as vs:
        t0 = time.time()
        r = subprocess.run([sys.executable, str(worker), "--job", str(d / "job.json"), "--result", str(d / "result.json")],
                           env=env, capture_output=True, text=True, timeout=3000)
        wall = time.time() - t0
    (d / "stdout.txt").write_text(r.stdout[-6000:] + "\n---STDERR---\n" + r.stderr[-6000:])
    res = json.loads((d / "result.json").read_text()) if (d / "result.json").exists() else {"ok": False, "error": "no result file"}
    rec: dict[str, Any] = {"rc": r.returncode, "wall_s": round(wall, 1), "peak_vram_gib_over_base_smi": vs.peak_gib_over_base,
                           "worker_ok": res.get("ok"), "worker_error": res.get("error"), "worker_clips": res.get("clips"),
                           "worker_stages": res.get("stages")}
    log({"label": "f tier3 ltx", **{k: rec[k] for k in ("rc", "wall_s", "worker_ok", "worker_error")}})
    (d / "ltx_record.json").write_text(json.dumps(rec, indent=1, default=str))
    out = SCR / "tiers_results.json"
    allr = json.loads(out.read_text())
    tmp = SCR / "tmp_frame.png"
    for sid in HERO:
        mp = d / f"{sid}_t3.mp4"
        if not mp.exists():
            allr[f"{sid}_t3"] = {"shot": sid, "tier": 3, "not_run": res.get("error") or r.stderr[-300:]}
            continue
        sl = ShotLayers(sid)
        emb, kface = key_face_emb(sl)
        dec = read_frames(mp)
        wc = next((c for c in rec["worker_clips"] or [] if c["id"] == sid), {})
        allr[f"{sid}_t3"] = {"shot": sid, "tier": 3, "frames": len(dec), "dur_s": round(len(dec) / FPS, 2),
                             "worker_seconds": wc.get("seconds"), "worker_peak_vram_gb": wc.get("peak_vram_gb"),
                             "time_per_video_s": round(wall / (len(HERO) * len(dec) / FPS), 1),
                             "flicker": lib.flicker_metrics(dec), "ccip": ccip_track(dec, emb, kface, tmp)}
    out.write_text(json.dumps(allr, indent=1))
    print("[ltx] done", flush=True)


MIX = {  # per shot tier chosen from the measured table and my reading of stills (see F_motion_ladder.md)
    "ri": [("ri_a", 3), ("ri_b", 2), ("ri_c", 1), ("ri_d", 2)],
    "lotm": [("lotm_a", 0), ("lotm_b", 1), ("lotm_c", 3), ("lotm_d", 1)],
}


def clip_path(sid: str, tier: int) -> Path:
    if tier == 3:
        return SCR / "ltx" / f"{sid}_t3.mp4"
    return SCR / "clips" / f"{sid}_t{'2nb' if tier == 2 else tier}.mp4"


def cmd_assemble(_: argparse.Namespace) -> None:
    """Concatenate the chosen tier of every shot (re-scaled to the scene size, NVENC) into one video per scene."""
    for scene, shots in MIX.items():
        w, h = SHOTS[shots[0][0]]["out"]
        ins: list[str] = []
        for sid, tier in shots:
            ins += ["-i", str(clip_path(sid, tier))]
        fc = "".join(f"[{i}:v]scale={w}:{h}:flags=lanczos,setsar=1,fps={FPS}[v{i}];" for i in range(len(shots)))
        fc += "".join(f"[v{i}]" for i in range(len(shots))) + f"concat=n={len(shots)}:v=1:a=0[o]"
        out = OUT / ("F_scene3_motion.mp4" if scene == "ri" else "F_lotm_motion.mp4")
        t0 = time.time()
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *ins, "-filter_complex", fc, "-map", "[o]", "-c:v", "h264_nvenc",
                        "-preset", "p5", "-rc", "vbr", "-cq", "19", "-b:v", "0", "-pix_fmt", "yuv420p", str(out)], check=True)
        log({"label": f"f assemble {scene}", "seconds": round(time.time() - t0, 1), "bytes": out.stat().st_size,
             "mix": [f"{s}:t{t}" for s, t in shots]})


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("layers").set_defaults(fn=cmd_layers)
    p = sub.add_parser("tiers")
    p.add_argument("--tiers", default="0,1,2")
    p.add_argument("--shots", default="")
    p.set_defaults(fn=cmd_tiers)
    sub.add_parser("ltx").set_defaults(fn=cmd_ltx)
    sub.add_parser("assemble").set_defaults(fn=cmd_assemble)
    a = ap.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
