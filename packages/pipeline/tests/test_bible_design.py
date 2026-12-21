from echotales.core.enums import OBSERVER_READER, BlockType, TargetKind
from echotales.core.interval import FuzzyInterval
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
from echotales.pipeline.bible.design import build_design_plan
from echotales.pipeline.storyboard.schema import (
    CastMember,
    Layer,
    Panel,
    Purpose,
    Segment,
    Storyboard,
)


def test_design_respects_cutoffs_and_unknown_time(tmp_path):
    store = Store(str(tmp_path / 'test.db'))
    store.add_novel('n', 'Test', '', '')
    store.add_chapter(Chapter(novel_id='n', number=1, title='', source_href='', blocks=[
        Block(index=i, block_type=BlockType.PROSE, text='text') for i in range(10)]))
    interval = FuzzyInterval(from_lb=1, from_ub=1, to_lb=2, to_ub=2)
    pos = DiscoursePosition(chapter=1, offset=0)
    for entity, persona, hair in [('a', 'pa', 'black'), ('b', 'pb', 'red')]:
        store.add_self(Self(id=entity, novel_id='n', canonical_label=entity, first_attested_pos=pos))
        store.add_persona(Persona(id=persona, novel_id='n', body_label=persona, first_attested_pos=pos))
        store.add_self_persona_binding(SelfPersonaBinding(self_id=entity, persona_id=persona, interval=interval,
                                                          learned_at_pos=pos, observer_id=OBSERVER_READER))
        store.add_attribute('n', Attribute(target_kind=TargetKind.PERSONA, target_id=persona, key='hair_color',
                                           value=hair, interval=interval, learned_at_pos=pos, observer_id=OBSERVER_READER))
    store.add_attribute('n', Attribute(target_kind=TargetKind.PERSONA, target_id='pa', key='eye_color',
                                       value='green', interval=interval, learned_at_pos=DiscoursePosition(chapter=1, offset=8),
                                       observer_id=OBSERVER_READER))
    cast = [CastMember(entity_id='a', name='A', persona_id='pa'), CastMember(entity_id='b', name='B', persona_id='pb')]
    panels = [Panel(panel_id='early', segment_id='s', layer=Layer.PRESENT, purpose=Purpose.BEAT,
                    source_blocks=[2], cast=cast),
              Panel(panel_id='later', segment_id='s', layer=Layer.PRESENT, purpose=Purpose.BEAT,
                    source_blocks=[9], cast=cast),
              Panel(panel_id='past', segment_id='past', layer=Layer.PAST, purpose=Purpose.BEAT,
                    source_blocks=[9], cast=cast)]
    board = Storyboard(novel_id='n', chapter=1, panels=panels, segments=[
        Segment(segment_id='s', chapter=1, block_from=0, block_to=9, layer=Layer.PRESENT, place='room'),
        Segment(segment_id='past', chapter=1, block_from=0, block_to=9, layer=Layer.PAST)])
    plan = build_design_plan(store, board, data_root=tmp_path, quality='standard')
    early = next(c for c in plan['concepts'] if c['panel_id'] == 'early' and c['self_id'] == 'a')
    later = next(c for c in plan['concepts'] if c['panel_id'] == 'later' and c['self_id'] == 'a')
    assert 'eye_colour' not in early['grounded_traits']
    assert later['grounded_traits']['eye_colour']['value'] == 'green'
    assert all(c['panel_id'] != 'past' for c in plan['concepts'])
    assert plan['panels']['past']['rejected'][0]['reason'] == 'unknown_story_time'
    assert plan['panels']['early']['world_style']['place'] == 'room'
    assert early['fictional_completion']
    assert plan['panels']['early']['design_clauses']['a'].startswith('hair color: black')
    store.close()


