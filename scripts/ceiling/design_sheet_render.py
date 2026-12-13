"""Build reproducible design-sheet jobs from a design bible.

The framing and style survive first, then complete attested clauses in slot
order, then complete filled slots and finally the genre lead. Clauses that
exceed the 75 usable CLIP tokens are skipped, never cut mid-phrase.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import time
from pathlib import Path

from scripts.ceiling.style_lock import STYLE_LOCK_ANCHOR, style_lock_negative_prompt

ATTESTED = ('age_band', 'outfit', 'hair', 'eye_colour', 'build', 'signature_item',
            'silhouette', 'posture', 'palette')
FILLED = ('silhouette', 'posture', 'signature_item', 'palette')
FRAMING = 'Single full-body standing figure, front three-quarter view, plain light neutral background'


def _token_count(text):
    # No model downloads during job planning. The fallback matches prompt.py's estimate.
    try:
        from transformers import CLIPTokenizer
        tokenizer = CLIPTokenizer.from_pretrained('openai/clip-vit-large-patch14', local_files_only=True)
        return len(tokenizer(text, verbose=False)['input_ids'])
    except (ImportError, OSError):
        return int(len(text.replace(',', ' , ').split()) * 1.3) + 2


def _clean(value, names):
    text = str(value or '')
    for name in names:
        if name:
            text = re.sub(r'(?<!\w)' + re.escape(name) + r'(?!\w)', '', text, flags=re.I)
    return re.sub(r'\s+', ' ', text).strip(' ,.;:')


def build_prompt(epoch, names=(), genre_lead=''):
    parts = [FRAMING, STYLE_LOCK_ANCHOR]
    traits = epoch.get('attested_traits') or {}
    filled = epoch.get('filled_slots') or {}
    for slot in ATTESTED:
        value = traits.get(slot)
        if isinstance(value, dict):
            value = value.get('value')
        value = _clean(value, names)
        if value:
            parts.append(('colour palette: ' if slot == 'palette' else '') + value)
    for slot in FILLED:
        if slot in traits:
            continue
        value = _clean(filled.get(slot), names)
        if value:
            parts.append(('colour palette: ' if slot == 'palette' else '') + value)
    lead = _clean(genre_lead, names)
    if lead:
        parts.append(lead)
    kept = []
    for part in parts:
        if _token_count(', '.join([*kept, part])) <= 77:
            kept.append(part)
    return ', '.join(kept)


def build_jobs(characters, candidates=3, genre_lead='', width=576, height=768):
    names = [str(c.get('display_name') or '') for c in characters]
    jobs = []
    for character in characters:
        for epoch in character['epochs']:
            label = str(epoch['label'])
            prompt = build_prompt(epoch, names, genre_lead)
            for index in range(1, candidates + 1):
                key = json.dumps([character['id'], label, index], ensure_ascii=False)
                seed = int.from_bytes(hashlib.sha256(key.encode()).digest()[:8], 'big') & ((1 << 63) - 1)
                jobs.append(dict(character_id=character['id'], epoch=label, candidate_index=index,
                                 seed=seed, prompt=prompt, negative=style_lock_negative_prompt(),
                                 width=width, height=height))
    return jobs


def _slug(value):
    return re.sub(r'[^a-zA-Z0-9_-]+', '-', str(value)).strip('-_') or 'character'


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bible', required=True)
    parser.add_argument('--genre-lead-json')
    parser.add_argument('--out-dir', required=True)
    parser.add_argument('--candidates', type=int, default=3)
    parser.add_argument('--render', action='store_true')
    args = parser.parse_args(argv)
    if args.candidates < 1:
        parser.error('--candidates must be positive')
    characters = json.loads(Path(args.bible).read_text())
    lead = json.loads(Path(args.genre_lead_json).read_text())['genre_lead'] if args.genre_lead_json else ''
    jobs = build_jobs(characters, args.candidates, lead)
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / 'jobs.json').write_text(json.dumps(jobs, ensure_ascii=False, indent=2) + '\n')
    if args.render:
        from scripts.ceiling.zimage_runner import RenderJob, render_t2i_batch

        render_jobs = [RenderJob(prompt=j['prompt'], out_path=out / (
            f"{_slug(j['character_id'])}__e{_slug(j['epoch'])}__c{j['candidate_index']}.png"),
            width=j['width'], height=j['height'], seed=j['seed'], negative_prompt=j['negative']) for j in jobs]
        paths = [j.out_path for j in render_jobs]
        if len(set(paths)) != len(paths):
            raise ValueError('Output filenames collide; character and epoch slugs must be unique')
        start = time.monotonic()
        render_t2i_batch(render_jobs)
        elapsed = time.monotonic() - start
        manifest = [{**job, 'path': str(path), 'batch_elapsed_seconds': elapsed}
                    for job, path in zip(jobs, paths, strict=True)]
        (out / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n')


if __name__ == '__main__':
    main()
