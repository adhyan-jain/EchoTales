"""Render arbitrary scene prompts with the guarded Klein probe runtime."""
import argparse
import hashlib
import json
import os
import re
import threading
import time
from pathlib import Path

from scripts.ceiling import klein_probe


def plan(prompts_path, characters_path, seed_base=7000, max_panels=None):
    characters = json.loads(Path(characters_path).read_text())
    if not isinstance(characters, dict) or any(
        not isinstance(k, str) or not k.strip() or not isinstance(v, str) or not v
        for k, v in characters.items()
    ):
        raise ValueError('characters must map nonempty names to paths')
    if len({name.casefold() for name in characters}) != len(characters):
        raise ValueError('character names must be unique ignoring case')
    if max_panels is not None and max_panels < 1:
        raise ValueError('max-panels must be positive')
    names = sorted(characters, key=lambda name: (-len(name), name.casefold()))
    paths = {name: Path(characters[name]) for name in names}
    hashes = {name: hashlib.sha256(path.read_bytes()).hexdigest() for name, path in paths.items()}
    jobs, seen = [], set()
    for line in Path(prompts_path).read_text().splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        if not isinstance(row, dict):
            raise ValueError('each prompt row must be an object')
        panel_id, prompt = row.get('panel_id'), row.get('prompt')
        if (not isinstance(panel_id, str) or not panel_id or panel_id in ('.', '..')
                or '/' in panel_id or '\\' in panel_id or not isinstance(prompt, str) or not prompt.strip()):
            raise ValueError('invalid panel_id or prompt')
        if panel_id in seen:
            raise ValueError(f'duplicate panel_id: {panel_id}')
        seen.add(panel_id)
        # Claim spans in longest-first order so a shorter name inside a full name does not count twice.
        occupied, matched = [], []
        for name in names:
            pattern = r'(?<!\w)' + re.escape(name) + r'(?!\w)'
            for match in re.finditer(pattern, prompt, re.IGNORECASE):
                if not any(match.start() < end and start < match.end() for start, end in occupied):
                    occupied.append(match.span())
                    matched.append(name)
                    break
        seed = (seed_base + int.from_bytes(hashlib.sha256(panel_id.encode()).digest()[:8], 'big')) % (2**63)
        record = {'panel_id': panel_id, 'prompt': prompt, 'seed': seed,
                  'references': [hashes[n] for n in matched[:2]],
                  'dropped_references': [hashes[n] for n in matched[2:]],
                  'seconds': None, 'peak_vram_mib': None}
        jobs.append((record, [paths[n] for n in matched[:2]]))
        if max_panels is not None and len(jobs) >= max_panels:
            break
    return jobs


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument('--prompts', required=True)
    parser.add_argument('--characters', required=True)
    parser.add_argument('--out', required=True)
    parser.add_argument('--max-panels', type=int)
    parser.add_argument('--seed-base', type=int, default=7000)
    parser.add_argument('--dry-run', action='store_true')
    args = parser.parse_args(argv)
    jobs = plan(args.prompts, args.characters, args.seed_base, args.max_panels)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    manifest = {'status': 'planned' if args.dry_run else 'running',
                'encoder': 'bnb4', 'encoder_source': 'prequantized',
                'steps': 4, 'guidance': 1.0, 'panels': [job[0] for job in jobs]}
    lock = threading.Lock()

    def write():
        with lock:
            tmp = out / 'manifest.tmp'
            tmp.write_text(json.dumps(manifest, indent=2) + '\n')
            tmp.replace(out / 'manifest.json')

    write()
    if args.dry_run:
        return 0
    try:
        import torch
        from PIL import Image

        root = Path(os.environ.get('ECHOTALES_KLEIN_DIR', '~/.cache/echotales/flux2-klein-4b')).expanduser()
        source = klein_probe.encoder_source(root, 'bnb4')
        peak = [None]

        def sample():
            result = klein_probe.sample_resources()
            if peak[0] is not None:
                peak[0] = max(peak[0], result['vram_mib'])
            return result

        with klein_probe.ResourceGuard(manifest, write, sampler=sample) as guard:
            embeddings = klein_probe.encode_prompts([r for r, _ in jobs], root, 'bnb4', source)
            pipe = klein_probe.load_klein(root)
            for (row, paths), embedding in zip(jobs, embeddings, strict=True):
                images = []
                for path in paths:
                    with Image.open(path) as image:
                        images.append(image.convert('RGB').resize((1024, 1024), Image.Resampling.LANCZOS))
                torch.cuda.synchronize()
                peak[0] = 0
                started = time.monotonic()
                result = klein_probe.render_klein(pipe, embedding, images, row, 1024, 1024)
                torch.cuda.synchronize()
                if not guard.check():
                    raise RuntimeError(manifest['reason'])
                result.save(out / f"{row['panel_id']}.png")
                row['seconds'] = time.monotonic() - started
                row['peak_vram_mib'] = peak[0]
                peak[0] = None
                write()
        manifest['status'] = 'complete'
        write()
    except Exception as exc:
        manifest.update(status='aborted', reason=f'{type(exc).__name__}: {exc}')
        write()
        raise
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
