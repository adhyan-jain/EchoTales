"""Build reproducible design-sheet jobs from a design bible.

Complete clauses are added in priority order and skipped if they exceed the
prompt budget.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import time
from pathlib import Path

from scripts.ceiling.style_lock import style_lock_negative_prompt

ATTESTED = ('age_band', 'outfit', 'hair', 'eye_colour', 'build', 'signature_item',
            'silhouette', 'posture', 'palette')
FILLED = ('palette', 'signature_item', 'silhouette', 'posture')
# auto_panel_engine.compile_autonomous_prompt uses the 512-token Qwen3 encoder.
PROMPT_BUDGET = 512
STYLE_ANCHOR = 'flat cel-shaded manhwa illustration, clean lineart'
FRAMING = 'Single full-body standing figure, front three-quarter view, plain light neutral background'


def _token_count(text):
    # Conservative word-based estimate; the Qwen3 tokenizer is not loaded during planning.
    return int(len(text.replace(',', ' , ').split()) * 1.3) + 2


def _clean(value, names):
    text = str(value or '')
    for name in names:
        if name:
            text = re.sub(r'(?<!\w)' + re.escape(name) + r'(?!\w)', '', text, flags=re.I)
    return re.sub(r'\s+', ' ', text).strip(' ,.;:')


def build_prompt(epoch, names=(), genre_lead=''):
    parts = [FRAMING]
    traits = epoch.get('attested_traits') or {}
    filled = epoch.get('filled_slots') or {}
    for slot in ATTESTED:
        value = traits.get(slot)
        if isinstance(value, dict):
            value = value.get('value')
        value = _clean(value, names)
        if value:
            parts.append({'palette': 'colour palette: ', 'hair': 'hair: ', 'eye_colour': 'eyes: '}.get(slot, '') + value)
    lead = _clean(genre_lead, names)
    # Genre leads contain several style clauses; retain the one describing dress or era.
    dress_terms = r'\b(?:dress|attire|cloth(?:es|ing)?|costume|garments?|robes?|gowns?|coats?|fashion|era|period|century)\b'  # no title or genre words: the lead supplies them
    # Split on ; and . only: a dress clause is a comma list and must not be cut after its first item.
    for clause in re.split(r'[;.]', lead):
        if re.search(dress_terms, clause, re.I):
            parts.append(' '.join(clause.split()[:25]))
            break
    for slot in FILLED:
        if slot in traits:
            continue
        value = _clean(filled.get(slot), names)
        if value:
            parts.append(('colour palette: ' if slot == 'palette' else '') + value)
    parts.append(STYLE_ANCHOR)
    kept = []
    for part in parts:
        if _token_count(', '.join([*kept, part])) > PROMPT_BUDGET:
            break  # priority order: a lower-priority part must never leapfrog a dropped attested one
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
