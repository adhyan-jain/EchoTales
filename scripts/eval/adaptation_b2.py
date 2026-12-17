"""Run matched single-character reference comparisons, offline and sequentially.

Example (one original case, no defaults inferred):
  .venv/bin/python scripts/eval/adaptation_b2.py --cases /tmp/b2-cases.json --out /tmp/b2-run

Case JSON: {"cases": [{"id": "case1", "character_id": "character1",
"cast": ["character1"], "reference": {"character_id": "character1",
"path": "/tmp/reference.png", "sha256": "<SHA-256 of reference bytes>"},
"prompt": "...", "protected": {"subject": "..."}, "seed": 1,
"width": 512, "height": 768}]}. Protected values must occur in the prompt.
The input is frozen before rendering. The blind sheets and commitment are in
blind/, and the corresponding private key is in sealed/. A pilot is never a
quality claim: independent calibrated ballots must be assessed separately.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import time
from pathlib import Path

import blind_pairs
from echotales.pipeline.adaptation import _render
from echotales.pipeline.render.semantic_compiler import validate_prompt
from echotales.pipeline.runtime.admission import verify_models

MAX_CASES = 100


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()


def prepare(config):
    cases = config.get('cases')
    if not isinstance(cases, list) or not 1 <= len(cases) <= MAX_CASES:
        raise ValueError('case list must contain 1 to 100 entries')
    result, seen = [], set()
    for case in cases:
        ident, subject = case['id'], case['character_id']
        if not isinstance(ident, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,80}', ident) or ident in seen:
            raise ValueError('case IDs must be unique and safe')
        seen.add(ident)
        if not isinstance(subject, str) or not subject.strip() or case.get('cast') != [subject]:
            raise ValueError('each case must have one explicitly identified character')
        ref = case['reference']
        if ref.get('character_id') != subject or not isinstance(ref.get('sha256'), str) or not re.fullmatch(r'[0-9a-f]{64}', ref['sha256']):
            raise ValueError('explicit character-to-reference mapping and SHA-256 required')
        data = Path(ref['path']).read_bytes()
        if not data or _sha(data) != ref['sha256']:
            raise ValueError('reference digest mismatch')
        prompt, protected = case['prompt'], case['protected']
        if not isinstance(prompt, str) or not prompt.strip() or not isinstance(protected, dict) or not protected or any(not isinstance(k, str) or not isinstance(v, str) or not v.strip() for k, v in protected.items()):
            raise ValueError('prompt and protected clauses required')
        if not all(validate_prompt(prompt, protected).values()):
            raise ValueError('protected clauses must appear in the prompt')
        if any(type(case.get(k)) is not int for k in ('seed', 'width', 'height')) or not 0 <= case['seed'] < 2**32 or case['width'] <= 0 or case['height'] <= 0:
            raise ValueError('invalid seed or dimensions')
        frozen = {k: case[k] for k in ('id', 'character_id', 'cast', 'prompt', 'protected', 'seed', 'width', 'height')}
        frozen['reference'] = {'character_id': subject, 'sha256': ref['sha256']}
        result.append((frozen, data))
    return result


def run(config, out, *, renderer=None, verifier=None):
    prepared = prepare(config)
    renderer = renderer or _render
    verifier = verifier or verify_models
    verification = verifier()
    if not all(verification.get('models', {}).get(name, {}).get('ok') is True for name in ('z-image-turbo', 'flux2-klein-4b-q4km')):
        raise ValueError('model verification failed')
    root = Path(out)
    root.mkdir(parents=True, exist_ok=False)
    for name in ('references', 'klein', 'zimage'):
        (root / name).mkdir()
    frozen = [case for case, _ in prepared]
    (root / 'cases.json').write_bytes(_canonical(frozen) + b'\n')
    hashes = {case['id']: _sha(_canonical(case)) for case in frozen}
    results = []
    for case, data in prepared:
        ident = case['id']
        reference = root / 'references' / (ident + '.png')
        reference.write_bytes(data)
        row = {'id': ident, 'case_sha256': hashes[ident], 'status': 'eligible_for_blind_review', 'runs': {}}
        for backend in ('klein', 'zimage'):
            request = {k: case[k] for k in ('prompt', 'protected', 'seed', 'width', 'height')}
            request.update(panel_id=ident, references=[str(reference)], output_path=str(root / backend / (ident + '.png')))
            if backend == 'zimage':
                request['anchor'] = True
            started = time.monotonic()
            try:
                if _sha(reference.read_bytes()) != case['reference']['sha256']:
                    raise ValueError('reference changed before rendering')
                receipts, measurements = renderer([request], backend)
                elapsed = time.monotonic() - started
                if len(receipts) != 1:
                    raise ValueError('missing renderer receipt')
                receipt = receipts[0]
                conditioning = receipt.get('conditioning', {})
                refs = conditioning.get('references', [])
                image = Path(request['output_path'])
                peak = measurements.get('peak_vram_mib') if isinstance(measurements, dict) else None
                if (receipt.get('panel_id') != ident or receipt.get('prompt') != case['prompt'] or receipt.get('seed') != case['seed'] or receipt.get('protected_coverage') != dict.fromkeys(case['protected'], True) or not image.is_file() or receipt.get('sha256') != _sha(image.read_bytes()) or _sha(reference.read_bytes()) != case['reference']['sha256'] or len(refs) != 1 or refs[0].get('sha256') != case['reference']['sha256'] or conditioning.get('applied') is not True or (backend == 'klein' and 'references' not in conditioning.get('source', '')) or (backend == 'zimage' and ('anchor_face' not in conditioning.get('source', '') or conditioning.get('anchor') != 'applied')) or type(peak) not in (int, float) or not math.isfinite(peak) or not 0 <= peak <= 7680):
                    raise ValueError('render or conditioning receipt incomplete or invalid')
                row['runs'][backend] = {'receipt': receipt, 'device': measurements, 'elapsed_seconds': elapsed}
            except Exception as exc:
                row['status'] = 'ineligible'
                row['runs'][backend] = {'error': str(exc), 'elapsed_seconds': time.monotonic() - started}
                break
        results.append(row)
        (root / 'results.json').write_text(json.dumps({'cases': results}, indent=2), encoding='utf-8')
    valid = [r['id'] for r in results if r['status'] == 'eligible_for_blind_review']
    if valid:
        ids = root / 'ids.txt'
        ids.write_text('\n'.join(valid) + '\n', encoding='utf-8')
        blind_pairs.build(root / 'klein', root / 'zimage', ids, root / 'blind', 'klein', 'zimage', both_orders=True)
        sealed = root / 'sealed'
        sealed.mkdir(mode=0o700)
        os.replace(root / 'blind' / 'key_SEALED.json', sealed / 'key_SEALED.json')
        (sealed / 'key_commitment.txt').write_bytes((root / 'blind' / 'key_commitment.txt').read_bytes())
    report = {'status': 'unverified', 'flags': ['calibrated_independent_ballots_missing'] + (['pilot_under_30'] if len(valid) < 30 else []), 'case_count': len(prepared), 'blind_pair_count': len(valid), 'case_hashes': hashes, 'cases_sha256': _sha(_canonical(frozen)), 'models': verification, 'results': results}
    (root / 'results.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cases', required=True)
    parser.add_argument('--out', required=True)
    args = parser.parse_args()
    try:
        report = run(json.loads(Path(args.cases).read_text(encoding='utf-8')), args.out)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        report = {'status': 'unverified', 'flags': ['input_or_model_verification_failed'], 'detail': str(exc)}
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
