"""Frozen Q2 prompt validation and fail-closed runtime entry point."""
import argparse
import base64
import gc
import hashlib
import json
import os
import subprocess
import threading
import time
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


def encoder_source(root, encoder_name, allow_onthefly=False):
    if encoder_name != 'bnb4':
        return 'qwen3-4b-gguf'
    if (root / 'encoder_bnb4').is_dir():
        return 'prequantized'
    if allow_onthefly:
        return 'onthefly'
    raise FileNotFoundError('Missing encoder_bnb4; run scripts/ceiling/klein_prequant_encoder.py '
                            'or explicitly pass --allow-onthefly-quant')


def encode_prompts(rows, root, encoder_name, source):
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
        kwargs = {'torch_dtype': torch.bfloat16, 'local_files_only': True}
        if source == 'prequantized':
            path = root / 'encoder_bnb4'
        else:
            path = root / 'base/text_encoder'
            kwargs['quantization_config'] = BitsAndBytesConfig(
                load_in_4bit=True, bnb_4bit_quant_type='nf4', bnb_4bit_compute_dtype=torch.bfloat16)
        encoder = Qwen3ForCausalLM.from_pretrained(str(path), **kwargs).eval()

    def run(model, tok, prompt):
        with torch.no_grad():
            return Flux2KleinPipeline._get_qwen3_prompt_embeds(model, tok, prompt, device=torch.device('cuda'))

    # Transfer ownership into the helper; an extra reference would defeat release.
    holder = [encoder]
    del encoder
    return encode_then_unload(rows, holder.pop(), tokenizer, run, torch.cuda.empty_cache)

def picks_for_probe(path):
    """Sort approved picks without persisting their cast names."""
    path = Path(path)
    if path.is_dir():
        path = path / 'picks.json'
    if not path.is_file():
        raise FileNotFoundError(f'Missing picks file or directory: {path}')
    picks = json.loads(path.read_text())
    paths = sorted({str(Path(value)) for value in picks.values()})
    if len(paths) < 3:
        raise ValueError(f'Need three distinct approved picks in {path}')
    return [Path(value) for value in paths[:3]]


def process_swap_kib(proc=Path('/proc'), pid=None):
    """Sum VmSwap for the probe and its current descendants, including threaded children."""
    pending = [os.getpid() if pid is None else pid]
    seen = set()
    total = 0
    while pending:
        current = pending.pop()
        if current in seen:
            continue
        seen.add(current)
        directory = proc / str(current)
        try:
            status = (directory / 'status').read_text()
            for line in status.splitlines():
                if line.startswith('VmSwap:'):
                    total += int(line.split()[1])
                    break
            else:
                raise ValueError(f'Missing VmSwap for process {current}')
            for task in (directory / 'task').iterdir():
                try:
                    pending.extend(int(child) for child in (task / 'children').read_text().split())
                except FileNotFoundError:
                    # A thread can exit between listing it and reading its children.
                    continue
        except FileNotFoundError:
            if current == (os.getpid() if pid is None else pid) or directory.exists():
                raise
            # A child can exit between discovery and sampling.
    return total


def sample_resources():
    result = subprocess.run(
        ['nvidia-smi', '--query-gpu=memory.used', '--format=csv,noheader,nounits'],
        capture_output=True, text=True, check=True, timeout=5,
    )
    values = [int(line.strip()) for line in result.stdout.splitlines() if line.strip()]
    if len(values) != 1:
        raise RuntimeError('Expected exactly one GPU in nvidia-smi output')
    mem = {}
    for line in Path('/proc/meminfo').read_text().splitlines():
        key, value = line.split(':', 1)
        mem[key] = int(value.split()[0])
    return {'vram_mib': values[0], 'swap_kib': mem['SwapTotal'] - mem['SwapFree'],
            'process_swap_kib': process_swap_kib(),
            'ram_available_kib': mem['MemAvailable']}


class ResourceGuard:
    def __init__(self, manifest, write, sampler=sample_resources, abort=os._exit):
        self.manifest, self.write, self.sampler, self.abort = manifest, write, sampler, abort
        self.stop = threading.Event()
        self.baseline = None
        self.thread = None

    def check(self):
        sample = self.sampler()
        if self.baseline is None:
            self.baseline = sample['process_swap_kib']
            self.manifest['process_swap_baseline_kib'] = self.baseline
        self.manifest['resources'] = sample
        reason = None
        if sample['vram_mib'] > 7680:
            reason = 'device-wide VRAM exceeded 7680 MiB'
        # Desktop activity affects system swap; only the probe tree can trip this gate.
        elif sample['process_swap_kib'] > self.baseline + 256 * 1024:
            reason = 'probe process swap increased more than 256 MiB above baseline'
        if reason:
            self.manifest.update(status='aborted', reason=reason)
            self.write()
            return False
        return True

    def _run(self):
        while not self.stop.wait(0.25):
            try:
                if self.check():
                    continue
            except Exception as exc:
                self.manifest.update(status='aborted', reason=f'resource sampling failed: {exc}')
                self.write()
            # Interrupt an in-flight CUDA call, not just the next render.
            self.abort(1)
            return

    def __enter__(self):
        if not self.check():
            raise RuntimeError(self.manifest['reason'])
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()
        return self

    def __exit__(self, *args):
        self.stop.set()
        self.thread.join()


