"""Synthetic source-link integrity checks shared by adaptation and production."""
import pytest
from echotales.core.enums import BlockType, Prominence, SpanType
from echotales.core.models import Block, Chapter, DiscoursePosition, Self, Span
from echotales.core.store import Store
from echotales.pipeline.adaptation import adapt_board, verify_source
from echotales.pipeline.storyboard.production import extractive_board
from echotales.pipeline.storyboard.schema import Letter, LetterKind, Panel, Purpose
from echotales.pipeline.storyboard.source_validation import source_link_failures


def source_fixture(tmp_path):
    store = Store(tmp_path / 'source.db')
    store.add_novel('synthetic', 'Synthetic', 'synthetic.epub', 'generic')
    store.add_chapter(Chapter(novel_id='synthetic', number=1, title='One', source_href='1', blocks=[Block(index=0, block_type=BlockType.PROSE, text='Hello.'), Block(index=1, block_type=BlockType.PROSE, text='I wonder.')]))
    store.add_self(Self(id='synthetic:self:a', novel_id='synthetic', canonical_label='A', first_attested_pos=DiscoursePosition(chapter=1, offset=0), prominence=Prominence.INCIDENTAL))
    store.add_spans([Span(id='span:a', novel_id='synthetic', chapter=1, block_index=0, start=0, end=6, span_type=SpanType.DIALOGUE, text='Hello.', speaker_self_id='synthetic:self:a'), Span(id='span:b', novel_id='synthetic', chapter=1, block_index=1, start=0, end=9, span_type=SpanType.INNER_MONOLOGUE, text='I wonder.', speaker_self_id='synthetic:self:a')])
    store.conn.commit()
    return store


@pytest.mark.parametrize('kind', [LetterKind.SPEECH, LetterKind.SHOUT, LetterKind.WHISPER, LetterKind.DREAD])
def test_speech_kinds_preserve_source_and_never_enter_prompt(tmp_path, kind):
    store = source_fixture(tmp_path)
    board, meta = extractive_board(store, 'synthetic', 1)
    board.panels[0].letters[0].kind = kind
    assert verify_source(board, store, tmp_path, meta) == meta['cache_key']
    result = adapt_board(board, store=store, source_metadata=meta, data_root=tmp_path, fmt='comic', quality='preview')
    import json
    from pathlib import Path
    manifest = json.loads(Path(result['manifest']).read_text())
    assert 'Hello.' not in manifest['panels'][board.panels[0].panel_id]['receipt']['prompt']
    store.close()


@pytest.mark.parametrize('mutation,expected', [
    ('speaker', 'source speaker mismatch'), ('kind', 'source letter kind mismatch'),
    ('duplicate', 'duplicate protected source line'), ('unlinked', 'speech or thought lacks source ID'),
    ('alignment', 'invalid source letter linkage'), ('invented', 'invented panel carries protected dialogue'),
    ('missing_thought', 'missing speech or thought IDs'), ('prose', 'unlinked prose'),
])
def test_generated_and_cached_validation_agree(tmp_path, mutation, expected):
    from echotales.pipeline.storyboard.inputs import load_chapter

    store = source_fixture(tmp_path)
    board, meta = extractive_board(store, 'synthetic', 1)
    panel = board.panels[0]
    if mutation == 'speaker':
        panel.letters[0].speaker_id = 'synthetic:self:other'
    elif mutation == 'kind':
        panel.letters[0].kind = LetterKind.NARRATION
    elif mutation == 'duplicate':
        panel.letters.append(panel.letters[0].model_copy())
    elif mutation == 'unlinked':
        panel.letters.append(Letter(kind=LetterKind.WHISPER, text='Invented words.'))
    elif mutation == 'alignment':
        panel.source_blocks = [1]
    elif mutation == 'invented':
        panel.invented = True
    elif mutation == 'missing_thought':
        board.panels[1].letters.clear()
    else:
        panel.letters.append(Letter(kind=LetterKind.NARRATION, text='Invented prose.'))
    failures = source_link_failures(board, load_chapter(store, 'synthetic', 1))
    assert any(expected in failure for failure in failures)
    with pytest.raises(ValueError, match=expected):
        verify_source(board, store, tmp_path, meta)
    store.close()


