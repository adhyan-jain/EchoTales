"""Conservative source-backed recovery of an omitted active subject."""
import pytest
from echotales.pipeline.storyboard.inputs import ChapterInput, Line, RosterEntry, Scene
from echotales.pipeline.storyboard.production import _repair_active_subject_coverage
from echotales.pipeline.storyboard.schema import (
    CastMember,
    Layer,
    Panel,
    Purpose,
    Segment,
    Storyboard,
)
from echotales.pipeline.storyboard.source_validation import source_link_failures


def make_board(text):
    actor = CastMember(entity_id='mira', name='Mira', look_id='look')
    line = Line('s1', 1, 'narration', text, span_id='span1')
    inp = ChapterInput('fixture', 1, {1: text}, [line], [RosterEntry('mira', 'Mira')],
                       [Scene(1, 1, present_ids=['mira'])])
    board = Storyboard(novel_id='fixture', chapter=1,
                       segments=[Segment(segment_id='s', chapter=1, block_from=1, block_to=1,
                                         layer=Layer.PRESENT, present_cast=[actor])],
                       panels=[Panel(panel_id='p', segment_id='s', layer=Layer.PRESENT,
                                     purpose=Purpose.INSERT, visual='A flower', source_blocks=[1])])
    return board, inp


def test_recovers_source_action_once():
    text = 'Mira brushed her short black hair from her blue coat as a lantern flower opened in the pot.'
    board, inp = make_board(text)
    repairs = _repair_active_subject_coverage(board, inp)
    assert repairs == [{'panel_id': 's:active-subject', 'segment_id': 's', 'entity_id': 'mira',
                        'source_span_id': 'span1', 'source_block': 1}]
    assert board.panels[-1].visual == text
    assert board.panels[-1].cast[0].look_id == 'look'
    assert not source_link_failures(board, inp)
    assert not _repair_active_subject_coverage(board, inp)


@pytest.mark.parametrize('text', [
    'If Mira brushed her coat, she would leave.', 'Mira would brush her coat.',
    'Mira had brushed her coat.', 'Mira brushed her coat yesterday.',
    'Mira brushed her coat while hidden.', '"Mira brushed her coat."',
    'Mira imagined she brushed her coat.', 'Mira did not brush her coat.',
    'Mira watched the flower.', 'Mira brushed her coat if it was dirty.',
])
def test_does_not_infer_unsafe_action(text):
    board, inp = make_board(text)
    assert not _repair_active_subject_coverage(board, inp)
    assert len(board.panels) == 1


@pytest.mark.parametrize('condition', ['already_cast', 'withheld', 'past', 'no_presence', 'other_present', 'speech'])
def test_requires_unambiguous_present_absent_actor(condition):
    board, inp = make_board('Mira brushed her coat.')
    if condition == 'already_cast':
        board.panels[0].cast = board.segments[0].present_cast.copy()
        board.panels[0].visual = 'Mira brushes her coat.'
    elif condition == 'withheld':
        board.panels[0].withheld = True
    elif condition == 'past':
        board.segments[0].layer = Layer.PAST
    elif condition == 'no_presence':
        inp.scenes[0].present_ids = []
    elif condition == 'other_present':
        inp.scenes[0].present_ids.append('other')
    else:
        inp.lines[0].kind = 'speech'
    assert not _repair_active_subject_coverage(board, inp)


def test_fixture_action_is_inserted_before_later_source_block():
    text = 'Mira brushed her short black hair from her blue coat as a lantern flower opened in the pot.'
    board, inp = make_board(text)
    first = 'At dusk, Mira, with short black hair and a blue coat, found a glowing seed by the pond.'
    inp.blocks = {0: first, 1: text, 2: 'The pond shimmered.'}
    inp.lines.insert(0, Line('s0', 0, 'narration', first, span_id='span0'))
    inp.lines.append(Line('s2', 2, 'narration', inp.blocks[2], span_id='span2'))
    inp.scenes[0].block_from, inp.scenes[0].block_to = 0, 2
    board.segments[0].block_from, board.segments[0].block_to = 0, 2
    board.panels[0].source_blocks = [0]
    board.panels.append(Panel(panel_id='middle', segment_id='s', layer=Layer.PRESENT,
                              purpose=Purpose.INSERT, visual='Flower', source_blocks=[1]))
    board.panels.append(Panel(panel_id='later', segment_id='s', layer=Layer.PRESENT,
                              purpose=Purpose.INSERT, visual='Pond', source_blocks=[2]))
    assert [r['source_span_id'] for r in _repair_active_subject_coverage(board, inp)] == ['span0', 'span1']
    assert [p.panel_id for p in board.panels] == ['p', 's:active-subject', 'middle', 's:active-subject-1', 'later']
    assert not source_link_failures(board, inp)


def test_missing_actor_in_first_beat_is_repaired_even_if_later_beat_has_actor():
    first = 'At dusk, Mira, with short black hair and a blue coat, found a glowing seed by the pond.'
    second = 'Mira brushed her short black hair from her blue coat as a lantern flower opened in the pot.'
    board, inp = make_board(first)
    inp.lines = [Line('s0', 0, 'narration', first, span_id='span0'),
                 Line('s1', 1, 'narration', second, span_id='span1')]
    inp.blocks = {0: first, 1: second}
    inp.scenes[0].block_from = 0
    board.segments[0].block_from = 0
    board.panels[0].source_blocks = [0]
    board.panels[0].visual = 'The pond and a glowing seed at dusk.'
    board.panels.append(Panel(panel_id='later', segment_id='s', layer=Layer.PRESENT,
                              purpose=Purpose.BEAT, visual='Mira brushes her hair.',
                              cast=board.segments[0].present_cast.copy(), source_blocks=[1]))
    receipts = _repair_active_subject_coverage(board, inp)
    assert [r['source_span_id'] for r in receipts] == ['span0']
    assert [p.panel_id for p in board.panels] == ['p', 's:active-subject', 'later']
    assert board.panels[1].visual == first
    assert not _repair_active_subject_coverage(board, inp)
    assert not source_link_failures(board, inp)
