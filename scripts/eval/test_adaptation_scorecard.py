"""Synthetic-only checks of adaptation evaluation gates."""
import importlib.util
from pathlib import Path

import pytest


def load(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


benchmark = load('adaptation_benchmark')
scorecard = load('production_scorecard')


def config(tmp_path):
    baseline = tmp_path / 'baseline.py'
    baseline.write_text('baseline')
    return {'baseline_files': [str(baseline)], 'splits': {'holdout': [{'novel_id': 'n', 'scene_id': 's', 'input_id': 'i'}], 'dev': [{'novel_id': 'd', 'scene_id': 't', 'input_id': 'j'}]}, 'exposed_novel_ids': [], 'original_holdout_input_ids': ['i'], 'thresholds': {'fidelity': 0.5, 'creative': 0.5, 'calibration': 1, 'minimum_scenes': 2, 'minimum_raters': 2, 'minimum_raters_per_scene': 2, 'minimum_calibration_per_rater': 2}, 'protocol': {'blinded': True, 'independent_raters': True, 'known_answers_hidden': True, 'provenance': 'synthetic protocol'}}


def test_split_leakage(tmp_path):
    cfg = config(tmp_path)
    cfg['splits']['dev'][0]['novel_id'] = 'n'
    with pytest.raises(ValueError):
        benchmark.freeze(cfg)
    cfg = config(tmp_path)
    cfg['original_holdout_input_ids'].append('j')
    with pytest.raises(ValueError):
        benchmark.freeze(cfg)


def test_swaps_calibration_and_baseline_integrity(tmp_path):
    cfg = config(tmp_path)
    lock = benchmark.freeze(cfg)
    common = {'scene_id': 's', 'rater_id': 'r'}
    ballots = [dict(common, presentation_id='1', left='candidate', right='baseline', fidelity='left', creative='left'), dict(common, presentation_id='2', left='baseline', right='candidate', fidelity='right', creative='right')]
    calibration = [dict(left='candidate', right='baseline', fidelity='left', creative='right', expected_fidelity='candidate', expected_creative='baseline', rater_id='r', case_id='c1')]
    assert 'insufficient_judge_calibration' in benchmark.score(lock, ballots, calibration)['flags']
    ballots[1]['creative'] = 'left'
    assert 'swap_inconsistent' in benchmark.score(lock, ballots, calibration)['flags']
    Path(cfg['baseline_files'][0]).write_text('changed')
    assert 'baseline_hash_mismatch' in benchmark.score(lock, ballots, calibration)['flags']


def test_missing_run_is_unverified(tmp_path):
    assert scorecard.scorecard(tmp_path)['status'] == 'unverified'


def test_malformed_nested_panel_receipt_is_unverified_not_an_exception(tmp_path):
    import json

    (tmp_path / 'manifest.json').write_text(json.dumps({
        'status': 'complete', 'backend': 'zimage', 'panels': {'p': {'receipt': 'bad'}},
    }))
    (tmp_path / 'sequence.json').write_text(json.dumps({'panels': [{'panel_id': 'p'}]}))
    result = scorecard.scorecard(tmp_path)
    assert result['status'] == 'unverified'
    assert result['flags'] == ['missing_or_invalid_evidence']


def test_production_scorecard_requires_per_panel_renderer_and_context_trace(tmp_path):
    import json

    from echotales.pipeline.render.engine import renderer_spec

    manifest = {'status': 'complete', 'backend': 'zimage', 'source_key': 'a' * 16,
                'source_verification': 'verified', 'visual_verification': 'verified',
                'panels': {'p': {'receipt': {}, 'sha256': '0' * 64}},
                'gpu_sessions': [{'baseline_vram_mib': 10, 'peak_vram_mib': 100,
                                  'total_vram_mib': 8192}]}
    (tmp_path / 'manifest.json').write_text(json.dumps(manifest))
    (tmp_path / 'sequence.json').write_text(json.dumps({'panels': [{'panel_id': 'p'}]}))
    (tmp_path / 'panel_plan.jsonl').write_text(json.dumps({'panel_id': 'p', 'image_path': 'missing.png'}) + '\n')
    result = scorecard.scorecard(tmp_path)
    assert 'renderer_trace_incomplete' in result['flags']
    assert 'renderer_integrity_preflight_missing' in result['flags']
    manifest['renderer_integrity'] = 'malformed'
    manifest['panels']['p']['receipt'] = {
        'renderer': renderer_spec('zimage'),
        'prompt': None,
        'execution': {'prompt_characters': 0, 'generation_seconds': 'invalid',
                      'worker': {'template_tokens': 1}},
    }
    (tmp_path / 'manifest.json').write_text(json.dumps(manifest))
    result = scorecard.scorecard(tmp_path)
    assert 'renderer_trace_incomplete' in result['flags']
    assert 'renderer_integrity_preflight_missing' in result['flags']


def test_judges_must_each_calibrate_on_distinct_cases(tmp_path):
    cfg = config(tmp_path)
    cfg['splits']['holdout'].append({'novel_id': 'n', 'scene_id': 's2', 'input_id': 'i2'})
    lock = benchmark.freeze(cfg)
    ballots = []
    calibration = []
    for rater in ('r1', 'r2'):
        for scene in ('s', 's2'):
            for order, left, right, choice in [('a', 'candidate', 'baseline', 'left'), ('b', 'baseline', 'candidate', 'right')]:
                ballots.append({'rater_id': rater, 'scene_id': scene, 'presentation_id': rater + scene + order, 'left': left, 'right': right, 'fidelity': choice, 'creative': choice})
        for case in ('c1', 'c2'):
            calibration.append({'rater_id': rater, 'case_id': case, 'left': 'candidate', 'right': 'baseline', 'fidelity': 'left', 'creative': 'left', 'expected_fidelity': 'candidate', 'expected_creative': 'candidate'})
    assert benchmark.score(lock, ballots, calibration)['status'] == 'pilot'
    calibration[-1]['creative'] = 'right'
    assert 'judge_calibration_failed' in benchmark.score(lock, ballots, calibration)['flags']
    assert 'insufficient_judge_calibration' in benchmark.score(lock, ballots, calibration[:2])['flags']
    ballots = [b for b in ballots if not (b['scene_id'] == 's2' and b['rater_id'] == 'r2')]
    assert 'insufficient_fidelity_raters_per_scene' in benchmark.score(lock, ballots, calibration)['flags']


def test_hardware_and_source_fail_closed(tmp_path):
    import json
    manifest = {'status': 'complete', 'backend': 'stub', 'source_key': 'unverified', 'source_verification': 'verified', 'panels': {}, 'gpu_sessions': [{'peak_vram_mib': 1}]}
    (tmp_path / 'manifest.json').write_text(json.dumps(manifest))
    (tmp_path / 'sequence.json').write_text(json.dumps({'panels': []}))
    result = scorecard.scorecard(tmp_path)
    assert {'device_receipts_invalid', 'production_backend_unverified', 'independent_source_verification_missing', 'benchmark_unverified'} <= set(result['flags'])
    assert result['smoke']['status'] == 'complete'
    assert result['quality_gate']['status'] == 'unverified'
    manifest['gpu_sessions'] = [{'baseline_vram_mib': 100, 'peak_vram_mib': 7681, 'total_vram_mib': 8192}]
    (tmp_path / 'manifest.json').write_text(json.dumps(manifest))
    assert 'device_peak_exceeded' in scorecard.scorecard(tmp_path)['flags']
    manifest['gpu_sessions'][0]['peak_vram_mib'] = float('nan')
    (tmp_path / 'manifest.json').write_text(json.dumps(manifest))
    assert 'device_receipts_invalid' in scorecard.scorecard(tmp_path)['flags']


def test_real_director_key_and_evidence_bind_both_files(tmp_path):
    import json

    def put(name, data):
        (tmp_path / name).write_text(json.dumps(data))

    key = '0123456789abcdef'
    manifest = {'status': 'complete', 'backend': 'klein', 'source_key': key,
                'source_verification': 'verified', 'digest': 'a' * 64, 'panels': {}}
    board = {'model_id': 'synthetic-model', 'panels': []}
    meta = {'cache_key': key, 'model': 'synthetic-model', 'director_report': {
        'llm_calls': 3, 'llm_failures': 0, 'log': []}}
    put('manifest.json', manifest)
    put('sequence.json', {'panels': []})
    put('storyboard.json', board)
    put('storyboard.meta.json', meta)
    evidence = {'verified': True, 'verifier': 'synthetic independent verifier',
                'manifest_digest': 'a' * 64, 'source_key': key,
                'storyboard_sha256': scorecard._hash(tmp_path / 'storyboard.json'),
                'storyboard_meta_sha256': scorecard._hash(tmp_path / 'storyboard.meta.json')}
    result = scorecard.scorecard(tmp_path, evidence)
    assert 'independent_source_verification_missing' not in result['flags']
    assert 'source_metadata_mismatch' not in result['flags']
    assert 'director_receipt_incomplete' not in result['flags']
    evidence.pop('storyboard_sha256')
    assert 'independent_source_verification_missing' in scorecard.scorecard(tmp_path, evidence)['flags']
    evidence['storyboard_sha256'] = scorecard._hash(tmp_path / 'storyboard.json')
    meta['fallback'] = {'reasons': ['synthetic director failure'], 'director_report': meta['director_report']}
    put('storyboard.meta.json', meta)
    result = scorecard.scorecard(tmp_path, evidence)
    assert 'independent_source_verification_missing' in result['flags']
    assert 'source_fallback_reported' in result['flags']
    meta.pop('fallback')
    meta['director_report'].pop('llm_failures')
    put('storyboard.meta.json', meta)
    assert 'director_receipt_incomplete' in scorecard.scorecard(tmp_path, evidence)['flags']
    meta['director_report']['llm_failures'] = 1
    put('storyboard.meta.json', meta)
    assert 'director_failure_reported' in scorecard.scorecard(tmp_path, evidence)['flags']


def test_director_residency_and_embedding_receipts(tmp_path):
    import json

    from echotales.pipeline.storyboard.production import DIGEST

    session = {'baseline_vram_mib': 20, 'peak_vram_mib': 100, 'total_vram_mib': 8000}
    model = {'digest': DIGEST, 'size': 100, 'size_vram': 100}
    meta = {'cache_key': 'a' * 16, 'model': 'synthetic', 'production_safe': True,
            'director_report': {'llm_calls': 1, 'llm_failures': 0, 'log': []},
            'residency_trace': [{'phase': 'before', 'models': [model]}, {'phase': 'after', 'models': [model]}], 'gpu_session': session}
    manifest = {'status': 'complete', 'panels': {}, 'gpu_sessions': [session], 'embedding_status': 'available_unverified'}
    (tmp_path / 'sequence.json').write_text(json.dumps({'panels': []}))
    (tmp_path / 'manifest.json').write_text(json.dumps(manifest))
    (tmp_path / 'storyboard.meta.json').write_text(json.dumps(meta))
    result = scorecard.scorecard(tmp_path)
    assert 'director_model_evidence_missing' not in result['flags']
    assert 'embedding_device_receipts_missing' in result['flags']
    meta['residency_trace'][1]['models'][0]['size_vram'] = 99
    (tmp_path / 'storyboard.meta.json').write_text(json.dumps(meta))
    assert 'director_model_evidence_missing' in scorecard.scorecard(tmp_path)['flags']
    meta['residency_trace'] = [{'phase': 'before', 'models': [model]}]
    (tmp_path / 'storyboard.meta.json').write_text(json.dumps(meta))
    assert 'director_model_evidence_missing' in scorecard.scorecard(tmp_path)['flags']
    manifest['embedding_gpu_sessions'] = [dict(session, peak_vram_mib=7681)]
    (tmp_path / 'manifest.json').write_text(json.dumps(manifest))
    assert 'device_peak_exceeded' in scorecard.scorecard(tmp_path)['flags']


def test_timeline_digest_and_image_presence_fail_closed(tmp_path):
    import hashlib
    import json

    manifest = {'status': 'complete', 'backend': 'stub', 'source_key': 'unverified',
                'digest': 'a' * 64, 'panels': {'p': {'status': 'composed_only'}},
                'gpu_sessions': [], 'visual_timeline': 'visual_timeline.json'}
    timeline = {'source_key': 'unverified', 'generation_digest': 'a' * 64,
                'panels': [{'panel_id': 'p', 'image': None}]}
    path = tmp_path / 'visual_timeline.json'
    path.write_text(json.dumps(timeline))
    manifest['visual_timeline_sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()
    (tmp_path / 'sequence.json').write_text(json.dumps({'panels': [{'panel_id': 'p'}]}))
    (tmp_path / 'manifest.json').write_text(json.dumps(manifest))
    assert 'visual_timeline_unverified' not in scorecard.scorecard(tmp_path)['flags']
    path.write_text(json.dumps(dict(timeline, generation_digest='b' * 64)))
    assert 'visual_timeline_unverified' in scorecard.scorecard(tmp_path)['flags']
    path.write_text(json.dumps(timeline))
    manifest['panels']['p'] = {'sha256': 'c' * 64}
    (tmp_path / 'manifest.json').write_text(json.dumps(manifest))
    assert 'visual_timeline_unverified' in scorecard.scorecard(tmp_path)['flags']


def test_composed_text_panels_need_no_diffusion_receipt(tmp_path):
    import json

    (tmp_path / 'manifest.json').write_text(json.dumps({
        'status': 'complete', 'panels': {'p': {
            'status': 'composed_only', 'request_digest': 'digest'}},
        'exports': {'formats': {'comic': {'layout': [{'panel_id': 'p'}], 'paths': []}}},
    }))
    (tmp_path / 'sequence.json').write_text(json.dumps({'panels': [{'panel_id': 'p'}]}))
    (tmp_path / 'storyboard.json').write_text(json.dumps({'panels': [
        {'panel_id': 'p', 'shape': 'text_only', 'letters': []}]}))
    (tmp_path / 'panel_plan.jsonl').write_text(json.dumps({'panel_id': 'p'}) + '\n')
    flags = scorecard.scorecard(tmp_path)['flags']
    assert 'renderer_trace_incomplete' not in flags
    assert 'image_missing' not in flags
    assert 'required_export_formats_missing' in flags
    (tmp_path / 'storyboard.json').write_text(json.dumps({'panels': [
        {'panel_id': 'p', 'shape': 'standard', 'letters': []}]}))
    assert 'renderer_trace_incomplete' in scorecard.scorecard(tmp_path)['flags']
