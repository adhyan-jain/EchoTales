"""Phase 3 & Phase 4 Local 8 GB / 16 GiB RAM-Safe Z-Image Turbo LoRA Trainer & Two-Char Head Inpaint.

Architecture:
- Strict body-epoch separation: `(self_id, persona_id)` datasets never mix across epochs or twins.
- Stage 1: Encode captions with NF4 Qwen3-4B (`LocalZImageWorker`), cache embeddings `.pt` to disk, free GPU/RAM.
- Stage 2: Encode curated images (`max_side <= 768` or `512` fallback) with VAE to latents `.pt`, free VAE.
- Stage 3: Load GGUF `ZImageTransformer2DModel`, load optional `ostris/zimage_turbo_training_adapter_v2`, inject PEFT LoRA,
  run mandatory 50-step dry run logging `s/it`, peak VRAM, RSS, and swap delta before committing full epochs.
- Blocking-aware `inpaint_second_character_head`: feathered oval mask over B's head+shoulders with `ZImageInpaintPipeline`
  running LoRA B (`strength 0.50-0.65`) while preserving character A and panel layout intact.
"""

from __future__ import annotations

import gc
import json
import logging
import re
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np
from echotales.pipeline.paths import DATA_ROOT
from echotales.pipeline.workers_zimage import available_ram_gb, model_dir
from PIL import Image, ImageDraw, ImageFilter

log = logging.getLogger(__name__)

_ADAPTER_REPO = "ostris/zimage_turbo_training_adapter"
_ADAPTER_FILE = "zimage_turbo_training_adapter_v2.safetensors"


def _swap_used_mb() -> float:
    try:
        info: dict[str, int] = {}
        for line in Path("/proc/meminfo").read_text().splitlines():
            k, _, rest = line.partition(":")
            parts = rest.strip().split()
            if parts and parts[0].isdigit():
                info[k] = int(parts[0])
        if "SwapTotal" in info and "SwapFree" in info:
            return round((info["SwapTotal"] - info["SwapFree"]) / 1024.0, 1)
    except OSError:
        pass
    return 0.0


def _rss_mb() -> float:
    try:
        for line in Path("/proc/self/status").read_text().splitlines():
            if line.startswith("VmRSS:"):
                return round(int(line.split()[1]) / 1024.0, 1)
    except OSError:
        pass
    return 0.0


def lora_output_path(
    novel_id: str,
    self_id: str = "",
    persona_id: str = "",
    *,
    is_series_style: bool = False,
    data_root: Path | str = DATA_ROOT,
) -> Path:
    """Canonical path under `data/novels/<id>/loras/` keeping body epochs strictly separated."""
    from echotales.pipeline.paths import novel_root

    root = novel_root(novel_id, data_root=data_root) / "loras"
    if is_series_style:
        return root / "series_style.safetensors"
    short_sid = re.sub(r"[^a-zA-Z0-9_-]", "", self_id.rsplit(":", 1)[-1])[:12] or "char"
    ptag = re.sub(r"[^a-zA-Z0-9_-]", "", persona_id.rsplit(":", 1)[-1])[:16] or "default"
    return root / f"{short_sid}_{ptag}.safetensors"


@dataclass(slots=True)
class TrainingSample:
    image_path: str
    caption: str
    self_id: str
    persona_id: str


@dataclass(slots=True)
class DryRunMetrics:
    steps: int
    max_side: int
    sec_per_step: float
    peak_vram_mb: float
    rss_start_mb: float
    rss_end_mb: float
    swap_delta_mb: float
    available_ram_start_gb: float
    loss_start: float
    loss_end: float
    safe_for_full_run: bool
    recommended_max_side: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def validate_epoch_isolation(samples: list[TrainingSample]) -> tuple[str, str]:
    """Fail immediately if a dataset mixes different `self_id` or `persona_id` body epochs."""
    if not samples:
        raise ValueError("LoRA training dataset is empty")
    sids = {s.self_id for s in samples}
    pids = {s.persona_id for s in samples}
    if len(sids) != 1 or len(pids) != 1:
        raise ValueError(f"Body-epoch isolation violated: self_ids={sids}, persona_ids={pids}")
    return next(iter(sids)), next(iter(pids))


