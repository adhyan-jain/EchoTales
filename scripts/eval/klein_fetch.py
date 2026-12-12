"""Report Q2 download prerequisites without guessing unverified filenames."""
import argparse
import os
import shutil
from pathlib import Path


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--yes', action='store_true')
    a = p.parse_args()
    root = Path(os.environ.get('ECHOTALES_KLEIN_DIR', '~/.cache/echotales/flux2-klein-4b')).expanduser()
    ancestor = root
    while not ancestor.exists():
        ancestor = ancestor.parent
    free = shutil.disk_usage(ancestor).free
    print(f'Target: {root}; free: {free / 10**9:.1f} GB; required: 15 GB')
    # Offline plan documents estimates, not verifiable filenames, revisions or licences.
    print('UNVERIFIED: transformer GGUF repo/filename (about 2.60 GB), base VAE/config/tokenizer files and sizes')
    print('UNVERIFIED: Qwen3-4B GGUF repo/filename (about 2.4 GiB), revisions, SHA-256 and licence texts')
    print('UNVERIFIED: generated-image terms; no files can be fetched until these are resolved')
    if a.yes:
        p.error('Download blocked: exact files, revisions and licences are UNVERIFIED')


if __name__ == '__main__':
    main()
