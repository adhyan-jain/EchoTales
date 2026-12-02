"""Parts (b)-(c) standalone LoRA dataset curation, sequential training, checkpoint eval, and 4-column comparison sheet.

Zero storyboard/echotales imports; consumes confirmed picks (`data/scratch/ceiling/cast_v2/picks.json`),
uses `scripts.ceiling.auto_select.select_lora_dataset_40_to_15` autonomously (`40 -> 15` with `.txt` captions),
trains sequential Z-Image-Turbo PEFT LoRAs (`fy_body1 -> fy_body2 -> clan_head`) using the local de-distillation
training adapter (`ostris/zimage_turbo_training_adapter`), selects checkpoints by grouped relative identity on
20 held-out prompts, re-renders the 14 sentinels with LoRA + face detailer, and exports the final 4-column sheet:
`v66 | v68 | 2a text-only | 2b LoRA`.
"""

from __future__ import annotations

import argparse
import gc
import json
import math
import random
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import yaml
from PIL import Image, ImageDraw, ImageFont, ImageOps

from scripts.ceiling.auto_select import select_lora_dataset_40_to_15
from scripts.ceiling.ccip_utils import detect_faces, embed_ccip
from scripts.ceiling.run_sentinels import _parse_picks
from scripts.ceiling.run_sentinels import main as run_sentinels_main
from scripts.ceiling.specs import CHARACTER_SPECS, FANG_YUAN_FACE_DNA, LOCKED_STYLE_PREFIX
from scripts.ceiling.style_eval import DEFAULT_IDENTITY_GROUPS, relative_identity_eval
from scripts.ceiling.zimage_runner import (
    RenderJob,
    _load_transformer_and_vae,
    encode_prompts,
    model_dir,
    render_t2i_batch,
)

DEFAULT_LORA_ROOT = Path("data/scratch/ceiling/lora_work")
DEFAULT_PICKS = Path("data/scratch/ceiling/cast_v2/picks.json")
DEFAULT_2A_DIR = Path("data/scratch/ceiling/sentinels_2a")
DEFAULT_2B_DIR = Path("data/scratch/ceiling/sentinels_2b_lora")

TRIGGER_TOKENS: dict[str, str] = {
    "fy_body1": "ohwx_fy1",
    "fy_body2": "ohwx_fy2",
    "clan_head": "ohwx_clanhead",
}

_POSE_FRAMINGS: tuple[tuple[str, str, int, int], ...] = (
    ("close-up head portrait, front facing camera", "close-up portrait", 640, 768),
    ("chest-up portrait, three-quarter left angle", "three-quarter left view", 640, 832),
    ("chest-up portrait, three-quarter right angle", "three-quarter right view", 640, 832),
    ("side profile portrait facing left, clean silhouette", "left side profile", 640, 768),
    ("side profile portrait facing right, sharp nose bridge", "right side profile", 640, 768),
    ("back three-quarter view glancing back over shoulder", "back three-quarter view", 640, 832),
    ("waist-up front three-quarter portrait, slight low angle", "low-angle waist-up", 640, 832),
    ("full-body standing pose, clear studio spacing", "full-body standing", 576, 896),
    ("kneeling or sitting formal martial posture, medium wide", "seated or kneeling pose", 640, 832),
    ("slight high-angle upper-body view", "high-angle upper body", 640, 832),
)

_EXPRESSIONS: tuple[str, ...] = (
    "calm composed neutral gaze",
    "wild open-mouthed laugh or cold smirk",
    "angry furrowed brows and fierce glare",
    "surprised wide alert eyes",
    "sombre downcast brooding expression",
)