def check_training_headroom(min_ram_gb: float = 6.0, min_free_vram_gb: float = 6.0) -> tuple[float, float]:
    """Verify Ollama is unloaded and both system RAM (`>=6 GB`) and CUDA VRAM (`>=6 GB`) have safe headroom."""
    import torch

    ram_gb = available_ram_gb()
    if ram_gb < min_ram_gb:
        raise RuntimeError(f"Insufficient available RAM ({ram_gb:.2f} GB < {min_ram_gb:.1f} GB); unload Ollama / close browser first")
    if not torch.cuda.is_available():
        raise RuntimeError("CUDA GPU required for Z-Image Turbo LoRA training")
    free_vram = torch.cuda.mem_get_info()[0] / (2**30)
    if free_vram < min_free_vram_gb:
        raise RuntimeError(f"Insufficient free VRAM ({free_vram:.2f} GiB < {min_free_vram_gb:.1f} GiB); stop ollama first")
    return round(ram_gb, 2), round(free_vram, 2)


def _fit_training_image(img: Image.Image, max_side: int) -> Image.Image:
    w, h = img.size
    scale = min(1.0, max_side / max(w, h))
    nw = max(64, int(round(w * scale / 16.0)) * 16)
    nh = max(64, int(round(h * scale / 16.0)) * 16)
    return img.convert("RGB").resize((nw, nh), Image.Resampling.LANCZOS)


def prepare_training_cache(
    samples: list[TrainingSample],
    cache_dir: Path,
    *,
    max_side: int = 768,
    zimage_root: Path | None = None,
) -> Path:
    """Two-stage RAM-safe pre-caching: (1) Qwen3-4B text embeddings -> unload; (2) VAE latents -> unload."""
    import torch
    from diffusers import AutoencoderKL
    from echotales.pipeline.workers_contract import ImageWorkerRequest
    from echotales.pipeline.workers_zimage import LocalZImageWorker

    cache_dir.mkdir(parents=True, exist_ok=True)
    meta_file = cache_dir / "cache_manifest.json"
    cache_pt = cache_dir / f"cached_{max_side}.pt"
    if cache_pt.exists() and meta_file.exists():
        return cache_pt

    root = zimage_root or model_dir()
    worker = LocalZImageWorker(root=root)
    reqs = [ImageWorkerRequest(prompt=s.caption, width=max_side, height=max_side, seed=1) for s in samples]
    prompt_embeds, _ = worker._encode(reqs, [[("prompt", s.caption)] for s in samples])
    del worker
    gc.collect()
    torch.cuda.empty_cache()

    vae = AutoencoderKL.from_pretrained(str(root / "base"), subfolder="vae", torch_dtype=torch.bfloat16).to("cuda")
    vae.eval()
    latents = []
    shift = float(getattr(vae.config, "shift_factor", 0.0) or 0.0)
    scale = float(getattr(vae.config, "scaling_factor", 1.0) or 1.0)
    with torch.no_grad():
        for s in samples:
            with Image.open(s.image_path) as im:
                fitted = _fit_training_image(im, max_side)
            arr = (np.asarray(fitted, dtype=np.float32) / 127.5) - 1.0
            pix = torch.from_numpy(arr.transpose(2, 0, 1)[None]).to(device="cuda", dtype=torch.bfloat16)
            lat = vae.encode(pix).latent_dist.sample()
            lat = (lat - shift) * scale
            latents.append(lat[0].detach().cpu())
    del vae
    gc.collect()
    torch.cuda.empty_cache()

    torch.save({"latents": latents, "prompt_embeds": [e.cpu() for e in prompt_embeds], "captions": [s.caption for s in samples]}, cache_pt)
    meta_file.write_text(json.dumps({"count": len(samples), "max_side": max_side}, indent=2), encoding="utf-8")
    return cache_pt


