"""Run matched single- or multi-character reference comparisons, offline and sequentially.

Supports both:
- Single-character cases: ``{"id", "character_id", "cast": [id], "reference": {...}, ...}``
- Multi-character cases: ``{"id", "cast": [id1, id2, ...], "references": [{character_id, path, sha256}, ...], ...}``

Optional ``sequence_id`` groups cases into sequences for the 36-shot / 6-sequence B2 gate.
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
from echotales.pipeline.bible.world_style import NEUTRAL_STYLE_ANCHOR
from echotales.pipeline.render.engine import face_conditioning_valid
from echotales.pipeline.render.semantic_compiler import validate_prompt
from echotales.pipeline.runtime.admission import verify_models

MAX_CASES = 100


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()


def _normalize_references(case: dict) -> list[dict]:
    cast = case.get('cast')
    if not isinstance(cast, list) or not cast or any(not isinstance(c, str) or not c.strip() for c in cast):
        raise ValueError('each case must have a non-empty cast list')
    if len(set(cast)) != len(cast):
        raise ValueError('cast entries must be unique')

    if 'references' in case:
        refs = case['references']
        if not isinstance(refs, list) or len(refs) != len(cast):
            raise ValueError('references must match cast length')
    elif 'reference' in case:
        subject = case.get('character_id')
        if not isinstance(subject, str) or not subject.strip() or cast != [subject]:
            raise ValueError('each case must have one explicitly identified character')
        refs = [case['reference']]
    else:
        raise ValueError('explicit character-to-reference mapping and SHA-256 required')

    by_char: dict[str, dict] = {}
    for ref in refs:
        if not isinstance(ref, dict):
            raise ValueError('invalid reference entry')
        cid = ref.get('character_id')
        sha = ref.get('sha256')
        if not isinstance(cid, str) or cid not in cast or cid in by_char:
            raise ValueError('explicit character-to-reference mapping and SHA-256 required')
        if not isinstance(sha, str) or not re.fullmatch(r'[0-9a-f]{64}', sha):
            raise ValueError('explicit character-to-reference mapping and SHA-256 required')
        by_char[cid] = ref

    if set(by_char) != set(cast):
        raise ValueError('explicit character-to-reference mapping and SHA-256 required')
    return [by_char[cid] for cid in cast]


def prepare(config):
    cases = config.get('cases')
    if not isinstance(cases, list) or not 1 <= len(cases) <= MAX_CASES:
        raise ValueError('case list must contain 1 to 100 entries')
    result, seen = [], set()
    for case in cases:
        ident = case['id']
        if not isinstance(ident, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,80}', ident) or ident in seen:
            raise ValueError('case IDs must be unique and safe')
        seen.add(ident)
        refs_in = _normalize_references(case)
        ref_blobs: list[tuple[dict, bytes]] = []
        for ref in refs_in:
            data = Path(ref['path']).read_bytes()
            if not data or _sha(data) != ref['sha256']:
                raise ValueError('reference digest mismatch')
            ref_blobs.append(({'character_id': ref['character_id'], 'sha256': ref['sha256']}, data))

        prompt, protected = case['prompt'], case['protected']
        if not isinstance(prompt, str) or not prompt.strip() or not isinstance(protected, dict) or not protected or any(not isinstance(k, str) or not isinstance(v, str) or not v.strip() for k, v in protected.items()):
            raise ValueError('prompt and protected clauses required')
        if not all(validate_prompt(prompt, protected).values()):
            raise ValueError('protected clauses must appear in the prompt')
        if any(type(case.get(k)) is not int for k in ('seed', 'width', 'height')) or not 0 <= case['seed'] < 2**32 or case['width'] <= 0 or case['height'] <= 0:
            raise ValueError('invalid seed or dimensions')

        frozen = {
            'id': ident,
            'character_id': case.get('character_id', case['cast'][0]),
            'cast': list(case['cast']),
            'prompt': prompt,
            'protected': dict(protected),
            'seed': case['seed'],
            'width': case['width'],
            'height': case['height'],
            'references': [meta for meta, _ in ref_blobs],
        }
        if len(ref_blobs) == 1:
            frozen['reference'] = ref_blobs[0][0]
            face_prompt = case.get('face_prompt', f'{NEUTRAL_STYLE_ANCHOR} Close-up portrait, one face.')
            if not isinstance(face_prompt, str) or not face_prompt.strip():
                raise ValueError('face_prompt must be a nonempty portrait prompt')
            frozen['face_prompt'] = face_prompt
        if isinstance(case.get('sequence_id'), str) and case['sequence_id'].strip():
            frozen['sequence_id'] = case['sequence_id'].strip()
        result.append((frozen, [blob for _, blob in ref_blobs]))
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
    for case, blobs in prepared:
        ident = case['id']
        ref_paths: list[Path] = []
        for idx, (_meta, data) in enumerate(zip(case['references'], blobs, strict=True)):
            suffix = '.png' if len(blobs) == 1 else f'__{idx}.png'
            ref_path = root / 'references' / (ident + suffix)
            ref_path.write_bytes(data)
            ref_paths.append(ref_path)
        expected_hashes = [meta['sha256'] for meta in case['references']]
        row = {'id': ident, 'case_sha256': hashes[ident], 'cast_count': len(case['cast']), 'comparison_kind': 'matched' if len(case['cast']) == 1 else 'capability_probe', 'status': 'eligible_for_blind_review', 'runs': {}}
        if 'sequence_id' in case:
            row['sequence_id'] = case['sequence_id']
        for backend in ('klein', 'zimage'):
            use_zimage_anchor = backend == 'zimage' and len(ref_paths) == 1
            request = {k: case[k] for k in ('prompt', 'protected', 'seed', 'width', 'height')}
            request.update(
                panel_id=ident,
                references=[str(p) for p in ref_paths] if backend == 'klein' else [],
                output_path=str(root / backend / (ident + '.png')),
            )
            if use_zimage_anchor:
                # B2's frozen fixture binds its sole subject to the supplied bytes.
                subject = case['cast'][0]
                request['face_anchors'] = [{
                    'index': 0, 'self_id': subject, 'persona_id': subject, 'position': None,
                    'path': str(ref_paths[0]), 'sha256': expected_hashes[0], 'prompt': case['face_prompt'],
                    'asset_id': f'b2:{ident}', 'source_type': 'benchmark_fixture',
                }]
            started = time.monotonic()
            try:
                if [_sha(p.read_bytes()) for p in ref_paths] != expected_hashes:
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
                refs_ok = (
                    len(refs) == len(expected_hashes)
                    and [r.get('sha256') for r in refs] == expected_hashes
                    and conditioning.get('applied') is True
                ) if (backend == 'klein' or use_zimage_anchor) else True
                backend_ok = (
                    ('references' in conditioning.get('source', ''))
                    if backend == 'klein'
                    else (
                        (face_conditioning_valid(request, conditioning) and conditioning.get('anchor') == 'applied')
                        if use_zimage_anchor
                        else True
                    )
                )
                if (
                    receipt.get('panel_id') != ident
                    or receipt.get('prompt') != case['prompt']
                    or receipt.get('seed') != case['seed']
                    or receipt.get('protected_coverage') != dict.fromkeys(case['protected'], True)
                    or not image.is_file()
                    or receipt.get('sha256') != _sha(image.read_bytes())
                    or [_sha(p.read_bytes()) for p in ref_paths] != expected_hashes
                    or not refs_ok
                    or not backend_ok
                    or type(peak) not in (int, float)
                    or not math.isfinite(peak)
                    or not 0 <= peak <= 7680
                ):
                    raise ValueError('render or conditioning receipt incomplete or invalid')
                row['runs'][backend] = {'receipt': receipt, 'device': measurements, 'elapsed_seconds': elapsed}
            except Exception as exc:
                row['status'] = 'ineligible'
                row['runs'][backend] = {'error': str(exc), 'elapsed_seconds': time.monotonic() - started}
                break
        if row['status'] == 'eligible_for_blind_review' and row['comparison_kind'] != 'matched':
            row['status'] = 'unmatched_capability_probe'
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
    declared_sequences: dict[str, set[str]] = {}
    for case in frozen:
        if 'sequence_id' in case:
            declared_sequences.setdefault(case['sequence_id'], set()).add(case['id'])
    # One shot is not a sequence; partially failed groups do not count as
    # completed sequence evidence even when their surviving shots are usable.
    seq_ids = sorted(name for name, members in declared_sequences.items()
                     if len(members) >= 2 and members.issubset(valid))
    flags = ['calibrated_independent_ballots_missing']
    if len(valid) < 30:
        flags.append('pilot_under_30')
    if len(valid) < 36:
        flags.append('shots_under_36')
    if len(seq_ids) < 6:
        flags.append('sequences_under_6')
    if any(r['comparison_kind'] == 'capability_probe' for r in results):
        flags.append('unmatched_multi_actor_capability_probes')
    report = {
        'status': 'unverified',
        'flags': flags,
        'case_count': len(prepared),
        'blind_pair_count': len(valid),
        'sequence_count': len(seq_ids),
        'case_hashes': hashes,
        'cases_sha256': _sha(_canonical(frozen)),
        'models': verification,
        'results': results,
    }
    (root / 'results.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cases', required=True)
    parser.add_argument('--out', required=True)
    args = parser.parse_args()
    try:
        report = run(json.loads(Path(args.cases).read_text(encoding='utf-8')), args.out)
    except Exception as exc:
        print(json.dumps({'status': 'error', 'error': str(exc)}, indent=2))
        raise SystemExit(1) from exc
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
