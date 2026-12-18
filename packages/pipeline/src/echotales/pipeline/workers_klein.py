"""Offline, GPU-only Flux.2 Klein reference-image worker."""
from __future__ import annotations

import base64
import gc
import io
import os
import tempfile
import time
from pathlib import Path

from echotales.pipeline.render.coverage import check_token_limit
from echotales.pipeline.runtime.admission import AdmissionError, verify_placement
from echotales.pipeline.workers_contract import ImageWorkerRequest, ImageWorkerResponse
from echotales.worker_budget import admit


def _verify_component(model: object, name: str) -> None:
    try:
        verify_placement(model)
    except AdmissionError as exc:
        raise AdmissionError(f'{name}: {exc}') from exc


class LocalKleinWorker:
    def __init__(self, root: str | Path | None = None) -> None:
        self.root = Path(root or os.environ.get('ECHOTALES_KLEIN_DIR') or Path.home() / '.cache/echotales/flux2-klein-4b')
        self.stats: list[dict[str, object]] = []

        self._pipe = None
        self._cache = None
        self._entries = {}

    def close(self):
        import torch
        self._entries.clear()
        if self._cache is not None:
            self._cache.cleanup()
            self._cache = None
        self._pipe = None
        gc.collect()
        torch.cuda.empty_cache()

    def prepare(self, prompts):
        """Encode individually, spooling tensors so host RAM stays bounded."""
        import torch
        from diffusers import Flux2KleinPipeline
        from transformers import AutoTokenizer, Qwen3ForCausalLM

        if self._pipe is not None:
            # A feedback edit needs the encoder again. Preserve exact matches
            # for later panels on disk while releasing the denoiser on GPU.
            self._pipe = None
            gc.collect()
            torch.cuda.empty_cache()
        if self._cache is None:
            self._cache = tempfile.TemporaryDirectory(prefix="echotales-embeds-")
        if not torch.cuda.is_available():
            raise RuntimeError('the Klein worker needs a CUDA GPU')
        root = self.root
        tokenizer = AutoTokenizer.from_pretrained(str(root / 'base/tokenizer'), local_files_only=True)
        tokens = {p: check_token_limit(tokenizer, p, thinking=False) for p in prompts if p not in self._entries}
        started = time.monotonic()
        encoder = Qwen3ForCausalLM.from_pretrained(str(root / 'encoder_bnb4'), torch_dtype=torch.bfloat16,
                                                   local_files_only=True, device_map={'': 'cuda'}).eval()
        _verify_component(encoder, "Klein encoder")
        self.encoder_load_seconds = time.monotonic() - started
        try:
            with torch.no_grad():
                for i, (prompt, count) in enumerate(tokens.items(), start=len(self._entries)):
                    admit()
                    embedding = Flux2KleinPipeline._get_qwen3_prompt_embeds(
                        encoder, tokenizer, prompt, device=torch.device('cuda')).detach().cpu()
                    path = Path(self._cache.name) / f"{i}.pt"
                    torch.save(embedding, path)
                    del embedding
                    self._entries[prompt] = (path, count)
        finally:
            del encoder
            gc.collect()
            torch.cuda.empty_cache()

    def _load_pipe(self):
        import torch
        from diffusers import (
            AutoencoderKLFlux2,
            FlowMatchEulerDiscreteScheduler,
            Flux2KleinPipeline,
            Flux2Transformer2DModel,
            GGUFQuantizationConfig,
        )
        root = self.root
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
        return pipe

    def generate_many(self, requests: list[ImageWorkerRequest]) -> list[ImageWorkerResponse]:
        import torch
        from PIL import Image
        self.stats.clear()
        if any(r.prompt not in self._entries for r in requests):
            self.prepare([r.prompt for r in requests])
        if self._pipe is None:
            admit()
            self._pipe = self._load_pipe()
        pipe = self._pipe
        responses = []
        with torch.no_grad():
            for request in requests:
                admit()
                path, count = self._entries[request.prompt]
                embedding = torch.load(path, map_location='cpu', weights_only=True)
                generation_started = time.monotonic()
                _verify_component(pipe.transformer, "transformer")
                _verify_component(pipe.vae, "VAE")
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
                self.stats.append({'prompt_tokens': count, 'max_template_tokens': 512,
                                   'seconds': round(duration, 3), 'width': request.width,
                                   'height': request.height, 'seed': request.seed,
                                   'ref_count': len(refs), 'steps': 4, 'guidance_scale': 1.0})
                del image, buffer, refs, embedding
        return responses