def test_generated_cards_and_source_text_are_allowed(tmp_path):
    store = source_fixture(tmp_path)
    board, meta = extractive_board(store, 'synthetic', 1)
    board.panels.append(Panel(panel_id='card', segment_id=board.segments[0].segment_id, layer=board.panels[0].layer, purpose=Purpose.TIME_PLACE_CARD, letters=[Letter(kind=LetterKind.TIME_PLACE, text='Morning')]))
    assert verify_source(board, store, tmp_path, meta) == meta['cache_key']
    store.close()


@pytest.mark.parametrize('kind', [LetterKind.SPEECH, LetterKind.SHOUT, LetterKind.WHISPER, LetterKind.DREAD, LetterKind.THOUGHT])
def test_unlinked_dialogue_kinds_are_rejected(tmp_path, kind):
    store = source_fixture(tmp_path)
    board, meta = extractive_board(store, 'synthetic', 1)
    board.panels[0].letters.append(Letter(kind=kind, text='Invented words.'))
    with pytest.raises(ValueError, match='lacks source ID'):
        verify_source(board, store, tmp_path, meta)
    store.close()


def test_duplicated_thought_is_rejected(tmp_path):
    store = source_fixture(tmp_path)
    board, meta = extractive_board(store, 'synthetic', 1)
    board.panels[1].letters.append(board.panels[1].letters[0].model_copy())
    with pytest.raises(ValueError, match='duplicate protected source line'):
        verify_source(board, store, tmp_path, meta)
    store.close()


def test_repairs_source_speaker_and_restores_missing_line(tmp_path):
    from echotales.pipeline.storyboard.inputs import load_chapter
    from echotales.pipeline.storyboard.source_validation import repair_source_letters

    store = source_fixture(tmp_path)
    board, _ = extractive_board(store, 'synthetic', 1)
    inp = load_chapter(store, 'synthetic', 1)
    board.panels[0].letters[0].speaker_id = 'wrong'
    board.panels[1].letters.clear()
    original_cast = [p.model_dump()['cast'] for p in board.panels]
    receipts = repair_source_letters(board, inp)
    assert [r['action'] for r in receipts] == ['speaker', 'restore']
    assert board.panels[0].letters[0].speaker_id == inp.lines[0].speaker_id
    restored = board.panels[1].letters[0]
    assert (restored.text, restored.source_span_id, restored.speaker_id) == (
        inp.lines[1].text, inp.lines[1].span_id, inp.lines[1].speaker_id)
    assert [p.model_dump()['cast'] for p in board.panels] == original_cast
    assert not source_link_failures(board, inp)
    assert repair_source_letters(board, inp) == []
    store.close()


def test_repairs_letter_kind_from_exact_source_id(tmp_path):
    from echotales.pipeline.storyboard.inputs import load_chapter
    from echotales.pipeline.storyboard.source_validation import repair_source_letters

    store = source_fixture(tmp_path)
    board, _ = extractive_board(store, 'synthetic', 1)
    inp = load_chapter(store, 'synthetic', 1)
    board.panels[0].letters[0].kind = LetterKind.NARRATION
    board.panels[0].letters[0].speaker_id = 'wrong'
    repairs = repair_source_letters(board, inp)
    assert [(row['action'], row['source_span_id']) for row in repairs] == [
        ('kind', 'span:a'), ('speaker', 'span:a')]
    assert board.panels[0].letters[0].kind is LetterKind.SPEECH
    assert board.panels[0].letters[0].speaker_id == 'synthetic:self:a'
    assert not source_link_failures(board, inp)
    store.close()


def test_restores_unanchored_panel_only_from_exact_source_links(tmp_path):
    from echotales.pipeline.storyboard.inputs import load_chapter
    from echotales.pipeline.storyboard.source_validation import repair_missing_panel_anchors

    store = source_fixture(tmp_path)
    board, _ = extractive_board(store, 'synthetic', 1)
    inp = load_chapter(store, 'synthetic', 1)
    board.panels[0].source_blocks = []
    repairs = repair_missing_panel_anchors(board, inp)
    assert board.panels[0].source_blocks == [0]
    assert repairs == [{'action': 'restore_panel_anchor', 'panel_id': board.panels[0].panel_id,
                        'source_blocks': [0], 'source_span_ids': ['span:a']}]
    assert not source_link_failures(board, inp)
    store.close()


