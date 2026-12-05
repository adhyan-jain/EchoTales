"""Step 1 image-model bake-off: the 14 RI sentinels x 3 seeds x 3 arms, same frozen prompts, same sizes, same seeds.

Diagnostic only. Prompts are the Step 0 rerun's compiled prompts (data/scratch/ceiling/sentinels_v4_step0/ri_prompts.json), untouched
and not tuned per arm; sizes are D1_PLAN's; seeds are part_d.cand_seed(sid, 0..2). Every arm renders RAW text-to-image: no face
detailer, no ControlNet (s08 is plain t2i in every arm), so the comparison is the base model and nothing else. Arm A also gets the
current product's anchor face detailer as a reference row ("A+D"), because that is what the 5/14 of Step 0 was measured with.

  A  Z-Image-Turbo Q4_K_M (current)         9 steps, guidance 0
  B  Z-Image-Turbo Q8_0                     same code path, only the transformer GGUF differs
  C  NoobAI-XL 1.1 (Illustrious family)     the whole frozen prompt, encoded in 75-token CLIP chunks (the prompts are ~270 words, CLIP's
                                            window is 77 tokens, so plain truncation would drop everything after the style lead);
                                            model-family wrapper only: engine quality prefix "score_9, score_8_up", the model card's
                                            negative, engine steps 35 / CFG 7.0 (panels.py NoobAIEngine). No per-sentinel edits.

  render --arm A|B|C|AD    resumable, skips existing outputs, logs seconds and torch peak VRAM per phase to bakeoff/run_log.jsonl
  score                    faces + CCIP identity via part_d.eval_image (the Step 0 eval) -> data/diagnostic/Bakeoff_scores.json
  blind                    blind contact sheet + owner score sheet; the arm key goes to data/diagnostic/Bakeoff_blind_key.json (unread)
  report                   per-arm tables -> data/diagnostic/Bakeoff_report.md
Run: python -m scripts.diagnostic.bakeoff <subcommand>
"""

from __future__ import annotations

import os
import argparse
import json
import random
import time
from pathlib import Path
from typing import Any

from scripts.diagnostic import part_d as d
from scripts.diagnostic.common import OUT, ROOT

BO = ROOT / "data/scratch/diagnostic/bakeoff"
PROMPTS = ROOT / "data/scratch/ceiling/sentinels_v4_step0/ri_prompts.json"
RUN_LOG = BO / "run_log.jsonl"
SEEDS = (0, 1, 2)
ARMS = {"A": "Z-Image-Turbo Q4_K_M (current)", "B": "Z-Image-Turbo Q8_0", "C": "NoobAI-XL 1.1 (Illustrious family)",
        "D": "Two-stage: A composition, then C img2img refine (strength 0.40)"}
Q4, Q8 = "gguf/z-image-turbo-Q4_K_M.gguf", "gguf/z-image-turbo-Q8_0.gguf"
NOOBAI_ID = "Laxhar/noobai-XL-1.1"
NOOBAI_PREFIX = "score_9, score_8_up, "  # NoobAIEngine.quality_prefix, the checkpoint's own tag vocabulary
NOOBAI_NEG = "worst quality, old, early, low quality, lowres, signature, username, logo, bad hands, mutated hands, mammal, anthro, furry, ambiguous form, feral, semi-anthro"  # model card
NOOBAI_STEPS, NOOBAI_CFG = 35, 7.0  # NoobAIEngine defaults in panels.py


def raw_path(arm: str, sid: str, k: int) -> Path:
    return BO / "raw" / arm / f"{sid}_s{k}.png"


def log(rec: dict[str, Any]) -> None:
    BO.mkdir(parents=True, exist_ok=True)
    rec["t"] = time.strftime("%Y-%m-%d %H:%M:%S")
    with RUN_LOG.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec) + "\n")
    print("[bakeoff]", rec, flush=True)


def chunk_ids(ids: list[int], size: int = 75) -> list[list[int]]:
    """Split token ids into CLIP-sized windows; an empty prompt is one empty window so the encoder always sees something."""
    return [ids[i:i + size] for i in range(0, len(ids), size)] or [[]]