# Clean outfits paired explicitly into training captions (fy_body1 strictly uninjured, NO blood or torn robes)
_ATTIRE_VARIANTS: dict[str, tuple[str, ...]] = {
    "fy_body1": (
        "pristine intact deep forest-green silk cultivation robes with dark bronze belt, spotless clean cloth",
        "intact dark slate-green scholar-warrior long robe with neat wide sleeves, completely clean skin",
        "clean dark charcoal inner tunic layered under an untorn emerald overcoat",
        "simple unstained indigo-green travel robe with high collar, zero tears, zero stains",
    ),
    "fy_body2": (
        "simple pale grey-blue coarse cotton youth sleeping tunic tied with a cloth sash",
        "clean off-white apprentice martial jacket with muted slate cuffs",
        "plain ash-grey student robe tied cleanly at the waist",
        "modest pale blue-grey linen tunic with neat folded collar",
    ),
    "clan_head": (
        "crisp pure-white heavy ceremonial silk clan robes with structured metallic silver-trimmed high collar",
        "formal silver-embroidered white patriarch court robes and wide jade sash",
        "ceremonial ivory-white layered silk coat with silver cloud sleeve trim",
        "stately pure-white clan master tunic with silver filigree clasp",
    ),
}


@dataclass(slots=True)
class LoraSampleSpec:
    sample_id: str
    prompt: str
    caption: str
    width: int
    height: int
    seed: int


def _load_font(size: int = 14) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for p in (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ):
        if Path(p).exists():
            return ImageFont.truetype(p, size=size)
    return ImageFont.load_default()


def build_lora_40_prompts(char_id: str) -> list[LoraSampleSpec]:
    """Generate 40 diverse angle x framing x expression prompts for LoRA dataset curation."""
    cs = CHARACTER_SPECS[char_id]
    trig = TRIGGER_TOKENS[char_id]
    attires = _ATTIRE_VARIANTS[char_id]
    clean_face = FANG_YUAN_FACE_DNA if char_id.startswith("fy_") else cs.face_shape
    if char_id == "fy_body2":
        clean_face = (
            f"{FANG_YUAN_FACE_DNA}, softened 15-year-old adolescent cheeks, less angular boyish jaw, "
            "clear lucid dark eyes, smooth hairless teen skin"
        )
    specs: list[LoraSampleSpec] = []
    idx = 0
    for p_i, (pose_prompt, pose_cap, w, h) in enumerate(_POSE_FRAMINGS):
        # 4 expressions cycled per framing => 10 x 4 = 40 diverse samples covering all 5 expressions across angles
        for sub_i in range(4):
            expr = _EXPRESSIONS[(p_i + sub_i) % len(_EXPRESSIONS)]
            attire = attires[(p_i * 4 + sub_i) % len(attires)]
            extra_neg = "Clean intact skin and garments, zero blood, zero dirt, zero torn fabric." if char_id == "fy_body1" else cs.negative_notes
            prompt = (
                f"{LOCKED_STYLE_PREFIX} Single character only, {pose_prompt}, {expr}. "
                f"{cs.label}: {cs.age} {cs.gender}, {clean_face}, {cs.hair}, {cs.facial_hair}, {cs.build}. "
                f"Wearing {attire}. {extra_neg}"
            ).strip()
            caption = (
                f"{trig}, {cs.age} {cs.gender}, {pose_cap}, {expr}, {cs.hair}, {cs.facial_hair}, wearing {attire}, "
                "modern Korean dark-fantasy webtoon style"
            )
            specs.append(
                LoraSampleSpec(
                    sample_id=f"{char_id}_{idx + 1:02d}",
                    prompt=prompt,
                    caption=caption,
                    width=w,
                    height=h,
                    seed=cs.seed_base + 4000 + idx * 17,
                )
            )
            idx += 1
    return specs


