import json
from pathlib import Path

from echotales.pipeline.adaptation import adapt_board
from echotales.pipeline.cli import main
from echotales.pipeline.storyboard.schema import Storyboard


def make_board():
    return Storyboard.model_validate({'novel_id': 'synthetic', 'chapter': 1, 'segments': [{'segment_id': 's', 'chapter': 1, 'block_from': 0, 'block_to': 0, 'layer': 'present'}], 'panels': [{'panel_id': 'p1', 'segment_id': 's', 'layer': 'present', 'purpose': 'beat', 'visual': 'A red umbrella', 'source_blocks': [0], 'letters': [{'kind': 'speech', 'text': 'Hello', 'source_span_id': 'line'}]}]})


def test_plan_only_synthetic_cli(tmp_path, capsys):
    source = tmp_path / 'board.json'
    source.write_text(make_board().model_dump_json())
    code = main(['--db', str(tmp_path / 'missing.db'), 'adapt', '--novel', 'synthetic', '--chapters', '1', '--storyboard', str(source), '--data-root', str(tmp_path), '--quality', 'preview', '--plan-only'])
    assert code == 0
    output = capsys.readouterr().out
    result = json.loads(output)
    assert result['status'] == 'planned'
    assert result['panel_count'] == result['page_count'] == 1
    assert result['backend'] == 'stub'
    assert result['source_verification'] == 'unverified'
    assert result['visual_verification'] == 'unverified'
    assert result['factual_visual_audit_status'] == 'not_run'
    assert Path(result['manifest']).is_file()
    assert 'Hello' not in output and 'A red umbrella' not in output
    assert 'plan' not in result


def test_stub_resume_repairs_corrupt_image(tmp_path):
    board = make_board()
    result = adapt_board(board, data_root=tmp_path, fmt='comic')
    manifest = json.loads(Path(result['manifest']).read_text())
    image = Path(manifest['panels']['p1']['receipt']['output_path'])
    image.write_bytes(b'corrupt')
    resumed = adapt_board(board, data_root=tmp_path, fmt='comic', resume=True)
    assert resumed['out_dir'] == result['out_dir']
    assert resumed['factual_visual_audit_status'] == 'skipped'
    assert image.read_bytes().startswith(b'\x89PNG')
    plan = json.loads((Path(result['out_dir']) / 'sequence.json').read_text())
    assert plan['panels'][0]['protected']['letter_0'] == 'Hello'
    prompt = json.loads(Path(resumed['manifest']).read_text())['panels']['p1']['receipt']['prompt']
    assert 'A red umbrella' in prompt and 'Hello' not in prompt


def test_unresolved_defect_fails_and_persists(tmp_path, monkeypatch):
    import pytest
    from echotales.pipeline.render import feedback
    monkeypatch.setattr(feedback, 'observe_panel', lambda *args: {'panel_id': 'p1', 'hard_defects': ['unreadable_image'], 'duplicates': []})
    with pytest.raises(RuntimeError, match='unresolved image defect'):
        adapt_board(make_board(), data_root=tmp_path, fmt='comic')
    manifests = list(tmp_path.rglob('manifest.json'))
    assert len(manifests) == 1
    assert json.loads(manifests[0].read_text())['status'] == 'failed'


def test_real_adaptation_review_gate_blocks_unapplied_source_decisions(tmp_path):
    from echotales.pipeline.adaptation import _check_pending_adaptation_reviews
    from echotales.pipeline.corrections import Correction, CorrectionLog, CorrectionType

    path = tmp_path / 'review.jsonl'
    log = CorrectionLog(path)
    log.add(Correction(novel_id='synthetic', type=CorrectionType.REASSIGN_SPEAKER,
                       payload={'span_id': 'synthetic:1:0:0', 'speaker_id': 'synthetic:alice'}))
    import pytest
    with pytest.raises(ValueError, match='1 review decision'):
        _check_pending_adaptation_reviews(type('StoreRef', (), {'path': str(tmp_path / 'synthetic.db')})(), path)

    flags = CorrectionLog(tmp_path / 'flags.jsonl')
    flags.add(Correction(novel_id='synthetic', type=CorrectionType.FLAG, payload={'note': 'review later'}))
    _check_pending_adaptation_reviews(type('StoreRef', (), {'path': str(tmp_path / 'synthetic.db')})(), flags.path)


