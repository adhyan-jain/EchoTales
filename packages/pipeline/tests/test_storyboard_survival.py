"""Synthetic narration preservation cases."""
from echotales.pipeline.storyboard.inputs import ChapterInput, Line
from echotales.pipeline.storyboard.schema import (
    Layer,
    Letter,
    LetterKind,
    Panel,
    Purpose,
    Storyboard,
)
from echotales.pipeline.storyboard.source_validation import source_link_failures
from echotales.pipeline.storyboard.survival import preserve_at_risk_narration

FIRST = 'At dusk, Mira, with short black hair and a blue coat, found a glowing seed by the pond.'
SECOND = 'Mira brushed her short black hair from her blue coat as a lantern flower opened in the pot.'


def fixture(lines, visuals):
    source = [Line(f's{i}', i, 'narration', text, span_id=f'span{i}') for i, text in enumerate(lines)]
    inp = ChapterInput('fixture', 1, dict(enumerate(lines)), source, [], [])
    panels = [Panel(panel_id=f'p{i}', segment_id='s', layer=Layer.PRESENT, purpose=Purpose.BEAT,
                    visual=visual, source_blocks=[i]) for i, visual in enumerate(visuals)]
    return Storyboard(novel_id='fixture', chapter=1, panels=panels), inp


def test_missing_fixture_events_preserved_exactly_once():
    board, inp = fixture([FIRST, SECOND], [
        'Mira stands by the pond at dusk, her short black hair slightly wind-tousled, the blue coat catching the fading light.',
        'Mira brushes her hair from her blue coat, revealing the glowing seed in her hand.',
    ])
    receipts = preserve_at_risk_narration(board, inp)
    assert [r['risk_cues'] for r in receipts] == [['action:find'], ['action:open']]
    assert [p.letters[0].text for p in board.panels] == [FIRST, SECOND]
    assert all(p.duration_s > 0 for p in board.panels)
    assert not source_link_failures(board, inp)
    assert preserve_at_risk_narration(board, inp) == []


def test_faithful_paraphrases_do_not_add_captions():
    board, inp = fixture([FIRST, SECOND], [
        'By the pond Mira discovered a glowing seed.',
        'Mira brushes her hair as the lantern flower blossoms in its pot.',
    ])
    assert not preserve_at_risk_narration(board, inp)


def test_number_and_causation_and_withholding():
    board, inp = fixture(['Three doors opened because the bell rang.'], ['A door opens.'])
    board.panels[0].withheld = True
    receipts = preserve_at_risk_narration(board, inp)
    assert receipts[0]['status'] == 'unresolved_withheld'
    assert {'number', 'causal_relation'} <= set(receipts[0]['risk_cues'])
    assert not board.panels[0].letters


def test_existing_exact_source_line_is_not_duplicated():
    board, inp = fixture([FIRST], ['A pond.'])
    board.panels[0].letters.append(Letter(kind=LetterKind.NARRATION, text=FIRST, source_span_id='span0'))
    assert not preserve_at_risk_narration(board, inp)
    assert len(board.panels[0].letters) == 1


def test_existing_letters_sorted_in_source_order():
    board, inp = fixture([FIRST, SECOND], ['A pond.', 'A flower.'])
    board.panels = [board.panels[0]]
    board.panels[0].source_blocks = [0, 1]
    board.panels[0].letters = [Letter(kind=LetterKind.NARRATION, text=SECOND, source_span_id='span1')]
    preserve_at_risk_narration(board, inp)
    assert [item.source_span_id for item in board.panels[0].letters] == ['span0', 'span1']
