"""Standalone Z-Image-Turbo wrapper for `scripts/ceiling/` (t2i + img2img face detailer; zero storyboard imports)."""

from __future__ import annotations

import contextlib
import gc
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

TRANSFORMER_FILE = "gguf/z-image-turbo-Q4_K_M.gguf"
ENCODER_FILE = "te/Qwen3-4B-Q4_K_M.gguf"
STEPS = 9
GUIDANCE = 0.0
MAX_TOKENS = 512

_GGUF_TO_HF = {
    "attn_q": "self_attn.q_proj",
    "attn_k": "self_attn.k_proj",
    "attn_v": "self_attn.v_proj",
    "attn_output": "self_attn.o_proj",
    "attn_q_norm": "self_attn.q_norm",
    "attn_k_norm": "self_attn.k_norm",
    "attn_norm": "input_layernorm",
    "ffn_norm": "post_attention_layernorm",
    "ffn_gate": "mlp.gate_proj",
    "ffn_up": "mlp.up_proj",
    "ffn_down": "mlp.down_proj",
}


def model_dir() -> Path:
    root = Path(os.environ.get("ECHOTALES_ZIMAGE_DIR") or Path.home() / ".cache/echotales/zimage")
    for rel in ("base/model_index.json", TRANSFORMER_FILE, ENCODER_FILE):
        if not (root / rel).exists():
            raise FileNotFoundError(f"Missing Z-Image weight file {root / rel}")
    return root


def _hf_name(gguf_name: str) -> str | None:
    if gguf_name == "token_embd.weight":
        return "embed_tokens.weight"
    if gguf_name == "output_norm.weight":
        return "norm.weight"
    if gguf_name == "output.weight":
        return None
    _, i, rest = gguf_name.split(".", 2)
    key, suffix = rest.rsplit(".", 1)
    return f"layers.{i}.{_GGUF_TO_HF[key]}.{suffix}"


def _load_encoder(root: Path):
    import gguf
    import torch
    from bitsandbytes.nn import Linear4bit, Params4bit
    from gguf.quants import dequantize
    from transformers import AutoConfig, Qwen3Model
    from transformers.models.qwen3.modeling_qwen3 import Qwen3RotaryEmbedding

    cfg = AutoConfig.from_pretrained(str(root / "base/text_encoder"))
    with torch.device("meta"):
        model = Qwen3Model(cfg)

    def get(path: str):
        obj: Any = model
        for part in path.split("."):
            obj = getattr(obj, part)
        return obj

    plain = (gguf.GGMLQuantizationType.F32, gguf.GGMLQuantizationType.F16)
    for t in gguf.GGUFReader(str(root / ENCODER_FILE)).tensors:
        name = _hf_name(t.name)
        if name is None:
            continue
        arr = t.data if t.tensor_type in plain else dequantize(t.data, t.tensor_type)
        w = torch.from_numpy(np.ascontiguousarray(arr).astype(np.float32, copy=False))
        w = w.reshape(tuple(reversed(t.shape))).to(torch.bfloat16)
        mod_path, pname = name.rsplit(".", 1)
        mod = get(mod_path)
        if isinstance(mod, torch.nn.Linear):
            lin = Linear4bit(
                mod.in_features, mod.out_features, bias=False, compute_dtype=torch.bfloat16, quant_type="nf4", device="meta"
            )
            lin.weight = Params4bit(w, requires_grad=False, quant_type="nf4").to("cuda")
            parent, _, child = mod_path.rpartition(".")
            setattr(get(parent), child, lin)
        else:
            setattr(mod, pname, torch.nn.Parameter(w.to("cuda"), requires_grad=False))
        del w, arr
    model.rotary_emb = Qwen3RotaryEmbedding(cfg).to("cuda")
    return model.eval()


