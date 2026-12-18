"""Compare a completed adaptation with source-only prompts on the same renderer.

This development ablation preserves final seeds, references, controls and image
sizes. It removes project-produced visual instructions and panel-specific source
selection. It measures their combined contribution, not an isolated retrieval
or model-size effect. Human judgments are required for visual quality claims.
No source text or generated image is sent to a hosted service.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path

import blind_pairs
from echotales.core.store import Store
from echotales.pipeline.adaptation import (
    _execution_digest,
    _receipt_matches_request,
    _render,
    verify_source,
)
from echotales.pipeline.runtime.admission import verify_models
from echotales.pipeline.runtime.model_lock import require_model_lock
from echotales.pipeline.storyboard.schema import Storyboard
from PIL import Image


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def validate_dispatch(receipt, request, backend):
    if not _receipt_matches_request(receipt, request, backend):
        raise ValueError('dispatch metadata mismatch')
    with Image.open(request['output_path']) as image:
        if image.size != (request['width'], request['height']):
            raise ValueError('rendered dimensions differ from matched request')
        image.verify()
    expected = [{'path': path, 'sha256': sha(path)} for path in request.get('references', [])]
    conditioning = receipt.get('conditioning', {})
    if conditioning.get('references', []) != expected:
        raise ValueError('conditioning references differ from dispatch')
    if expected and conditioning.get('applied') is not True:
        raise ValueError('conditioning was not applied')


def run(run_dir: Path, store: Store, out: Path, *, renderer=None) -> dict:
    renderer = renderer or _render
    board = Storyboard.model_validate_json((run_dir / 'storyboard.json').read_text())
    manifest = json.loads((run_dir / 'manifest.json').read_text())
    meta = json.loads((run_dir / 'storyboard.meta.json').read_text())
    backend = manifest['backend']
    if backend not in ('klein', 'zimage') or manifest.get('status') != 'complete':
        raise ValueError('a completed real-model adaptation is required')
    source_key = verify_source(board, store, run_dir, source_metadata=meta)
    if manifest.get('source_key') != source_key:
        raise ValueError('adaptation source differs from current source')
    require_model_lock(backend)
    preflight = verify_models()
    model = 'z-image-turbo' if backend == 'zimage' else 'flux2-klein-4b-q4km'
    if preflight.get('models', {}).get(model, {}).get('ok') is not True:
        raise ValueError('renderer model bytes failed preflight')
    chapter = store.get_chapter(board.novel_id, board.chapter)
    source = '\n'.join(block.text for block in chapter.blocks if block.text.strip())
    if not source:
        raise ValueError('source chapter is empty')
    requests, bindings = [], []
    for panel in board.panels:
        if panel.shape.value == 'text_only':
            continue
        record = manifest['panels'][panel.panel_id]
        request = record['executed_request']
        receipt = record['receipt']
        if sha(request['output_path']) != record['sha256'] or receipt.get('sha256') != record['sha256']:
            raise ValueError('supported image differs from frozen receipt')
        validate_dispatch(receipt, request, backend)
        ident = f'panel_{len(bindings):04d}'
        baseline = dict(request, panel_id=ident,
                        prompt='manhwa comic art, clear visual storytelling. ' + source + '. no text, no lettering',
                        protected={'source_passage': source},
                        output_path=str(out / 'source_only' / (ident + '.png')))
        references = {path: sha(path) for path in request.get('references', [])}
        if _execution_digest(record['request_digest'], request, references) != record['executed_request_digest']:
            raise ValueError('supported conditioning or execution differs from frozen digest')
        bindings.append({'id': ident, 'panel_id': panel.panel_id,
                         'supported_path': request['output_path'],
                         'supported_sha256': record['sha256'],
                         'supported_request_digest': record['request_digest'],
                         'supported_execution_digest': record['executed_request_digest'],
                         'source_blocks': panel.source_blocks,
                         'supported_request': request, 'baseline_request': baseline,
                         'references_sha256': references})
        requests.append(baseline)
    if not requests:
        raise ValueError('no rendered panels to compare')
    out.mkdir(parents=True, exist_ok=False)
    (out / 'source_only').mkdir()
    (out / 'supported').mkdir()
    freeze = {'backend': backend, 'source_key': source_key, 'models': preflight,
              'source_sha256': hashlib.sha256(source.encode()).hexdigest(),
              'supported_manifest_sha256': sha(run_dir / 'manifest.json'),
              'model_lock': json.loads(Path(os.environ.get('ECHOTALES_MODEL_LOCK', str(Path(__file__).resolve().parents[2] / 'config.models.lock.json'))).read_text())['lock_digest'],
              'comparison_scope': 'compiled visual prompt versus full source text; references and spatial controls shared',
              'preserved': ['renderer', 'final seeds', 'dimensions', 'references', 'spatial controls'],
              'excluded_claims': ['isolated retrieval benefit', 'frontier parity', 'independent visual quality acceptance'],
              'pairs': bindings}
    (out / 'freeze.json').write_text(json.dumps(freeze, indent=2), encoding='utf-8')
    for binding in bindings:
        (out / 'supported' / (binding['id'] + '.png')).write_bytes(Path(binding['supported_path']).read_bytes())
    receipts, device = renderer(requests, backend)
    if len(receipts) != len(requests):
        raise ValueError('baseline renderer returned incomplete receipts')
    for request, receipt in zip(requests, receipts, strict=True):
        validate_dispatch(receipt, request, backend)
        if sha(request['output_path']) != receipt.get('sha256'):
            raise ValueError('baseline dispatch receipt mismatch')
    for binding in bindings:
        if any(sha(path) != digest for path, digest in binding['references_sha256'].items()):
            raise ValueError('conditioning changed during comparison')
    ids = out / 'ids.txt'
    ids.write_text('\n'.join(binding['id'] for binding in bindings) + '\n')
    blind_pairs.build(out / 'supported', out / 'source_only', ids, out / 'blind',
                      'project_supported', 'source_only', both_orders=True)
    sealed = out / 'sealed'
    sealed.mkdir(mode=0o700)
    (out / 'blind/key_SEALED.json').replace(sealed / 'key_SEALED.json')
    (sealed / 'key_commitment.txt').write_bytes((out / 'blind/key_commitment.txt').read_bytes())
    report = {'status': 'unverified', 'flags': ['independent_visual_ballots_missing'],
              'pair_count': len(bindings), 'freeze_sha256': sha(out / 'freeze.json'),
              'device': device, 'baseline_receipts': receipts}
    (out / 'report.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-dir', type=Path, required=True)
    parser.add_argument('--db', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    store = Store(args.db)
    try:
        print(json.dumps(run(args.run_dir.resolve(), store, args.out.resolve()), indent=2))
    finally:
        store.close()


if __name__ == '__main__':
    main()
