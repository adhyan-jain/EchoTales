"""Old storyboard pins must not hide the body learned after a persona rebuild."""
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
from echotales.pipeline.adaptation import _plan_face_anchors
from echotales.pipeline.bible.design import build_design_plan
from echotales.pipeline.bible.references import references_for_panel
from echotales.pipeline.storyboard.schema import (
    CastMember,
    Layer,
    Panel,
    Purpose,
    Segment,
    Storyboard,
)


def _world(tmp_path, *, disclosure=(1, 83), ambiguous=False):
    store = Store(str(tmp_path / 'store.db'))
    store.add_novel('n', 'Synthetic', '', '')
    store.add_chapter(Chapter(novel_id='n', number=1, title='', source_href='', blocks=[
        Block(index=i, block_type=BlockType.PROSE, text='x') for i in range(100)]))
    p0 = DiscoursePosition(chapter=1, offset=0)
    learned = DiscoursePosition(chapter=disclosure[0], offset=disclosure[1])
    old = FuzzyInterval(from_lb=1, from_ub=1, to_lb=1.8587, to_ub=1.8587)
    new = FuzzyInterval(from_lb=1.8587, from_ub=1.8587, to_lb=2, to_ub=2)
    store.add_self(Self(id='s', novel_id='n', canonical_label='S', first_attested_pos=p0))
    for pid, interval, knowledge, hair in [('body1', old, p0, 'black'), ('body2', new, learned, 'red')]:
        store.add_persona(Persona(id=pid, novel_id='n', body_label=pid, first_attested_pos=knowledge))
        store.add_self_persona_binding(SelfPersonaBinding(self_id='s', persona_id=pid, interval=interval,
                                                          learned_at_pos=knowledge, observer_id=OBSERVER_READER))
        store.add_attribute('n', Attribute(target_kind=TargetKind.PERSONA, target_id=pid, key='hair_color',
                                           value=hair, interval=interval, learned_at_pos=knowledge,
                                           observer_id=OBSERVER_READER))
    if ambiguous:
        store.add_persona(Persona(id='body3', novel_id='n', body_label='body3', first_attested_pos=learned))
        store.add_self_persona_binding(SelfPersonaBinding(self_id='s', persona_id='body3', interval=new,
                                                          learned_at_pos=learned, observer_id=OBSERVER_READER))
    directory = tmp_path / 'novels' / 'n' / 'refs'
    directory.mkdir(parents=True)
    image = directory / 'synthetic.png'
    image.write_bytes(b'synthetic portrait')
    fact = FactProvenance(fact_ref='hair', learned_at_pos=learned, valid_interval=new, certainty=Certainty.CERTAIN)
    asset = VisualAssetRecord(asset_id='a', asset_kind=VisualAssetKind.CHARACTER_PORTRAIT, self_id='s',
                              persona_id='body2', story_interval=new, source_facts=(fact,), image_path=str(image),
                              image_content_digest=hashlib.sha256(image.read_bytes()).hexdigest(),
                              effective_cutoff=learned)
    manifest = dict(asset.to_dict(), approved=True)
    panel = Panel(panel_id='p', segment_id='seg', layer=Layer.PRESENT, purpose=Purpose.BEAT,
                  source_blocks=[90], cast=[CastMember(entity_id='s', name='S', persona_id='body1')])
    board = Storyboard(novel_id='n', chapter=1, panels=[panel], segments=[
        Segment(segment_id='seg', chapter=1, block_from=0, block_to=99, layer=Layer.PRESENT)])
    return store, board, panel, manifest, str(image)


def test_stale_pin_repins_references_design_and_face(tmp_path):
    store, board, panel, manifest, image = _world(tmp_path)
    result = references_for_panel(store, board, panel, data_root=tmp_path, manifest_cache=[manifest])
    assert result['references'] == [image]
    assert result['design_clauses']['s'] == 'hair color: red'
    assert result['face_anchors']['s', 'body2']['asset_id'] == 'a'
    assert {'self_id': 's', 'reason': 'persona_repinned', 'from': 'body1', 'to': 'body2'} in result['audit']
    plan = build_design_plan(store, board, data_root=tmp_path, quality='high', extra_manifests=[manifest],
                             include_face_anchors=True)
    assert plan['concepts'][0]['persona_id'] == 'body2'
    anchor = _plan_face_anchors(panel, {}, plan['panels']['p'], {'blocking': {'actors': []}},
                                quality='high', backend='zimage')
    assert anchor['planned'] and anchor['actors'][0]['persona_id'] == 'body2'
    assert panel.cast[0].persona_id == 'body1'
    store.close()


def test_stale_pin_before_disclosure_does_not_leak(tmp_path):
    # A body the same chapter explains a few lines later is drawn at once; one a later chapter reveals is not.
    store, board, panel, manifest, _ = _world(tmp_path, disclosure=(2, 0))
    result = references_for_panel(store, board, panel, data_root=tmp_path, manifest_cache=[manifest])
    assert not result['references'] and not result['face_anchors'] and not result['design_clauses']
    assert any(r['reason'] == 'no_persona' for r in result['rejected'])
    assert not result.get('audit')
    store.close()


@pytest.mark.parametrize('pin, expected', [('body2', 'body2'), ('body1', None)])
def test_valid_pin_kept_but_stale_ambiguous_pin_rejected(tmp_path, pin, expected):
    store, board, panel, manifest, _ = _world(tmp_path, ambiguous=True)
    panel.cast[0].persona_id = pin
    result = references_for_panel(store, board, panel, data_root=tmp_path, manifest_cache=[manifest])
    assert not result.get('audit')
    if expected:
        assert result['provenance'][0]['persona_id'] == expected
        assert result['face_anchors']['s', expected]['asset_id'] == 'a'
    else:
        assert not result['references'] and not result['face_anchors'] and not result['design_clauses']
        assert any(r['reason'] == 'multiple_personas_unresolved' for r in result['rejected'])
    store.close()