def test_unanchored_panel_with_changed_letter_is_not_anchored(tmp_path):
    from echotales.pipeline.storyboard.inputs import load_chapter
    from echotales.pipeline.storyboard.source_validation import repair_missing_panel_anchors

    store = source_fixture(tmp_path)
    board, _ = extractive_board(store, 'synthetic', 1)
    inp = load_chapter(store, 'synthetic', 1)
    board.panels[0].source_blocks = []
    board.panels[0].letters[0].text = 'Changed.'
    assert repair_missing_panel_anchors(board, inp) == []
    assert 'non-invented panels lack source blocks' in source_link_failures(board, inp)
    store.close()


@pytest.mark.parametrize('unsafe', ['withheld', 'invented', 'ambiguous', 'wrong_layer', 'reverse'])
def test_missing_line_is_not_restored_when_placement_is_unsafe(tmp_path, unsafe):
    from echotales.pipeline.storyboard.inputs import load_chapter
    from echotales.pipeline.storyboard.schema import Layer
    from echotales.pipeline.storyboard.source_validation import repair_source_letters

    store = source_fixture(tmp_path)
    board, _ = extractive_board(store, 'synthetic', 1)
    inp = load_chapter(store, 'synthetic', 1)
    board.panels[1].letters.clear()
    if unsafe == 'withheld':
        board.panels[1].withheld = True
    elif unsafe == 'invented':
        board.panels[1].invented = True
    elif unsafe == 'ambiguous':
        extra = board.panels[1].model_copy(deep=True)
        extra.panel_id = 'extra'
        board.panels.append(extra)
    elif unsafe == 'wrong_layer':
        board.panels[1].layer = Layer.IMAGINED
    else:
        board.panels.reverse()
    assert not any(r['action'] == 'restore' for r in repair_source_letters(board, inp))
    assert any('missing speech or thought IDs' in f for f in source_link_failures(board, inp))
    store.close()


def test_invalid_source_text_does_not_get_speaker_repaired(tmp_path):
    from echotales.pipeline.storyboard.inputs import load_chapter
    from echotales.pipeline.storyboard.source_validation import repair_source_letters

    store = source_fixture(tmp_path)
    board, _ = extractive_board(store, 'synthetic', 1)
    letter = board.panels[0].letters[0]
    letter.text = 'Changed.'
    letter.speaker_id = 'wrong'
    assert not repair_source_letters(board, load_chapter(store, 'synthetic', 1))
    assert letter.speaker_id == 'wrong'
    store.close()


def narration_gap_fixture():
    from echotales.pipeline.storyboard.inputs import ChapterInput, Line, Scene
    from echotales.pipeline.storyboard.schema import Layer, Segment, Storyboard

    inp = ChapterInput('synthetic', 1, {0: 'First.', 1: 'Quiet rain. It fell.', 2: 'Last.'}, [
        Line('s0', 0, 'narration', 'First.', span_id='a', source_type='NARRATION_ACTION'),
        Line('s1', 1, 'narration', 'Quiet rain.', span_id='b', source_type='NARRATION_DESCRIPTION'),
        Line('s2', 1, 'narration', 'It fell.', span_id='c', source_type='NARRATION_ACTION'),
        Line('s3', 2, 'narration', 'Last.', span_id='d', source_type='NARRATION_ACTION'),
    ], [], [Scene(0, 2)])
    segment = Segment(segment_id='seg', chapter=1, block_from=0, block_to=2, layer=Layer.PRESENT)
    panels = [Panel(panel_id=f'p{b}', segment_id='seg', layer=Layer.PRESENT, purpose=Purpose.BEAT,
                    source_blocks=[b]) for b in (0, 2)]
    return Storyboard(novel_id='synthetic', chapter=1, segments=[segment], panels=panels), inp