def encode_prompts(prompts: list[str], root: Path | None = None) -> list[Any]:
    """Encode all prompts sequentially with Qwen3-4B (NF4), then free GPU VRAM cleanly."""
    import torch
    from transformers import AutoTokenizer

    root = root or model_dir()
    free_gib = torch.cuda.mem_get_info()[0] / 2**30
    if free_gib < 6.0:
        raise RuntimeError(f"Only {free_gib:.1f} GiB free GPU VRAM (need >=6.0 GiB); stop other GPU processes first.")

    tok = AutoTokenizer.from_pretrained(str(root / "base/tokenizer"))
    t0 = time.time()
    te = _load_encoder(root)
    embeds = []
    with torch.no_grad():
        for pr in prompts:
            txt = tok.apply_chat_template([{"role": "user", "content": pr}], tokenize=False, add_generation_prompt=True, enable_thinking=True)
            ids = tok(txt, return_tensors="pt").input_ids.cuda()
            hidden = te(input_ids=ids, output_hidden_states=True).hidden_states[-2]
            embeds.append(hidden[0].to(torch.bfloat16).cpu())
    del te
    gc.collect()
    torch.cuda.empty_cache()
    print(f"[zimage] encoded {len(prompts)} prompt(s) in {time.time() - t0:.1f}s")
    return embeds


def _load_transformer_and_vae(root: Path):
    import torch
    from diffusers import (
        AutoencoderKL,
        FlowMatchEulerDiscreteScheduler,
        GGUFQuantizationConfig,
        ZImageTransformer2DModel,
    )

    base = str(root / "base")
    transformer = ZImageTransformer2DModel.from_single_file(
        str(root / TRANSFORMER_FILE),
        config=base,
        subfolder="transformer",
        quantization_config=GGUFQuantizationConfig(compute_dtype=torch.bfloat16),
        torch_dtype=torch.bfloat16,
    ).to("cuda")
    vae = AutoencoderKL.from_pretrained(base, subfolder="vae", torch_dtype=torch.bfloat16).to("cuda")
    vae.enable_tiling()
    scheduler = FlowMatchEulerDiscreteScheduler.from_pretrained(base, subfolder="scheduler")
    return transformer, vae, scheduler


@dataclass(slots=True)
class RenderJob:
    prompt: str
    out_path: Path
    width: int
    height: int
    seed: int
    lora_path: Path | None = None
    lora_scale: float = 0.7
    negative_prompt: str = ""


