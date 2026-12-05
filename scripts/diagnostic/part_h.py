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
VISIBLE_FACES = {"pepper": 9, "carrot": 16, "bg_witch": 1, "other_cats": 15}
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


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for c in ("panels", "textrm", "faces", "cluster"):
        sub.add_parser(c)
    a = ap.parse_args()
    {"panels": cmd_panels, "textrm": cmd_textrm, "faces": cmd_faces, "cluster": cmd_cluster}[a.cmd](a)


if __name__ == "__main__":
    main()
