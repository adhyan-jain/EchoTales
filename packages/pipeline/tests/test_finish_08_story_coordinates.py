"""Spec 08: flashback panels pick the body that held at their story position.

RI ch1 applied identity references to 0 of 64 panels because every non-PRESENT
segment was refused as `unknown_story_time`. These fixtures pin the replacement:
a located PAST/MEMORY segment selects the body CERTAIN at `story_pos`, while the
reader's disclosure cutoff stays at the panel's own discourse block.
"""
import hashlib

import pytest
from echotales.core.enums import OBSERVER_READER, BlockType, TargetKind
from echotales.core.interval import Certainty, FuzzyInterval
from echotales.core.models import (
    Attribute,
    Block,
    Chapter,
    DiscoursePosition,
    Persona,
    Self,
    SelfPersonaBinding,
)
from echotales.core.store import Store
from echotales.core.visual_memory import FactProvenance, VisualAssetKind, VisualAssetRecord
from echotales.pipeline.bible.design import build_design_plan
from echotales.pipeline.bible.references import (
    assign_narrated_in_place_positions,
    references_for_panel,
)
from echotales.pipeline.storyboard.schema import (
    CastMember,
    Layer,
    Panel,
    Purpose,
    Segment,
    Storyboard,
)

BODY1 = FuzzyInterval(from_lb=1, from_ub=1, to_lb=2, to_ub=2)
BODY2 = FuzzyInterval(from_lb=2, from_ub=2, to_lb=4, to_ub=4)
P0 = DiscoursePosition(chapter=1, offset=0)


def _store(tmp_path, n_chapters=(1, 3)):
    store = Store(str(tmp_path / 't.db'))
    store.add_novel('n', 'T', '', '')
    for ch in n_chapters:
        store.add_chapter(Chapter(novel_id='n', number=ch, title='', source_href='', blocks=[
            Block(index=i, block_type=BlockType.PROSE, text='t') for i in range(10)]))
    return store


def _self(store, sid, bindings):
    """bindings: [(persona_id, interval, hair)]"""
    store.add_self(Self(id=sid, novel_id='n', canonical_label=sid, first_attested_pos=P0))
    for pid, interval, hair in bindings:
        store.add_persona(Persona(id=pid, novel_id='n', body_label=pid, first_attested_pos=P0))
        store.add_self_persona_binding(SelfPersonaBinding(
            self_id=sid, persona_id=pid, interval=interval, learned_at_pos=P0, observer_id=OBSERVER_READER))
        store.add_attribute('n', Attribute(target_kind=TargetKind.PERSONA, target_id=pid, key='hair_color',
                                           value=hair, interval=interval, learned_at_pos=P0,
                                           observer_id=OBSERVER_READER))


def _manifest(tmp_path, asset_id, self_id, persona_id, interval, learned):
    directory = tmp_path / 'novels' / 'n' / 'refs'
    directory.mkdir(parents=True, exist_ok=True)
    image = directory / f'{asset_id}.png'
    image.write_bytes(asset_id.encode())
    fact = FactProvenance(fact_ref=f'f_{asset_id}', learned_at_pos=learned, valid_interval=interval,
                          certainty=Certainty.CERTAIN)
    record = VisualAssetRecord(
        asset_id=asset_id, asset_kind=VisualAssetKind.CHARACTER_PORTRAIT, self_id=self_id, persona_id=persona_id,
        story_interval=interval, source_facts=(fact,), image_path=str(image),
        image_content_digest=hashlib.sha256(image.read_bytes()).hexdigest(), effective_cutoff=learned)
    record.save_manifest(directory / f'{asset_id}_manifest.json')
    return str(image)


def _board(panel_layer, seg_layer, story_pos, *, panel_blocks=(2,), cast_id='m', persona_id=None, chapter=3):
    cast = [CastMember(entity_id=cast_id, name=cast_id, persona_id=persona_id)]
    seg_kwargs = {} if story_pos is None else {'story_pos': story_pos, 'story_pos_source': 'reviewed'}
    panel = Panel(panel_id='p', segment_id='s', layer=panel_layer, purpose=Purpose.BEAT,
                  source_blocks=list(panel_blocks), cast=cast)
    board = Storyboard(novel_id='n', chapter=chapter, panels=[panel], segments=[
        Segment(segment_id='s', chapter=chapter, block_from=0, block_to=9, layer=seg_layer, **seg_kwargs)])
    return board, panel