def test_fictional_completion_stays_out_of_scene_clause(tmp_path):
    store = Store(str(tmp_path / 'completion.db'))
    store.add_novel('n', 'Test', '', '')
    store.add_chapter(Chapter(novel_id='n', number=1, title='', source_href='', blocks=[
        Block(index=0, block_type=BlockType.PROSE, text='text')]))
    pos = DiscoursePosition(chapter=1, offset=0)
    interval = FuzzyInterval(from_lb=1, from_ub=1, to_lb=2, to_ub=2)
    store.add_self(Self(id='a', novel_id='n', canonical_label='A', first_attested_pos=pos))
    store.add_persona(Persona(id='pa', novel_id='n', body_label='A', first_attested_pos=pos))
    store.add_self_persona_binding(SelfPersonaBinding(self_id='a', persona_id='pa', interval=interval,
                                                      learned_at_pos=pos, observer_id=OBSERVER_READER))
    store.add_attribute('n', Attribute(target_kind=TargetKind.PERSONA, target_id='pa', key='hair_color',
                                       value='black', interval=interval, learned_at_pos=pos,
                                       observer_id=OBSERVER_READER))
    board = Storyboard(novel_id='n', chapter=1, panels=[
        Panel(panel_id='p', segment_id='s', layer=Layer.PRESENT, purpose=Purpose.BEAT, source_blocks=[0],
              cast=[CastMember(entity_id='a', name='A', persona_id='pa')]),
    ], segments=[Segment(segment_id='s', chapter=1, block_from=0, block_to=0, layer=Layer.PRESENT)])
    plan = build_design_plan(store, board, data_root=tmp_path, quality='high')
    concept = plan['concepts'][0]
    assert {'silhouette', 'palette'} <= concept['fictional_completion'].keys()
    assert not {'silhouette', 'palette'} & concept['grounded_traits'].keys()
    clause = plan['panels']['p']['design_clauses']['a']
    # The 2026-12-21 Z-Image render drew the fictional silhouette as a giant figure and drifted grey.
    assert 'silhouette:' not in clause and 'palette:' not in clause
    assert 'hair color: black' in clause
    store.close()


def test_no_store_abstains(tmp_path):
    panel = Panel(panel_id='p', segment_id='s', layer=Layer.PRESENT, purpose=Purpose.BEAT, source_blocks=[0])
    board = Storyboard(novel_id='n', chapter=1, panels=[panel])
    plan = build_design_plan(None, board, data_root=tmp_path, quality='standard')
    assert plan['concepts'] == []
    assert plan['panels']['p']['references'] == []
    assert plan['panels']['p']['rejected'][0]['reason'] == 'missing_scope_or_withheld'