def render_klein(pipe, embedding, references, row, width, height):
    import torch

    return pipe(image=references or None, prompt_embeds=embedding.to('cuda'),
                width=width, height=height, num_inference_steps=4, guidance_scale=1.0,
                generator=torch.Generator('cuda').manual_seed(row['seed'])).images[0]


def load_klein(root):
    import torch
    from diffusers import (
        AutoencoderKLFlux2,
        FlowMatchEulerDiscreteScheduler,
        Flux2KleinPipeline,
        Flux2Transformer2DModel,
        GGUFQuantizationConfig,
    )

    base = str(root / 'base')
    transformer = Flux2Transformer2DModel.from_single_file(
        str(root / 'gguf/flux-2-klein-4b-Q4_K_M.gguf'), config=base, subfolder='transformer',
        quantization_config=GGUFQuantizationConfig(compute_dtype=torch.bfloat16),
        torch_dtype=torch.bfloat16, local_files_only=True).to('cuda')
    vae = AutoencoderKLFlux2.from_pretrained(base, subfolder='vae', torch_dtype=torch.bfloat16,
                                           local_files_only=True).to('cuda')
    vae.enable_tiling()
    scheduler = FlowMatchEulerDiscreteScheduler.from_pretrained(base, subfolder='scheduler', local_files_only=True)
    return Flux2KleinPipeline(scheduler=scheduler, vae=vae, text_encoder=None, tokenizer=None,
                              transformer=transformer, is_distilled=True)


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
    p.add_argument('--allow-onthefly-quant', action='store_true')
    a = p.parse_args()
    rows = validate(a.manifest)
    if a.dry_run:
        print(f'Frozen table valid: {len(rows)} prompts; {TABLE_SHA256}')
        return 0
    root = Path(os.environ.get('ECHOTALES_KLEIN_DIR', '~/.cache/echotales/flux2-klein-4b')).expanduser()
    if not root.is_dir():
        p.error(f'Missing klein weights at expected path: {root}')
    try:
        source = encoder_source(root, a.encoder, a.allow_onthefly_quant)
    except FileNotFoundError as exc:
        p.error(str(exc))
    try:
        picks = picks_for_probe(os.environ.get('ECHOTALES_CAST_PICKS', 'data/scratch/ceiling/cast_v2/picks.json'))
    except (OSError, ValueError) as exc:
        p.error(str(exc))
    if not a.out:
        p.error('--out is required for a render')
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    manifest = {'probe_id': 'Q2b', 'status': 'running', 'control_references': 'none', 'renders': [],
                'aliases': {alias: hashlib.sha256(str(path).encode()).hexdigest()
                            for alias, path in zip(('Asha', 'Bram', 'preflight_3'), picks, strict=True)},
                'steps': 4, 'guidance': 1.0, 'encoder': a.encoder, 'encoder_source': source}
    write_lock = threading.Lock()
    def write():
        # The sampler may stop a render while the main thread is recording it.
        with write_lock:
            target = out / 'manifest.json'
            temporary = out / 'manifest.tmp'
            temporary.write_text(json.dumps(manifest, indent=2) + '\n')
            temporary.replace(target)
    write()
    try:
        import torch
        from echotales.pipeline.workers_contract import ImageWorkerRequest
        from echotales.pipeline.workers_zimage import LocalZImageWorker
        from PIL import Image

        with ResourceGuard(manifest, write):
            # Worker only records reference metadata; it cannot condition on these images.
            if not a.smoke:
                worker = LocalZImageWorker()
                try:
                    requests = [ImageWorkerRequest(prompt=r['prompt'], seed=r['seed'], width=a.width,
                                                   height=a.height) for r in rows]
                    responses = worker.generate_many(requests)
                    for row, response in zip(rows, responses, strict=True):
                        (out / f"zimage_{row['id']}.png").write_bytes(base64.b64decode(response.image_b64))
                        manifest['renders'].append({'engine': 'zimage', 'id': row['id'], 'seed': row['seed']})
                        write()
                finally:
                    worker.close()
                    del worker
                    gc.collect()
                    torch.cuda.empty_cache()
            embeddings = encode_prompts(rows, root, a.encoder, source)
            pipe = load_klein(root)
            try:
                images = []
                for path in picks:
                    with Image.open(path) as image:
                        images.append(image.convert('RGB').resize((a.width, a.height), Image.Resampling.LANCZOS))
                jobs = [(rows[0], embeddings[0], n, f'preflight_{n}') for n in (1, 2, 3)]
                if not a.smoke:
                    jobs += [(row, emb, 2 if row['id'].startswith('T') else 0, row['id'])
                             for row, emb in zip(rows, embeddings, strict=True)]
                for row, emb, count, name in jobs:
                    started = time.monotonic()
                    result = render_klein(pipe, emb, images[:count], row, a.width, a.height)
                    result.save(out / f'klein_{name}.png')
                    manifest['renders'].append({'engine': 'klein', 'id': name, 'seed': row['seed'],
                                                'references': count, 'seconds': time.monotonic() - started})
                    write()
            finally:
                del pipe
                gc.collect()
                torch.cuda.empty_cache()
        manifest['status'] = 'complete'
        write()
        return 0
    except Exception as exc:
        manifest.update(status='aborted', reason=f'{type(exc).__name__}: {exc}')
        write()
        raise


if __name__ == '__main__':
    raise SystemExit(main())