def test_ingested_source_generates_and_exports(tmp_path, capsys):
    from echotales.core.enums import BlockType, Prominence, SpanType
    from echotales.core.models import Block, Chapter, DiscoursePosition, Self, Span
    from echotales.core.store import Store

    db = tmp_path / 'source.db'
    store = Store(db)
    store.add_novel('synthetic', 'Synthetic', 'synthetic.epub', 'generic')
    store.add_chapter(Chapter(novel_id='synthetic', number=1, title='One', source_href='1', blocks=[Block(index=0, block_type=BlockType.PROSE, text='Hello there.')]))
    store.add_self(Self(id='synthetic:self:alice', novel_id='synthetic', canonical_label='Alice', first_attested_pos=DiscoursePosition(chapter=1, offset=0), prominence=Prominence.INCIDENTAL))
    store.add_spans([Span(id='synthetic:span:1', novel_id='synthetic', chapter=1, block_index=0, start=0, end=12, span_type=SpanType.DIALOGUE, text='Hello there.', speaker_self_id='synthetic:self:alice')])
    store.conn.commit()
    store.close()
    code = main(['--db', str(db), 'adapt', '--novel', 'synthetic', '--chapters', '1', '--data-root', str(tmp_path), '--quality', 'preview', '--format', 'comic'])
    assert code == 0
    output = capsys.readouterr().out
    result = json.loads(output)
    assert result['status'] == 'complete'
    assert result['panel_count'] == result['page_count'] == 1
    assert result['backend'] == 'stub'
    assert result['source_verification'] == 'verified'
    assert result['visual_verification'] == 'unverified'
    assert 'Hello there.' not in output and 'exports' not in result
    assert json.loads(Path(result['manifest']).read_text())['exports']
    out = Path(result['out_dir'])
    board = json.loads((out / 'storyboard.json').read_text())
    assert board['panels'][0]['letters'][0]['text'] == 'Hello there.'
    assert board['panels'][0]['letters'][0]['source_span_id'] == 'synthetic:span:1'
    assert board['panels'][0]['cast'][0]['entity_id'] == 'synthetic:self:alice'
    assert json.loads((out / 'storyboard.meta.json').read_text())['limitations']


def test_generated_metadata_rejects_changed_source(tmp_path):
    import pytest
    from echotales.core.enums import BlockType
    from echotales.core.models import Block, Chapter
    from echotales.core.store import Store
    from echotales.pipeline.adaptation import verify_source
    from echotales.pipeline.storyboard.production import extractive_board

    store = Store(tmp_path / 'source.db')
    store.add_novel('synthetic', 'Synthetic', 'synthetic.epub', 'generic')
    def chapter(text):
        return Chapter(novel_id='synthetic', number=1, title='One', source_href='1', blocks=[Block(index=0, block_type=BlockType.PROSE, text=text)])
    store.add_chapter(chapter('A blue kite.'))
    board, meta = extractive_board(store, 'synthetic', 1)
    assert verify_source(board, store, tmp_path, meta) == meta['cache_key']
    store.add_chapter(chapter('A green kite.'))
    with pytest.raises(ValueError, match='stale'):
        verify_source(board, store, tmp_path, meta)
    store.close()