def test_scoped_sheet_render_cache_and_isolation(tmp_path):
    import json
    from pathlib import Path

    from echotales.pipeline.bible.design_sheets import generate_design_sheets
    from echotales.pipeline.bible.references import load_manifests
    from echotales.pipeline.render.engine import render_batch

    store = Store(str(tmp_path / 'sheets.db'))
    store.add_novel('n', 'Test', '', '')
    store.add_chapter(Chapter(novel_id='n', number=1, title='', source_href='', blocks=[
        Block(index=i, block_type=BlockType.PROSE, text='text') for i in range(5)]))
    pos = DiscoursePosition(chapter=1, offset=0)
    interval = FuzzyInterval(from_lb=1, from_ub=1, to_lb=2, to_ub=2)
    store.add_self(Self(id='a', novel_id='n', canonical_label='A', first_attested_pos=pos))
    store.add_persona(Persona(id='pa', novel_id='n', body_label='A', first_attested_pos=pos))
    store.add_self_persona_binding(SelfPersonaBinding(self_id='a', persona_id='pa', interval=interval,
                                                      learned_at_pos=pos, observer_id=OBSERVER_READER))
    store.add_attribute('n', Attribute(target_kind=TargetKind.PERSONA, target_id='pa', key='hair_color', value='black',
                                       interval=interval, learned_at_pos=pos, observer_id=OBSERVER_READER))
    store.add_attribute('n', Attribute(target_kind=TargetKind.PERSONA, target_id='pa', key='visual_presentation',
                                       value='feminine', evidence='she', interval=interval, learned_at_pos=pos,
                                       observer_id=OBSERVER_READER))
    cast = [CastMember(entity_id='a', name='A', persona_id='pa')]
    panels = [Panel(panel_id=str(i), segment_id='s', layer=Layer.PRESENT, purpose=Purpose.BEAT,
                    source_blocks=[i], cast=cast) for i in (1, 2)]
    board = Storyboard(novel_id='n', chapter=1, panels=panels, segments=[
        Segment(segment_id='s', chapter=1, block_from=0, block_to=4, layer=Layer.PRESENT)])
    plan = build_design_plan(store, board, data_root=tmp_path, quality='standard')
    calls = []

    def fake_render(requests, backend):
        calls.append(requests)
        return render_batch(requests, backend=backend), {'fake': True}

    run_dir = tmp_path / 'novels' / 'n' / 'adaptations' / 'v1'
    kwargs = dict(data_root=tmp_path, run_dir=run_dir, backend='stub', render=fake_render)
    generated = generate_design_sheets(store, board, plan, **kwargs)
    assert len(generated['sheets']) == 1
    completion = plan['concepts'][0]['fictional_completion']
    assert completion
    assert all(f'{key}: {value}' in calls[0][0]['prompt'] for key, value in completion.items())
    assert generated['measurements'] == {'fake': True}
    sheet = generated['sheets'][0]
    data = json.loads(Path(sheet['manifest_path']).read_text())
    assert data['source_facts'][0]['source_row_id'] is not None
    assert data['image_content_digest'] == sheet['sha256']
    assert not data.get('approved', False)
    assert load_manifests(tmp_path / 'novels' / 'n') == []
    assert generate_design_sheets(store, board, plan, **kwargs)['sheets'][0]['reused']
    assert len(calls) == 1
    # Changed evidence invalidates the cache and creates a new scoped sheet.
    store.add_attribute('n', Attribute(target_kind=TargetKind.PERSONA, target_id='pa', key='eye_color', value='green',
                                       interval=interval, learned_at_pos=pos, observer_id=OBSERVER_READER))
    revised = build_design_plan(store, board, data_root=tmp_path, quality='standard')
    updated = generate_design_sheets(store, board, revised, **kwargs)
    assert updated['sheets'][0]['asset_id'] != sheet['asset_id']
    assert len(calls) == 2
    trace_path = Path(updated['sheets'][0]['receipt_path'])
    trace = json.loads(trace_path.read_text())
    trace['sha256'] = '0' * 64
    trace_path.write_text(json.dumps(trace))
    assert not generate_design_sheets(store, board, revised, **kwargs)['sheets'][0]['reused']
    assert len(calls) == 3
    scoped = build_design_plan(store, board, data_root=tmp_path, quality='standard', extra_manifests=[data])
    assert scoped['panels']['1']['references'] == [sheet['image_path']]
    assert build_design_plan(store, board, data_root=tmp_path, quality='standard')['panels']['1']['references'] == []
    store.close()


