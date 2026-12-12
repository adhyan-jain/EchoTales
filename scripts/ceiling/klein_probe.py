"""Frozen Q2 prompt validation and fail-closed runtime entry point."""
import argparse
import hashlib
import json
import os
from pathlib import Path

TABLE = Path(__file__).with_name('klein_probe_prompts.json')
TABLE_SHA256 = '1ff2d505fd52b9174669bb70477f4eca918db1e5d8ea8baafe6ea1609ea042ae'


def validate(path):
    rows = json.loads(Path(path).read_text())
    digest = hashlib.sha256(json.dumps(rows, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    if digest != TABLE_SHA256:
        raise ValueError('Frozen Q2 prompt/seed table has changed')
    return rows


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
    a = p.parse_args()
    rows = validate(a.manifest)
    if a.dry_run:
        print(f'Frozen table valid: {len(rows)} prompts; {TABLE_SHA256}')
        return 0
    root = Path(os.environ.get('ECHOTALES_KLEIN_DIR', '~/.cache/echotales/flux2-klein-4b')).expanduser()
    if not root.is_dir():
        p.error(f'Missing klein weights at expected path: {root}')
    # The recipe and identity conditioning must be verified before any scored run.
    p.error('Q2 runtime is not implemented; filenames, recipe and reference path remain UNVERIFIED')


if __name__ == '__main__':
    raise SystemExit(main())