def jobs_for(arm: str) -> list[tuple[str, int, str, tuple[int, int], int]]:
    rows = json.loads(PROMPTS.read_text())
    return [(sid, k, rows[sid]["prompt"], d.D1_PLAN[sid]["wh"], d.cand_seed(sid, k)) for k in SEEDS for sid in d.SID_ORDER if not raw_path(arm, sid, k).exists()]


# --- Z-Image arms -----------------------------------------------------------------------------------------------------

def render_zimage(arm: str, tfile: str) -> None:
    import gc

    import torch
    from diffusers import ZImagePipeline

    from scripts.ceiling import zimage_runner as zr

    zr.TRANSFORMER_FILE = tfile
    todo = jobs_for(arm)
    if not todo:
        print(arm, "nothing to do")
        return
    torch.cuda.reset_peak_memory_stats()
    t0 = time.time()
    embeds = zr.encode_prompts([j[2] for j in todo])
    log({"arm": arm, "phase": "encode", "n": len(todo), "seconds": round(time.time() - t0, 1), "peak_alloc_gib": round(torch.cuda.max_memory_allocated() / 2**30, 2)})
    torch.cuda.reset_peak_memory_stats()
    t0 = time.time()
    try:
        transformer, vae, scheduler = zr._load_transformer_and_vae(zr.model_dir())
    except torch.cuda.OutOfMemoryError as exc:
        log({"arm": arm, "phase": "load", "status": "OOM", "free_gib": round(torch.cuda.mem_get_info()[0] / 2**30, 2), "peak_alloc_gib": round(torch.cuda.max_memory_allocated() / 2**30, 2), "err": str(exc)[:200]})
        return
    log({"arm": arm, "phase": "load", "seconds": round(time.time() - t0, 1), "alloc_gib": round(torch.cuda.memory_allocated() / 2**30, 2), "peak_alloc_gib": round(torch.cuda.max_memory_allocated() / 2**30, 2)})
    pipe = ZImagePipeline(scheduler=scheduler, vae=vae, text_encoder=None, tokenizer=None, transformer=transformer)
    for i, ((sid, k, _p, (w, h), seed), emb) in enumerate(zip(todo, embeds, strict=True), 1):
        torch.cuda.reset_peak_memory_stats()
        t0 = time.time()
        try:
            img = pipe(prompt_embeds=[emb.to("cuda")], height=max(256, h // 16 * 16), width=max(256, w // 16 * 16), num_inference_steps=zr.STEPS,
                       guidance_scale=zr.GUIDANCE, generator=torch.Generator("cuda").manual_seed(int(seed))).images[0]
        except torch.cuda.OutOfMemoryError as exc:
            log({"arm": arm, "phase": "denoise", "sid": sid, "k": k, "status": "OOM", "peak_alloc_gib": round(torch.cuda.max_memory_allocated() / 2**30, 2), "err": str(exc)[:200]})
            break
        raw_path(arm, sid, k).parent.mkdir(parents=True, exist_ok=True)
        img.save(raw_path(arm, sid, k))
        log({"arm": arm, "phase": "image", "sid": sid, "k": k, "seconds": round(time.time() - t0, 2), "peak_alloc_gib": round(torch.cuda.max_memory_allocated() / 2**30, 2),
             "peak_reserved_gib": round(torch.cuda.max_memory_reserved() / 2**30, 2), "i": f"{i}/{len(todo)}"})
    del pipe, transformer, vae
    gc.collect()
    torch.cuda.empty_cache()


def render_detail_a() -> None:
    """The current product's anchor face detailer over arm A's raw frames (arm AD); the detailer prompt is part_d.detail_prompt as in Step 0."""
    import torch

    from scripts.ceiling.ccip_utils import detect_faces
    from scripts.ceiling.zimage_runner import DetailJob, render_face_detail_batch

    rows = json.loads(PROMPTS.read_text())
    picks, _, boxes = d.load_refs()
    jobs = []
    for k in SEEDS:
        for sid in d.SID_ORDER:
            src, dst = raw_path("A", sid, k), raw_path("AD", sid, k)
            if dst.exists() or not src.exists():
                continue
            dst.parent.mkdir(parents=True, exist_ok=True)
            fs = detect_faces(src)
            if not fs or d.D1_PLAN[sid].get("skip_detail"):
                dst.write_bytes(src.read_bytes())
                continue
            best = max(fs, key=lambda f: (f.raw_box[2] - f.raw_box[0]) * (f.raw_box[3] - f.raw_box[1]))
            ak = d.D1_PLAN[sid]["anchor"]
            jobs.append(DetailJob(src_path=src, out_path=dst, face_box=best.raw_box, prompt=d.detail_prompt(sid, rows[sid]["prompt"]), seed=d.cand_seed(sid, k) + 500,
                                  strength=0.45, anchor_ref_path=picks[ak] if ak else None, anchor_face_box=boxes.get(ak) if ak else None, anchor_blend=0.52))
    if jobs:
        torch.cuda.reset_peak_memory_stats()
        t0 = time.time()
        render_face_detail_batch(jobs)
        log({"arm": "AD", "phase": "detail_batch", "n": len(jobs), "seconds": round(time.time() - t0, 1), "peak_alloc_gib": round(torch.cuda.max_memory_allocated() / 2**30, 2)})


# --- NoobAI arm ---------------------------------------------------------------------------------------------------------

def _encode_long(prompt: str, tok1: Any, tok2: Any, te1: Any, te2: Any, n_chunks: int | None = None) -> tuple[Any, Any]:
    """SDXL prompt embeds for a prompt of any length: each 75-token window is encoded alone (BOS + window + EOS, padded to 77) and the
    penultimate hidden states of both encoders are concatenated along the sequence axis; pooled comes from the first window of encoder 2."""
    import torch

    def one(tok: Any, te: Any, ids: list[int]) -> tuple[Any, Any]:
        seq = [tok.bos_token_id, *ids, tok.eos_token_id]
        seq += [tok.pad_token_id] * (77 - len(seq))
        out = te(torch.tensor([seq], device="cuda"), output_hidden_states=True)
        return out.hidden_states[-2], getattr(out, "text_embeds", None)

    c1, c2 = chunk_ids(tok1(prompt, add_special_tokens=False).input_ids), chunk_ids(tok2(prompt, add_special_tokens=False).input_ids)
    n = max(len(c1), len(c2), n_chunks or 0)
    c1 += [[]] * (n - len(c1))
    c2 += [[]] * (n - len(c2))
    hs, pooled = [], None
    for a, b in zip(c1, c2, strict=True):
        h1, _ = one(tok1, te1, a)
        h2, p2 = one(tok2, te2, b)
        hs.append(torch.cat([h1, h2], dim=-1))
        pooled = p2 if pooled is None else pooled
    return torch.cat(hs, dim=1), pooled


D_STRENGTH = 0.40  # low-denoise refine: keeps Z-Image's composition and cast layout, lets the anime model redraw surface detail


def render_noobai(arm: str = "C") -> None:
    """Arm C (t2i) or arm D (img2img over arm A's raw frame with the identical C prompt, steps and CFG; same seed as C)."""
    import gc

    import torch
    from diffusers import StableDiffusionXLImg2ImgPipeline, StableDiffusionXLPipeline
    from transformers import AutoTokenizer, CLIPTextModel, CLIPTextModelWithProjection

    todo = jobs_for(arm)
    if arm == "D":
        todo = [j for j in todo if raw_path("A", j[0], j[1]).exists()]
    if not todo:
        print(arm, "nothing to do")
        return
    # snapshot_download(local_files_only) raises IncompleteSnapshotError: the cache holds only the
    # diffusers folders, not the single-file checkpoint, README or .gitattributes (measured 2026-12-05).
    import glob
    root = glob.glob(os.path.expanduser("~/.cache/huggingface/hub/models--Laxhar--noobai-XL-1.1/snapshots/*"))[0]
    torch.cuda.reset_peak_memory_stats()
    t0 = time.time()
    tok1, tok2 = AutoTokenizer.from_pretrained(root, subfolder="tokenizer"), AutoTokenizer.from_pretrained(root, subfolder="tokenizer_2")
    te1 = CLIPTextModel.from_pretrained(root, subfolder="text_encoder", torch_dtype=torch.float16).to("cuda").eval()
    te2 = CLIPTextModelWithProjection.from_pretrained(root, subfolder="text_encoder_2", torch_dtype=torch.float16).to("cuda").eval()
    enc = []
    with torch.no_grad():
        for _sid, _k, prompt, _wh, _seed in todo:
            pe, pp = _encode_long(NOOBAI_PREFIX + prompt, tok1, tok2, te1, te2)
            ne, npp = _encode_long(NOOBAI_NEG, tok1, tok2, te1, te2, n_chunks=pe.shape[1] // 77)
            enc.append((pe.cpu(), pp.cpu(), ne.cpu(), npp.cpu()))
    del te1, te2
    gc.collect()
    torch.cuda.empty_cache()
    log({"arm": arm, "phase": "encode", "n": len(todo), "seconds": round(time.time() - t0, 1), "peak_alloc_gib": round(torch.cuda.max_memory_allocated() / 2**30, 2),
         "chunks_max": max(e[0].shape[1] // 77 for e in enc)})
    torch.cuda.reset_peak_memory_stats()
    t0 = time.time()
    pipe = StableDiffusionXLPipeline.from_pretrained(root, text_encoder=None, text_encoder_2=None, tokenizer=None, tokenizer_2=None, torch_dtype=torch.float16).to("cuda")
    pipe.vae.enable_tiling()
    # Default tile threshold is 1024 px, so every frame here (<= 896x1152) decoded untiled and OOMed an 8 GB card on the
    # first VAE upsample (measured 2026-12-05, 720 MiB alloc with 734 MiB free). 512 px tiles force tiled decode.
    pipe.vae.tile_sample_min_size = 512
    pipe.vae.tile_latent_min_size = 64
    img2img = StableDiffusionXLImg2ImgPipeline(**pipe.components) if arm == "D" else None
    log({"arm": arm, "phase": "load", "seconds": round(time.time() - t0, 1), "alloc_gib": round(torch.cuda.memory_allocated() / 2**30, 2), "peak_alloc_gib": round(torch.cuda.max_memory_allocated() / 2**30, 2)})
    for i, ((sid, k, _p, (w, h), seed), (pe, pp, ne, npp)) in enumerate(zip(todo, enc, strict=True), 1):
        torch.cuda.reset_peak_memory_stats()
        t0 = time.time()
        embeds = dict(prompt_embeds=pe.to("cuda"), pooled_prompt_embeds=pp.to("cuda"), negative_prompt_embeds=ne.to("cuda"), negative_pooled_prompt_embeds=npp.to("cuda"))
        gen = torch.Generator("cuda").manual_seed(int(seed))
        if arm == "D":
            from PIL import Image
            with Image.open(raw_path("A", sid, k)) as src:
                src = src.convert("RGB").resize((w // 16 * 16, h // 16 * 16))
            img = img2img(image=src, strength=D_STRENGTH, num_inference_steps=NOOBAI_STEPS, guidance_scale=NOOBAI_CFG, generator=gen, **embeds).images[0]
        else:
            img = pipe(height=h // 16 * 16, width=w // 16 * 16, num_inference_steps=NOOBAI_STEPS, guidance_scale=NOOBAI_CFG, generator=gen, **embeds).images[0]
        raw_path(arm, sid, k).parent.mkdir(parents=True, exist_ok=True)
        img.save(raw_path(arm, sid, k))
        log({"arm": arm, "phase": "image", "sid": sid, "k": k, "seconds": round(time.time() - t0, 2), "peak_alloc_gib": round(torch.cuda.max_memory_allocated() / 2**30, 2),
             "peak_reserved_gib": round(torch.cuda.max_memory_reserved() / 2**30, 2), "i": f"{i}/{len(todo)}"})
    del pipe
    gc.collect()
    torch.cuda.empty_cache()


def cmd_render(a: argparse.Namespace) -> None:
    {"A": lambda: render_zimage("A", Q4), "B": lambda: render_zimage("B", Q8), "C": render_noobai, "D": lambda: render_noobai("D"), "AD": render_detail_a}[a.arm]()


# --- score ------------------------------------------------------------------------------------------------------------

def auto_pass(sid: str, rec: dict[str, Any]) -> bool:
    lo, hi = d.FACE_RANGE[sid]
    return lo <= rec["faces"] <= hi and not (rec["ident_applicable"] and rec.get("ident") != "PASS")


def cmd_score(a: argparse.Namespace) -> None:
    from scripts.ceiling.style_eval import SENTINEL_CAST_MAP

    ys = d.load_yaml()
    _, refs, _ = d.load_refs()
    res: dict[str, Any] = {}
    for arm in ("A", "B", "C", "D", "AD"):
        res[arm] = {}
        for sid in d.SID_ORDER:
            for k in SEEDS:
                p = raw_path(arm, sid, k)
                if not p.exists():
                    continue
                r = d.eval_image(p, SENTINEL_CAST_MAP[sid][0], bool(ys[sid].get("face_check")), refs)
                lo, hi = d.FACE_RANGE[sid]
                r["faces_ok"] = lo <= r["faces"] <= hi
                r["pass"] = auto_pass(sid, r)
                res[arm][f"{sid}_s{k}"] = r
    (OUT / "Bakeoff_scores.json").write_text(json.dumps(res, indent=1))
    print({arm: f"{sum(v['pass'] for v in rows.values())}/{len(rows)}" for arm, rows in res.items()})


# --- blind sheet ------------------------------------------------------------------------------------------------------

def cmd_blind(a: argparse.Namespace) -> None:
    from PIL import Image, ImageDraw, ImageOps

    arms = [x for x in ("A", "B", "C", "D") if all(raw_path(x, sid, k).exists() for sid in d.SID_ORDER for k in SEEDS)]
    if len(arms) < 2:
        raise SystemExit(f"need >= 2 complete arms for a blind sheet, have {arms}")
    ys = d.load_yaml()
    rng = random.Random(20261205)
    cell, cap, pad, hdr = (230, 288), 22, 6, 40
    cols = len(arms) * len(SEEDS)
    key: dict[str, Any] = {}
    rows_md = ["# Bake-off owner score sheet (blind)", "",
               "Look at `data/diagnostic/Bakeoff_blind_sheet.png`. Each sentinel row has " + str(cols) + " frames labelled `sNN-1` .. `sNN-" + str(cols) + "`; "
               "the model behind each label is hidden. Per frame: P = pass (right person, right clothes, right action, usable as a webtoon panel), F = fail, then 1-5 overall look.", "",
               "| frame | sentinel requirement | P/F | look 1-5 | note |", "|---|---|---|---|---|"]
    W = pad + cols * (cell[0] + pad)
    H = pad + len(d.SID_ORDER) * (hdr + cell[1] + cap + pad)
    canvas = Image.new("RGB", (W, H), (18, 20, 24))
    dr = ImageDraw.Draw(canvas)
    f, fb = d.font(12), d.font(14)
    for r, sid in enumerate(d.SID_ORDER):
        y0 = pad + r * (hdr + cell[1] + cap + pad)
        y = ys[sid]
        req = f"{y.get('title', sid)} | {y['required_action_or_expression']}"
        dr.text((pad + 2, y0 + 4), f"{sid[:3]}  {req}"[:230], fill=(240, 244, 248), font=fb)
        order = [(arm, k) for arm in arms for k in SEEDS]
        rng.shuffle(order)
        for c, (arm, k) in enumerate(order, 1):
            label = f"{sid[:3]}-{c}"
            key[label] = {"arm": arm, "seed_k": k, "sid": sid, "file": str(raw_path(arm, sid, k).relative_to(ROOT))}
            rows_md.append(f"| {label} | {y['required_action_or_expression']} | | | |")
            x = pad + (c - 1) * (cell[0] + pad)
            ty = y0 + hdr
            dr.rectangle([x, ty, x + cell[0], ty + cap + cell[1]], fill=(44, 48, 56))
            dr.text((x + 4, ty + 3), label, fill=(240, 244, 248), font=f)
            with Image.open(raw_path(arm, sid, k)) as im:
                fit = ImageOps.contain(im.convert("RGB"), (cell[0] - 4, cell[1] - 4))
            canvas.paste(fit, (x + 2 + (cell[0] - 4 - fit.width) // 2, ty + cap + 2 + (cell[1] - 4 - fit.height) // 2))
    canvas.save(OUT / "Bakeoff_blind_sheet.png")
    (OUT / "Bakeoff_blind_key.json").write_text(json.dumps({"arms": {x: ARMS[x] for x in arms}, "key": key}, indent=1))
    (OUT / "Bakeoff_owner_score_sheet.md").write_text("\n".join(rows_md) + "\n")
    print("blind sheet", canvas.size, "arms", arms, "frames", len(key))


# --- report -----------------------------------------------------------------------------------------------------------

def _timing(arm: str) -> dict[str, Any]:
    recs = [json.loads(x) for x in RUN_LOG.read_text().splitlines()] if RUN_LOG.exists() else []
    recs = [r for r in recs if r.get("arm") == arm]
    imgs = [r["seconds"] for r in recs if r.get("phase") == "image" and r.get("status") is None]
    enc = [r for r in recs if r.get("phase") == "encode"]
    ld = [r for r in recs if r.get("phase") == "load" and "seconds" in r]
    out: dict[str, Any] = {"n_images": len(imgs)}
    if imgs:
        s = sorted(imgs)
        out.update(median_s=s[len(s) // 2], mean_s=round(sum(s) / len(s), 2), peak_alloc_gib=max(r["peak_alloc_gib"] for r in recs if r.get("phase") == "image"),
                   peak_reserved_gib=max(r["peak_reserved_gib"] for r in recs if r.get("phase") == "image"))
    if enc:
        out["encode_s_per_prompt"] = round(sum(r["seconds"] for r in enc) / sum(r["n"] for r in enc), 2)
        out["encode_peak_gib"] = max(r["peak_alloc_gib"] for r in enc)
    if ld:
        out["load_s"] = ld[-1]["seconds"]
        out["resident_gib"] = ld[-1].get("alloc_gib")
    out["failures"] = [r for r in recs if r.get("status") == "OOM"]
    if arm == "D" and imgs:
        # Arm D is only the refine stage; a viewer pays for stage 1 (arm A) as well, so the comparable cost is A + D.
        a_med = _timing("A").get("median_s")
        if a_med is not None:
            out["median_s_two_stage_total"] = round(out["median_s"] + a_med, 2)
    return out


def cmd_report(a: argparse.Namespace) -> None:
    sc = json.loads((OUT / "Bakeoff_scores.json").read_text())
    names = {**ARMS, "AD": "A + current anchor face detailer (reference)"}
    lines = ["| arm | model | auto pass | faces in range | CCIP identity pass | median s/shot | peak VRAM (torch alloc GiB) |", "|---|---|---|---|---|---|---|"]
    summary: dict[str, Any] = {}
    for arm in ("A", "B", "C", "D", "AD"):
        rows = sc.get(arm, {})
        if not rows:
            lines.append(f"| {arm} | {names[arm]} | NOT RUN | | | | |")
            continue
        n = len(rows)
        ps = sum(v["pass"] for v in rows.values())
        fo = sum(v["faces_ok"] for v in rows.values())
        ia = [v for v in rows.values() if v["ident_applicable"]]
        ip = sum(v.get("ident") == "PASS" for v in ia)
        t = _timing(arm)
        summary[arm] = {"pass": ps, "n": n, "faces_ok": fo, "ident_pass": ip, "ident_n": len(ia), "timing": t}
        lines.append(f"| {arm} | {names[arm]} | {ps}/{n} | {fo}/{n} | {ip}/{len(ia)} | {t.get('median_s_two_stage_total', t.get('median_s', '-'))} | {t.get('peak_alloc_gib', '-')} |")
    per = ["", "| sentinel | " + " | ".join(f"{x} passes of 3" for x in ("A", "B", "C", "D", "AD") if x in sc) + " |", "|---|" + "---|" * len([x for x in ("A", "B", "C", "D", "AD") if x in sc])]
    for sid in d.SID_ORDER:
        per.append(f"| {sid} | " + " | ".join(str(sum(sc[x].get(f"{sid}_s{k}", {}).get("pass", False) for k in SEEDS)) for x in ("A", "B", "C", "D", "AD") if x in sc) + " |")
    txt = "\n".join(lines + per)
    (OUT / "Bakeoff_report.md").write_text(txt + "\n")
    (OUT / "Bakeoff_summary.json").write_text(json.dumps(summary, indent=1))
    print(txt)
    print(json.dumps({k: v["timing"] for k, v in summary.items()}, indent=1))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("render")
    r.add_argument("--arm", required=True, choices=["A", "B", "C", "D", "AD"])
    for n in ("score", "blind", "report"):
        sub.add_parser(n)
    a = ap.parse_args()
    {"render": cmd_render, "score": cmd_score, "blind": cmd_blind, "report": cmd_report}[a.cmd](a)


if __name__ == "__main__":
    main()