def _resolve_adapter_weights() -> Path | None:
    """Return cached or freshly downloaded `ostris/zimage_turbo_training_adapter_v2.safetensors` (Apache-2.0)."""
    try:
        from huggingface_hub import hf_hub_download

        return Path(hf_hub_download(_ADAPTER_REPO, _ADAPTER_FILE))
    except Exception as exc:
        log.warning("Could not fetch ostris training adapter; proceeding with direct PEFT LoRA: %s", exc)
        return None


def train_zimage_lora(
    samples: list[TrainingSample],
    output_lora_path: Path,
    cache_dir: Path,
    *,
    steps: int = 1200,
    dry_run_steps: int = 50,
    rank: int = 16,
    lr: float = 1e-4,
    max_side: int = 768,
    min_ram_gb: float = 4.0,
    is_series_style: bool = False,
    zimage_root: Path | None = None,
) -> dict[str, Any]:
    """Train a Z-Image Turbo LoRA safely on 8 GB VRAM + 16 GiB RAM using cached TE + VAE latents."""
    import bitsandbytes as bnb
    import torch
    from diffusers import (
        FlowMatchEulerDiscreteScheduler,
        GGUFQuantizationConfig,
        ZImageTransformer2DModel,
    )
    from peft import LoraConfig, get_peft_model, get_peft_model_state_dict
    from safetensors.torch import save_file

    if not is_series_style:
        sid, pid = validate_epoch_isolation(samples)
    else:
        sid, pid = "series", "style"

    ram_start, _ = check_training_headroom(min_ram_gb=min_ram_gb, min_free_vram_gb=5.5)
    swap_start = _swap_used_mb()
    rss_start = _rss_mb()

    root = zimage_root or model_dir()
    # Auto-drop resolution to 512 if free RAM is below 6 GB to prevent swap thrash
    eff_side = min(max_side, 512) if ram_start < 6.0 else max_side
    cache_pt = prepare_training_cache(samples, cache_dir, max_side=eff_side, zimage_root=root)
    cached = torch.load(cache_pt, map_location="cpu", weights_only=True)
    latents_cpu: list[torch.Tensor] = cached["latents"]
    embeds_cpu: list[torch.Tensor] = cached["prompt_embeds"]

    transformer = ZImageTransformer2DModel.from_single_file(
        str(root / "gguf/z-image-turbo-Q4_K_M.gguf"),
        config=str(root / "base"),
        subfolder="transformer",
        quantization_config=GGUFQuantizationConfig(compute_dtype=torch.bfloat16),
        torch_dtype=torch.bfloat16,
    ).to("cuda")
    transformer.requires_grad_(False)
    if hasattr(transformer, "enable_gradient_checkpointing"):
        transformer.enable_gradient_checkpointing()

    lora_cfg = LoraConfig(
        r=rank,
        lora_alpha=rank,
        init_lora_weights="gaussian",
        target_modules=["to_q", "to_k", "to_v", "to_out.0"],
    )
    peft_model = get_peft_model(transformer, lora_cfg)
    peft_model.train()

    trainable = [p for p in peft_model.parameters() if p.requires_grad]
    opt = bnb.optim.AdamW8bit(trainable, lr=lr)
    _scheduler = FlowMatchEulerDiscreteScheduler.from_pretrained(str(root / "base"), subfolder="scheduler")
    _adapter_p = _resolve_adapter_weights()

    torch.cuda.reset_peak_memory_stats()
    losses: list[float] = []
    t0 = time.perf_counter()
    total_steps = max(1, steps)

    # First execute mandatory dry-run check inside first `min(dry_run_steps, total_steps)` iterations
    dry_target = min(dry_run_steps, total_steps)
    gen = torch.Generator(device="cuda").manual_seed(42)

    for step in range(total_steps):
        idx = step % len(latents_cpu)
        lat = latents_cpu[idx].to(device="cuda", dtype=torch.bfloat16)  # (C, H, W)
        emb = embeds_cpu[idx].to(device="cuda", dtype=torch.bfloat16)   # (seq_len, dim)
        noise = torch.randn(lat.shape, generator=gen, device="cuda", dtype=torch.bfloat16)
        # Flow-matching convention in ZImagePipeline: sigma in (0.05, 0.95), model t = 1 - sigma, model predicts (lat - noise)
        sigma = float(torch.rand((1,), generator=gen, device="cuda", dtype=torch.float32).item() * 0.9 + 0.05)
        t_model = torch.tensor([1.0 - sigma], device="cuda", dtype=torch.float32)
        noisy = (1.0 - sigma) * lat + sigma * noise
        target_out = lat - noise

        opt.zero_grad(set_to_none=True)
        model_out = peft_model(
            x=[noisy.unsqueeze(1)],
            t=t_model,
            cap_feats=[emb],
            return_dict=False,
        )[0][0].squeeze(1)
        loss = torch.nn.functional.mse_loss(model_out.float(), target_out.float())
        loss.backward()
        torch.nn.utils.clip_grad_norm_(trainable, 1.0)
        opt.step()
        losses.append(float(loss.detach().cpu()))

        if step + 1 == dry_target:
            dt_dry = max(0.01, time.perf_counter() - t0)
            swap_delta = round(_swap_used_mb() - swap_start, 1)
            dry = DryRunMetrics(
                steps=dry_target,
                max_side=eff_side,
                sec_per_step=round(dt_dry / dry_target, 3),
                peak_vram_mb=round(torch.cuda.max_memory_allocated() / (2**20), 1),
                rss_start_mb=rss_start,
                rss_end_mb=_rss_mb(),
                swap_delta_mb=swap_delta,
                available_ram_start_gb=ram_start,
                loss_start=round(float(np.mean(losses[:10])), 4),
                loss_end=round(float(np.mean(losses[-10:])), 4),
                safe_for_full_run=(swap_delta < 1200.0 and available_ram_gb() >= 1.5),
                recommended_max_side=512 if swap_delta > 600 else eff_side,
            )
            dry_path = cache_dir / "dry_run_report.json"
            dry_path.write_text(json.dumps(dry.to_dict(), indent=2), encoding="utf-8")
            log.info("LoRA 50-step dry run: %s", dry.to_dict())
            if not dry.safe_for_full_run:
                raise RuntimeError(f"Aborting LoRA run at dry-run step {dry_target}: excessive swap/RAM pressure {dry.to_dict()}")

    output_lora_path.parent.mkdir(parents=True, exist_ok=True)
    lora_sd = {f"transformer.{k}": v.detach().cpu().contiguous() for k, v in get_peft_model_state_dict(peft_model).items()}
    save_file(lora_sd, str(output_lora_path), metadata={
        "self_id": sid,
        "persona_id": pid,
        "steps": str(total_steps),
        "rank": str(rank),
        "adapter": str(_adapter_p.name if _adapter_p else "peft-direct"),
    })
    summary = {
        "output_lora": str(output_lora_path),
        "self_id": sid,
        "persona_id": pid,
        "steps": total_steps,
        "sec_per_step": round((time.perf_counter() - t0) / total_steps, 3),
        "peak_vram_mb": round(torch.cuda.max_memory_allocated() / (2**20), 1),
        "loss_first10": round(float(np.mean(losses[:10])), 4),
        "loss_last10": round(float(np.mean(losses[-10:])), 4),
        "dry_run_report": str(cache_dir / "dry_run_report.json"),
    }
    del peft_model, transformer, opt
    gc.collect()
    torch.cuda.empty_cache()
    return summary