def test_smoke_fixture_single_present_actor_gets_high_quality_sheet(tmp_path):
    from echotales.pipeline.bible.design_sheets import generate_design_sheets
    from echotales.pipeline.render.engine import render_batch

    from scripts.eval.adaptation_smoke import NOVEL, seed_fixture_bible

    store = Store(str(tmp_path / 'fixture.db'))
    store.add_novel(NOVEL, 'Test', '', '')
    store.add_chapter(Chapter(novel_id=NOVEL, number=1, title='', source_href='', blocks=[
        Block(index=i, block_type=BlockType.PROSE, text='synthetic') for i in range(2)]))
    pos = DiscoursePosition(chapter=1, offset=0)
    store.add_self(Self(id='a', novel_id=NOVEL, canonical_label='Mira', first_attested_pos=pos))
    store.add_persona(Persona(id='pa', novel_id=NOVEL, body_label='Mira', first_attested_pos=pos))
    store.add_self_persona_binding(SelfPersonaBinding(
        self_id='a', persona_id='pa', interval=FuzzyInterval.open_ended(1, last_evidence=1),
        learned_at_pos=DiscoursePosition(chapter=5, offset=0), observer_id='other'))
    seed_fixture_bible(store)
    panels = [
        Panel(panel_id='early-actor', segment_id='s', layer=Layer.PRESENT, purpose=Purpose.BEAT, source_blocks=[0],
              cast=[CastMember(entity_id='a', name='Mira', persona_id='pa')]),
        Panel(panel_id='later-actor', segment_id='s', layer=Layer.PRESENT, purpose=Purpose.BEAT, source_blocks=[1],
              cast=[CastMember(entity_id='a', name='Mira', persona_id='pa')]),
    ]
    board = Storyboard(novel_id=NOVEL, chapter=1, panels=panels, segments=[
        Segment(segment_id='s', chapter=1, block_from=0, block_to=1, layer=Layer.PRESENT)])
    high = build_design_plan(store, board, data_root=tmp_path, quality='high')
    assert [c['panel_id'] for c in high['concepts']] == ['early-actor', 'later-actor']
    standard = build_design_plan(store, board, data_root=tmp_path, quality='standard')
    assert [c['panel_id'] for c in standard['concepts']] == ['early-actor', 'later-actor']
    result = generate_design_sheets(store, board, high, data_root=tmp_path,
                                    run_dir=tmp_path / 'novels' / NOVEL / 'run', backend='stub',
                                    render=lambda requests, backend: (render_batch(requests, backend=backend), None))
    assert len(result['sheets']) == 1
    assert result['sheets'][0]['panel_id'] == 'later-actor'
    import json
    from pathlib import Path
    record = json.loads(Path(result['sheets'][0]['manifest_path']).read_text())
    assert 'feminine-presenting person' in record['prompt']
    assert record['presentation_status'] == 'known'
    assert record['provisional'] is False
    assert record['creative_completion']
    assert any('visual_presentation' in f['fact_ref'] for f in record['source_facts'])
    later_plan = build_design_plan(store, board, data_root=tmp_path, quality='high', extra_manifests=[record])
    assert later_plan['panels']['later-actor']['references'] == [result['sheets'][0]['image_path']]
    provenance = later_plan['panels']['later-actor']['provenance'][0]
    assert provenance['design_status']['presentation_status'] == 'known'
    assert provenance['design_status']['provisional'] is False
    assert provenance['design_status']['creative_completion'] == record['creative_completion']
    early_plan = build_design_plan(store, board, data_root=tmp_path, quality='high', extra_manifests=[record])
    assert early_plan['panels']['early-actor']['references'] == []
    import pytest

    def incomplete_receipt(requests, backend):
        receipts = render_batch(requests, backend=backend)
        receipts[0]['protected_coverage'] = {}
        return receipts, None

    rejected_dir = tmp_path / 'rejected-sheet'
    with pytest.raises(RuntimeError, match='receipt does not match'):
        generate_design_sheets(store, board, high, data_root=tmp_path,
                               run_dir=rejected_dir, backend='stub', render=incomplete_receipt)
    assert not list(rejected_dir.rglob('*.json'))
    panels[0].withheld = True
    panels[1].withheld = True
    assert build_design_plan(store, board, data_root=tmp_path, quality='high')['concepts'] == []
    store.close()


