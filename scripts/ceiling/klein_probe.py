"""Frozen Q2 prompt validation and fail-closed runtime entry point."""
import argparse
import gc
import hashlib
import json
import os
import weakref
from pathlib import Path

TABLE = Path(__file__).with_name('klein_probe_prompts.json')
TABLE_SHA256 = '1ff2d505fd52b9174669bb70477f4eca918db1e5d8ea8baafe6ea1609ea042ae'


def validate(path):
    rows = json.loads(Path(path).read_text())
    digest = hashlib.sha256(json.dumps(rows, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    if digest != TABLE_SHA256:
        raise ValueError('Frozen Q2 prompt/seed table has changed')
    return rows



def encode_then_unload(rows, encoder, tokenizer, encode, clear_cache):
    """Keep embeddings on CPU so the transformer cannot overlap encoder residency."""
    refs = [weakref.ref(parameter) for parameter in encoder.parameters()]
    try:
        embeddings = [encode(encoder, tokenizer, row['prompt']).detach().cpu() for row in rows]
    finally:
        # The caller must relinquish its own model reference before invoking this helper.
        del encoder
        gc.collect()
        clear_cache()
    if any(ref() is not None for ref in refs):
        raise RuntimeError('Text encoder parameters remain alive after unloading')
    return embeddings


def encode_prompts(rows, root, encoder_name):
    import torch
    from diffusers import Flux2KleinPipeline
    from transformers import AutoTokenizer, BitsAndBytesConfig, Qwen3ForCausalLM

    tokenizer = AutoTokenizer.from_pretrained(str(root / 'base/tokenizer'), local_files_only=True)
    if encoder_name == 'qwen3-4b-gguf':
        # The Z-Image loader uses vanilla Qwen3 weights; its parity with the klein
        # encoder has not been established, even if the hidden-state shapes match.
        from echotales.pipeline.workers_zimage import LocalZImageWorker
        encoder = LocalZImageWorker()._load_encoder()
    else:
        config = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type='nf4',
                                    bnb_4bit_compute_dtype=torch.bfloat16)
        encoder = Qwen3ForCausalLM.from_pretrained(
            str(root / 'base/text_encoder'), quantization_config=config,
            device_map={'': 'cuda'}, torch_dtype=torch.bfloat16, local_files_only=True,
        ).eval()

    def run(model, tok, prompt):
        with torch.no_grad():
            return Flux2KleinPipeline._get_qwen3_prompt_embeds(model, tok, prompt, device=torch.device('cuda'))

    # Transfer ownership into the helper; an extra reference would defeat release.
    holder = [encoder]
    del encoder
    return encode_then_unload(rows, holder.pop(), tokenizer, run, torch.cuda.empty_cache)

def main():
    p = argparse.ArgumentParser()
    p.add_argument('--manifest', default=str(TABLE))
    p.add_argument('--engines', default='zimage,klein', choices=['zimage,klein'])
    p.add_argument('--samples-per-prompt', type=int, default=1, choices=[1])
    p.add_argument('--width', type=int, default=1024, choices=[1024])
    p.add_argument('--height', type=int, default=1024, choices=[1024])
    p.add_argument('--max-vram-mib', type=int, default=7680, choices=[7680])
    p.add_argument('--no-offload', action='store_true')
    p.add_argument('--out')
    p.add_argument('--dry-run', action='store_true')
    p.add_argument('--smoke', action='store_true')
    p.add_argument('--encoder', choices=['bnb4', 'qwen3-4b-gguf'], default='bnb4')
    a = p.parse_args()
    rows = validate(a.manifest)
    if a.dry_run:
        print(f'Frozen table valid: {len(rows)} prompts; {TABLE_SHA256}')
        return 0
    root = Path(os.environ.get('ECHOTALES_KLEIN_DIR', '~/.cache/echotales/flux2-klein-4b')).expanduser()
    if not root.is_dir():
        p.error(f'Missing klein weights at expected path: {root}')
    # Rendering remains blocked until reference handling and resource gates are implemented.
    p.error('Q2 render runtime and resource gates are not implemented')


if __name__ == '__main__':
    raise SystemExit(main())
