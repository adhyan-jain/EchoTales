"""Synthetic dispatch tests; no assertion of model or visual quality."""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
import reasoning_ablation as ablation
from echotales.pipeline.render.engine import render_batch, renderer_spec
from echotales.pipeline.storyboard.schema import Layer, Panel, Purpose, Storyboard


def test_ablation_preserves_dispatch_budget_and_freezes_source(tmp_path, monkeypatch):
    root = tmp_path / 'run'
    root.mkdir()
    board = Storyboard(novel_id='original', chapter=1, panels=[Panel(
        panel_id='p', segment_id='s', layer=Layer.PRESENT, purpose=Purpose.BEAT,
        visual='A lantern', source_blocks=[0])])
    request = {'panel_id': 'p', 'prompt': 'A lantern in a close-up',
               'protected': {'subject': 'lantern'}, 'seed': 11,
               'width': 64, 'height': 64, 'references': [],
               'output_path': str(root / 'image.png')}
    receipt = render_batch([request], backend='stub')[0]
    receipt['renderer'] = renderer_spec('zimage')
    execution_digest = ablation._execution_digest('request', request, {})
    (root / 'storyboard.json').write_text(board.model_dump_json())
    (root / 'storyboard.meta.json').write_text('{}')
    (root / 'manifest.json').write_text(json.dumps({
        'backend': 'zimage', 'status': 'complete', 'source_key': 'key', 'panels': {'p': {
            'request_digest': 'request', 'executed_request_digest': execution_digest,
            'executed_request': request, 'receipt': receipt, 'sha256': receipt['sha256']}}}))
    monkeypatch.setattr(ablation, 'verify_source', lambda *a, **kw: 'key')
    monkeypatch.setattr(ablation, 'require_model_lock', lambda *a: {})
    monkeypatch.setattr(ablation, 'verify_models', lambda: {'models': {'z-image-turbo': {'ok': True}}})
    store = SimpleNamespace(get_chapter=lambda *a: SimpleNamespace(blocks=[
        SimpleNamespace(text='The lantern shone on the wet stone.')]))
    calls = []

    def renderer(requests, backend):
        assert backend == 'zimage'
        calls.extend(requests)
        results = render_batch(requests, backend='stub')
        for result in results:
            result['renderer'] = renderer_spec('zimage')
        return results, {'peak_vram_mib': 100}

    report = ablation.run(root, store, tmp_path / 'comparison', renderer=renderer)
    assert report['status'] == 'unverified'
    assert report['pair_count'] == 1
    baseline = calls[0]
    for key in ('seed', 'width', 'height', 'references'):
        assert baseline[key] == request[key]
    assert 'The lantern shone on the wet stone.' in baseline['prompt']
    assert 'close-up' not in baseline['prompt']
    assert (tmp_path / 'comparison/sealed/key_SEALED.json').exists()
    assert not (tmp_path / 'comparison/blind/key_SEALED.json').exists()
    Path(request['output_path']).write_bytes(b'corrupted')
    with pytest.raises(ValueError, match='supported image'):
        ablation.run(root, store, tmp_path / 'rejected', renderer=renderer)


def test_dispatch_rejects_changed_conditioning_and_wrong_dimensions(tmp_path):
    from PIL import Image

    request = {'panel_id': 'p', 'prompt': 'a lantern', 'protected': {'subject': 'lantern'},
               'seed': 1, 'width': 64, 'height': 64, 'references': [],
               'output_path': str(tmp_path / 'image.png')}
    receipt = render_batch([request], backend='stub')[0]
    receipt['renderer'] = renderer_spec('zimage')
    ref = tmp_path / 'reference.png'
    Image.new('RGB', (4, 4)).save(ref)
    request['references'] = [str(ref)]
    receipt['conditioning'] = {'applied': True, 'references': [{'path': str(ref), 'sha256': '0' * 64}]}
    with pytest.raises(ValueError, match='conditioning references'):
        ablation.validate_dispatch(receipt, request, 'zimage')
    request['references'] = []
    receipt['conditioning'] = {'references': []}
    Image.new('RGB', (63, 64)).save(request['output_path'])
    with pytest.raises(ValueError, match='dimensions'):
        ablation.validate_dispatch(receipt, request, 'zimage')
