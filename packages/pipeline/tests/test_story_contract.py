import json
from pathlib import Path

import pytest
from echotales.pipeline.storyboard.schema import Storyboard
from echotales.pipeline.storyboard.story_contract import check, enforce_story_contract


def test_cross_scene_reveal_and_mentioned_cast_fail():
    contract = dict(story_end=2, withheld=[2], scenes=[dict(start=0, end=1, absent_names=['Fang Zhi']), dict(start=2, end=2)])
    board = dict(panels=[dict(panel_id='p1', source_blocks=[0], cast=[dict(name='Fang Zhi')]), dict(panel_id='p2', source_blocks=[1, 2])])
    result = check(board, contract)
    assert {e['kind'] for e in result['errors']} == {'referenced_person_present', 'cross_scene_panel', 'early_identity_reveal'}
    board['panels'][0]['cast'] = []
    board['panels'][1]['source_blocks'] = [1]
    board['panels'].append(dict(panel_id='p3', source_blocks=[2], withheld=True))
    assert check(board, contract)['status'] == 'passed'


def test_runtime_refuses_wrong_contract_identity(tmp_path):
    board = Storyboard(novel_id='ri', chapter=1)
    path = tmp_path/'story_contracts/ri/ch1.json'
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(dict(novel_id='other', chapter=1)))
    with pytest.raises(ValueError, match='identity mismatch'):
        enforce_story_contract(board, tmp_path)


def test_saved_ri_board_exposes_recorded_failures():
    root = Path(__file__).resolve().parents[3]
    board = root/'data/scratch/full_chapter_acceptance_2026-12-18/current_output/novels/RI/adaptations/ch1/v1/storyboard.json'
    if not board.exists():
        pytest.skip('private artifact unavailable')
    contract = json.loads((root/'data/gold/story_contracts/ri_ch1.json').read_text())
    result = check(json.loads(board.read_text()), contract)
    assert {'referenced_person_present', 'cross_scene_panel', 'early_identity_reveal'} <= {e['kind'] for e in result['errors']}


def test_reviewed_input_roles_and_scene_boundaries(tmp_path):
    import hashlib

    from echotales.pipeline.storyboard.inputs import ChapterInput, Line, RosterEntry
    from echotales.pipeline.storyboard.story_contract import apply_input_contract

    inp = ChapterInput('ri', 1, {0: 'The chief prayed.'},
                       [Line('s0', 0, 'speech', 'Ancestors!', 'fang', 'Fang Yuan')],
                       [RosterEntry('fang', 'Fang Yuan'), RosterEntry('chief', 'clan head')], [])
    contract = dict(novel_id='ri', chapter=1,
                    source_sha256=hashlib.sha256(json.dumps(sorted(inp.blocks.items()), ensure_ascii=False).encode()).hexdigest(),
                    speakers={'0': 'clan head'}, scenes=[dict(start=0, end=0, set='temple',
                    present_names=['clan head'], absent_names=['Fang Yuan'])])
    path = tmp_path/'story_contracts/ri/ch1.json'
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(contract))
    apply_input_contract(inp, tmp_path/'ri.db')
    assert inp.lines[0].speaker_id == 'chief'
    assert inp.scenes[0].present_ids == ['chief']
    assert inp.scenes[0].referenced_ids == ['fang']
    first = inp.reviewed_contract
    contract['scenes'][0]['set'] = 'different temple'
    path.write_text(json.dumps(contract))
    apply_input_contract(inp, tmp_path/'ri.db')
    assert inp.reviewed_contract != first
    inp.blocks[0] = 'A different edition'
    with pytest.raises(ValueError, match='does not match'):
        apply_input_contract(inp, tmp_path/'ri.db')


def test_speaker_and_thought_checks_use_source_span_identity():
    contract = dict(story_end=0, scenes=[dict(start=0, end=0)], source_lines={
        's1': dict(block=0, kind='thought', speaker_id='chief')})
    panel = dict(panel_id='p1', source_blocks=[0], letters=[dict(
        source_span_id='s1', speaker_id='fang', kind='speech')])
    kinds = {x['kind'] for x in check(dict(panels=[panel]), contract)['errors']}
    assert kinds == {'wrong_speaker', 'thought_spoken_aloud'}
    panel['letters'][0].update(speaker_id='chief', kind='thought')
    assert check(dict(panels=[panel]), contract)['status'] == 'passed'
    panel['letters'].append(panel['letters'][0].copy())
    assert check(dict(panels=[panel]), contract)['errors'][0]['kind'] == 'duplicate_source_line'