def test_aspect_cast_and_extractive_text(tmp_path):
    board = make_board()
    panel = board.panels[0]
    from echotales.pipeline.storyboard.schema import Shape
    panel.shape = Shape.WIDE
    panel.visual = 'Hello'
    from echotales.pipeline.storyboard.schema import CastMember
    panel.cast = [CastMember(entity_id='alice', name='Alice', persona_id='alice:1')]
    board.segments[0].place = 'A garden'
    result = adapt_board(board, data_root=tmp_path, fmt='comic')
    out = Path(result['out_dir'])
    row = json.loads((out / 'panel_plan.jsonl').read_text())
    assert (row['width'], row['height']) == (1024, 576)
    assert row['cast'][0]['self_id'] == 'alice'
    assert row['cast'][0]['persona_id'] == 'alice:1'
    assert row['location'] == 'A garden'
    receipt = json.loads(Path(result['manifest']).read_text())['panels']['p1']['receipt']
    assert 'Alice' in receipt['prompt'] and 'A garden' in receipt['prompt']
    assert 'Hello' not in receipt['prompt']
    assert all(receipt['protected_coverage'].values())
    assert json.loads((out / 'attempts.jsonl').read_text())['receipt'] == receipt


def test_changed_board_creates_new_version(tmp_path):
    board = make_board()
    first = adapt_board(board, data_root=tmp_path, fmt='comic')
    original = Path(first['manifest']).read_bytes()
    board.panels[0].visual = 'A blue umbrella'
    second = adapt_board(board, data_root=tmp_path, fmt='comic', resume=True)
    assert first['out_dir'] != second['out_dir']
    assert Path(first['manifest']).read_bytes() == original


def test_changed_later_panel_reuses_earlier_image(tmp_path, monkeypatch):
    from echotales.pipeline import adaptation

    board = make_board()
    board.panels.append(board.panels[0].model_copy(update={'panel_id': 'p2', 'visual': 'A blue kite'}))
    first = adapt_board(board, data_root=tmp_path, fmt='comic')
    first_manifest = json.loads(Path(first['manifest']).read_text())
    calls = []
    original = adaptation._render

    def render(requests, backend):
        calls.extend(row['panel_id'] for row in requests)
        return original(requests, backend)

    monkeypatch.setattr(adaptation, '_render', render)
    board.panels[1].visual = 'A green kite'
    second = adapt_board(board, data_root=tmp_path, fmt='comic', resume=True)
    second_manifest = json.loads(Path(second['manifest']).read_text())
    assert 'p1' not in calls and 'p2' in calls
    old_path = Path(first_manifest['panels']['p1']['receipt']['output_path'])
    new_path = Path(second_manifest['panels']['p1']['receipt']['output_path'])
    assert old_path != new_path and old_path.read_bytes() == new_path.read_bytes()
    assert old_path.stat().st_ino != new_path.stat().st_ino


def test_resume_reuses_source_verified_generated_board(tmp_path, capsys, monkeypatch):
    from echotales.core.enums import BlockType
    from echotales.core.models import Block, Chapter
    from echotales.core.store import Store
    from echotales.pipeline.storyboard import production

    db = tmp_path / 'source.db'
    store = Store(db)
    store.add_novel('synthetic', 'Synthetic', 'synthetic.epub', 'generic')
    store.add_chapter(Chapter(novel_id='synthetic', number=1, title='One', source_href='1', blocks=[Block(index=0, block_type=BlockType.PROSE, text='A blue kite.')]))
    store.conn.commit()
    store.close()
    args = ['--db', str(db), 'adapt', '--novel', 'synthetic', '--chapters', '1', '--data-root', str(tmp_path), '--quality', 'preview', '--plan-only']
    assert main(args) == 0
    first = json.loads(capsys.readouterr().out)
    monkeypatch.setattr(production, 'generate_board', lambda *a, **kw: (_ for _ in ()).throw(AssertionError('regenerated')))
    assert main([*args, '--resume']) == 0
    resumed = json.loads(capsys.readouterr().out)
    assert resumed['out_dir'] == first['out_dir']


