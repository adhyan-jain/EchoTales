"""Offline, GPU-only Flux.2 Klein reference-image worker."""
from __future__ import annotations

import base64
import gc
import io
import os
import time
from pathlib import Path

from echotales.pipeline.render.coverage import check_token_limit
from echotales.pipeline.runtime.admission import AdmissionError, verify_placement
from echotales.pipeline.workers_contract import ImageWorkerRequest, ImageWorkerResponse


def _verify_component(model: object, name: str) -> None:
    try:
        verify_placement(model)
    except AdmissionError as exc:
        raise AdmissionError(f'{name}: {exc}') from exc


class LocalKleinWorker:
    def __init__(self, root: str | Path | None = None) -> None:
        self.root = Path(root or os.environ.get('ECHOTALES_KLEIN_DIR') or Path.home() / '.cache/echotales/flux2-klein-4b')
        self.stats: list[dict[str, object]] = []

    def generate_many(self, requests: list[ImageWorkerRequest]) -> list[ImageWorkerResponse]:
        import torch
        from diffusers import (
            AutoencoderKLFlux2,
            FlowMatchEulerDiscreteScheduler,
            Flux2KleinPipeline,
            Flux2Transformer2DModel,
            GGUFQuantizationConfig,
        )
        from PIL import Image
        from transformers import AutoTokenizer, Qwen3ForCausalLM

        if not torch.cuda.is_available():
            raise RuntimeError('the Klein worker needs a CUDA GPU')
        root = self.root
        tokenizer = AutoTokenizer.from_pretrained(str(root / 'base/tokenizer'), local_files_only=True)
        prompt_tokens = [check_token_limit(tokenizer, request.prompt, thinking=False) for request in requests]
        started = time.monotonic()
        encoder = Qwen3ForCausalLM.from_pretrained(str(root / 'encoder_bnb4'), torch_dtype=torch.bfloat16,
                                                   local_files_only=True, device_map={'': 'cuda'}).eval()
        _verify_component(encoder, "Klein encoder")
        self.encoder_load_seconds = time.monotonic() - started
        try:
            with torch.no_grad():
                embeds = [Flux2KleinPipeline._get_qwen3_prompt_embeds(
                    encoder, tokenizer, r.prompt, device=torch.device('cuda')).detach().cpu() for r in requests]
        finally:
            del encoder
            gc.collect()
            torch.cuda.empty_cache()
        started = time.monotonic()
        base = str(root / 'base')
        transformer = Flux2Transformer2DModel.from_single_file(
            str(root / 'gguf/flux-2-klein-4b-Q4_K_M.gguf'), config=base, subfolder='transformer',
            quantization_config=GGUFQuantizationConfig(compute_dtype=torch.bfloat16),
            torch_dtype=torch.bfloat16, local_files_only=True, device="cuda").to('cuda')
        vae = AutoencoderKLFlux2.from_pretrained(base, subfolder='vae', torch_dtype=torch.bfloat16,
                                                local_files_only=True).to('cuda')
        _verify_component(transformer, "transformer")
        _verify_component(vae, "VAE")
        vae.enable_tiling()
        scheduler = FlowMatchEulerDiscreteScheduler.from_pretrained(base, subfolder='scheduler', local_files_only=True)
        pipe = Flux2KleinPipeline(scheduler=scheduler, vae=vae, text_encoder=None, tokenizer=None,
                                  transformer=transformer, is_distilled=True)
        self.pipeline_load_seconds = time.monotonic() - started
        responses = []
        try:
            for index, (request, embedding) in enumerate(zip(requests, embeds, strict=True)):
                generation_started = time.monotonic()
                _verify_component(transformer, "transformer")
                _verify_component(vae, "VAE")
                refs = [Image.open(io.BytesIO(base64.b64decode(data, validate=True))).convert('RGB')
                        for data in request.reference_images_b64]
                image = pipe(image=refs or None, prompt_embeds=embedding.to('cuda'), width=request.width,
                             height=request.height, num_inference_steps=4, guidance_scale=1.0,
                             generator=torch.Generator('cuda').manual_seed(request.seed)).images[0]
                buffer = io.BytesIO()
                image.save(buffer, format='PNG')
                duration = time.monotonic() - generation_started
                responses.append(ImageWorkerResponse(image_b64=base64.b64encode(buffer.getvalue()).decode('ascii'),
                                                     seed=request.seed, duration_s=duration, conditioned=bool(refs),
                                                     conditioning_source='references' if refs else ''))
                self.stats.append({'prompt_tokens': prompt_tokens[index], 'max_template_tokens': 512,
                                   'seconds': round(duration, 3), 'width': request.width,
                                   'height': request.height, 'seed': request.seed,
                                   'ref_count': len(refs), 'steps': 4, 'guidance_scale': 1.0})
        finally:
            del pipe, transformer, vae
            gc.collect()
            torch.cuda.empty_cache()
        return responses