def test_concealed_clue_is_split_from_previous_scene():
    from echotales.pipeline.storyboard.inputs import ChapterInput, Line
    from echotales.pipeline.storyboard.schema import (
        Layer,
        Letter,
        LetterKind,
        Panel,
        Purpose,
        Segment,
    )
    from echotales.pipeline.storyboard.validators import Report, WPanel, _detect_and_mark_withheld

    inp = ChapterInput('ri', 1, {78: 'Hope.', 79: 'A pair of clear eyes.', 80: 'Fang Yuan spoke.'},
                       [Line('s78', 78, 'speech', 'Hope.', 'chief', span_id='l78'),
                        Line('s79', 79, 'narration', 'Eyes.', span_id='l79')], [], [], withheld_blocks=(79,))
    segments = [Segment(segment_id='a', chapter=1, block_from=78, block_to=78, layer=Layer.PRESENT),
                Segment(segment_id='b', chapter=1, block_from=79, block_to=80, layer=Layer.PRESENT)]
    panel = Panel(panel_id='p', segment_id='a', layer=Layer.PRESENT, purpose=Purpose.BEAT,
                  source_blocks=[78, 79], letters=[Letter(kind=LetterKind.SPEECH, text='Hope.', speaker_id='chief', source_span_id='l78'),
                                                   Letter(kind=LetterKind.NARRATION, text='Eyes.', source_span_id='l79')])
    wrappers = [WPanel(panel)]
    _detect_and_mark_withheld(wrappers, segments, inp, Report())
    assert [w.panel.source_blocks for w in wrappers] == [[78], [79]]
    assert wrappers[1].panel.segment_id == 'b'
    assert wrappers[1].panel.withheld
    assert not wrappers[0].panel.withheld
    assert wrappers[0].panel.letters[0].speaker_id == 'chief'
    assert wrappers[1].panel.letters[0].source_span_id == 'l79'


def test_narration_recovery_cannot_unhide_a_reviewed_clue():
    from echotales.pipeline.storyboard.inputs import ChapterInput
    from echotales.pipeline.storyboard.schema import Layer, Panel, Purpose, Segment
    from echotales.pipeline.storyboard.story_contract import repair_reviewed_concealment

    inp = ChapterInput('ri', 1, {79: 'A pair of clear eyes.', 80: 'I am back!'}, [], [], [],
                       reviewed_contract='reviewed', withheld_blocks=(79,))
    board = Storyboard(novel_id='ri', chapter=1, segments=[Segment(
        segment_id='s', chapter=1, block_from=79, block_to=80, layer=Layer.PRESENT)], panels=[
        Panel(panel_id='p1', segment_id='s', layer=Layer.PRESENT, purpose=Purpose.BEAT, source_blocks=[79]),
        Panel(panel_id='p2', segment_id='s', layer=Layer.PRESENT, purpose=Purpose.BEAT, source_blocks=[79], withheld=True)])
    repair_reviewed_concealment(board, inp)
    assert len(board.panels) == 1
    assert board.panels[0].withheld
    assert board.panels[0].shot.value == 'extreme_close'


def test_source_indices_can_start_at_one_or_have_gaps():
    board = dict(panels=[dict(panel_id='p1', source_blocks=[1]), dict(panel_id='p2', source_blocks=[3])])
    contract = dict(story_end=3, story_blocks=[1, 3], scenes=[dict(start=1, end=3)])
    assert check(board, contract)['status'] == 'passed'


def test_decorative_unanchored_establishing_does_not_block_source_recovery():
    from types import SimpleNamespace

    from echotales.pipeline.storyboard.schema import Layer, Letter, LetterKind, Panel, Purpose
    from echotales.pipeline.storyboard.story_contract import remove_unanchored_establishing

    def panel(**kw):
        return Panel(panel_id='p', segment_id='s', layer=Layer.PRESENT, purpose=Purpose.ESTABLISHING, **kw)

    anchored = panel(source_blocks=[1])
    lettered = panel(letters=[Letter(kind=LetterKind.NARRATION, text='Source', source_span_id='s1')])
    board = Storyboard(novel_id='ri', chapter=1, panels=[panel(), anchored, lettered])
    removed = remove_unanchored_establishing(board, SimpleNamespace(reviewed_contract='reviewed'))
    assert len(removed) == 1
    assert board.panels == [anchored, lettered]