def build_heldout_20_prompts(char_id: str) -> list[LoraSampleSpec]:
    """Build 20 held-out evaluation prompts testing pose, lighting, and attire transfer."""
    cs = CHARACTER_SPECS[char_id]
    trig = TRIGGER_TOKENS[char_id]
    scenes = [
        ("dramatic sunset mountain cliffside wind blowing", "standing profile looking left", 640, 832),
        ("dim lantern-lit stone hall interior", "kneeling front three-quarter gaze", 640, 832),
        ("cool blue moonlight outside wooden window", "close-up face portrait", 640, 768),
        ("misty rain courtyards at dawn", "chest-up three-quarter right", 640, 832),
        ("warm torchlight stone staircase", "back three-quarter glance over shoulder", 640, 832),
        ("stormy overcast sky open arena", "slight low-angle determined stance", 640, 832),
        ("quiet timber study room", "sitting calmly front facing", 640, 832),
        ("amber hearth glow inside hall", "laughing with head tilted back", 640, 832),
        ("moonlit rooftop eaves", "full-body ready martial stance", 576, 896),
        ("dramatic spotlight chiaroscuro void", "angry fierce glare medium close", 640, 768),
    ]
    eval_attires = [
        "simple dark charcoal martial vest and wrapped forearms",
        "plain clean ivory travel cloak over simple dark tunic",
    ]
    specs: list[LoraSampleSpec] = []
    for s_i, (bg, pose, w, h) in enumerate(scenes):
        for a_i, att in enumerate(eval_attires):
            idx = s_i * 2 + a_i
            prompt = (
                f"Modern Korean dark-fantasy action webtoon style, clean cel shading, crisp dark ink lineart, no text. "
                f"{trig}, {cs.age} {cs.gender}, {pose}, {bg}, wearing {att}."
            )
            specs.append(
                LoraSampleSpec(
                    sample_id=f"eval_{idx + 1:02d}",
                    prompt=prompt,
                    caption=prompt,
                    width=w,
                    height=h,
                    seed=91000 + cs.seed_base + idx * 31,
                )
            )
    return specs