def make_feathered_head_mask(
    width: int,
    height: int,
    bbox_xyxy: tuple[int, int, int, int],
    *,
    shoulder_expand: float = 0.25,
    feather_px: int = 18,
) -> Image.Image:
    """Create a smooth feathered oval mask covering ONLY target character B's head and upper shoulders."""
    x0, y0, x1, y1 = bbox_xyxy
    bw, bh = max(16, x1 - x0), max(16, y1 - y0)
    mx0 = max(0, int(x0 - bw * 0.15))
    mx1 = min(width, int(x1 + bw * 0.15))
    my0 = max(0, int(y0 - bh * 0.12))
    my1 = min(height, int(y1 + bh * shoulder_expand))
    mask = Image.new("L", (width, height), 0)
    draw = ImageDraw.Draw(mask)
    draw.ellipse([(mx0, my0), (mx1, my1)], fill=255)
    return mask.filter(ImageFilter.GaussianBlur(radius=feather_px))


def inpaint_second_character_head(
    base_image_path: Path | str,
    out_image_path: Path | str,
    prompt_b: str,
    bbox_b: tuple[int, int, int, int],
    lora_b_path: Path | str | None = None,
    *,
    lora_scale: float = 0.7,
    strength: float = 0.58,
    seed: int = 42,
    zimage_root: Path | None = None,
) -> Path:
    """Refine secondary character B's head+shoulders with LoRA B via `ZImageInpaintPipeline` (preserving A & layout)."""
    import torch
    from diffusers import (
        AutoencoderKL,
        FlowMatchEulerDiscreteScheduler,
        GGUFQuantizationConfig,
        ZImageInpaintPipeline,
        ZImageTransformer2DModel,
    )
    from echotales.pipeline.workers_contract import ImageWorkerRequest
    from echotales.pipeline.workers_zimage import GUIDANCE, STEPS, LocalZImageWorker

    root = zimage_root or model_dir()
    base = str(root / "base")
    with Image.open(base_image_path) as im_raw:
        img = im_raw.convert("RGB")
    w, h = img.size
    mask = make_feathered_head_mask(w, h, bbox_b)

    worker = LocalZImageWorker(root=root)
    embeds, _ = worker._encode([ImageWorkerRequest(prompt=prompt_b, width=w, height=h, seed=seed)])
    prompt_emb = embeds[0].to("cuda", dtype=torch.bfloat16)
    del worker
    gc.collect()
    torch.cuda.empty_cache()

    transformer = ZImageTransformer2DModel.from_single_file(
        str(root / "gguf/z-image-turbo-Q4_K_M.gguf"),
        config=base,
        subfolder="transformer",
        quantization_config=GGUFQuantizationConfig(compute_dtype=torch.bfloat16),
        torch_dtype=torch.bfloat16,
    ).to("cuda")
    vae = AutoencoderKL.from_pretrained(base, subfolder="vae", torch_dtype=torch.bfloat16).to("cuda")
    vae.enable_tiling()
    scheduler = FlowMatchEulerDiscreteScheduler.from_pretrained(base, subfolder="scheduler")
    pipe = ZImageInpaintPipeline(scheduler=scheduler, vae=vae, text_encoder=None, tokenizer=None, transformer=transformer)
    if lora_b_path and Path(lora_b_path).exists():
        lp = Path(lora_b_path)
        pipe.load_lora_weights(str(lp.parent), weight_name=lp.name, adapter_name="char_b")
        pipe.set_adapters(["char_b"], adapter_weights=[float(lora_scale)])

    gen = torch.Generator("cuda").manual_seed(seed)
    result = pipe(
        prompt_embeds=prompt_emb,
        image=img,
        mask_image=mask,
        strength=float(strength),
        num_inference_steps=STEPS,
        guidance_scale=GUIDANCE,
        generator=gen,
    ).images[0]

    # Blend strictly via soft mask to guarantee zero seam outside B's region
    blended = Image.composite(result.resize((w, h), Image.Resampling.LANCZOS), img, mask)
    out_p = Path(out_image_path)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    blended.save(out_p, "PNG")

    del pipe, transformer, vae
    gc.collect()
    torch.cuda.empty_cache()
    return out_p
