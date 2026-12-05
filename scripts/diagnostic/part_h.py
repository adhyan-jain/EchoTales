"""Part H: manhwa to anime on Pepper&Carrot (diagnostic only; edits nothing in packages/).

Source art: Pepper&Carrot by David Revoy (www.peppercarrot.com), CC BY 4.0
(https://creativecommons.org/licenses/by/4.0/). Images stay under data/scratch/diagnostic/H* (gitignored); only notes
and JSON are committed.

Steps, run in order (each appends to data/diagnostic/H_run_log.jsonl with wall time and VRAM):
  panels   crop the detected panels of the 8 story pages (CPU)
  textrm   mask balloons / SFX from the OCR boxes and remove them with LaMa on the GPU
  ccip     anime face detection + CCIP embeddings on every panel, cluster, report purity
  outpaint extend the clean panels of the chosen shots to 16:9 with the frozen Z-Image inpaint
  layers   alpha / depth / clean plate per shot (reuses part_f.cmd_layers via a redirected SHOTS and SCR)
  motion   tier 0/1/2 clips per shot (reuses part_f.render_frame), tier 3 LTX for hero shots
  voice    Chatterbox lines from the OCR text, designed voices by DSP, WER with whisper-base.en
  mix      assemble data/diagnostic/H_clip.mp4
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

from scripts.diagnostic import part_h_lib as lib
from scripts.diagnostic.common import OUT, ROOT

SRC = ROOT / "data" / "scratch" / "diagnostic" / "H_src"
SCR = ROOT / "data" / "scratch" / "diagnostic" / "H"
PREP = OUT / "H_prep" / "h_prep.json"
RUN_LOG = OUT / "H_run_log.jsonl"
LAMA = ROOT / "data" / "models" / "lama" / "big-lama.pt"
CREDIT = "Pepper&Carrot by David Revoy (www.peppercarrot.com), CC BY 4.0"
W16, H16 = 1024, 576


def log(rec: dict[str, Any]) -> None:
    RUN_LOG.parent.mkdir(parents=True, exist_ok=True)
    rec = {**rec, "t": time.strftime("%Y-%m-%d %H:%M:%S")}
    with RUN_LOG.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec) + "\n")
    print("[log]", rec, flush=True)


class VramSampler:
    """nvidia-smi memory.used sampled in a thread: covers torch and subprocess work alike (peak minus baseline)."""

    def __init__(self) -> None:
        self.base = self._read()
        self.peak = self.base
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
            self._stop.wait(0.2)

    def __enter__(self) -> VramSampler:
        self._t.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._stop.set()
        self._t.join()

    @property
    def peak_gib(self) -> float:
        return round(self.peak / 1024, 2)

    @property
    def over_base_gib(self) -> float:
        return round(max(0, self.peak - self.base) / 1024, 2)


def prep() -> dict[str, Any]:
    return json.loads(PREP.read_text(encoding="utf-8"))


def panel_key(page: str, i: int) -> str:
    return f"{page.split('_')[-1].replace('.jpg', '')}_p{i}"  # E01P01_p0


def cmd_panels(_: argparse.Namespace) -> None:
    d = prep()
    out = SCR / "panels"
    out.mkdir(parents=True, exist_ok=True)
    n = 0
    t0 = time.time()
    index: dict[str, Any] = {}
    for p in d["pages"]:
        if p["page"] not in d["selected_pages"]:
            continue
        img = np.asarray(Image.open(SRC / p["page"]).convert("RGB"))
        for pan in p["panels"]:
            x0, y0, x1, y1 = pan["box"]
            key = panel_key(p["page"], pan["order"])
            Image.fromarray(img[y0:y1, x0:x1]).save(out / f"{key}.png")
            bub = []
            for b in p["bubbles"]:
                if b["panel"] == pan["order"]:
                    bx = b["box"]
                    bub.append({**b, "box_local": [max(0, bx[0] - x0), max(0, bx[1] - y0), min(x1 - x0, bx[2] - x0), min(y1 - y0, bx[3] - y0)]})
            index[key] = {"page": p["page"], "size": [x1 - x0, y1 - y0], "bubbles": bub}
            n += 1
    (SCR / "panel_index.json").write_text(json.dumps(index, indent=1, ensure_ascii=False), encoding="utf-8")
    log({"label": "h panels crop", "seconds": round(time.time() - t0, 2), "n_panels": n})
    # contact sheet for the eyeball pass
    keys = sorted(index)
    th = [Image.open(out / f"{k}.png").convert("RGB") for k in keys]
    cell_w, cell_h, cols = 360, 220, 4
    rows = (len(keys) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * cell_w, rows * (cell_h + 16)), "white")
    from PIL import ImageDraw

    dr = ImageDraw.Draw(sheet)
    for i, (k, im) in enumerate(zip(keys, th, strict=True)):
        im = im.copy()
        im.thumbnail((cell_w - 4, cell_h - 4))
        x, y = (i % cols) * cell_w, (i // cols) * (cell_h + 16)
        sheet.paste(im, (x + 2, y + 16))
        dr.text((x + 4, y + 2), k, fill="black")
    sheet.save(SCR / "panels_sheet.jpg", quality=80)


def removable(text: str) -> bool:
    """Text worth removing: 3+ letters. Digits and 1-2 letter marks are in-scene (broom tag 18, mailbox 33), not lettering."""
    return sum(c.isalpha() for c in text) >= 3


def lama_inpaint(model: Any, img: np.ndarray, mask: np.ndarray) -> np.ndarray:
    """big-lama TorchScript on the GPU: image [0,1] and binary mask, padded to a multiple of 8 (reflect)."""
    import torch
    import torch.nn.functional as tnf

    h, w = img.shape[:2]
    ph, pw = (-h) % 8, (-w) % 8
    x = torch.from_numpy(img).permute(2, 0, 1)[None].float().cuda() / 255.0
    m = torch.from_numpy((mask > 127).astype(np.float32))[None, None].cuda()
    x, m = tnf.pad(x, (0, pw, 0, ph), mode="reflect"), tnf.pad(m, (0, pw, 0, ph), mode="reflect")
    with torch.no_grad():
        y = model(x, m)
    return (y[0, :, :h, :w].permute(1, 2, 0).clamp(0, 1).cpu().numpy() * 255).astype(np.uint8)


def cmd_textrm(_: argparse.Namespace) -> None:
    import torch

    index = json.loads((SCR / "panel_index.json").read_text(encoding="utf-8"))
    outd = SCR / "clean"
    outd.mkdir(exist_ok=True)
    (SCR / "masks").mkdir(exist_ok=True)
    model = torch.jit.load(str(LAMA), map_location="cuda").eval()
    n_params = sum(p.numel() for p in model.parameters())
    res: dict[str, Any] = {}
    torch.cuda.reset_peak_memory_stats()
    t0 = time.time()
    with VramSampler() as vs:
        for key in sorted(index):
            img = np.asarray(Image.open(SCR / "panels" / f"{key}.png").convert("RGB"))
            boxes = [tuple(b["box_local"]) for b in index[key]["bubbles"] if removable(b["text"])]
            texts = [b["text"] for b in index[key]["bubbles"] if removable(b["text"])]
            if not boxes:
                Image.fromarray(img).save(outd / f"{key}.png")
                res[key] = {"n_boxes": 0}
                continue
            mask, kinds = lib.text_mask(img, boxes)
            Image.fromarray(mask).save(SCR / "masks" / f"{key}.png")
            t1 = time.time()
            out = lama_inpaint(model, img, mask)
            torch.cuda.synchronize()
            Image.fromarray(out).save(outd / f"{key}.png")
            res[key] = {"n_boxes": len(boxes), "texts": texts, "balloon": kinds, "mask_frac": round(float((mask > 0).mean()), 4),
                        "lama_s": round(time.time() - t1, 3)}
    wall = time.time() - t0
    # residual check: OCR again on the cleaned panels
    from scripts.diagnostic.h_panels import _ocr_engine, ocr_lines

    eng = _ocr_engine()
    for key, r in res.items():
        if not r["n_boxes"]:
            continue
        lines = ocr_lines(eng, cv2.cvtColor(np.asarray(Image.open(outd / f"{key}.png").convert("RGB")), cv2.COLOR_RGB2BGR))
        r["residual_ocr"] = [ln["text"] for ln in lines if removable(ln["text"]) and ln["conf"] >= 0.5]
    (SCR / "textrm_results.json").write_text(json.dumps(res, indent=1, ensure_ascii=False), encoding="utf-8")
    nb = sum(r["n_boxes"] for r in res.values())
    log({"label": "h textrm lama", "seconds": round(wall, 1), "n_panels_with_text": sum(1 for r in res.values() if r["n_boxes"]),
         "n_boxes": nb, "n_balloon": sum(sum(r.get("balloon", [])) for r in res.values()),
         "peak_torch_alloc_gib": round(torch.cuda.max_memory_allocated() / 2**30, 2), "peak_smi_gib": vs.peak_gib,
         "smi_over_base_gib": vs.over_base_gib, "lama_params_m": round(n_params / 1e6, 1),
         "panels_with_residual_text": sum(1 for r in res.values() if r.get("residual_ocr"))})


def cmd_faces(_: argparse.Namespace) -> None:
    """Anime YOLO face detection + CCIP embedding on every panel (CPU onnx, so VRAM is 0 by construction). Writes a
    numbered crop sheet so the faces can be labelled by eye before `cluster` scores them."""
    from PIL import ImageDraw

    from scripts.ceiling.ccip_utils import detect_faces, embed_ccip

    index = json.loads((SCR / "panel_index.json").read_text(encoding="utf-8"))
    (SCR / "faces").mkdir(exist_ok=True)
    faces: list[dict[str, Any]] = []
    embs = []
    t0 = time.time()
    for key in sorted(index):
        for fb in detect_faces(SCR / "panels" / f"{key}.png"):
            faces.append({"id": len(faces), "panel": key, "conf": round(fb.confidence, 3), "box": list(fb.raw_box),
                          "size": [fb.crop.width, fb.crop.height]})
            embs.append(embed_ccip(fb.crop))
            fb.crop.save(SCR / "faces" / f"f{len(faces) - 1:02d}.png")
    np.save(SCR / "face_embs.npy", np.stack(embs) if embs else np.zeros((0, 768), np.float32))
    (SCR / "faces.json").write_text(json.dumps(faces, indent=1), encoding="utf-8")
    cell, cols = 150, 8
    rows = (len(faces) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * cell, rows * (cell + 14)), "white")
    dr = ImageDraw.Draw(sheet)
    for f in faces:
        im = Image.open(SCR / "faces" / f"f{f['id']:02d}.png").convert("RGB")
        im.thumbnail((cell - 4, cell - 4))
        x, y = (f["id"] % cols) * cell, (f["id"] // cols) * (cell + 14)
        sheet.paste(im, (x + 2, y + 14))
        dr.text((x + 3, y + 1), f"{f['id']} {f['panel'][3:]} {f['conf']}", fill="black")
    sheet.save(SCR / "faces_sheet.jpg", quality=85)
    per = {k: sum(1 for f in faces if f["panel"] == k) for k in sorted(index)}
    log({"label": "h faces detect+embed", "seconds": round(time.time() - t0, 1), "n_panels": len(index),
         "n_faces": len(faces), "panels_with_face": sum(1 for v in per.values() if v), "per_panel": per})


# Eyeball labels for the 16 detected faces (faces_sheet.jpg), keyed by face id. Labels are mine, not a gold set.
FACE_LABELS = {0: "pepper", 1: "pepper", 2: "pepper", 3: "pepper", 4: "pepper", 5: "pepper", 6: "bg_witch", 7: "pepper",
               8: "pepper", 9: "carrot", 10: "dream_cat", 11: "carrot", 12: "white_fluffy", 13: "white_thin", 14: "carrot",
               15: "pepper"}
# Faces a viewer can see in the 21 panels, counted by eye per label (not only what the detector found).
VISIBLE_FACES = {"pepper": 9, "bg_witch": 1, "cats_incl_dream_cats": 32}
THRESHOLDS = (0.10, 0.15, 0.178, 0.25, 0.35, 0.50)


def cmd_cluster(_: argparse.Namespace) -> None:
    from scripts.ceiling.ccip_utils import ccip_sim

    faces = json.loads((SCR / "faces.json").read_text(encoding="utf-8"))
    embs = np.load(SCR / "face_embs.npy")
    n = len(faces)
    labels = [FACE_LABELS[f["id"]] for f in faces]
    dist = np.zeros((n, n))
    for i in range(n):
        for j in range(i + 1, n):
            dist[i, j] = dist[j, i] = 1.0 - ccip_sim(embs[i], embs[j])
    same = [dist[i, j] for i in range(n) for j in range(i + 1, n) if labels[i] == labels[j]]
    diff = [dist[i, j] for i in range(n) for j in range(i + 1, n) if labels[i] != labels[j]]
    pep = [dist[i, j] for i in range(n) for j in range(i + 1, n) if labels[i] == labels[j] == "pepper"]
    rows = []
    for thr in THRESHOLDS:
        cl = lib.cluster_by_distance(dist, thr)
        ok, tot = lib.purity(labels, cl)
        pok, ptot = lib.pairwise_agreement(labels, cl)
        pep_cl = {cl[i] for i in range(n) if labels[i] == "pepper"}
        rows.append({"thr": thr, "n_clusters": len(set(cl)), "purity": [ok, tot], "pair_agree": [pok, ptot],
                     "pepper_split_into": len(pep_cl)})
    out = {"n_faces": n, "labels": labels, "same_label_dist": [round(float(np.min(same)), 3), round(float(np.median(same)), 3), round(float(np.max(same)), 3), len(same)],
           "diff_label_dist": [round(float(np.min(diff)), 3), round(float(np.median(diff)), 3), round(float(np.max(diff)), 3), len(diff)],
           "pepper_pair_dist": [round(float(np.min(pep)), 3), round(float(np.median(pep)), 3), round(float(np.max(pep)), 3), len(pep)],
           "sweep": rows, "visible_faces_by_eye": VISIBLE_FACES, "detected": n}
    (SCR / "cluster_results.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    log({"label": "h ccip cluster", **out})


KITCHEN = "Dark moody teal-green digital painting of a witch's stone kitchen, "
FAIRY = "Soft warm watercolour and ink storybook illustration of a cosy witch's cottage, "
# One entry per shot of the clip. `line` is the OCR text of the panel's balloon (E01P03 'Happy?!' was OCR'd as
# 'ichddoh' and is read by eye, flagged in the notes); None means no dialogue. `outp` extends the panel to 16:9 and
# `plate` paints the empty background for the layer split. Both are hand-written scene prompts.
SHOTS_H: dict[str, dict[str, Any]] = {
    "h01": dict(panel="E01P01_p0", line="...and the last touch.", who="pepper", tier=1,
                outp=KITCHEN + "a round arched window glowing pale green, shelves of jars, a bubbling cauldron over a fire.",
                plate=KITCHEN + "an empty kitchen, a round glowing window, shelves of jars, a cauldron on a fire, nobody present.",
                fx=dict(particles="embers", front=True, flicker=0.15, blink=False, breath=True, shake=None)),
    "h02": dict(panel="E01P01_p1", line="...mmm probably not strong enough.", who="pepper", tier=1,
                outp=KITCHEN + "a round arched window glowing pale green, shelves of jars, a cauldron.",
                plate=KITCHEN + "an empty kitchen, a round glowing window, shelves of jars, a cauldron, nobody present.",
                fx=dict(particles="embers", front=True, flicker=0.15, blink=False, breath=True, shake=None)),
    "h03": dict(panel="E01P02_p0", line="ha... perfect.", who="pepper", tier=3,
                outp=KITCHEN + "a cauldron erupting with bright yellow magical light and sparkles, shelves of jars.",
                plate=KITCHEN + "an empty kitchen, a cauldron glowing with bright yellow light, nobody present.",
                fx=dict(particles="embers", front=True, flicker=0.2, blink=False, breath=True, shake=None)),
    "h04": dict(panel="E01P02_p1", line="NO! Don't even think about it.", who="pepper", tier=1,
                outp=KITCHEN + "a cauldron under a yellow glowing broom, shelves of jars, stone wall.",
                plate=KITCHEN + "an empty kitchen, a cauldron with a glowing yellow broom across it, nobody present.",
                fx=dict(particles="embers", front=True, flicker=0.15, blink=False, breath=True, shake=None)),
    "h05": dict(panel="E01P02_p2", line=None, who=None, tier=1,
                outp=KITCHEN + "a cauldron with a glowing yellow broom across it, a round window, shelves of jars.",
                plate=KITCHEN + "an empty kitchen, a round window, a cauldron with a glowing yellow broom, nobody present.",
                fx=dict(particles="embers", front=True, flicker=0.15, blink=False, breath=False, shake=None)),
    "h06": dict(panel="E01P03_p0", line="Happy?!", who="pepper", tier=1,
                outp="Deep blue night sky with stars, a crescent moon, soft clouds below, a chequered race flag on a pole, tiny witches on brooms far away.",
                plate="Deep blue night sky with stars and soft clouds, a crescent moon, an empty sky, nobody present.",
                fx=dict(particles=None, front=False, flicker=0.0, blink=False, breath=True, shake=None)),
    "h07": dict(panel="E02P01_p1", line=None, who=None, tier=1,
                outp=FAIRY + "an alchemy workshop with bubbling pots, a big arched sunlit window, wooden crates of bottles.",
                plate=FAIRY + "an empty alchemy workshop, bubbling pots, a sunlit arched window, wooden crates, nobody present.",
                fx=dict(particles=None, front=False, flicker=0.0, blink=False, breath=True, shake=None)),
    "h08": dict(panel="E02P03_p0", line=None, who=None, tier=1,
                outp=FAIRY + "a worn grey stone step and a stained plaster wall, small coloured potion bottles on the floor.",
                plate=FAIRY + "an empty worn stone step and a stained plaster wall, nobody present.",
                fx=dict(particles=None, front=False, flicker=0.0, blink=False, breath=True, shake=None)),
    "h09": dict(panel="E02P04_p0", line=None, who=None, tier=1,
                outp=FAIRY + "a large arched window with warm yellow light, four cats holding potion flasks.",
                plate=FAIRY + "an empty room with a large arched window with warm yellow light, nobody present.",
                fx=dict(particles=None, front=False, flicker=0.0, blink=False, breath=True, shake=None)),
    "h10": dict(panel="E02P04_p2", line=None, who=None, tier=1,
                outp=FAIRY + "a large arched window with warm yellow light, four cats drinking potions.",
                plate=FAIRY + "an empty room with a large arched window with warm yellow light, nobody present.",
                fx=dict(particles=None, front=False, flicker=0.0, blink=False, breath=True, shake=None)),
    "h11": dict(panel="E02P05_p0", line=None, who=None, tier=1,
                outp=FAIRY + "a wooden bathtub full of colourful foam in front of an arched window, brick wall, steam.",
                plate=FAIRY + "an empty wooden bathtub with foam in front of an arched window, brick wall, nobody present.",
                fx=dict(particles=None, front=False, flicker=0.0, blink=False, breath=True, shake=None)),
    "h12": dict(panel="E02P02_p2", line=None, who=None, tier=1,
                outp="Bright rainbow light rays of yellow, orange, blue and violet with small glowing symbols, over a grey stone floor.",
                plate="Bright rainbow light rays of yellow, orange, blue and violet with small glowing symbols, over a grey stone floor, empty, nobody present.",
                fx=dict(particles=None, front=False, flicker=0.0, blink=False, breath=True, shake=None)),
}


def cmd_outpaint(_: argparse.Namespace) -> None:
    """Extend each shot's cleaned panel to 1024x576 with the frozen Z-Image inpaint (part_f.inpaint_plates, strength
    0.98) and keep the source pixels outside the seam. Baseline is the blurred edge-replicate canvas, no model."""
    from scripts.diagnostic import part_f

    outd = SCR / "outpaint"
    jobs, meta = [], {}
    for i, (sid, sh) in enumerate(SHOTS_H.items()):
        d = outd / sid
        d.mkdir(parents=True, exist_ok=True)
        img = np.asarray(Image.open(SCR / "clean" / f"{sh['panel']}.png").convert("RGB"))
        canvas, mask, placed = lib.outpaint_canvas(img, W16, H16)
        Image.fromarray(canvas).save(d / "blur.png")
        Image.fromarray(canvas).save(d / "init.png")
        Image.fromarray(cv2.GaussianBlur(mask, (0, 0), 3)).save(d / "mask.png")
        meta[sid] = {"panel": sh["panel"], "src": [img.shape[1], img.shape[0]], "placed": list(placed),
                     "new_area_frac": lib.new_area_fraction(placed, W16, H16)}
        if meta[sid]["new_area_frac"] > 0:
            jobs.append(dict(src=d / "init.png", mask=d / "mask.png", out=d / "raw.png", prompt=sh["outp"], seed=33000 + 41 * i))
    t0 = time.time()
    with VramSampler() as vs:
        part_f.RUN_LOG = RUN_LOG
        part_f.gpu_step("h outpaint zimage", part_f.inpaint_plates, jobs)
    for sid in meta:
        d = outd / sid
        init = np.asarray(Image.open(d / "init.png").convert("RGB"))
        if (d / "raw.png").exists():
            raw = np.asarray(Image.open(d / "raw.png").convert("RGB")).astype(np.float32)
            keep = (np.asarray(Image.open(d / "mask.png"), dtype=np.float32) / 255.0)[..., None]
            out = (raw * keep + init.astype(np.float32) * (1 - keep)).clip(0, 255).astype(np.uint8)
        else:
            out = init
        Image.fromarray(out).save(d / "out.png")
    (SCR / "outpaint_meta.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    log({"label": "h outpaint total", "seconds": round(time.time() - t0, 1), "n_shots": len(meta), "n_needing_outpaint": len(jobs),
         "smi_over_base_gib": vs.over_base_gib, "peak_smi_gib": vs.peak_gib,
         "new_area": {k: v["new_area_frac"] for k, v in meta.items()}})


# (shot, speaker, text, exaggeration). Pepper's five lines are the OCR'd balloons. E02 has no dialogue, so Carrot's two
# lines are the panel's own lettering ("Glup Glup Glup", "Mmm") read in a voice designed by DSP; that is a stand-in for a
# cat voice, not a transcription of speech, and the notes say so.
VOICE_LINES = [
    ("h01", "pepper", "...and the last touch.", 0.55),
    ("h02", "pepper", "...mmm probably not strong enough.", 0.45),
    ("h03", "pepper", "ha... perfect.", 0.6),
    ("h04", "pepper", "NO! Don't even think about it.", 0.9),
    ("h06", "pepper", "Happy?!", 0.7),
    ("h08", "carrot", "Glup, glup, glup.", 0.5),
    ("h10", "carrot", "Mmm.", 0.5),
]
CARROT_SEMITONES = 5.0


def f0_median(path: Path) -> float | None:
    import librosa

    y, sr = librosa.load(str(path), sr=16000)
    f0, voiced, _ = librosa.pyin(y, fmin=70, fmax=600, sr=sr)
    v = f0[voiced & ~np.isnan(f0)]
    return round(float(np.median(v)), 1) if len(v) >= 5 else None


def cmd_voice(_: argparse.Namespace) -> None:
    import gc

    import librosa
    import soundfile as sf
    import torch
    from echotales.pipeline.voice.engine import ChatterboxEngine, SynthesisRequest, release_engine

    ad = SCR / "audio"
    ad.mkdir(exist_ok=True)
    eng = ChatterboxEngine()
    recs: list[dict[str, Any]] = []
    torch.cuda.reset_peak_memory_stats()
    with VramSampler() as vs:
        t_load0 = time.time()
        eng._ensure_model()
        load_s = time.time() - t_load0
        t0 = time.time()
        for sid, who, text, exag in VOICE_LINES:
            raw = ad / f"{sid}_raw.wav"
            t1 = time.time()
            eng.synthesize(SynthesisRequest(text=text, out_path=raw, exaggeration=exag, cfg_weight=0.5))
            y, sr = sf.read(str(raw))
            if who == "carrot":
                y = librosa.effects.pitch_shift(y.astype(np.float32), sr=sr, n_steps=CARROT_SEMITONES)
            sf.write(str(ad / f"{sid}.wav"), y, sr, subtype="PCM_16")
            recs.append({"shot": sid, "who": who, "text": text, "exaggeration": exag, "synth_s": round(time.time() - t1, 2),
                         "dur_s": round(len(y) / sr, 2)})
        synth = time.time() - t0
        release_engine(eng)
    gc.collect()
    torch.cuda.empty_cache()
    from transformers import pipeline

    t2 = time.time()
    asr = pipeline("automatic-speech-recognition", model="openai/whisper-base.en", device=0)
    edits = words = 0
    for r in recs:
        y, sr = sf.read(str(ad / f"{r['shot']}.wav"))
        y16 = librosa.resample(y.astype(np.float32), orig_sr=sr, target_sr=16000)
        r["asr"] = asr({"raw": y16, "sampling_rate": 16000})["text"].strip()
        e, n = lib.wer(r["text"], r["asr"])
        r["wer_edits"], r["wer_ref_words"] = e, n
        r["f0_median_hz"] = f0_median(ad / f"{r['shot']}.wav")
        if r["who"] == "pepper":
            edits += e
            words += n
    asr_s = time.time() - t2
    pep = [r["f0_median_hz"] for r in recs if r["who"] == "pepper" and r["f0_median_hz"]]
    car = [r["f0_median_hz"] for r in recs if r["who"] == "carrot" and r["f0_median_hz"]]
    (SCR / "voice_results.json").write_text(json.dumps(recs, indent=1, ensure_ascii=False), encoding="utf-8")
    log({"label": "h voice chatterbox", "model_load_s": round(load_s, 1), "synth_s": round(synth, 1), "n_lines": len(recs),
         "audio_s": round(sum(r["dur_s"] for r in recs), 2), "rtf": round(synth / sum(r["dur_s"] for r in recs), 2),
         "peak_smi_gib": vs.peak_gib, "smi_over_base_gib": vs.over_base_gib,
         "torch_peak_gib": round(torch.cuda.max_memory_allocated() / 2**30, 2), "asr_s": round(asr_s, 1),
         "pepper_wer": [edits, words], "pepper_f0_hz": pep, "carrot_f0_hz": car,
         "lines_with_f0": [len(pep) + len(car), len(recs)], "carrot_shift_semitones": CARROT_SEMITONES})


def bind_part_f() -> Any:
    """Point the F ladder's module globals at Part H's shots and scratch dir instead of copying 600 lines of it. Why: F's
    layer split, tier renderers and LTX driver are exactly what H needs, and they only read these globals at call time."""
    from scripts.diagnostic import part_f as pf

    pf.SCR, pf.RUN_LOG = SCR, RUN_LOG
    pf.SHOTS = {sid: dict(scene="h", src=SCR / "outpaint" / sid / "out.png", out=(lib_w16, lib_h16), y_bias=0.5,
                          drift=1.0 if i % 2 == 0 else -1.0, plate=sh["plate"], fx=sh["fx"])
                for i, (sid, sh) in enumerate(SHOTS_H.items())}
    pf.HERO = {sid: ((768, 448), LTX_PROMPT[sid]) for sid in LTX_PROMPT}
    for name in ("pylib",):  # LTX worker deps and weights live in F's scratch; link rather than download again
        if not (SCR / name).exists():
            (SCR / name).symlink_to(ROOT / "data" / "scratch" / "diagnostic" / "F" / name)
    if not (SCR / "tiers_results.json").exists():
        (SCR / "tiers_results.json").write_text("{}")
    return pf


lib_w16, lib_h16 = W16, H16
LTX_PROMPT = {"h03": "A young witch in an orange hat stands beside a black cauldron in a dark stone kitchen, the cauldron erupts "
                     "with bright yellow magical light and sparkles that float upward, her hair and hat move slightly, "
                     "slow camera push-in."}


def cmd_layers(_: argparse.Namespace) -> None:
    pf = bind_part_f()
    with VramSampler() as vs:
        t0 = time.time()
        pf.cmd_layers(_)
        wall = time.time() - t0
    meta = json.loads((SCR / "layers_meta.json").read_text())
    cover = {sid: float((np.asarray(Image.open(SCR / "layers" / sid / "alpha.png")) > 127).mean()) for sid in meta}
    ok = [sid for sid, c in cover.items() if 0.01 < c <= 0.60]  # the same usable-split rule ShotLayers.has_char applies
    log({"label": "h layers total", "seconds": round(wall, 1), "peak_smi_gib": vs.peak_gib, "smi_over_base_gib": vs.over_base_gib,
         "n_shots": len(meta), "layer_split_usable": [len(ok), len(meta)], "alpha_cover": {k: round(v, 3) for k, v in cover.items()},
         "faces_found": {sid: m["faces"] for sid, m in meta.items()}, "plate_faces_after": {sid: m["plate_faces_after"] for sid, m in meta.items()}})


def shot_seconds() -> dict[str, float]:
    voice = {r["shot"]: r["dur_s"] for r in json.loads((SCR / "voice_results.json").read_text(encoding="utf-8"))}
    return {sid: max(lib.shot_duration(voice.get(sid, 0.0)), 3.0) for sid in SHOTS_H}


def cmd_motion(a: argparse.Namespace) -> None:
    pf = bind_part_f()
    durs = shot_seconds()
    res_path = SCR / "motion_results.json"
    res: dict[str, Any] = {}
    tmp = SCR / "tmp_frame.png"
    for sid in SHOTS_H:
        sl = pf.ShotLayers(sid)
        emb, kface = pf.key_face_emb(sl)
        n = round(durs[sid] * pf.FPS)
        outp = SCR / "clips" / f"{sid}_t1.mp4"
        with VramSampler() as vs:
            t0 = time.time()
            frames = [pf.render_frame(sl, 1, i, n) for i in range(n)]
            synth = time.time() - t0
            enc = pf.encode_nvenc(frames, outp)
        dec = pf.read_frames(outp)
        res[sid] = {"tier": 1, "frames": n, "dur_s": durs[sid], "synth_s": round(synth, 2), "encode_s": round(enc, 2),
                    "time_per_video_s": round((synth + enc) / durs[sid], 2), "peak_vram_gib_over_base": vs.over_base_gib,
                    "layer_split_used": bool(sl.has_char), "alpha_cover": round(float((sl.alpha > 0.5).mean()), 3),
                    "z": sl.z, "z_measured_ordered": sl.z_measured_ordered,
                    "flicker": pf.lib.flicker_metrics(dec), "ccip": pf.ccip_track(dec, emb, kface, tmp)}
        print("[motion]", sid, {k: res[sid][k] for k in ("synth_s", "time_per_video_s", "layer_split_used", "alpha_cover")}, flush=True)
        res_path.write_text(json.dumps(res, indent=1))
    log({"label": "h motion tier1", "n_shots": len(res), "total_video_s": round(sum(durs.values()), 2),
         "synth_s": round(sum(r["synth_s"] for r in res.values()), 1),
         "fallback_to_tier0": [sid for sid, r in res.items() if not r["layer_split_used"]],
         "max_vram_over_base_gib": max(r["peak_vram_gib_over_base"] for r in res.values())})


def cmd_ltx(_: argparse.Namespace) -> None:
    pf = bind_part_f()
    pf.cmd_ltx(_)
    r = json.loads((SCR / "tiers_results.json").read_text())
    ltx = json.loads((SCR / "ltx" / "ltx_record.json").read_text())
    log({"label": "h tier3 ltx", "shots": sorted(LTX_PROMPT), "ltx_record": {k: ltx.get(k) for k in ("rc", "wall_s", "worker_ok", "worker_error", "peak_vram_gib_over_base_smi")},
         "results": {k: v for k, v in r.items() if k.endswith("_t3")}})


def cmd_mix(_: argparse.Namespace) -> None:
    """Concatenate the shot clips (tier 3 for h03, tier 1 otherwise), lay each voice line `lead` s after its cut, normalise
    the dialogue to -16 LUFS and mux with NVENC. No music or sfx: none that is licence-clean exists in the repo."""
    import pyloudnorm as pyln
    import soundfile as sf

    durs = shot_seconds()
    sr = 24000
    starts, t = {}, 0.0
    for sid in SHOTS_H:
        starts[sid] = t
        t += durs[sid]
    total = t
    track = np.zeros(int(total * sr) + sr, np.float32)
    placed = []
    for sid, who, _text, _ex in VOICE_LINES:
        y, r = sf.read(str(SCR / "audio" / f"{sid}.wav"), dtype="float32")
        y = y if y.ndim == 1 else y.mean(axis=1)
        if r != sr:
            import librosa

            y = librosa.resample(y, orig_sr=r, target_sr=sr)
        i0 = int((starts[sid] + 0.35) * sr)
        track[i0:i0 + len(y)] += y
        placed.append((sid, who, round(starts[sid] + 0.35, 2), round(len(y) / sr, 2)))
    meter = pyln.Meter(sr)
    before = float(meter.integrated_loudness(track))
    track = pyln.normalize.loudness(track, before, -16.0)
    peak_pre = float(np.abs(track).max())
    wav = SCR / "mix.wav"
    # float wav + ffmpeg alimiter below: scaling by the peak instead pulled the dialogue to -19.3 LUFS, because sparse
    # speech with a shouted "NO!" has a high crest factor; the limiter keeps -16 without clipping
    sf.write(str(wav), track[:int(total * sr)], sr, subtype="FLOAT")
    ins, fc = [], ""
    for i, sid in enumerate(SHOTS_H):
        mp = SCR / "ltx" / f"{sid}_t3.mp4" if SHOTS_H[sid]["tier"] == 3 else SCR / "clips" / f"{sid}_t1.mp4"
        ins += ["-i", str(mp)]
        # tpad clone: LTX gives 2.04 s and the shot is held 3.0 s, so the last frame is frozen for the remainder
        fc += f"[{i}:v]scale={W16}:{H16}:flags=lanczos,setsar=1,fps=24,tpad=stop_mode=clone:stop_duration=1.2,trim=duration={durs[sid]},setpts=PTS-STARTPTS[v{i}];"
    fc += "".join(f"[v{i}]" for i in range(len(SHOTS_H))) + f"concat=n={len(SHOTS_H)}:v=1:a=0[o]"
    out = OUT / "H_clip.mp4"
    t0 = time.time()
    with VramSampler() as vs:
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *ins, "-i", str(wav), "-filter_complex", fc, "-map", "[o]", "-map", f"{len(ins) // 2}:a",
                        "-c:v", "h264_nvenc", "-preset", "p5", "-rc", "vbr", "-cq", "19", "-b:v", "0", "-pix_fmt", "yuv420p",
                        "-af", "alimiter=limit=0.95:level=disabled", "-c:a", "aac", "-b:a", "160k", "-shortest", str(out)], check=True)
        dec = SCR / "mix_out.wav"
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(out), "-vn", "-ar", str(sr), "-ac", "1", str(dec)], check=True)
    y_out, _ = sf.read(str(dec), dtype="float32")
    after = float(meter.integrated_loudness(y_out))
    probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_type,duration", "-of", "json", str(out)],
                           capture_output=True, text=True, check=True).stdout
    log({"label": "h mix", "seconds": round(time.time() - t0, 1), "clip_s": round(total, 2), "bytes": out.stat().st_size,
         "lufs_before": round(before, 2), "lufs_after_limiter_decoded": round(after, 2), "peak_pre_limiter": round(peak_pre, 2),
         "peak_out": round(float(np.abs(y_out).max()), 3), "lines_placed": placed,
         "shots": {sid: ("t3" if SHOTS_H[sid]["tier"] == 3 else "t1") for sid in SHOTS_H}, "ffprobe": json.loads(probe),
         "peak_smi_gib": vs.peak_gib, "smi_over_base_gib": vs.over_base_gib})


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for c in ("panels", "textrm", "faces", "cluster", "outpaint", "voice", "layers", "motion", "ltx", "mix"):
        sub.add_parser(c)
    a = ap.parse_args()
    {"panels": cmd_panels, "textrm": cmd_textrm, "faces": cmd_faces, "cluster": cmd_cluster, "outpaint": cmd_outpaint, "voice": cmd_voice, "layers": cmd_layers, "motion": cmd_motion, "ltx": cmd_ltx, "mix": cmd_mix}[a.cmd](a)


if __name__ == "__main__":
    main()
