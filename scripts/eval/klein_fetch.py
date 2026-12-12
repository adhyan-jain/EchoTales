"""Fetch the pinned Q2 model inputs, recording the downloaded bytes."""
import argparse
import hashlib
import json
import os
import shutil
from pathlib import Path

BASE = 'black-forest-labs/FLUX.2-klein-4B'
BASE_REV = 'e7b7dc27f91deacad38e78976d1f2b499d76a294'
GGUF = 'unsloth/FLUX.2-klein-4B-GGUF'
GGUF_REV = 'a09d5bb51ac4000ccd9643d10e9db3ed14200508'
GGUF_FILE = 'flux-2-klein-4b-Q4_K_M.gguf'
BASE_FILES = {'model_index.json', 'scheduler/scheduler_config.json', 'transformer/config.json',
              'vae/config.json', 'vae/diffusion_pytorch_model.safetensors', 'text_encoder/config.json',
              'text_encoder/generation_config.json', 'LICENSE.md'}


def fetch(root):
    from huggingface_hub import HfApi, hf_hub_download

    ancestor = root
    while not ancestor.exists():
        ancestor = ancestor.parent
    if shutil.disk_usage(ancestor).free < 15_000_000_000:
        raise RuntimeError('At least 15 GB free disk space is required')
    # bnb4 quantizes these shards while loading; it cannot load an encoder from config alone.
    available = set(HfApi().list_repo_files(BASE, revision=BASE_REV))
    files = BASE_FILES | {f for f in available if f.startswith('tokenizer/')}
    files |= {f for f in available if f.startswith('text_encoder/') and
              (f.endswith('.safetensors') or f.endswith('.safetensors.index.json'))}
    if not available >= BASE_FILES or not any(f.startswith('tokenizer/') for f in files) or not any(
        f.startswith('text_encoder/') and f.endswith('.safetensors') for f in files
    ):
        raise RuntimeError('Pinned base repository is missing required files')
    records = []
    for repo, revision, subdir, names in ((BASE, BASE_REV, 'base', sorted(files)),
                                           (GGUF, GGUF_REV, 'gguf', [GGUF_FILE, 'LICENSE.md'])):
        for name in names:
            path = Path(hf_hub_download(repo_id=repo, filename=name, revision=revision, local_dir=root / subdir))
            digest = hashlib.sha256()
            with path.open('rb') as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b''):
                    digest.update(chunk)
            records.append({'repo': repo, 'revision': revision, 'file': name,
                            'path': str(path.relative_to(root)), 'size': path.stat().st_size,
                            'sha256': digest.hexdigest()})
    (root / 'manifest.json').write_text(json.dumps({'files': records}, indent=2) + '\n')
    return records


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--yes', action='store_true')
    args = parser.parse_args()
    root = Path(os.environ.get('ECHOTALES_KLEIN_DIR', '~/.cache/echotales/flux2-klein-4b')).expanduser()
    ancestor = root
    while not ancestor.exists():
        ancestor = ancestor.parent
    print(f'Target: {root}; free: {shutil.disk_usage(ancestor).free / 10**9:.1f} GB; required: 15 GB')
    print(f'{BASE}@{BASE_REV}; {GGUF}@{GGUF_REV}/{GGUF_FILE}; bnb4 requires base encoder shards')
    if args.yes:
        print(f'Downloaded {len(fetch(root))} files; manifest: {root / "manifest.json"}')


if __name__ == '__main__':
    main()