def test_restores_complete_parsed_narration_as_text_only():
    from echotales.pipeline.storyboard.schema import Shape
    from echotales.pipeline.storyboard.source_validation import repair_missing_narration_blocks

    board, inp = narration_gap_fixture()
    receipts = repair_missing_narration_blocks(board, inp)
    assert [p.source_blocks for p in board.panels] == [[0], [1], [2]]
    panel = board.panels[1]
    assert panel.shape == Shape.TEXT_ONLY and not panel.visual and not panel.cast
    assert [(letter.text, letter.source_span_id) for letter in panel.letters] == [
        ('Quiet rain.', 'b'), ('It fell.', 'c')]
    assert receipts == [{'action': 'restore_narration_block', 'panel_id': panel.panel_id,
                         'source_block': 1, 'source_span_ids': ['b', 'c']}]
    assert not source_link_failures(board, inp)
    assert repair_missing_narration_blocks(board, inp) == []


def test_restores_exact_narration_inside_unambiguously_spanning_panel():
    from echotales.pipeline.storyboard.schema import LetterKind
    from echotales.pipeline.storyboard.source_validation import repair_missing_narration_blocks

    board, inp = narration_gap_fixture()
    spanning = board.panels[0]
    spanning.source_blocks = [0, 2]
    spanning.letters = [
        Letter(kind=LetterKind.NARRATION, text='First.', source_span_id='a'),
        Letter(kind=LetterKind.NARRATION, text='Last.', source_span_id='d'),
    ]
    receipts = repair_missing_narration_blocks(board, inp)
    assert receipts == [{'action': 'restore_narration_in_spanning_panel',
                         'panel_id': spanning.panel_id, 'source_block': 1,
                         'source_span_ids': ['b', 'c']}]
    assert spanning.source_blocks == [0, 1, 2]
    assert [letter.source_span_id for letter in spanning.letters] == ['a', 'b', 'c', 'd']
    assert not source_link_failures(board, inp)


def test_spanning_panel_narration_repair_requires_unique_ordered_source_citations():
    from echotales.pipeline.storyboard.schema import LetterKind
    from echotales.pipeline.storyboard.source_validation import repair_missing_narration_blocks

    board, inp = narration_gap_fixture()
    spanning = board.panels[0]
    spanning.source_blocks = [0, 2]
    spanning.letters = [
        Letter(kind=LetterKind.NARRATION, text='Last.', source_span_id='d'),
        Letter(kind=LetterKind.NARRATION, text='First.', source_span_id='a'),
    ]
    assert repair_missing_narration_blocks(board, inp) == []
    assert spanning.source_blocks == [0, 2]
    assert 'missing source block coverage' in source_link_failures(board, inp)


@pytest.mark.parametrize('unsafe', ['speech', 'unparsed', 'partial', 'empty', 'scene', 'layer',
                                    'reverse', 'straddling', 'duplicate'])
def test_narration_gap_fails_closed(unsafe):
    from echotales.pipeline.storyboard.inputs import Scene
    from echotales.pipeline.storyboard.schema import Layer
    from echotales.pipeline.storyboard.source_validation import (
        repair_missing_narration_blocks,
        source_failure_summary,
    )

    board, inp = narration_gap_fixture()
    if unsafe == 'speech':
        inp.lines[1].kind = 'speech'
    elif unsafe == 'unparsed':
        inp.lines[1].source_type = None
    elif unsafe == 'partial':
        inp.lines.pop(2)
    elif unsafe == 'empty':
        inp.lines = [line for line in inp.lines if line.block != 1]
    elif unsafe == 'scene':
        inp.scenes.append(Scene(1, 1))
    elif unsafe == 'layer':
        board.segments[0].layer = Layer.PAST
        for panel in board.panels:
            panel.layer = Layer.PAST
    elif unsafe == 'reverse':
        board.panels.reverse()
    elif unsafe == 'straddling':
        board.panels[0].source_blocks = [0, 2]
    else:
        inp.lines[2].span_id = 'b'
    assert repair_missing_narration_blocks(board, inp) == []
    assert 'missing source block coverage (1)' in source_failure_summary(source_link_failures(board, inp))


