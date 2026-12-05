"""Part F tier 3 with Wan 2.2 TI2V-5B (Q4_K_M GGUF) on the two LTX hero frames. Diagnostic only.

Subcommands:
  encode  CPU only. umt5-xxl Q4_K_M GGUF kept quantized in RAM (mmap) and dequantized one Linear at a
          time in fp32, because transformers' GGUF loader would dequantize the whole encoder to ~11 GB
          and this laptop has ~5 GB of free RAM. Writes prompt embeddings to a .pt file.
  run     GPU. Transformer GGUF resident on the GPU (no offload), VAE resident, denoise to latents, free
          the transformer, then decode. Logs seconds and peak VRAM per clip.

Why a custom text-encoder runner rather than ComfyUI: nothing but diffusers exists in this repo (the LTX
worker uses it), and ComfyUI would add a second stack just to reach the same GGUF kernels.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WAN = ROOT / "data/scratch/diagnostic/wan"
CFG = WAN / "cfg"
TRANSFORMER_GGUF = WAN / "Wan2.2-TI2V-5B-Q4_K_M.gguf"
VAE_FILE = WAN / "VAE/Wan2.2_VAE.safetensors"
T5_GGUF = WAN / "umt5-xxl-encoder-Q4_K_M.gguf"
OUT = ROOT / "data/scratch/diagnostic/F/wan"
EMBEDS = OUT / "embeds.pt"
SRC = ROOT / "data/scratch/diagnostic/F/ltx"

# Same hero frames, sizes and prompts as the LTX tier-3 run (F_ltx_record.json / ltx/job.json).
CLIPS = {
    "ri_a": dict(size=(640, 736), start=SRC / "ri_a_start.png", prompt=(
        "A young man in a grey robe stands by a rain-soaked window at night, rain falling outside, his long "
        "black hair and robe move slightly in the draught, he turns his head a little toward the camera, "
        "slow camera push-in.")),
    "lotm_c": dict(size=(768, 448), start=SRC / "lotm_c_start.png", prompt=(
        "A young man in a pale shirt reaches out in a dim Victorian room lit by a blood-red moon and a "
        "candle, the candle flame flickers, smoke drifts, slow camera push-in.")),
}
# Wan's own default negative prompt (Wan2.2 shared_config), used with CFG.
NEGATIVE = ("色调艳丽，过曝，静态，细节模糊不清，字幕，风格，作品，画作，画面，静止，整体发灰，最差质量，低质量，"
            "JPEG压缩残留，丑陋的，残缺的，多余的手指，画得不好的手部，画得不好的脸部，畸形的，毁容的，形态畸形的肢体，"
            "手指融合，静止不动的画面，杂乱的背景，三条腿，背景人很多，倒着走")
TEXT_LEN = 512


def avail_ram_gb() -> float:
    for line in open("/proc/meminfo"):
        if line.startswith("MemAvailable:"):
            return int(line.split()[1]) / 2**20
    return -1.0


# ----------------------------------------------------------------------------- CPU text encoder


def build_quantized_umt5():
    import gguf
    import torch
    from diffusers.quantizers.gguf.utils import GGUFParameter, dequantize_gguf_tensor
    from torch import nn
    from transformers import UMT5Config, UMT5EncoderModel

    class QLinear(nn.Module):
        def __init__(self, q: GGUFParameter, out_f: int, in_f: int):
            super().__init__()
            self.q, self.out_f, self.in_f = q, out_f, in_f
            # transformers' UMT5DenseGatedActDense reads wo.weight.dtype; an fp32 stub keeps activations fp32.
            self.weight = torch.empty(0, dtype=torch.float32)

        def forward(self, x):
            w = dequantize_gguf_tensor(self.q).to(torch.float32)
            return torch.nn.functional.linear(x.to(torch.float32), w)

    class QEmbedding(nn.Module):
        """Row lookup in the quantized table so the 256k x 4096 matrix is never fully dequantized."""

        def __init__(self, data, qtype):
            super().__init__()
            self.data, self.qtype = data, qtype

        def forward(self, ids):
            rows = torch.from_numpy(self.data[ids.reshape(-1).numpy()].copy())
            w = dequantize_gguf_tensor(GGUFParameter(rows, quant_type=self.qtype)).to(torch.float32)
            return w.reshape(*ids.shape, -1)

    cfg = UMT5Config.from_pretrained(CFG / "text_encoder")
    with torch.device("meta"):
        model = UMT5EncoderModel(cfg)
    reader = gguf.GGUFReader(str(T5_GGUF))
    T = {t.name: t for t in reader.tensors}

    def raw(t):
        return torch.from_numpy(t.data)  # memmap-backed, not copied

    def qp(t):
        return GGUFParameter(raw(t), quant_type=t.tensor_type)

    def dense(t):
        return torch.from_numpy(t.data.copy()).to(torch.float32)

    enc = model.encoder
    emb = QEmbedding(T["token_embd.weight"].data, T["token_embd.weight"].tensor_type)
    enc.embed_tokens = emb
    model.shared = emb
    mp = {"attn_q": ("layer", 0, "SelfAttention", "q"), "attn_k": ("layer", 0, "SelfAttention", "k"),
          "attn_v": ("layer", 0, "SelfAttention", "v"), "attn_o": ("layer", 0, "SelfAttention", "o"),
          "ffn_gate": ("layer", 1, "DenseReluDense", "wi_0"), "ffn_up": ("layer", 1, "DenseReluDense", "wi_1"),
          "ffn_down": ("layer", 1, "DenseReluDense", "wo")}
    for i, blk in enumerate(enc.block):
        for g, (_, li, sub, nm) in mp.items():
            t = T[f"enc.blk.{i}.{g}.weight"]
            out_f, in_f = (t.shape[1], t.shape[0])  # gguf lists [in, out]
            setattr(getattr(blk.layer[li], sub), nm, QLinear(qp(t), int(out_f), int(in_f)))
        blk.layer[0].layer_norm.weight = nn.Parameter(dense(T[f"enc.blk.{i}.attn_norm.weight"]), requires_grad=False)
        blk.layer[1].layer_norm.weight = nn.Parameter(dense(T[f"enc.blk.{i}.ffn_norm.weight"]), requires_grad=False)
        rb = blk.layer[0].SelfAttention.relative_attention_bias
        blk.layer[0].SelfAttention.relative_attention_bias = nn.Embedding(rb.num_embeddings, rb.embedding_dim)
        blk.layer[0].SelfAttention.relative_attention_bias.weight = nn.Parameter(
            dense(T[f"enc.blk.{i}.attn_rel_b.weight"]), requires_grad=False)
    enc.final_layer_norm.weight = nn.Parameter(dense(T["enc.output_norm.weight"]), requires_grad=False)
    model.eval()
    # rotary/position buffers etc. created on the meta device must be real; UMT5 has none besides weights.
    for n, p in list(model.named_parameters()) + list(model.named_buffers()):
        if p.is_meta:
            raise RuntimeError(f"meta tensor left unassigned: {n}")
    return model, reader  # reader kept so the memmap stays alive


def cmd_encode(args) -> int:
    import torch
    from transformers import AutoTokenizer

    OUT.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    tok = AutoTokenizer.from_pretrained(CFG / "tokenizer")
    model, _reader = build_quantized_umt5()
    print(f"built quantized umt5 in {time.time() - t0:.1f}s, ram avail {avail_ram_gb():.2f} GB", flush=True)
    texts = {k: v["prompt"] for k, v in CLIPS.items()}
    texts["_negative"] = NEGATIVE
    out: dict[str, torch.Tensor] = {}
    secs: dict[str, float] = {}
    for k, text in texts.items():
        t = time.time()
        ids = tok(text, return_tensors="pt", truncation=True, max_length=TEXT_LEN, add_special_tokens=True)
        with torch.no_grad():
            h = model(input_ids=ids.input_ids, attention_mask=ids.attention_mask).last_hidden_state[0]
        n = h.shape[0]
        pad = torch.zeros(TEXT_LEN - n, h.shape[1])
        out[k] = torch.cat([h, pad]).to(torch.bfloat16)
        secs[k] = round(time.time() - t, 1)
        print(f"{k}: {n} tokens, {secs[k]}s, finite={bool(torch.isfinite(h).all())}, "
              f"mean abs {h.abs().mean():.4f}, std {h.std():.4f}, ram avail {avail_ram_gb():.2f} GB", flush=True)
    torch.save(out, EMBEDS)
    (OUT / "encode_record.json").write_text(json.dumps({"seconds": secs, "total_s": round(time.time() - t0, 1)}))
    return 0


def convert_wan22_vae(sd: dict) -> dict:
    """Original Wan2.2_VAE.safetensors keys -> diffusers AutoencoderKLWan keys.

    diffusers' own `convert_wan_vae_to_diffusers` is the Wan2.1 mapping and fails on this VAE (decoder
    widths differ: expected 1024 got 512 at up_blocks.0.resnets.2). The diffusers-format 2.2 VAE is 2.8 GB
    fp32 and the link ran at ~400 KB/s, so the 1.4 GB original is remapped instead; `vaecheck`
    (encode then decode a hero frame) guards the mapping numerically.
    """
    import re

    res = {"residual.0": "norm1", "residual.2": "conv1", "residual.3": "norm2", "residual.6": "conv2"}
    out = {}
    for k, v in sd.items():
        n = k
        if re.match(r"^conv[12]\.", n):
            n = "quant_conv." + n[6:] if n.startswith("conv1.") else "post_quant_conv." + n[6:]
        else:
            n = re.sub(r"^(encoder|decoder)\.conv1\.", r"\1.conv_in.", n)
            n = re.sub(r"^(encoder|decoder)\.head\.0\.", r"\1.norm_out.", n)
            n = re.sub(r"^(encoder|decoder)\.head\.2\.", r"\1.conv_out.", n)
            n = re.sub(r"\.middle\.0\.", ".mid_block.resnets.0.", n)
            n = re.sub(r"\.middle\.1\.", ".mid_block.attentions.0.", n)
            n = re.sub(r"\.middle\.2\.", ".mid_block.resnets.1.", n)
            m = re.match(r"^encoder\.downsamples\.(\d+)\.downsamples\.(\d+)\.(.*)$", n)
            if m:
                b, i, rest = m.groups()
                n = (f"encoder.down_blocks.{b}.downsampler.{rest}" if int(i) == 2 else
                     f"encoder.down_blocks.{b}.resnets.{i}.{rest}")
            m = re.match(r"^decoder\.upsamples\.(\d+)\.upsamples\.(\d+)\.(.*)$", n)
            if m:
                b, i, rest = m.groups()
                n = (f"decoder.up_blocks.{b}.upsampler.{rest}" if int(i) == 3 else
                     f"decoder.up_blocks.{b}.resnets.{i}.{rest}")
            for a, b2 in res.items():
                n = n.replace(f".{a}.", f".{b2}.")
            n = re.sub(r"(resnets\.\d+)\.shortcut\.", r"\1.conv_shortcut.", n)
        out[n] = v
    return out


def load_wan22_vae(dtype):
    import torch
    from diffusers import AutoencoderKLWan
    from safetensors.torch import load_file

    cfg = AutoencoderKLWan.load_config(str(CFG), subfolder="vae")
    with torch.device("meta"):
        vae = AutoencoderKLWan.from_config(cfg)
    sd = convert_wan22_vae(load_file(str(VAE_FILE)))
    want = vae.state_dict()
    missing, extra = set(want) - set(sd), set(sd) - set(want)
    bad = [k for k in want if k in sd and tuple(want[k].shape) != tuple(sd[k].shape)]
    if missing or extra or bad:
        raise RuntimeError(f"VAE mapping wrong: missing {sorted(missing)[:3]} extra {sorted(extra)[:3]} shape {bad[:3]}")
    vae.load_state_dict({k: v.to(dtype) for k, v in sd.items()}, assign=True)
    return vae.eval()


def cmd_vaecheck(args) -> int:
    """Encode then decode a hero frame; high PSNR proves the remapped weights are right."""
    import numpy as np
    import torch
    from PIL import Image

    dev = "cuda" if args.gpu else "cpu"
    vae = load_wan22_vae(torch.float32 if dev == "cpu" else torch.bfloat16).to(dev)
    img = Image.open(CLIPS["ri_a"]["start"]).convert("RGB").resize((256, 288), Image.LANCZOS)
    x = torch.from_numpy(np.asarray(img)).permute(2, 0, 1).float().div(127.5).sub(1)[None, :, None].to(dev, vae.dtype)
    with torch.no_grad():
        z = vae.encode(x).latent_dist.mode()
        y = vae.decode(z, return_dict=False)[0].clamp(-1, 1)
    mse = ((y.float() - x.float()) ** 2).mean().item() / 4
    print(f"vae roundtrip psnr {10 * np.log10(1 / mse):.2f} dB, latent {tuple(z.shape)}")
    return 0


# ----------------------------------------------------------------------------- GPU run


def cmd_run(args) -> int:
    import imageio
    import numpy as np
    import torch
    from diffusers import (GGUFQuantizationConfig, UniPCMultistepScheduler,
                           WanImageToVideoPipeline, WanTransformer3DModel)
    from PIL import Image

    assert torch.cuda.is_available(), "no CUDA"
    OUT.mkdir(parents=True, exist_ok=True)
    emb = torch.load(EMBEDS)
    free0 = torch.cuda.mem_get_info()[0] / 2**30
    print(f"gpu free before: {free0:.2f} GiB, ram avail {avail_ram_gb():.2f} GB", flush=True)
    record: dict = {"gpu_free_gib_before": round(free0, 2), "steps": args.steps, "guidance": args.guidance,
                    "frames": args.frames, "fps": 24, "clips": []}

    t0 = time.time()
    tr = WanTransformer3DModel.from_single_file(
        str(TRANSFORMER_GGUF), config=str(CFG), subfolder="transformer",
        quantization_config=GGUFQuantizationConfig(compute_dtype=torch.bfloat16), torch_dtype=torch.bfloat16)
    tr = tr.to("cuda")
    vae = load_wan22_vae(torch.bfloat16).to("cuda")
    vae.enable_tiling()
    sch = UniPCMultistepScheduler.from_pretrained(CFG, subfolder="scheduler")
    pipe = WanImageToVideoPipeline(tokenizer=None, text_encoder=None, vae=vae, scheduler=sch,
                                   image_encoder=None, image_processor=None, transformer=tr,
                                   transformer_2=None, boundary_ratio=None, expand_timesteps=True)
    record["load_s"] = round(time.time() - t0, 1)
    record["vram_after_load_gib"] = round(torch.cuda.memory_allocated() / 2**30, 2)
    print(f"loaded in {record['load_s']}s, allocated {record['vram_after_load_gib']} GiB", flush=True)

    latents = {}
    for seed in args.seeds:
        for cid, c in CLIPS.items():
            if args.only and cid not in args.only:
                continue
            w, h = c["size"]
            img = Image.open(c["start"]).convert("RGB").resize((w, h), Image.LANCZOS)
            torch.cuda.reset_peak_memory_stats()
            t = time.time()
            rec = {"id": cid, "seed": seed, "width": w, "height": h, "frames": args.frames}
            try:
                out = pipe(image=img, prompt_embeds=emb[cid][None].to("cuda", torch.bfloat16),
                           negative_prompt_embeds=emb["_negative"][None].to("cuda", torch.bfloat16),
                           height=h, width=w, num_frames=args.frames, num_inference_steps=args.steps,
                           guidance_scale=args.guidance, generator=torch.Generator("cuda").manual_seed(seed),
                           output_type="latent")
                latents[(cid, seed)] = out.frames.detach().cpu()
                rec.update(ok=True, denoise_s=round(time.time() - t, 1),
                           peak_alloc_gib=round(torch.cuda.max_memory_allocated() / 2**30, 2),
                           peak_reserved_gib=round(torch.cuda.max_memory_reserved() / 2**30, 2))
            except Exception as exc:  # record the measured failure, e.g. OOM, instead of dying silently
                rec.update(ok=False, error=f"{type(exc).__name__}: {exc}"[:500])
                torch.cuda.empty_cache()
            print(json.dumps(rec), flush=True)
            record["clips"].append(rec)
            (OUT / "run_record.json").write_text(json.dumps(record, indent=1))

    pipe.transformer = None
    del tr
    import gc
    gc.collect()
    torch.cuda.empty_cache()
    for (cid, seed), lat in latents.items():
        rec = next(r for r in record["clips"] if r["id"] == cid and r["seed"] == seed)
        torch.cuda.reset_peak_memory_stats()
        t = time.time()
        try:
            lat = lat.to("cuda", vae.dtype)
            mean = torch.tensor(vae.config.latents_mean).view(1, vae.config.z_dim, 1, 1, 1).to(lat)
            std = 1.0 / torch.tensor(vae.config.latents_std).view(1, vae.config.z_dim, 1, 1, 1).to(lat)
            with torch.no_grad():
                video = vae.decode(lat / std + mean, return_dict=False)[0]
            frames = pipe.video_processor.postprocess_video(video, output_type="np")[0]
            path = OUT / f"{cid}_wan_s{seed}.mp4"
            imageio.mimwrite(str(path), [(f * 255).astype(np.uint8) for f in frames], fps=24, codec="libx264",
                             quality=8, macro_block_size=1)
            rec.update(decode_s=round(time.time() - t, 1), frames_written=len(frames), output=str(path),
                       decode_peak_alloc_gib=round(torch.cuda.max_memory_allocated() / 2**30, 2))
        except Exception as exc:
            rec.update(ok=False, error=f"decode {type(exc).__name__}: {exc}"[:500])
        print(json.dumps(rec), flush=True)
        (OUT / "run_record.json").write_text(json.dumps(record, indent=1))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("encode")
    v = sub.add_parser("vaecheck")
    v.add_argument("--gpu", action="store_true")
    r = sub.add_parser("run")
    r.add_argument("--seeds", type=int, nargs="+", default=[4242, 4243, 4244])
    r.add_argument("--only", nargs="*")
    r.add_argument("--steps", type=int, default=30)
    r.add_argument("--guidance", type=float, default=5.0)
    r.add_argument("--frames", type=int, default=49)
    args = ap.parse_args()
    return {"encode": cmd_encode, "run": cmd_run, "vaecheck": cmd_vaecheck}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