def _flashback_world(tmp_path):
    store = _store(tmp_path)
    _self(store, 'm', [('body1', BODY1, 'black'), ('body2', BODY2, 'red')])
    paths = {
        'm1': _manifest(tmp_path, 'm1', 'm', 'body1', BODY1, DiscoursePosition(chapter=3, offset=0)),
        'm1_late': _manifest(tmp_path, 'm1_late', 'm', 'body1', BODY1, DiscoursePosition(chapter=3, offset=9)),
        'm2': _manifest(tmp_path, 'm2', 'm', 'body2', BODY2, DiscoursePosition(chapter=3, offset=0)),
    }
    return store, paths


def test_finish_08_flashback_uses_story_pos_body_and_present_cutoff(tmp_path):
    store, img = _flashback_world(tmp_path)
    board, panel = _board(Layer.PAST, Layer.PAST, 1.2)
    result = references_for_panel(store, board, panel, data_root=tmp_path)
    assert result['references'] == [img['m1']]
    prov = result['provenance'][0]
    assert prov['persona_id'] == 'body1' and prov['story_pos'] == 1.2
    # The cutoff is the reader's discourse block in ch3, never the flashback's time.
    assert prov['cutoff'] == {'chapter': 3, 'offset': 2}
    assert img['m2'] not in result['references'] and img['m1_late'] not in result['references']
    rejected = {r.get('asset_id'): r['reason'] for r in result['rejected']}
    assert rejected.get('m2') == 'embodiment_mismatch'
    assert result['design_clauses']['m'] == 'hair color: black'
    store.close()


def test_finish_08_late_disclosed_fact_excluded_at_same_cutoff(tmp_path):
    store = _store(tmp_path)
    _self(store, 'm', [('body1', BODY1, 'black')])
    only_late = _manifest(tmp_path, 'late', 'm', 'body1', BODY1, DiscoursePosition(chapter=3, offset=9))
    board, panel = _board(Layer.MEMORY, Layer.MEMORY, 1.2)
    result = references_for_panel(store, board, panel, data_root=tmp_path)
    assert only_late not in result['references']
    # Same asset admitted once the panel's block reaches the disclosure point.
    board2, panel2 = _board(Layer.MEMORY, Layer.MEMORY, 1.2, panel_blocks=(9,))
    assert references_for_panel(store, board2, panel2, data_root=tmp_path)['references'] == [only_late]
    store.close()


@pytest.mark.parametrize('panel_layer, seg_layer, story_pos', [
    (Layer.PAST, Layer.PAST, None),       # unlocated
    (Layer.PAST, Layer.PAST, 99.0),       # in the future of the present panel
    (Layer.DREAM, Layer.DREAM, 1.0),
    (Layer.IMAGINED, Layer.IMAGINED, 1.0),
    (Layer.LORE, Layer.LORE, 1.0),
    (Layer.PRESENT, Layer.PAST, 1.2),     # layer mismatch
    (Layer.PAST, Layer.PRESENT, None),
])
def test_finish_08_unlocated_or_future_or_dream_rejected_unknown_story_time(
        tmp_path, panel_layer, seg_layer, story_pos):
    store, _ = _flashback_world(tmp_path)
    board, panel = _board(panel_layer, seg_layer, story_pos)
    result = references_for_panel(store, board, panel, data_root=tmp_path)
    assert result['references'] == []
    assert [r['reason'] for r in result['rejected']] == ['unknown_story_time']
    store.close()


def test_finish_08_missing_segment_rejected_unknown_story_time(tmp_path):
    store, _ = _flashback_world(tmp_path)
    board, panel = _board(Layer.PAST, Layer.PAST, 1.2)
    board.segments = []
    result = references_for_panel(store, board, panel, data_root=tmp_path)
    assert [r['reason'] for r in result['rejected']] == ['unknown_story_time']
    store.close()


def test_finish_08_distinguishes_no_persona_vs_multiple_personas_unresolved(tmp_path):
    store = _store(tmp_path, (1,))
    _self(store, 'none', [])
    _self(store, 'single', [('solo', BODY1, 'black')])
    _self(store, 'twin', [('t1', BODY1, 'black'), ('t2', BODY1, 'red')])
    seg = Segment(segment_id='s', chapter=1, block_from=0, block_to=9, layer=Layer.PRESENT)

    def run(cast_id, persona_id=None):
        cast = [CastMember(entity_id=cast_id, name=cast_id, persona_id=persona_id)]
        # block 5 of 10 -> story position 1.5, inside BODY1.
        panel = Panel(panel_id='p', segment_id='s', layer=Layer.PRESENT, purpose=Purpose.BEAT,
                      source_blocks=[5], cast=cast)
        board = Storyboard(novel_id='n', chapter=1, panels=[panel], segments=[seg])
        result = references_for_panel(store, board, panel, data_root=tmp_path)
        return [r['reason'] for r in result['rejected'] if r.get('self_id') == cast_id
                and r['reason'] in {'no_persona', 'multiple_personas_unresolved', 'ambiguous_embodiment'}]

    assert run('none') == ['no_persona']
    assert run('single', 'other') == ['no_persona']   # requested body is not the bound one
    assert run('twin') == ['multiple_personas_unresolved']
    assert run('twin', 't1') == []                    # an explicit body resolves the clone
    store.close()