def test_director_source_links_require_all_speech():
    from echotales.pipeline.storyboard.inputs import ChapterInput, Line
    from echotales.pipeline.storyboard.production import source_link_failures

    inp = ChapterInput('synthetic', 1, {0: 'Hello'}, [Line('s0', 0, 'speech', 'Hello', span_id='span0')], [], [])
    board = make_board()
    board.panels[0].source_blocks = []
    assert 'no source-linked panels' in source_link_failures(board, inp)
    board.panels[0].source_blocks = [0]
    board.panels[0].letters[0].source_span_id = 'span0'
    assert source_link_failures(board, inp) == []
    board.panels[0].letters.clear()
    assert any('missing speech' in failure for failure in source_link_failures(board, inp))


def test_director_source_links_require_blocks_thought_and_valid_letters():
    from echotales.pipeline.storyboard.inputs import ChapterInput, Line
    from echotales.pipeline.storyboard.production import source_link_failures
    from echotales.pipeline.storyboard.schema import Letter, LetterKind

    inp = ChapterInput('synthetic', 1, {0: 'Hello', 1: 'Thinking'}, [Line('s0', 0, 'speech', 'Hello', span_id='line'), Line('s1', 1, 'thought', 'Thinking', span_id='thought')], [], [])
    board = make_board()
    failures = source_link_failures(board, inp)
    assert 'missing source block coverage' in failures
    assert any('thought' in failure for failure in failures)
    board.panels[0].source_blocks.append(1)
    board.panels[0].letters.append(Letter(kind=LetterKind.THOUGHT, text='Thinking', source_span_id='thought'))
    assert source_link_failures(board, inp) == []
    board.panels[0].letters.append(Letter(kind=LetterKind.SPEECH, text='fabricated'))
    board.panels[0].letters.append(Letter(kind=LetterKind.NARRATION, text='fabricated', source_span_id='unknown'))
    failures = source_link_failures(board, inp)
    assert 'speech or thought lacks source ID' in failures
    assert 'invalid source letter linkage' in failures