@pytest.mark.parametrize('flag', ['withheld', 'invented'])
def test_unrelated_flagged_panel_does_not_block_narration_gap(flag):
    from echotales.pipeline.storyboard.source_validation import repair_missing_narration_blocks

    board, inp = narration_gap_fixture()
    setattr(board.panels[0], flag, True)
    receipts = repair_missing_narration_blocks(board, inp)
    assert [receipt['source_block'] for receipt in receipts] == [1]
    restored = board.panels[1]
    assert [(letter.text, letter.source_span_id) for letter in restored.letters] == [
        ('Quiet rain.', 'b'), ('It fell.', 'c')]
    assert not restored.visual and not restored.cast


def test_unrelated_panel_layer_does_not_block_narration_gap():
    from echotales.pipeline.storyboard.schema import Layer
    from echotales.pipeline.storyboard.source_validation import repair_missing_narration_blocks

    board, inp = narration_gap_fixture()
    board.panels[0].layer = Layer.DREAM
    receipts = repair_missing_narration_blocks(board, inp)
    assert [receipt['source_block'] for receipt in receipts] == [1]
    assert board.panels[1].layer == board.segments[0].layer
    assert [(letter.text, letter.source_span_id) for letter in board.panels[1].letters] == [
        ('Quiet rain.', 'b'), ('It fell.', 'c')]
    assert not source_link_failures(board, inp)


@pytest.mark.parametrize('flag', ['withheld', 'invented'])
def test_flagged_panel_covering_block_does_not_restore_narration(flag):
    from echotales.pipeline.storyboard.source_validation import repair_missing_narration_blocks

    board, inp = narration_gap_fixture()
    board.panels[0].source_blocks = [0, 1]
    setattr(board.panels[0], flag, True)
    assert repair_missing_narration_blocks(board, inp) == []
    assert all(not panel.letters for panel in board.panels)


def test_leading_cold_open_precedes_restored_first_block():
    from echotales.pipeline.storyboard.source_validation import repair_missing_narration_blocks

    board, inp = narration_gap_fixture()
    board.panels.pop(0)
    board.panels.insert(0, Panel(panel_id='open', segment_id='seg', layer=board.segments[0].layer,
                                 purpose=Purpose.COLD_OPEN, invented=True))
    assert [r['source_block'] for r in repair_missing_narration_blocks(board, inp)] == [0, 1]
    assert [p.source_blocks for p in board.panels] == [[], [0], [1], [2]]


@pytest.mark.parametrize('position', ['before', 'after'])
def test_transition_segment_context_places_repair(position):
    from echotales.pipeline.storyboard.inputs import Scene
    from echotales.pipeline.storyboard.schema import Segment
    from echotales.pipeline.storyboard.source_validation import repair_missing_narration_blocks

    board, inp = narration_gap_fixture()
    layer = board.segments[0].layer
    boundary = 0 if position == 'before' else 1
    board.segments = [Segment(segment_id='s0', chapter=1, block_from=0, block_to=boundary, layer=layer),
                      Segment(segment_id='s2', chapter=1, block_from=boundary + 1, block_to=2, layer=layer)]
    inp.scenes = [Scene(0, boundary), Scene(boundary + 1, 2)]
    board.panels[0].segment_id = 's0'
    board.panels[1].segment_id = 's2'
    transition = Panel(panel_id='transition', segment_id='s0' if position == 'before' else 's2',
                       layer=layer, purpose=Purpose.TRANSITION, invented=True)
    board.panels.insert(1, transition)
    assert [r['source_block'] for r in repair_missing_narration_blocks(board, inp)] == [1]
    assert [p.panel_id for p in board.panels] == (['p0', 'transition', 'source-narration-1', 'p2']
        if position == 'before' else ['p0', 'source-narration-1', 'transition', 'p2'])


