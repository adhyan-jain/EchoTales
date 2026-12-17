"""Synthetic B2 runner tests; no model or real source data is used."""
import hashlib
import importlib.util
import json
import sys
from pathlib import Path

import pytest
from PIL import Image

sys.path.insert(0, str(Path(__file__).parent))
spec = importlib.util.spec_from_file_location('adaptation_b2', Path(__file__).with_name('adaptation_b2.py'))
b2 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(b2)


def make_case(tmp_path):
    ref = tmp_path / 'ref.png'
    Image.new('RGB', (4, 4)).save(ref)
    digest = hashlib.sha256(ref.read_bytes()).hexdigest()
    return {'cases': [{'id': 'c1', 'character_id': 'person1', 'cast': ['person1'], 'reference': {'character_id': 'person1', 'path': str(ref), 'sha256': digest}, 'prompt': 'a person in a coat', 'protected': {'subject': 'person in a coat'}, 'seed': 7, 'width': 512, 'height': 768}]}


def verifier():
    return {'models': {'z-image-turbo': {'ok': True}, 'flux2-klein-4b-q4km': {'ok': True}}}


def test_matched_render_and_sealed_key(tmp_path):
    case = make_case(tmp_path)
    calls = []

    def render(requests, backend):
        request = requests[0]
        calls.append((backend, request.copy(), Path(request['references'][0]).read_bytes()))
        Image.new('RGB', (4, 4)).save(request['output_path'])
        digest = hashlib.sha256(Path(request['output_path']).read_bytes()).hexdigest()
        return ([{'panel_id': request['panel_id'], 'prompt': request['prompt'], 'seed': request['seed'], 'protected_coverage': {'subject': True}, 'sha256': digest, 'conditioning': {'applied': True, 'source': 'anchor_face' if backend == 'zimage' else 'references', 'anchor': 'applied' if backend == 'zimage' else 'disabled', 'references': [{'sha256': case['cases'][0]['reference']['sha256']}]}}], {'peak_vram_mib': 20})

    out = tmp_path / 'run'
    result = b2.run(case, out, renderer=render, verifier=verifier)
    assert [c[0] for c in calls] == ['klein', 'zimage']
    for key in ('prompt', 'protected', 'seed', 'width', 'height'):
        assert calls[0][1][key] == calls[1][1][key]
    assert calls[0][2] == calls[1][2]
    assert calls[1][1]['anchor'] is True
    assert set(result['flags']) == {'pilot_under_30', 'calibrated_independent_ballots_missing'}
    assert (out / 'sealed/key_SEALED.json').is_file()
    assert not (out / 'blind/key_SEALED.json').exists()
    assert len(list((out / 'blind/pairs').glob('*.png'))) == 2
    assert json.loads((out / 'results.json').read_text())['case_hashes'] == result['case_hashes']


def test_reject_multicast_and_digest(tmp_path):
    case = make_case(tmp_path)
    case['cases'][0]['cast'].append('person2')
    with pytest.raises(ValueError):
        b2.prepare(case)
    case['cases'][0]['cast'].pop()
    case['cases'][0]['reference']['sha256'] = '0' * 64
    with pytest.raises(ValueError):
        b2.prepare(case)


def test_anchor_failure_does_not_fallback(tmp_path):
    case = make_case(tmp_path)
    calls = []

    def fail(requests, backend):
        calls.append((backend, requests[0]))
        if backend == 'zimage':
            raise RuntimeError('anchor unavailable')
        request = requests[0]
        Image.new('RGB', (4, 4)).save(request['output_path'])
        return ([{'panel_id': request['panel_id'], 'prompt': request['prompt'], 'seed': request['seed'], 'protected_coverage': {'subject': True}, 'sha256': hashlib.sha256(Path(request['output_path']).read_bytes()).hexdigest(), 'conditioning': {'applied': True, 'source': 'references', 'references': [{'sha256': case['cases'][0]['reference']['sha256']}]}}], {'peak_vram_mib': 20})

    result = b2.run(case, tmp_path / 'run', renderer=fail, verifier=verifier)
    assert result['results'][0]['status'] == 'ineligible'
    assert result['blind_pair_count'] == 0
    assert [backend for backend, _ in calls] == ['klein', 'zimage']
    assert calls[1][1]['anchor'] is True


def test_over_budget_render_is_not_eligible_for_blind_review(tmp_path):
    case = make_case(tmp_path)

    def render(requests, backend):
        request = requests[0]
        Image.new('RGB', (4, 4)).save(request['output_path'])
        return ([{'panel_id': request['panel_id'], 'prompt': request['prompt'],
                  'seed': request['seed'], 'protected_coverage': {'subject': True},
                  'sha256': hashlib.sha256(Path(request['output_path']).read_bytes()).hexdigest(),
                  'conditioning': {'applied': True, 'source': 'references',
                                   'references': [{'sha256': case['cases'][0]['reference']['sha256']}]}}],
                {'peak_vram_mib': 7681})

    result = b2.run(case, tmp_path / 'run', renderer=render, verifier=verifier)
    assert result['results'][0]['status'] == 'ineligible'
    assert result['blind_pair_count'] == 0