def test_stale_automatic_cache_generates_with_trace_and_resume(tmp_path, capsys, monkeypatch):
    from echotales.core.enums import BlockType
    from echotales.core.models import Block, Chapter
    from echotales.core.store import Store
    from echotales.pipeline.paths import storyboard_path
    from echotales.pipeline.storyboard import production

    db = tmp_path / 'source.db'
    store = Store(db)
    store.add_novel('synthetic', 'Synthetic', 'synthetic.epub', 'generic')
    store.add_chapter(Chapter(novel_id='synthetic', number=1, title='One', source_href='1', blocks=[Block(index=0, block_type=BlockType.PROSE, text='A blue kite.')]))
    store.conn.commit()
    store.close()
    path = storyboard_path('synthetic', 1, data_root=tmp_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    original = make_board().model_dump_json()
    path.write_text(original)
    args = ['--db', str(db), 'adapt', '--novel', 'synthetic', '--chapters', '1', '--data-root', str(tmp_path), '--quality', 'preview', '--plan-only']
    assert main(args) == 0
    first = json.loads(capsys.readouterr().out)
    meta = json.loads((Path(first['out_dir']) / 'storyboard.meta.json').read_text())
    assert 'missing cached storyboard or source metadata' in meta['replaced_cache']['reason']
    assert path.read_text() == original
    monkeypatch.setattr(production, 'generate_board', lambda *a, **kw: (_ for _ in ()).throw(AssertionError('regenerated')))
    assert main([*args, '--resume']) == 0
    assert json.loads(capsys.readouterr().out)['out_dir'] == first['out_dir']
    assert main([*args, '--storyboard', str(path)]) == 2
    assert 'error:' in capsys.readouterr().err
    assert path.read_text() == original


def test_partial_chapter_range_is_rejected_before_output(tmp_path, capsys):
    from echotales.core.enums import BlockType
    from echotales.core.models import Block, Chapter
    from echotales.core.store import Store

    db = tmp_path / 'source.db'
    store = Store(db)
    store.add_novel('synthetic', 'Synthetic', 'synthetic.epub', 'generic')
    for chapter in (1, 3):
        store.add_chapter(Chapter(novel_id='synthetic', number=chapter, title='Chapter', source_href=str(chapter), blocks=[Block(index=0, block_type=BlockType.PROSE, text='A kite.')]))
    store.conn.commit()
    store.close()
    code = main(['--db', str(db), 'adapt', '--novel', 'synthetic', '--chapters', '1-3', '--data-root', str(tmp_path), '--plan-only'])
    assert code == 2
    assert 'chapters are missing' in capsys.readouterr().err
    assert not list(tmp_path.rglob('manifest.json'))


def test_unsafe_qwen_cache_regenerates_but_explicit_board_remains_usable(tmp_path, capsys, monkeypatch):
    from echotales.core.enums import BlockType
    from echotales.core.models import Block, Chapter
    from echotales.core.store import Store
    from echotales.pipeline.adaptation import _digest
    from echotales.pipeline.paths import asset_dir, storyboard_path
    from echotales.pipeline.storyboard import production
    from echotales.pipeline.storyboard.director import _stage_scenes, cache_key
    from echotales.pipeline.storyboard.inputs import load_chapter
    from echotales.pipeline.storyboard.prompts import BEHAVIOR_VERSION

    db = tmp_path / 'source.db'
    store = Store(db)
    store.add_novel('synthetic', 'Synthetic', 'synthetic.epub', 'generic')
    store.add_chapter(Chapter(novel_id='synthetic', number=1, title='One', source_href='1', blocks=[Block(index=0, block_type=BlockType.PROSE, text='A blue kite.')]))
    store.conn.commit()
    board, _ = production.extractive_board(store, 'synthetic', 1)
    board.model_id = 'qwen3:8b'
    inp = load_chapter(store, 'synthetic', 1)
    old_meta = {'model': board.model_id, 'behavior_version': BEHAVIOR_VERSION, 'cache_key': cache_key(inp, board.model_id, _stage_scenes(store, inp, None))}
    path = storyboard_path('synthetic', 1, data_root=tmp_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    old_board = board.model_dump_json()
    path.write_text(old_board)
    path.with_suffix('.meta.json').write_text(json.dumps(old_meta))
    legacy = asset_dir('synthetic', 'adaptations', data_root=tmp_path) / 'ch1' / 'v1'
    legacy.mkdir(parents=True)
    (legacy / 'storyboard.json').write_text(old_board)
    (legacy / 'storyboard.meta.json').write_text(json.dumps(old_meta))
    old_digest = _digest({'schema': 1, 'board': board.model_dump(mode='json'), 'source': old_meta['cache_key'], 'quality': 'preview', 'backend': 'stub', 'source_metadata': old_meta})
    (legacy / 'manifest.json').write_text(json.dumps({'digest': old_digest, 'backend': 'stub', 'source_key': old_meta['cache_key']}))
    store.close()
    calls = []
    def generate(*args, **kwargs):
        calls.append(1)
        return board.model_copy(deep=True), dict(
            old_meta,
            production_safe=True,
            model_digest=production.DIGEST,
            quantization='Q4_K_M',
        )
    monkeypatch.setattr(production, 'generate_board', generate)
    args = ['--db', str(db), 'adapt', '--novel', 'synthetic', '--chapters', '1', '--data-root', str(tmp_path), '--quality', 'preview', '--plan-only']
    assert main([*args, '--resume']) == 0
    result = json.loads(capsys.readouterr().out)
    metadata = json.loads((Path(result['out_dir']) / 'storyboard.meta.json').read_text())
    assert result['out_dir'] != str(legacy) and len(calls) == 1
    assert metadata['production_safe'] is True
    assert metadata['model_digest'] == production.DIGEST
    assert 'production-safe' in metadata['replaced_cache']['reason']
    assert path.read_text() == old_board
    assert main([*args, '--resume']) == 0
    assert json.loads(capsys.readouterr().out)['out_dir'] == result['out_dir']
    assert len(calls) == 1
    assert main([*args, '--storyboard', str(path)]) == 0
    assert json.loads(capsys.readouterr().out)['source_verification'] == 'verified'