@pytest.mark.parametrize('case', ['ordinary', 'invalid_segment', 'same_segment_transition'])
def test_unanchored_ambiguity_is_reported_without_source_text(case):
    import json

    from echotales.pipeline.storyboard.source_validation import repair_missing_narration_blocks

    board, inp = narration_gap_fixture()
    panel = Panel(panel_id='unanchored', segment_id='bad' if case == 'invalid_segment' else 'seg',
                  layer=board.segments[0].layer,
                  purpose=Purpose.BEAT if case == 'ordinary' else Purpose.TRANSITION, invented=True)
    board.panels.insert(1, panel)
    diagnostics = {}
    assert repair_missing_narration_blocks(board, inp, diagnostics) == []
    if case == 'ordinary':
        assert 'ambiguous_unanchored' in diagnostics['board_reasons']
    elif case == 'invalid_segment':
        assert diagnostics['segment_mismatch_indices'] == [1]
    else:
        assert 'ambiguous_transition' in diagnostics['blocks'][0]['reasons']
        assert diagnostics['blocks'][0]['exact_coverage'] is True
    assert diagnostics['unanchored'] == [(1, panel.purpose.value)]
    assert 'Quiet rain.' not in json.dumps(diagnostics)


def test_unrelated_anchor_inversion_does_not_block_safe_gap():
    from echotales.pipeline.storyboard.inputs import Line
    from echotales.pipeline.storyboard.source_validation import repair_missing_narration_blocks

    board, inp = narration_gap_fixture()
    inp.blocks.update({3: 'Later.', 4: 'Last again.'})
    inp.lines.extend([
        Line('s4', 3, 'narration', 'Later.', span_id='e', source_type='NARRATION_ACTION'),
        Line('s5', 4, 'narration', 'Last again.', span_id='f', source_type='NARRATION_ACTION'),
    ])
    inp.scenes[0].block_to = 4
    board.segments[0].block_to = 4
    for block in (4, 3):
        board.panels.append(Panel(panel_id=f'p{block}', segment_id='seg', layer=board.segments[0].layer,
                                  purpose=Purpose.BEAT, source_blocks=[block]))
    diagnostics = {}
    assert [r['source_block'] for r in repair_missing_narration_blocks(board, inp, diagnostics)] == [1]
    assert [panel.panel_id for panel in board.panels] == ['p0', 'source-narration-1', 'p2', 'p4', 'p3']
    assert diagnostics['anchor_inversion_positions'] == [2]
    assert diagnostics['anchor_inversion_count'] == 1
    assert diagnostics['missing_blocks'] == [1]
    assert diagnostics['blocks'][0]['reasons'] == []


def test_inversion_across_gap_rejects_insertion():
    from echotales.pipeline.storyboard.source_validation import repair_missing_narration_blocks

    board, inp = narration_gap_fixture()
    board.panels.reverse()
    diagnostics = {}
    assert repair_missing_narration_blocks(board, inp, diagnostics) == []
    assert diagnostics['anchor_inversion_positions'] == [0]
    assert diagnostics['anchor_inversion_count'] == 1
    assert 'inconsistent_position' in diagnostics['blocks'][0]['reasons']
    assert [panel.panel_id for panel in board.panels] == ['p2', 'p0']


@pytest.mark.parametrize('unsafe', ['out_of_range', 'unsorted_source', 'existing_source_link'])
def test_invalid_source_or_anchor_still_rejects_gap(unsafe):
    from echotales.pipeline.storyboard.source_validation import repair_missing_narration_blocks

    board, inp = narration_gap_fixture()
    if unsafe == 'out_of_range':
        board.panels[0].source_blocks = [99]
    elif unsafe == 'unsorted_source':
        inp.lines.reverse()
    else:
        board.panels[0].letters.append(Letter(kind=LetterKind.NARRATION, text='Quiet rain.', source_span_id='b'))
    diagnostics = {}
    assert repair_missing_narration_blocks(board, inp, diagnostics) == []
    if unsafe == 'out_of_range':
        assert 'invalid_anchor_order' in diagnostics['board_reasons']
    elif unsafe == 'unsorted_source':
        assert 'invalid_source_order' in diagnostics['board_reasons']
    else:
        assert 'source_ineligible' in diagnostics['blocks'][0]['reasons']
        assert 'invalid source letter linkage' in source_link_failures(board, inp)