def test_undisclosed_presentation_uses_explicitly_provisional_sheet(tmp_path):
    import json
    from pathlib import Path

    from echotales.pipeline.bible.design_sheets import generate_design_sheets
    from echotales.pipeline.render.engine import render_batch

    store = Store(str(tmp_path / 'neutral.db'))
    store.add_novel('neutral', 'Synthetic', '', '')
    store.add_chapter(Chapter(novel_id='neutral', number=1, title='', source_href='', blocks=[
        Block(index=0, block_type=BlockType.PROSE, text='A has short black hair.'),
        Block(index=1, block_type=BlockType.PROSE, text='A introduces herself as a woman.'),
    ]))
    pos = DiscoursePosition(chapter=1, offset=0)
    interval = FuzzyInterval.open_ended(1, last_evidence=2)
    store.add_self(Self(id='a', novel_id='neutral', canonical_label='A', first_attested_pos=pos))
    store.add_persona(Persona(id='pa', novel_id='neutral', body_label='A', first_attested_pos=pos))
    store.add_self_persona_binding(SelfPersonaBinding(
        self_id='a', persona_id='pa', interval=interval, learned_at_pos=pos, observer_id=OBSERVER_READER,
    ))
    store.add_attribute('neutral', Attribute(
        target_kind=TargetKind.PERSONA, target_id='pa', key='hair_color', value='black',
        interval=interval, learned_at_pos=pos, observer_id=OBSERVER_READER,
        evidence='A has short black hair.',
    ))
    cast = [CastMember(entity_id='a', name='A', persona_id='pa')]
    board = Storyboard(novel_id='neutral', chapter=1, panels=[
        Panel(panel_id='early', segment_id='s', layer=Layer.PRESENT, purpose=Purpose.BEAT,
              source_blocks=[0], cast=cast),
        Panel(panel_id='later', segment_id='s', layer=Layer.PRESENT, purpose=Purpose.BEAT,
              source_blocks=[1], cast=cast),
    ], segments=[Segment(segment_id='s', chapter=1, block_from=0, block_to=1, layer=Layer.PRESENT)])
    plan = build_design_plan(store, board, data_root=tmp_path, quality='high')
    result = generate_design_sheets(
        store, board, plan, data_root=tmp_path, run_dir=tmp_path / 'novels' / 'neutral' / 'run', backend='stub',
        render=lambda requests, backend: (render_batch(requests, backend=backend), None),
    )
    assert [sheet['panel_id'] for sheet in result['sheets']] == ['early']
    record = json.loads(Path(result['sheets'][0]['manifest_path']).read_text())
    assert 'gender-ambiguous person' in record['prompt']
    assert record['presentation_status'] == 'unknown' and record['provisional'] is True
    assert not any('visual_presentation' in fact['fact_ref'] for fact in record['source_facts'])
    later = build_design_plan(store, board, data_root=tmp_path, quality='high', extra_manifests=[record])
    assert later['panels']['later']['references'] == [result['sheets'][0]['image_path']]
    assert later['panels']['later']['provenance'][0]['design_status']['provisional'] is True

    store.add_attribute('neutral', Attribute(
        target_kind=TargetKind.PERSONA, target_id='pa', key='visual_presentation', value='feminine',
        interval=interval, learned_at_pos=DiscoursePosition(chapter=1, offset=1),
        observer_id=OBSERVER_READER, evidence='A introduces herself as a woman.',
    ))
    after_disclosure = build_design_plan(store, board, data_root=tmp_path, quality='high', extra_manifests=[record])
    assert after_disclosure['panels']['early']['references'] == [result['sheets'][0]['image_path']]
    assert after_disclosure['panels']['later']['references'] == []
    assert any(
        item['reason'] == 'provisional_superseded_by_known_presentation'
        for item in after_disclosure['panels']['later']['rejected']
    )
    store.close()


def test_presentation_evidence_must_be_visible_and_unambiguous(tmp_path):
    from echotales.pipeline.bible.design_sheets import _presentation_facts

    store = Store(str(tmp_path / 'evidence.db'))
    store.add_novel('n', 'Synthetic', '', '')
    interval = FuzzyInterval(from_lb=1, from_ub=1, to_lb=2, to_ub=2)
    early = DiscoursePosition(chapter=1, offset=0)
    late = DiscoursePosition(chapter=1, offset=1)

    def add(value, learned, evidence='source', observer=OBSERVER_READER):
        store.add_attribute('n', Attribute(target_kind=TargetKind.PERSONA, target_id='p', key='visual_presentation',
                                           value=value, interval=interval, learned_at_pos=learned,
                                           observer_id=observer, evidence=evidence))

    assert _presentation_facts(store, 's', 'p', 1.2, early)[0] is None
    add('feminine', late, 'her')
    assert _presentation_facts(store, 's', 'p', 1.2, early)[0] is None
    assert _presentation_facts(store, 's', 'p', 1.2, late)[0] == 'feminine'
    add('masculine', late, 'he', observer='someone_else')
    assert _presentation_facts(store, 's', 'p', 1.2, late)[0] == 'feminine'
    store.add_attribute('n', Attribute(target_kind=TargetKind.SELF, target_id='s', key='gender',
                                       value='male', evidence='he', interval=interval, learned_at_pos=late,
                                       observer_id=OBSERVER_READER))
    assert _presentation_facts(store, 's', 'p', 1.2, late)[0] is None
    store.close()
