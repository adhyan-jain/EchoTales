"""Audit an adaptation directory; absent evidence is unverified, never a pass.

Usage: production_scorecard.py RUN_DIR [--source-evidence JSON] [--benchmark JSON].
Source evidence must be produced by an independent verifier and bind the
manifest digest and source_key, with verified=true, verifier provenance, and
storyboard_sha256 and storyboard_meta_sha256 binding the actual files.
This audit checks file integrity and coverage, not visual quality or truth.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
from pathlib import Path


def _hash(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def _scorecard(run_dir, source_evidence=None, benchmark=None):
    root = Path(run_dir)
    flags = []
    try:
        manifest = _read(root / 'manifest.json')
        sequence = _read(root / 'sequence.json')
    except (OSError, ValueError):
        return {'status': 'unverified', 'flags': ['manifest_or_sequence_missing']}
    files = {}
    for name in ('manifest.json', 'sequence.json', 'storyboard.json', 'storyboard.meta.json', 'panel_plan.jsonl'):
        path = root / name
        if path.is_file():
            files[name] = _hash(path)
    panels = sequence.get('panels', [])
    ids = [p.get('panel_id') for p in panels]
    if not ids or len(set(ids)) != len(ids) or None in ids:
        flags.append('sequence_invalid')
    try:
        timeline_path = root / 'visual_timeline.json'
        timeline = _read(timeline_path)
        timeline_rows = timeline['panels']
        if (manifest.get('visual_timeline') != 'visual_timeline.json'
                or manifest.get('visual_timeline_sha256') != _hash(timeline_path)
                or timeline.get('source_key') != manifest.get('source_key')
                or timeline.get('generation_digest') != manifest.get('digest')
                or [row['panel_id'] for row in timeline_rows] != ids):
            raise ValueError('timeline binding mismatch')
        for row in timeline_rows:
            if row.get('image') is None and manifest['panels'][row['panel_id']].get('status') != 'composed_only':
                raise ValueError('timeline image missing')
            if row.get('image') is not None and (
                    row['image']['sha256'] != manifest['panels'][row['panel_id']]['sha256']
                    or row['measurements']['descriptor']['sha256'] != row['image']['sha256']):
                raise ValueError('timeline image mismatch')
    except (OSError, ValueError, KeyError, TypeError):
        flags.append('visual_timeline_unverified')
    if manifest.get('status') != 'complete':
        flags.append('run_incomplete')
    if manifest.get('backend') not in ('zimage', 'klein'):
        flags.append('production_backend_unverified')
    try:
        from echotales.pipeline.render.engine import renderer_spec
        expected_renderer = renderer_spec(manifest.get('backend'))
    except (ImportError, ValueError):
        expected_renderer = None
    if manifest.get('backend') in ('zimage', 'klein'):
        try:
            from echotales.pipeline.runtime.admission import KLEIN_ENCODER_HASHES, Z_HASHES
            if manifest['backend'] == 'zimage':
                required_integrity_files = set(Z_HASHES)
            else:
                required_integrity_files = {
                    'base/model_index.json', 'base/vae/config.json',
                    'base/vae/diffusion_pytorch_model.safetensors',
                    'base/transformer/config.json', 'base/scheduler/scheduler_config.json',
                    'gguf/flux-2-klein-4b-Q4_K_M.gguf', *KLEIN_ENCODER_HASHES,
                }
            integrity = manifest.get('renderer_integrity', {})
            checked = integrity.get('checked') if isinstance(integrity, dict) else None
            if (not isinstance(integrity, dict) or integrity.get('ok') is not True
                    or integrity.get('errors') != [] or not isinstance(checked, list)
                    or not required_integrity_files.issubset(set(checked))):
                flags.append('renderer_integrity_preflight_missing')
        except (ImportError, KeyError, TypeError):
            flags.append('renderer_integrity_preflight_missing')
    if manifest.get('source_verification') != 'verified':
        flags.append('source_verification_missing')
    if manifest.get('visual_verification') != 'verified':
        flags.append('visual_verification_missing')
    evidence = source_evidence or {}
    if not (evidence.get('verified') is True and evidence.get('verifier') and evidence.get('manifest_digest') == manifest.get('digest') and evidence.get('source_key') == manifest.get('source_key') and isinstance(manifest.get('source_key'), str) and re.fullmatch(r'(?:[0-9a-f]{16}|[0-9a-f]{64})', manifest['source_key']) and isinstance(manifest.get('digest'), str) and re.fullmatch(r'[0-9a-f]{64}', manifest['digest']) and 'storyboard.json' in files and 'storyboard.meta.json' in files and evidence.get('storyboard_sha256') == files['storyboard.json'] and evidence.get('storyboard_meta_sha256') == files['storyboard.meta.json']):
        flags.append('independent_source_verification_missing')
    source_meta = {}
    try:
        source_meta = _read(root / 'storyboard.meta.json')
        if source_meta.get('cache_key') != manifest.get('source_key') or not source_meta.get('model'):
            flags.append('source_metadata_mismatch')
        report = source_meta.get('director_report', source_meta)
        if source_meta.get('fallback') is not None:
            flags.append('source_fallback_reported')
        if not isinstance(report, dict) or type(report.get('llm_calls')) is not int or report['llm_calls'] <= 0 or type(report.get('llm_failures')) is not int or report['llm_failures'] < 0 or not isinstance(report.get('log'), list) or any(not isinstance(entry, dict) or not isinstance(entry.get('rule'), str) for entry in report.get('log', [])):
            flags.append('director_receipt_incomplete')
        elif report['llm_failures'] or any(isinstance(entry, dict) and entry.get('rule') == 'llm_failure' for entry in report['log']):
            flags.append('director_failure_reported')
    except (OSError, ValueError, AttributeError):
        source_meta = {}
        flags.append('source_metadata_missing')
    try:
        source_panels = {p['panel_id']: p for p in _read(root / 'storyboard.json')['panels']}
    except (OSError, ValueError, KeyError, TypeError):
        source_panels = {}
    records = manifest.get('panels', {})
    plans = []
    try:
        plans = [json.loads(line) for line in (root / 'panel_plan.jsonl').read_text().splitlines() if line.strip()]
    except (OSError, ValueError):
        flags.append('panel_plan_missing')
    plan_by_id = {p.get('panel_id'): p for p in plans}
    if len(plan_by_id) != len(plans) or set(plan_by_id) != set(ids) or set(records) != set(ids):
        flags.append('panel_coverage_incomplete')
    verified_images = 0
    for panel_id in ids:
        record = records.get(panel_id, {})
        if record.get('status') == 'composed_only' and source_panels.get(panel_id, {}).get('shape') == 'text_only':
            if not record.get('request_digest'):
                flags.append('composed_panel_trace_incomplete')
            continue
        receipt = record.get('receipt', {})
        execution = receipt.get('execution', {})
        renderer = receipt.get('renderer')
        worker = execution.get('worker') if isinstance(execution, dict) else None
        token_count = worker.get('template_tokens', worker.get('prompt_tokens')) if isinstance(worker, dict) else None
        max_tokens = (expected_renderer or {}).get('inference', {}).get('max_template_tokens')
        prompt = receipt.get('prompt')
        generation_seconds = execution.get('generation_seconds') if isinstance(execution, dict) else None
        trace_valid = (
            expected_renderer is not None and renderer == expected_renderer
            and isinstance(execution, dict)
            and isinstance(prompt, str)
            and type(execution.get('prompt_characters')) is int
            and execution['prompt_characters'] == len(prompt)
            and type(generation_seconds) in (int, float)
            and math.isfinite(generation_seconds) and generation_seconds >= 0
            and type(token_count) is int and 0 < token_count <= max_tokens
        )
        if not trace_valid:
            flags.append('renderer_trace_incomplete')
        path = root / plan_by_id.get(panel_id, {}).get('image_path', '')
        try:
            actual = _hash(path)
            if actual == record.get('sha256') == receipt.get('sha256') and receipt.get('panel_id') == panel_id and record.get('request_digest'):
                verified_images += 1
            else:
                flags.append('receipt_or_image_mismatch')
        except OSError:
            flags.append('image_missing')
    exports = manifest.get('exports', {})
    formats = exports.get('formats', {})
    coverage = {}
    if not formats:
        flags.append('exports_missing')
    if not {'comic', 'webtoon'}.issubset(formats):
        flags.append('required_export_formats_missing')
    for name, export in formats.items():
        layout_ids = [x.get('panel_id') for x in export.get('layout', [])]
        paths = export.get('paths', [])
        paths_ok = bool(paths) and all(Path(p).is_file() for p in paths)
        layout_ok = layout_ids == ids
        coverage[name] = {'layout_complete': layout_ok, 'files_present': paths_ok}
        if not layout_ok or not paths_ok:
            flags.append('export_coverage_incomplete')
    display_text = []
    try:
        board = _read(root / 'storyboard.json')
        if board.get('model_id') != source_meta.get('model'):
            flags.append('source_model_mismatch')
        expected_letters = [(p['panel_id'], i, letter.get('kind'), letter.get('text')) for p in board['panels'] for i, letter in enumerate(p.get('letters', []))]
        letters = [(x.get('panel_id'), x.get('index'), x.get('kind'), x.get('text')) for x in exports.get('letters', [])]
        letter_coverage = letters == expected_letters
        if not letter_coverage:
            flags.append('lettering_coverage_incomplete')
        # Report shortened/omitted display text separately so evidence verification stays exact on Letter.text.
        board_letters = {
            (p['panel_id'], i): letter
            for p in board['panels']
            for i, letter in enumerate(p.get('letters', []))
        }
        if exports.get('letters'):
            for x in exports['letters']:
                src = board_letters.get((x.get('panel_id'), x.get('index')), {})
                display_text.append({
                    'panel_id': x.get('panel_id'),
                    'index': x.get('index'),
                    'kind': x.get('kind'),
                    'display_text': x.get('display_text') if x.get('display_text') is not None else (src.get('display_text') or x.get('text')),
                    'omitted': bool(x.get('omitted', src.get('display_omit', False))),
                })
        else:
            for p in board['panels']:
                for i, letter in enumerate(p.get('letters', [])):
                    display_text.append({
                        'panel_id': p['panel_id'],
                        'index': i,
                        'kind': letter.get('kind'),
                        'display_text': letter.get('display_text') or letter.get('text'),
                        'omitted': bool(letter.get('display_omit', False)),
                    })
    except (OSError, ValueError, KeyError, TypeError):
        letter_coverage = None
        flags.append('storyboard_missing')
    sessions = manifest.get('gpu_sessions', [])
    def valid_session(session):
        keys = ('baseline_vram_mib', 'peak_vram_mib', 'total_vram_mib')
        if not isinstance(session, dict) or any(type(session.get(k)) not in (int, float) or not math.isfinite(session[k]) for k in keys):
            return False
        return 0 <= session['baseline_vram_mib'] <= session['peak_vram_mib'] <= session['total_vram_mib'] and session['total_vram_mib'] > 0

    if not isinstance(sessions, list) or not sessions or not all(valid_session(session) for session in sessions):
        flags.append('device_receipts_invalid')
    auxiliary = []
    for key in ('design_sheet_gpu_sessions', 'embedding_gpu_sessions'):
        group = manifest.get(key, [])
        if not isinstance(group, list) or any(not valid_session(s) for s in group):
            flags.append('auxiliary_device_receipts_invalid')
        elif group:
            auxiliary.extend(group)
    if manifest.get('design_sheets') and not manifest.get('design_sheet_gpu_sessions'):
        flags.append('design_sheet_device_receipts_missing')
    if (manifest.get('embeddings') or manifest.get('embedding_status') not in (None, 'disabled')) and not manifest.get('embedding_gpu_sessions'):
        flags.append('embedding_device_receipts_missing')
    if source_meta.get('model') != 'extractive':
        from echotales.pipeline.storyboard.production import DIGEST

        trace = source_meta.get('residency_trace')
        def valid_trace_entry(entry, phase):
            if not isinstance(entry, dict) or entry.get('phase') != phase:
                return False
            models = entry.get('models')
            if not isinstance(models, list) or len(models) != 1 or not isinstance(models[0], dict):
                return False
            model = models[0]
            size, vram = model.get('size'), model.get('size_vram')
            return (model.get('digest') == DIGEST and type(size) is int and type(vram) is int
                    and size > 0 and vram >= size)

        if (source_meta.get('production_safe') is not True or not isinstance(trace, list)
                or not trace or len(trace) % 2 or any(not valid_trace_entry(entry, 'before' if i % 2 == 0 else 'after') for i, entry in enumerate(trace))):
            flags.append('director_model_evidence_missing')
        director_session = source_meta.get('gpu_session')
        if not valid_session(director_session):
            flags.append('director_device_receipt_missing')
        else:
            auxiliary.append(director_session)
    if isinstance(sessions, list) and any(valid_session(s) and s['peak_vram_mib'] > 7680 for s in sessions + auxiliary):
        flags.append('device_peak_exceeded')
    benchmark_ok = isinstance(benchmark, dict) and benchmark.get('status') == 'eligible' and benchmark.get('flags') == []
    if benchmark_ok:
        thresholds = benchmark.get('thresholds', {})
        raters = benchmark.get('calibration_by_rater', {})
        axes = benchmark.get('axes', {})
        benchmark_ok = (all(type(thresholds.get(k)) is int and thresholds[k] >= (20 if k == 'minimum_calibration_per_rater' else 2) for k in ('minimum_scenes', 'minimum_raters', 'minimum_raters_per_scene', 'minimum_calibration_per_rater'))
                        and isinstance(thresholds.get('calibration'), (int, float)) and thresholds['calibration'] >= 0.85
                        and type(benchmark.get('raters')) is int and benchmark['raters'] >= thresholds['minimum_raters']
                        and isinstance(raters, dict) and len(raters) == benchmark['raters']
                        and all(isinstance(r, dict) and type(r.get('cases')) is int and r['cases'] >= thresholds['minimum_calibration_per_rater'] and all(isinstance(r.get('axes', {}).get(a), (int, float)) and r['axes'][a] >= thresholds.get('calibration', 1) for a in ('fidelity', 'creative')) for r in raters.values())
                        and all(isinstance(axes.get(a), dict) and axes[a].get('scenes', 0) >= thresholds['minimum_scenes'] and axes[a].get('interval_95_scene_bootstrap') is not None for a in ('fidelity', 'creative'))
                        and all(isinstance(benchmark.get(k), str) and re.fullmatch(r'[0-9a-f]{64}', benchmark[k]) for k in ('freeze_sha256', 'ballots_sha256', 'calibration_sha256')))
    if not benchmark_ok:
        flags.append('benchmark_unverified')
    return {'status': 'unverified' if flags else 'eligible', 'flags': sorted(set(flags)), 'provenance': {'files_sha256': files, 'manifest_digest': manifest.get('digest'), 'source_key': manifest.get('source_key'), 'source_evidence_sha256': hashlib.sha256(json.dumps(evidence, sort_keys=True).encode()).hexdigest() if evidence else None}, 'panels': {'planned': len(ids), 'verified_images': verified_images}, 'exports': coverage, 'lettering_complete': letter_coverage, 'display_text': display_text, 'overflow': exports.get('overflow', []), 'device_sessions': sessions, 'iterations': sum(1 + bool(v.get('refinement')) for v in records.values()), 'benchmark': benchmark, 'smoke': {'status': 'complete' if manifest.get('status') == 'complete' else 'incomplete'}, 'quality_gate': {'status': 'unverified' if flags else 'eligible', 'flags': sorted(set(flags))}}


def scorecard(run_dir, source_evidence=None, benchmark=None):
    """Return malformed or incomplete run data as unverified, never as a CLI crash."""
    try:
        return _scorecard(run_dir, source_evidence, benchmark)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, IndexError, OverflowError) as exc:
        return {'status': 'unverified', 'flags': ['missing_or_invalid_evidence'], 'detail': str(exc)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run_dir')
    parser.add_argument('--source-evidence')
    parser.add_argument('--benchmark')
    args = parser.parse_args()
    try:
        evidence = _read(Path(args.source_evidence)) if args.source_evidence else None
        benchmark = _read(Path(args.benchmark)) if args.benchmark else None
        result = scorecard(args.run_dir, evidence, benchmark)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        result = {'status': 'unverified', 'flags': ['missing_or_invalid_evidence'], 'detail': str(exc)}
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