def render_t2i_batch(jobs: list[RenderJob], *, root: Path | None = None) -> list[Path]:
    """Skip already existing `out_path`s, encode remaining prompts once, and render all images."""
    import torch
    from diffusers import ZImagePipeline

    pending = [j for j in jobs if not j.out_path.exists()]
    if not pending:
        print(f"[zimage] all {len(jobs)} image(s) already exist on disk; skipping render")
        return [j.out_path for j in jobs]

    root = root or model_dir()
    embeds = encode_prompts([j.prompt for j in pending], root=root)
    transformer, vae, scheduler = _load_transformer_and_vae(root)
    pipe = ZImagePipeline(scheduler=scheduler, vae=vae, text_encoder=None, tokenizer=None, transformer=transformer)

    active_lora: Path | None = None
    t_batch = time.time()
    for i, (job, emb) in enumerate(zip(pending, embeds, strict=True), 1):
        if job.lora_path != active_lora:
            if hasattr(pipe, "unload_lora_weights"):
                with contextlib.suppress(Exception):
                    pipe.unload_lora_weights()
            if job.lora_path and job.lora_path.exists():
                pipe.load_lora_weights(str(job.lora_path.parent), weight_name=job.lora_path.name, adapter_name="char")
                pipe.set_adapters(["char"], adapter_weights=[float(job.lora_scale)])
            active_lora = job.lora_path
        t0 = time.time()
        gen = torch.Generator("cuda").manual_seed(int(job.seed))
        w = max(256, (job.width // 16) * 16)
        h = max(256, (job.height // 16) * 16)
        img = pipe(
            prompt_embeds=[emb.to("cuda")],
            height=h,
            width=w,
            num_inference_steps=STEPS,
            guidance_scale=GUIDANCE,
            generator=gen,
        ).images[0]
        job.out_path.parent.mkdir(parents=True, exist_ok=True)
        img.save(job.out_path)
        elapsed = time.time() - t0
        eta = (time.time() - t_batch) / i * (len(pending) - i)
        print(f"[zimage] {i}/{len(pending)} {job.out_path.name} ({w}x{h}) in {elapsed:.1f}s (ETA {eta / 60:.1f}m)", flush=True)

    del pipe, transformer, vae
    gc.collect()
    torch.cuda.empty_cache()
    return [j.out_path for j in jobs]


@dataclass(slots=True)
class DetailJob:
    src_path: Path
    out_path: Path
    face_box: tuple[int, int, int, int]
    prompt: str
    seed: int
    strength: float = 0.42
    target_side: int = 896
    lora_path: Path | None = None
    lora_scale: float = 0.75
    anchor_ref_path: Path | None = None
    anchor_face_box: tuple[int, int, int, int] | None = None
    anchor_blend: float = 0.44


def _reinhard_match(src_rgb: np.ndarray, ref_rgb: np.ndarray) -> np.ndarray:
    """Match mean/std per RGB channel of `src_rgb` to `ref_rgb` lighting so pasted anchor crops blend naturally."""
    s = src_rgb.astype(np.float32)
    r = ref_rgb.astype(np.float32)
    out = np.empty_like(s)
    for c in range(3):
        sm, ss = float(s[..., c].mean()), max(1e-3, float(s[..., c].std()))
        rm, rs = float(r[..., c].mean()), max(1e-3, float(r[..., c].std()))
        ratio = min(1.8, max(0.55, rs / ss))
        out[..., c] = np.clip((s[..., c] - sm) * ratio + rm, 0.0, 255.0)
    return out.astype(np.uint8)


def _blend_anchor_face(crop_up: Image.Image, anchor_path: Path, anchor_box: tuple[int, int, int, int] | None, alpha_max: float) -> Image.Image:
    """Color-match and soft-feather an AnchorPortrait face crop onto `crop_up` before Img2Img denoising."""
    with Image.open(anchor_path) as aim_raw:
        aim = aim_raw.convert("RGB")
    aw, ah = aim.size
    if anchor_box is not None:
        ax0, ay0, ax1, ay1 = anchor_box
        pad_x = max(8, int((ax1 - ax0) * 0.28))
        pad_y = max(8, int((ay1 - ay0) * 0.28))
        face_crop = aim.crop((max(0, ax0 - pad_x), max(0, ay0 - pad_y), min(aw, ax1 + pad_x), min(ah, ay1 + pad_y)))
    else:
        face_crop = aim.crop((int(aw * 0.22), int(ah * 0.12), int(aw * 0.78), int(ah * 0.68)))

    cw, ch = crop_up.size
    # Map anchor crop into central ~60% of `crop_up` (which spans 1.9x detected face box)
    tx0, ty0 = int(cw * 0.20), int(ch * 0.20)
    tx1, ty1 = int(cw * 0.80), int(ch * 0.80)
    tw, th = max(32, tx1 - tx0), max(32, ty1 - ty0)
    resized_anchor = np.asarray(face_crop.resize((tw, th), Image.Resampling.LANCZOS))
    target_patch = np.asarray(crop_up.crop((tx0, ty0, tx1, ty1)))
    matched = Image.fromarray(_reinhard_match(resized_anchor, target_patch))

    mask = Image.new("L", (tw, th), 0)
    md = ImageDraw.Draw(mask)
    mx, my = int(tw * 0.14), int(th * 0.12)
    md.ellipse([(mx, my), (tw - mx, th - my)], fill=int(255 * max(0.0, min(1.0, alpha_max))))
    mask = mask.filter(ImageFilter.GaussianBlur(radius=max(6, int(min(tw, th) * 0.12))))
    out = crop_up.copy()
    out.paste(matched, (tx0, ty0), mask)
    return out


def render_face_detail_batch(jobs: list[DetailJob], *, root: Path | None = None) -> list[Path]:
    """YOLO-cropped 768-1024px face detailer via ZImageImg2ImgPipeline (denoise 0.35-0.5) + feathered paste-back."""
    import torch
    from diffusers import ZImageImg2ImgPipeline

    pending = [j for j in jobs if not j.out_path.exists()]
    if not pending:
        return [j.out_path for j in jobs]

    root = root or model_dir()
    embeds = encode_prompts([j.prompt for j in pending], root=root)
    transformer, vae, scheduler = _load_transformer_and_vae(root)
    pipe = ZImageImg2ImgPipeline(scheduler=scheduler, vae=vae, text_encoder=None, tokenizer=None, transformer=transformer)

    active_lora: Path | None = None
    for i, (job, emb) in enumerate(zip(pending, embeds, strict=True), 1):
        if job.lora_path != active_lora:
            if hasattr(pipe, "unload_lora_weights"):
                with contextlib.suppress(Exception):
                    pipe.unload_lora_weights()
            if job.lora_path and job.lora_path.exists():
                pipe.load_lora_weights(str(job.lora_path.parent), weight_name=job.lora_path.name, adapter_name="char")
                pipe.set_adapters(["char"], adapter_weights=[float(job.lora_scale)])
            active_lora = job.lora_path

        with Image.open(job.src_path) as im_raw:
            base_img = im_raw.convert("RGB")
        bw_img, bh_img = base_img.size
        fx0, fy0, fx1, fy1 = job.face_box
        fw, fh = max(32, fx1 - fx0), max(32, fy1 - fy0)
        cx, cy = (fx0 + fx1) / 2.0, (fy0 + fy1) / 2.0
        half = max(fw, fh) * 0.95
        cx0 = max(0, round(cx - half))
        cy0 = max(0, round(cy - half))
        cx1 = min(bw_img, round(cx + half))
        cy1 = min(bh_img, round(cy + half))
        cw, ch = cx1 - cx0, cy1 - cy0
        if cw < 32 or ch < 32:
            job.out_path.parent.mkdir(parents=True, exist_ok=True)
            base_img.save(job.out_path)
            continue

        crop = base_img.crop((cx0, cy0, cx1, cy1))
        up_side = max(768, min(1024, (job.target_side // 16) * 16))
        scale = up_side / max(cw, ch)
        up_w = max(256, (round(cw * scale) // 16) * 16)
        up_h = max(256, (round(ch * scale) // 16) * 16)
        crop_up = crop.resize((up_w, up_h), Image.Resampling.LANCZOS)
        if job.anchor_ref_path and job.anchor_ref_path.exists():
            crop_up = _blend_anchor_face(crop_up, job.anchor_ref_path, job.anchor_face_box, job.anchor_blend)

        # Ensure >= 3 effective denoising steps with FlowMatchEulerDiscreteScheduler when strength is 0.35-0.5
        gen = torch.Generator("cuda").manual_seed(int(job.seed))
        steps_eff = 12
        refined_up = pipe(
            prompt_embeds=[emb.to("cuda")],
            image=crop_up,
            strength=float(job.strength),
            height=up_h,
            width=up_w,
            num_inference_steps=steps_eff,
            guidance_scale=GUIDANCE,
            generator=gen,
        ).images[0]
        refined = refined_up.resize((cw, ch), Image.Resampling.LANCZOS)

        # Feathered elliptical alpha mask inside crop box so paste-back has zero seam
        mask = Image.new("L", (cw, ch), 0)
        mdraw = ImageDraw.Draw(mask)
        mx, my = max(4, int(cw * 0.08)), max(4, int(ch * 0.08))
        mdraw.ellipse([(mx, my), (cw - mx, ch - my)], fill=255)
        mask = mask.filter(ImageFilter.GaussianBlur(radius=max(8, int(min(cw, ch) * 0.09))))

        comp = base_img.copy()
        comp.paste(refined, (cx0, cy0), mask)
        job.out_path.parent.mkdir(parents=True, exist_ok=True)
        comp.save(job.out_path)
        print(f"[detailer] {i}/{len(pending)} {job.out_path.name} ({up_w}x{up_h}, s={job.strength})", flush=True)

    del pipe, transformer, vae
    gc.collect()
    torch.cuda.empty_cache()
    return [j.out_path for j in jobs]


def derive_epoch_reference(
    parent_ref: Path,
    age_delta: str,
    attire: str,
    *,
    face_dna: str,
    style_prefix: str,
    out_dir: Path,
    strengths: tuple[float, ...] = (0.55, 0.57, 0.59, 0.60, 0.62, 0.63, 0.65, 0.66, 0.67, 0.68, 0.69, 0.70),
    variations: tuple[str, ...] = (
        "front facing steady camera",
        "slight three-quarter angle left",
        "slight three-quarter angle right",
        "close chest-up front portrait",
    ),
    seed_base: int = 22000,
    width: int = 576,
    height: int = 768,
    lora_path: Path | None = None,
    lora_scale: float = 0.6,
    root: Path | None = None,
) -> list[dict[str, Any]]:
    """Derive a younger/older epoch reference portrait suite via img2img from an approved `parent_ref`."""
    import torch
    from diffusers import ZImageImg2ImgPipeline

    out_dir.mkdir(parents=True, exist_ok=True)
    with Image.open(parent_ref) as im_raw:
        parent_img = im_raw.convert("RGB")
    w = max(256, (width // 16) * 16)
    h = max(256, (height // 16) * 16)
    parent_resized = parent_img.resize((w, h), Image.Resampling.LANCZOS)

    records: list[dict[str, Any]] = []
    prompts: list[str] = []
    pending_idxs: list[int] = []

    for i, st in enumerate(strengths):
        out_p = out_dir / f"{i + 1:02d}.png"
        pose = variations[i % len(variations)]
        prompt = (
            f"{style_prefix} {pose}. {age_delta}, preserving the exact same person's facial identity and "
            f"{face_dna}. Wearing {attire}. Clean uninjured skin."
        )
        rec = {
            "idx": i + 1,
            "path": str(out_p),
            "strength": float(st),
            "seed": seed_base + i * 31,
            "prompt": prompt,
        }
        records.append(rec)
        if not out_p.exists():
            prompts.append(prompt)
            pending_idxs.append(i)

    if not pending_idxs:
        return records

    root = root or model_dir()
    embeds = encode_prompts(prompts, root=root)
    transformer, vae, scheduler = _load_transformer_and_vae(root)
    pipe = ZImageImg2ImgPipeline(scheduler=scheduler, vae=vae, text_encoder=None, tokenizer=None, transformer=transformer)
    if lora_path and lora_path.exists():
        pipe.load_lora_weights(str(lora_path.parent), weight_name=lora_path.name, adapter_name="epoch_parent")
        pipe.set_adapters(["epoch_parent"], adapter_weights=[float(lora_scale)])

    for rec_i, emb in zip(pending_idxs, embeds, strict=True):
        rec = records[rec_i]
        gen = torch.Generator("cuda").manual_seed(int(rec["seed"]))
        t0 = time.time()
        # 12 inference steps so strength 0.55..0.70 executes 6..8 clean Euler steps
        out_im = pipe(
            prompt_embeds=[emb.to("cuda")],
            image=parent_resized,
            strength=float(rec["strength"]),
            height=h,
            width=w,
            num_inference_steps=12,
            guidance_scale=GUIDANCE,
            generator=gen,
        ).images[0]
        out_im.save(rec["path"])
        print(
            f"[epoch_derive] {rec['idx']:02d}/{len(records)} strength={rec['strength']:.2f} "
            f"-> {Path(rec['path']).name} in {time.time() - t0:.1f}s",
            flush=True,
        )

    del pipe, transformer, vae
    gc.collect()
    torch.cuda.empty_cache()
    return records


def generate_fy2_face_transfer_candidates(
    parent_ref: Path,
    parent_face_box: tuple[int, int, int, int],
    teen_bases: list[dict[str, Any]],
    *,
    crop_prompt: str,
    refine_prompts: list[str],
    out_dir: Path,
    crop_strength: float = 0.52,
    refine_strength: float = 0.30,
    seed_base: int = 24000,
    root: Path | None = None,
) -> list[dict[str, Any]]:
    """Crop fy_body1 face -> img2img (0.45-0.60) age-down -> feathered inner-face inpaint onto teen bases -> light refine (0.25-0.35)."""
    import torch
    from diffusers import ZImageImg2ImgPipeline

    out_dir.mkdir(parents=True, exist_ok=True)
    crop_out = out_dir / "aged_down_crop.png"
    records: list[dict[str, Any]] = []
    pending_bases: list[tuple[int, dict[str, Any], str, Path]] = []

    for i, (base_rec, r_prompt) in enumerate(zip(teen_bases, refine_prompts, strict=True), 1):
        out_p = out_dir / f"xf_{i:02d}.png"
        rec = {
            "idx": i,
            "source_t2i_idx": base_rec["idx"],
            "source_t2i_path": str(base_rec["path"]),
            "path": str(out_p),
            "crop_strength": float(crop_strength),
            "refine_strength": float(refine_strength),
            "seed": seed_base + i * 29,
        }
        records.append(rec)
        if not out_p.exists():
            pending_bases.append((i, base_rec, r_prompt, out_p))

    if not pending_bases and crop_out.exists():
        return records

    prompts_needed: list[str] = []
    if not crop_out.exists():
        prompts_needed.append(crop_prompt)
    prompts_needed.extend(r_prompt for _, _, r_prompt, _ in pending_bases)

    root = root or model_dir()
    embeds = encode_prompts(prompts_needed, root=root)
    transformer, vae, scheduler = _load_transformer_and_vae(root)
    pipe = ZImageImg2ImgPipeline(scheduler=scheduler, vae=vae, text_encoder=None, tokenizer=None, transformer=transformer)

    emb_iter = iter(embeds)
    if not crop_out.exists():
        crop_emb = next(emb_iter)
        with Image.open(parent_ref) as im_raw:
            p_im = im_raw.convert("RGB")
        pw, ph = p_im.size
        fx0, fy0, fx1, fy1 = parent_face_box
        pad_x = max(8, int((fx1 - fx0) * 0.25))
        pad_y = max(8, int((fy1 - fy0) * 0.25))
        src_crop = p_im.crop((max(0, fx0 - pad_x), max(0, fy0 - pad_y), min(pw, fx1 + pad_x), min(ph, fy1 + pad_y)))
        src_512 = src_crop.resize((512, 512), Image.Resampling.LANCZOS)
        gen = torch.Generator("cuda").manual_seed(seed_base)
        aged_crop = pipe(
            prompt_embeds=[crop_emb.to("cuda")],
            image=src_512,
            strength=float(crop_strength),
            height=512,
            width=512,
            num_inference_steps=12,
            guidance_scale=GUIDANCE,
            generator=gen,
        ).images[0]
        aged_crop.save(crop_out)
        print(f"[fy2_xfer] saved aged-down face crop s={crop_strength:.2f} -> {crop_out.name}", flush=True)

    with Image.open(crop_out) as im_c:
        aged_im = im_c.convert("RGB")
    # Center 68% of the 512x512 padded crop corresponds roughly to the inner face region
    aw, ah = aged_im.size
    inner_face = aged_im.crop((int(aw * 0.14), int(ah * 0.14), int(aw * 0.86), int(ah * 0.86)))

    for idx_i, base_rec, _, out_p in pending_bases:
        emb = next(emb_iter)
        with Image.open(base_rec["path"]) as b_raw:
            base_im = b_raw.convert("RGB")
        bw, bh = base_im.size
        bx0, by0, bx1, by1 = base_rec["face_box"]
        fw, fh = max(32, bx1 - bx0), max(32, by1 - by0)
        patch = inner_face.resize((fw, fh), Image.Resampling.LANCZOS)

        # Feathered elliptical inner-face mask leaving teen jaw perimeter/hair/neck untouched
        mask = Image.new("L", (fw, fh), 0)
        mdraw = ImageDraw.Draw(mask)
        mx, my = max(4, int(fw * 0.12)), max(4, int(fh * 0.12))
        mdraw.ellipse([(mx, my), (fw - mx, fh - my)], fill=255)
        mask = mask.filter(ImageFilter.GaussianBlur(radius=max(6, int(min(fw, fh) * 0.10))))

        comp = base_im.copy()
        comp.paste(patch, (bx0, by0), mask)
        w = max(256, (bw // 16) * 16)
        h = max(256, (bh // 16) * 16)
        comp = comp.resize((w, h), Image.Resampling.LANCZOS)

        gen = torch.Generator("cuda").manual_seed(seed_base + idx_i * 29)
        t0 = time.time()
        refined = pipe(
            prompt_embeds=[emb.to("cuda")],
            image=comp,
            strength=float(refine_strength),
            height=h,
            width=w,
            num_inference_steps=12,
            guidance_scale=GUIDANCE,
            generator=gen,
        ).images[0]
        refined.save(out_p)
        print(f"[fy2_xfer] {idx_i}/{len(records)} base=t2i#{base_rec['idx']:02d} refine={refine_strength:.2f} -> {out_p.name} in {time.time() - t0:.1f}s", flush=True)

    del pipe, transformer, vae
    gc.collect()
    torch.cuda.empty_cache()
    return records


def extract_depth_map(image_path: Path, out_path: Path) -> Path:
    """Compute a structural ControlNet guide (cached Depth-Anything-V2 if complete, else multi-scale Canny edges)."""
    if out_path.exists():
        return out_path
    import cv2

    with Image.open(image_path) as raw:
        im = raw.convert("RGB")
        w, h = im.size

    da_snaps = list(Path.home().glob(".cache/huggingface/hub/models--depth-anything--Depth-Anything-V2-Small-hf/snapshots/*/config.json"))
    if da_snaps:
        import torch
        from transformers import AutoModelForDepthEstimation

        mod = AutoModelForDepthEstimation.from_pretrained(str(da_snaps[0].parent), local_files_only=True).to("cuda").eval()
        arr_in = np.asarray(im.resize((518, 518), Image.Resampling.BICUBIC), dtype=np.float32) / 255.0
        mean = np.array([0.485, 0.456, 0.406], dtype=np.float32)
        std = np.array([0.229, 0.224, 0.225], dtype=np.float32)
        pix = torch.from_numpy(((arr_in - mean) / std).transpose(2, 0, 1)).unsqueeze(0).to("cuda")
        with torch.no_grad():
            pred = mod(pixel_values=pix).predicted_depth
        depth = torch.nn.functional.interpolate(pred.unsqueeze(1), size=(h, w), mode="bicubic", align_corners=False).squeeze()
        arr = depth.detach().float().cpu().numpy()
        mn, mx = float(arr.min()), float(arr.max())
        norm = ((arr - mn) / max(1e-5, mx - mn) * 255.0).clip(0, 255).astype(np.uint8)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        Image.fromarray(norm, mode="L").convert("RGB").save(out_path)
        del mod, pix, pred, depth
        gc.collect()
        torch.cuda.empty_cache()
        return out_path

    # Clean structural Canny edge map (architectural columns, shrine tiers, horizon, window lattice)
    gray = cv2.cvtColor(np.asarray(im), cv2.COLOR_RGB2GRAY)
    blur = cv2.GaussianBlur(gray, (5, 5), 1.2)
    edges = cv2.Canny(blur, 55, 140)
    edges = cv2.dilate(edges, np.ones((2, 2), np.uint8), iterations=1)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(edges, mode="L").convert("RGB").save(out_path)
    return out_path


@dataclass(slots=True)
class ControlNetJob:
    prompt: str
    control_image_path: Path
    out_path: Path
    width: int
    height: int
    seed: int
    control_scale: float = 0.45
    lora_path: Path | None = None
    lora_scale: float = 0.7


def render_controlnet_batch(jobs: list[ControlNetJob], *, root: Path | None = None) -> list[Path]:
    """Render geometry-locked panels via cached `Z-Image-Turbo-Fun-Controlnet-Union-2.1` (0 missing/unexpected keys)."""
    import torch
    from diffusers import ZImageControlNetInpaintPipeline, ZImageControlNetModel
    from safetensors.torch import load_file

    pending = [j for j in jobs if not j.out_path.exists()]
    if not pending:
        print(f"[zimage-cn] all {len(jobs)} image(s) already exist; skipping render")
        return [j.out_path for j in jobs]

    cn_cands = sorted(
        Path.home().glob(".cache/huggingface/hub/models--alibaba-pai--Z-Image-Turbo-Fun-Controlnet-Union-2.1/snapshots/*/*.safetensors")
    )
    if not cn_cands:
        raise FileNotFoundError("Missing Z-Image-Turbo-Fun-Controlnet-Union-2.1 safetensors in HuggingFace cache")

    root = root or model_dir()
    embeds = encode_prompts([j.prompt for j in pending], root=root)
    sd = load_file(str(cn_cands[0]))
    cn = ZImageControlNetModel(
        control_layers_places=[0, 2, 4],
        control_refiner_layers_places=[0, 1],
        control_in_dim=33,
        add_control_noise_refiner="control_noise_refiner",
    ).to(torch.bfloat16)
    cn.load_state_dict(sd, strict=True)
    cn = cn.to("cuda")

    transformer, vae, scheduler = _load_transformer_and_vae(root)
    if hasattr(vae, "enable_tiling"):
        vae.enable_tiling()
    if hasattr(vae, "enable_slicing"):
        vae.enable_slicing()
    pipe = ZImageControlNetInpaintPipeline(
        scheduler=scheduler, vae=vae, text_encoder=None, tokenizer=None, transformer=transformer, controlnet=cn
    )

    latent_queue: list[tuple[ControlNetJob, int, int, torch.Tensor, float]] = []
    active_lora: Path | None = None
    for _i, (job, emb) in enumerate(zip(pending, embeds, strict=True), 1):
        if job.lora_path != active_lora:
            if hasattr(pipe, "unload_lora_weights"):
                with contextlib.suppress(Exception):
                    pipe.unload_lora_weights()
            if job.lora_path and job.lora_path.exists():
                pipe.load_lora_weights(str(job.lora_path.parent), weight_name=job.lora_path.name, adapter_name="char")
                pipe.set_adapters(["char"], adapter_weights=[float(job.lora_scale)])
            active_lora = job.lora_path

        w = max(256, (job.width // 16) * 16)
        h = max(256, (job.height // 16) * 16)
        with Image.open(job.control_image_path) as c_raw:
            c_im = c_raw.convert("RGB").resize((w, h), Image.Resampling.LANCZOS)
        # Full-white mask + neutral base instructs Union-2.1 to generate fresh content respecting `control_image` depth/edges
        blank_im = Image.new("RGB", (w, h), (127, 127, 127))
        full_mask = Image.new("L", (w, h), 255)
        gen = torch.Generator("cuda").manual_seed(int(job.seed))
        t0 = time.time()
        lat = pipe(
            prompt_embeds=[emb.to("cuda")],
            height=h,
            width=w,
            image=blank_im,
            mask_image=full_mask,
            control_image=c_im,
            controlnet_conditioning_scale=float(job.control_scale),
            num_inference_steps=STEPS,
            guidance_scale=GUIDANCE,
            generator=gen,
            output_type="latent",
        ).images
        latent_queue.append((job, w, h, lat.detach().cpu(), time.time() - t0))
        del lat
        torch.cuda.empty_cache()

    img_proc = pipe.image_processor
    del pipe, cn, transformer
    gc.collect()
    torch.cuda.empty_cache()

    with torch.inference_mode():
        for i, (job, w, h, lat_cpu, dt) in enumerate(latent_queue, 1):
            t_dec = time.time()
            lat = lat_cpu.to(device="cuda", dtype=vae.dtype)
            lat = (lat / vae.config.scaling_factor) + vae.config.shift_factor
            dec = vae.decode(lat, return_dict=False)[0]
            out_im = img_proc.postprocess(dec, output_type="pil")[0]
            job.out_path.parent.mkdir(parents=True, exist_ok=True)
            out_im.save(job.out_path)
            print(f"[zimage-cn] {i}/{len(pending)} {job.out_path.name} ({w}x{h}, scale={job.control_scale}) in {dt + (time.time() - t_dec):.1f}s", flush=True)

    del vae
    gc.collect()
    torch.cuda.empty_cache()
    return [j.out_path for j in jobs]