def test_finish_08_design_plan_uses_flashback_story_pos(tmp_path):
    store, _ = _flashback_world(tmp_path)
    cast = [CastMember(entity_id='m', name='m')]
    panels = [
        Panel(panel_id='flash', segment_id='fs', layer=Layer.PAST, purpose=Purpose.BEAT, source_blocks=[2], cast=cast),
        # Prominence counts PRESENT panels only, so the flashback consumes an existing prominent cast.
        Panel(panel_id='now', segment_id='ps', layer=Layer.PRESENT, purpose=Purpose.BEAT, source_blocks=[5], cast=cast),
    ]
    board = Storyboard(novel_id='n', chapter=3, panels=panels, segments=[
        Segment(segment_id='fs', chapter=3, block_from=0, block_to=3, layer=Layer.PAST,
                story_pos=1.2, story_pos_source='reviewed'),
        Segment(segment_id='ps', chapter=3, block_from=4, block_to=9, layer=Layer.PRESENT)])
    plan = build_design_plan(store, board, data_root=tmp_path, quality='high')
    flash = [c for c in plan['concepts'] if c['panel_id'] == 'flash']
    assert [(c['persona_id'], c['story_pos'], c['cutoff']) for c in flash] == [
        ('body1', 1.2, {'chapter': 3, 'offset': 2})]
    now = [c for c in plan['concepts'] if c['panel_id'] == 'now']
    assert [c['persona_id'] for c in now] == ['body2']
    store.close()


def test_finish_08_no_cross_character_reference_leak(tmp_path):
    store = _store(tmp_path)
    _self(store, 'm', [('body1', BODY1, 'black')])
    _self(store, 'other_self', [('other_body', BODY1, 'blond')])
    leak = _manifest(tmp_path, 'o1', 'other_self', 'other_body', BODY1, DiscoursePosition(chapter=3, offset=0))
    board, panel = _board(Layer.PAST, Layer.PAST, 1.2)
    result = references_for_panel(store, board, panel, data_root=tmp_path)
    assert result['references'] == [] and leak not in result['references']
    assert result['provenance'] == []
    store.close()


def _seg(sid, layer, a, b, place='', chapter=1.0, **kw):
    return Segment(segment_id=sid, chapter=chapter, block_from=a, block_to=b, layer=layer, place=place, **kw)


def _assign(segments):
    board = Storyboard(novel_id='n', chapter=1, segments=segments, panels=[])
    out = assign_narrated_in_place_positions(board, {1.0: 20})
    return board, {s.segment_id: s for s in out.segments}


def test_finish_08_narrated_in_place_opening_past_segment_assigned():
    board, got = _assign([_seg('a', Layer.PAST, 4, 9, 'old hall'), _seg('b', Layer.PRESENT, 10, 19, 'room')])
    assert got['a'].story_pos == 1 + 4 / 20 and got['a'].story_pos_source == 'narrated_in_place'
    assert got['b'].story_pos is None
    assert board.segments[0].story_pos is None  # input untouched


def test_finish_08_past_sandwiched_in_present_scene_stays_unlocated():
    _, got = _assign([_seg('a', Layer.PRESENT, 0, 4, 'room'), _seg('b', Layer.PAST, 5, 9, 'old hall'),
                      _seg('c', Layer.PRESENT, 10, 19, 'room')])
    assert got['b'].story_pos is None and got['b'].story_pos_source == ''


def test_finish_08_past_between_different_present_places_is_assigned():
    _, got = _assign([_seg('a', Layer.PRESENT, 0, 4, 'room'), _seg('b', Layer.PAST, 5, 9, 'old hall'),
                      _seg('c', Layer.PRESENT, 10, 19, 'street')])
    assert got['b'].story_pos_source == 'narrated_in_place'


def test_finish_08_memory_dream_imagined_lore_never_assigned_and_existing_kept():
    kept = _seg('k', Layer.PAST, 0, 3, story_pos=0.4, story_pos_source='reviewed')
    _, got = _assign([kept, _seg('m', Layer.MEMORY, 4, 5), _seg('d', Layer.DREAM, 6, 7),
                      _seg('i', Layer.IMAGINED, 8, 9), _seg('l', Layer.LORE, 10, 11),
                      _seg('p', Layer.PRESENT, 12, 19)])
    assert got['k'].story_pos == 0.4 and got['k'].story_pos_source == 'reviewed'
    assert all(got[k].story_pos is None for k in 'mdil')