def build_dataset_sheet(items: list[dict[str, Any]], out_path: Path, *, cols: int = 5, title: str = "Dataset") -> Path:
    font = _load_font(12)
    tw, th, pad, hdr = 176, 224, 8, 30
    rows = max(1, math.ceil(len(items) / cols))
    w = pad + cols * (tw + pad)
    h = hdr + pad + rows * (th + pad)
    canvas = Image.new("RGB", (w, h), (22, 24, 28))
    draw = ImageDraw.Draw(canvas)
    draw.text((pad, 6), title, fill=(240, 240, 240), font=font)
    for i, it in enumerate(items):
        r, c = divmod(i, cols)
        x0 = pad + c * (tw + pad)
        y0 = hdr + pad + r * (th + pad)
        p = Path(it["path"])
        tile = Image.new("RGB", (tw, th), (40, 42, 48))
        if p.exists():
            with Image.open(p) as im:
                fit = ImageOps.contain(im.convert("RGB"), (tw, th))
            tile.paste(fit, ((tw - fit.width) // 2, (th - fit.height) // 2))
        td = ImageDraw.Draw(tile)
        td.rectangle([0, 0, tw, 18], fill=(0, 0, 0))
        lbl = f"{p.stem} c={it.get('ccip', 0):.2f}" if "ccip" in it else p.stem
        td.text((4, 2), lbl[:28], fill=(235, 245, 235), font=font)
        canvas.paste(tile, (x0, y0))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_path)
    return out_path


def find_training_adapter() -> Path:
    cands = sorted(
        Path.home().glob(".cache/huggingface/hub/models--ostris--zimage_turbo_training_adapter/snapshots/*/zimage_turbo_training_adapter_v2.safetensors")
    )
    if not cands:
        raise FileNotFoundError("Missing cached ostris/zimage_turbo_training_adapter_v2.safetensors")
    return cands[-1]


def curate_character_dataset(
    char_id: str,
    ref_img_path: Path,
    out_root: Path,
    *,
    condition_lora: Path | None = None,
    condition_scale: float = 0.55,
    ccip_min: float = 0.85,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Render 40 diverse images (optionally conditioned on condition_lora) -> autonomous 40->15 curation."""
    char_dir = out_root / "datasets" / char_id
    raw_dir = char_dir / "raw_40"
    cur_dir = char_dir / "selected_15"
    specs = build_lora_40_prompts(char_id)
    cap_by_name = {f"{s.sample_id}.png": s.caption for s in specs}

    jobs = [
        RenderJob(
            prompt=s.prompt,
            out_path=raw_dir / f"{s.sample_id}.png",
            width=s.width,
            height=s.height,
            seed=s.seed,
            lora_path=condition_lora,
            lora_scale=condition_scale,
        )
        for s in specs
    ]
    render_t2i_batch(jobs)

    faces = detect_faces(ref_img_path)
    ref_crop = faces[0].crop if faces else Image.open(ref_img_path).convert("RGB")
    ref_emb = embed_ccip(ref_crop)

    cand_paths = [raw_dir / f"{s.sample_id}.png" for s in specs]
    selected, flags = select_lora_dataset_40_to_15(cand_paths, ref_emb, target_k=15, ccip_min=ccip_min)
    if len(selected) < 10 and ccip_min > 0.78:
        selected, flags = select_lora_dataset_40_to_15(cand_paths, ref_emb, target_k=15, ccip_min=0.78)

    cur_dir.mkdir(parents=True, exist_ok=True)
    enriched: list[dict[str, Any]] = []
    for rec in selected:
        src = Path(rec["path"])
        dst_img = cur_dir / src.name
        dst_txt = cur_dir / f"{src.stem}.txt"
        dst_img.write_bytes(src.read_bytes())
        cap = cap_by_name[src.name]
        dst_txt.write_text(cap, encoding="utf-8")
        enriched.append({**rec, "selected_path": str(dst_img), "caption": cap})

    (char_dir / "selected_15.json").write_text(json.dumps({"selected": enriched, "flags": flags}, indent=2))
    build_dataset_sheet([{"path": str(p)} for p in cand_paths], char_dir / "dataset_40_sheet.png", cols=8, title=f"{char_id} 40-candidate pool")
    build_dataset_sheet(enriched, char_dir / "dataset_15_sheet.png", cols=5, title=f"{char_id} auto-curated 15")
    return enriched, flags


def train_character_lora(
    char_id: str,
    selected_items: list[dict[str, Any]],
    out_dir: Path,
    *,
    steps: int = 1500,
    save_every: int = 250,
    rank: int = 16,
    lr: float = 1e-4,
    train_size: tuple[int, int] = (512, 640),
    seed: int = 42,
) -> list[Path]:
    """Train a Z-Image-Turbo PEFT LoRA with frozen training adapter on 8GB VRAM, saving checkpoints every `save_every`."""
    import bitsandbytes as bnb
    import torch
    import torch.nn.functional as fn
    from diffusers import ZImagePipeline
    from peft import LoraConfig
    from peft.utils import get_peft_model_state_dict

    out_dir.mkdir(parents=True, exist_ok=True)
    ckpt_paths = [out_dir / f"step_{st:04d}" / "lora.safetensors" for st in range(save_every, steps + 1, save_every)]
    if ckpt_paths and all(p.exists() for p in ckpt_paths):
        print(f"[lora:{char_id}] all {len(ckpt_paths)} checkpoints already exist; skipping training")
        return ckpt_paths

    root = model_dir()
    adapter_file = find_training_adapter()
    random.seed(seed)
    torch.manual_seed(seed)

    # 1. Pre-encode captions with Qwen3-4B NF4 -> frees text encoder VRAM cleanly
    captions = [str(it["caption"]) for it in selected_items]
    prompt_embeds = encode_prompts(captions, root=root)

    # 2. Pre-encode curated images with tiled VAE -> frees VAE VRAM cleanly
    tw, th = (train_size[0] // 16) * 16, (train_size[1] // 16) * 16
    transformer, vae, scheduler = _load_transformer_and_vae(root)
    shift = float(getattr(vae.config, "shift_factor", 0.0) or 0.0)
    scale = float(getattr(vae.config, "scaling_factor", 1.0) or 1.0)
    cached_latents: list[torch.Tensor] = []
    with torch.no_grad():
        for it in selected_items:
            p = Path(it.get("selected_path") or it["path"])
            with Image.open(p) as im_raw:
                im = ImageOps.fit(im_raw.convert("RGB"), (tw, th), Image.Resampling.LANCZOS)
            arr = (np.asarray(im, dtype=np.float32) / 127.5) - 1.0
            pix = torch.from_numpy(arr).permute(2, 0, 1).unsqueeze(0).to(device="cuda", dtype=vae.dtype)
            lat = (vae.encode(pix).latent_dist.sample() - shift) * scale
            cached_latents.append(lat.squeeze(0).to(torch.bfloat16).cpu())
    del vae
    gc.collect()
    torch.cuda.empty_cache()

    # 3. Load frozen de-distill adapter + attach trainable PEFT LoRA adapter
    pipe = ZImagePipeline(scheduler=scheduler, vae=None, text_encoder=None, tokenizer=None, transformer=transformer)
    pipe.load_lora_weights(str(adapter_file.parent), weight_name=adapter_file.name, adapter_name="de_distill")
    lora_cfg = LoraConfig(
        r=rank,
        lora_alpha=rank,
        init_lora_weights="gaussian",
        target_modules=["to_q", "to_k", "to_v", "to_out.0"],
    )
    transformer.add_adapter(lora_cfg, adapter_name="char")
    pipe.set_adapters(["de_distill", "char"], adapter_weights=[1.0, 1.0])

    trainable_params = []
    for name, param in transformer.named_parameters():
        is_char = ".lora_" in name and ".char." in name
        param.requires_grad_(is_char)
        if is_char:
            param.data = param.data.float()
            trainable_params.append(param)
    if not trainable_params:
        raise RuntimeError(f"Zero trainable LoRA params found for adapter 'char' in {char_id}")

    if hasattr(transformer, "enable_gradient_checkpointing"):
        transformer.enable_gradient_checkpointing()
    if hasattr(transformer, "enable_input_require_grads"):
        transformer.enable_input_require_grads()

    optimizer = bnb.optim.AdamW8bit(trainable_params, lr=lr, weight_decay=1e-2)
    transformer.train()

    n_items = len(cached_latents)
    order = list(range(n_items))
    random.shuffle(order)
    t_start = time.time()
    torch.cuda.reset_peak_memory_stats()
    saved: list[Path] = []
    running_loss = 0.0

    for step in range(1, steps + 1):
        pos = (step - 1) % n_items
        if pos == 0 and step > 1:
            random.shuffle(order)
        idx = order[pos]
        x0 = cached_latents[idx].unsqueeze(0).to("cuda", dtype=torch.float32)
        cap = prompt_embeds[idx].to("cuda", dtype=torch.bfloat16)

        eps = torch.randn_like(x0)
        # Logit-normal FlowMatch sigma sampling focused around mid-frequencies
        sigma = torch.sigmoid(torch.randn((1,), device="cuda", dtype=torch.float32)).clamp(0.04, 0.96)
        x_t = (1.0 - sigma.view(1, 1, 1, 1)) * x0 + sigma.view(1, 1, 1, 1) * eps
        x_t.requires_grad_(True)
        # Matches ZImagePipeline.__call__: timestep = (1000 - t) / 1000 = 1 - sigma, model_out = x0 - eps
        t_cond = 1.0 - sigma
        target = (x0 - eps).to(torch.float32)

        x_in = list(x_t.unsqueeze(2).to(torch.bfloat16).unbind(dim=0))
        out_list = transformer(x_in, t_cond, [cap], return_dict=False)[0]
        pred = torch.stack([o.float() for o in out_list], dim=0).squeeze(2)

        loss = fn.mse_loss(pred, target)
        loss.backward()
        torch.nn.utils.clip_grad_norm_(trainable_params, 1.0)
        lr_scale = 0.5 * (1.0 + math.cos(math.pi * step / max(1, steps)))
        for pg in optimizer.param_groups:
            pg["lr"] = max(1e-6, lr * max(0.1, lr_scale))
        optimizer.step()
        optimizer.zero_grad(set_to_none=True)
        running_loss += float(loss.detach().cpu())

        if step in (50, 100) or step % 100 == 0:
            peak_gib = torch.cuda.max_memory_allocated() / 2**30
            el = time.time() - t_start
            avg_loss = running_loss / (50 if step == 50 else 100)
            if step != 50:
                running_loss = 0.0
            print(
                f"[lora:{char_id}] step {step}/{steps} loss={avg_loss:.4f} "
                f"s/step={el / step:.2f}s peakVRAM={peak_gib:.2f}GiB",
                flush=True,
            )

        if step % save_every == 0 or step == steps:
            ckpt_dir = out_dir / f"step_{step:04d}"
            ckpt_dir.mkdir(parents=True, exist_ok=True)
            lora_sd = get_peft_model_state_dict(transformer, adapter_name="char")
            ZImagePipeline.save_lora_weights(
                save_directory=str(ckpt_dir),
                transformer_lora_layers=lora_sd,
                weight_name="lora.safetensors",
            )
            ckpt_file = ckpt_dir / "lora.safetensors"
            saved.append(ckpt_file)

    del optimizer, pipe, transformer
    gc.collect()
    torch.cuda.empty_cache()
    return saved


def evaluate_lora_checkpoints(
    char_id: str,
    ckpt_paths: list[Path],
    ref_embs: dict[str, np.ndarray],
    eval_root: Path,
) -> tuple[Path, list[dict[str, Any]]]:
    """Evaluate all checkpoints on 20 held-out prompts using relative identity; return winning checkpoint path."""
    prompts = build_heldout_20_prompts(char_id)
    summary: list[dict[str, Any]] = []

    for ckpt in ckpt_paths:
        tag = ckpt.parent.name
        c_dir = eval_root / tag
        jobs = [
            RenderJob(
                prompt=sp.prompt,
                out_path=c_dir / f"{sp.sample_id}.png",
                width=sp.width,
                height=sp.height,
                seed=sp.seed,
                lora_path=ckpt,
                lora_scale=0.75,
            )
            for sp in prompts
        ]
        render_t2i_batch(jobs)

        passed = 0
        margins: list[float] = []
        exp_sims: list[float] = []
        face_hits = 0
        for sp in prompts:
            img_p = c_dir / f"{sp.sample_id}.png"
            faces = detect_faces(img_p)
            if faces:
                face_hits += 1
            fembs = [embed_ccip(f.crop) for f in faces]
            rel = relative_identity_eval(
                fembs,
                [char_id],
                ref_embs,
                margin=0.05,
                identity_groups=DEFAULT_IDENTITY_GROUPS,
            )
            if rel["status"] == "PASS":
                passed += 1
            if rel.get("margin") is not None:
                margins.append(float(rel["margin"]))
            if rel.get("expected_best_score") is not None:
                exp_sims.append(float(rel["expected_best_score"]))

        pass_rate = passed / len(prompts)
        mean_margin = float(np.mean(margins)) if margins else -1.0
        mean_sim = float(np.mean(exp_sims)) if exp_sims else 0.0
        face_rate = face_hits / len(prompts)
        score = pass_rate * 2.0 + mean_margin + mean_sim * 0.5 + face_rate * 0.25
        summary.append({
            "checkpoint": str(ckpt),
            "tag": tag,
            "pass_count": passed,
            "total": len(prompts),
            "pass_rate": round(pass_rate, 4),
            "mean_margin": round(mean_margin, 4),
            "mean_ccip": round(mean_sim, 4),
            "face_rate": round(face_rate, 4),
            "score": round(score, 4),
        })

    summary.sort(key=lambda r: (-r["pass_rate"], -r["mean_margin"], -r["score"]))
    (eval_root / "checkpoints_eval.json").write_text(json.dumps(summary, indent=2))
    return Path(summary[0]["checkpoint"]), summary


def build_four_way_sheet(
    report_2a_path: Path,
    report_2b_path: Path,
    out_path: Path,
    *,
    thumb_w: int = 310,
    thumb_h: int = 280,
) -> Path:
    """Build final 4-column comparison contact sheet: `v66 | v68 | 2a text-only | 2b LoRA`."""
    r2a = json.loads(report_2a_path.read_text(encoding="utf-8"))
    r2b = json.loads(report_2b_path.read_text(encoding="utf-8"))
    by_2a = {s["id"]: s for s in r2a["sentinels"]}
    by_2b = {s["id"]: s for s in r2b["sentinels"]}

    v68_rep_p = Path("data/eval/v68_baseline/sentinel_report.json")
    v68_by_id = {s["id"]: s for s in json.loads(v68_rep_p.read_text()).get("sentinels", [])} if v68_rep_p.exists() else {}
    spec_yaml = yaml.safe_load(Path("data/gold/sentinels/ri_ch1.yaml").read_text(encoding="utf-8"))
    v66_dir = Path("data/novels/RI/panels/ch1/v66_phase1/ch1_storyboard/art")

    font_hdr = _load_font(15)
    font_sub = _load_font(11)
    pad = 10
    hdr_h = 42
    col_w = thumb_w + pad
    w = pad + 4 * col_w
    sids = list(by_2b.keys())
    row_h = hdr_h + thumb_h + pad
    h = pad + max(1, len(sids)) * row_h

    canvas = Image.new("RGB", (w, h), (22, 24, 28))
    draw = ImageDraw.Draw(canvas)
    colors = {"PASS": (40, 150, 62), "FAIL": (205, 52, 50), "SKIPPED": (130, 130, 140)}

    for r_i, meta in enumerate(spec_yaml["sentinels"]):
        sid = meta["id"]
        s2a = by_2a.get(sid, {})
        s2b = by_2b.get(sid, {})
        v68_r = v68_by_id.get(sid, {})
        v66_pid = meta.get("v66_panel_id")
        v66_img = str(v66_dir / f"{v66_pid}.png") if v66_pid and (v66_dir / f"{v66_pid}.png").exists() else v68_r.get("v66_image")

        y0 = pad + r_i * row_h
        st = s2b.get("status", "SKIPPED")
        draw.rectangle([pad, y0, w - pad, y0 + hdr_h - 6], fill=(36, 39, 46))
        draw.rectangle([pad, y0, pad + 88, y0 + hdr_h - 6], fill=colors.get(st, (120, 120, 120)))
        draw.text((pad + 10, y0 + 10), st, fill=(255, 255, 255), font=font_hdr)
        draw.text((pad + 98, y0 + 3), f"{sid} — {meta.get('title', sid)[:70]}", fill=(242, 242, 242), font=font_hdr)
        draw.text(
            (pad + 98, y0 + 21),
            f"2a={s2a.get('id_status', '-')} | 2b={s2b.get('id_status', '-')} (2a score={s2a.get('winner', {}).get('rel', {}).get('argmax_score', '-')}, 2b score={s2b.get('winner', {}).get('rel', {}).get('argmax_score', '-')})",
            fill=(185, 200, 215),
            font=font_sub,
        )

        iy = y0 + hdr_h
        cols_data = [
            (f"v66 ({v66_pid or '-'})", v66_img),
            (f"v68 ({v68_r.get('panel_id') or '-'})", v68_r.get("image")),
            (f"2a text-only (c{s2a.get('winner', {}).get('cand', '-')})", s2a.get("winner", {}).get("path")),
            (f"2b LoRA (c{s2b.get('winner', {}).get('cand', '-')})", s2b.get("winner", {}).get("path")),
        ]
        for c_i, (label, img_p) in enumerate(cols_data):
            x0 = pad + c_i * col_w
            tile = Image.new("RGB", (thumb_w, thumb_h), (42, 44, 50))
            if img_p and Path(img_p).exists():
                with Image.open(img_p) as im:
                    fit = ImageOps.contain(im.convert("RGB"), (thumb_w, thumb_h))
                tile.paste(fit, ((thumb_w - fit.width) // 2, (thumb_h - fit.height) // 2))
            td = ImageDraw.Draw(tile)
            td.rectangle([0, 0, thumb_w, 20], fill=(0, 0, 0))
            td.text((6, 3), label[:44], fill=(255, 255, 255), font=font_sub)
            canvas.paste(tile, (x0, iy))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_path)
    return out_path


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Autonomous LoRA curation, sequential training, eval & Part 2b 4-col sheet.")
    ap.add_argument("--work-dir", default=str(DEFAULT_LORA_ROOT))
    ap.add_argument("--picks-file", default=str(DEFAULT_PICKS))
    ap.add_argument("--steps", type=int, default=1500)
    ap.add_argument("--save-every", type=int, default=250)
    ap.add_argument("--smoke-steps", type=int, default=0, help="Run a tiny N-step smoke check (e.g. 10) before full training")
    args = ap.parse_args(argv)

    work = Path(args.work_dir)
    work.mkdir(parents=True, exist_ok=True)
    picks = _parse_picks(None, Path(args.picks_file), Path("data/scratch/ceiling/cast_v2"))

    ref_embs: dict[str, np.ndarray] = {}
    for cid, rp in picks.items():
        fs = detect_faces(rp)
        crop = fs[0].crop if fs else Image.open(rp).convert("RGB")
        ref_embs[cid] = embed_ccip(crop)

    chosen_loras: dict[str, str] = {}
    summary_log: dict[str, Any] = {}

    # Strict epoch order: train fy_body1 first -> derive fy_body2 40-dataset from fy_body1 LoRA -> train clan_head
    for char_id in ("fy_body1", "fy_body2", "clan_head"):
        cond_lora = Path(chosen_loras["fy_body1"]) if char_id == "fy_body2" and "fy_body1" in chosen_loras else None
        curated, ds_flags = curate_character_dataset(
            char_id,
            picks[char_id],
            work,
            condition_lora=cond_lora,
            condition_scale=0.55,
        )
        if args.smoke_steps > 0:
            train_character_lora(char_id, curated, work / "smoke_ckpts" / char_id, steps=args.smoke_steps, save_every=args.smoke_steps)
            return 0
        ckpts = train_character_lora(
            char_id,
            curated,
            work / "checkpoints" / char_id,
            steps=args.steps,
            save_every=args.save_every,
        )
        best_ckpt, eval_rows = evaluate_lora_checkpoints(char_id, ckpts, ref_embs, work / "eval" / char_id)
        chosen_loras[char_id] = str(best_ckpt)
        summary_log[char_id] = {"dataset_flags": ds_flags, "selected_15_count": len(curated), "best_checkpoint": str(best_ckpt), "eval": eval_rows}

    loras_json = work / "chosen_loras.json"
    loras_json.write_text(json.dumps(chosen_loras, indent=2))
    (work / "lora_summary.json").write_text(json.dumps(summary_log, indent=2))

    # Render Part 2b sentinels with trained LoRAs + face detailer, then assemble final 4-column comparison sheet
    run_sentinels_main([
        "--picks-file", str(args.picks_file),
        "--loras", json.dumps(chosen_loras),
        "--out", str(DEFAULT_2B_DIR),
        "--col-label", "2b LoRA",
    ])
    final_sheet = build_four_way_sheet(
        DEFAULT_2A_DIR / "ceiling_report.json",
        DEFAULT_2B_DIR / "ceiling_report.json",
        Path("data/scratch/ceiling/sentinels_final_4col.png"),
    )
    print(f"LoRA pipeline + Part 2b complete! Final 4-column sheet: {final_sheet}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
