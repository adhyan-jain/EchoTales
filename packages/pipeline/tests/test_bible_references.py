import hashlib
import json
from dataclasses import replace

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
from echotales.pipeline.bible.references import references_for_panel
from echotales.pipeline.persona.scoped_reference import emit_scoped_reference
from echotales.pipeline.storyboard.schema import (
    CastMember,
    Layer,
    Panel,
    Purpose,
    Segment,
    Storyboard,
)


def test_scoped_assets_and_facts(tmp_path, monkeypatch, capsys):
    store = Store(str(tmp_path / 'test.db'))
    store.add_novel('n', 'Test', '', '')
    store.add_chapter(Chapter(novel_id='n', number=1, title='', source_href='', blocks=[
        Block(index=i, block_type=BlockType.PROSE, text='text') for i in range(10)]))
    interval = FuzzyInterval(from_lb=1, from_ub=1, to_lb=2, to_ub=2)
    pos = DiscoursePosition(chapter=1, offset=0)
    store.add_self(Self(id='s', novel_id='n', canonical_label='S', first_attested_pos=pos))
    store.add_persona(Persona(id='p', novel_id='n', body_label='P', first_attested_pos=pos))
    store.add_self_persona_binding(SelfPersonaBinding(self_id='s', persona_id='p', interval=interval, learned_at_pos=pos, observer_id=OBSERVER_READER))
    for key, value, offset in [('hair_color', 'black', 0), ('eye_color', 'green', 8)]:
        store.add_attribute('n', Attribute(target_kind=TargetKind.PERSONA, target_id='p', key=key, value=value,
                                         interval=interval, learned_at_pos=DiscoursePosition(chapter=1, offset=offset), observer_id=OBSERVER_READER))
    class Engine:
        def generate(self, request):
            request.out_path.write_bytes(b'synthetic emission')

    emitted = emit_scoped_reference(store, 'n', 's', story_pos=1.2,
                                    discourse_cutoff=DiscoursePosition(chapter=1, offset=2),
                                    engine=Engine(), out_dir=tmp_path / 'emission')
    assert emitted.asset_record.image_content_digest == hashlib.sha256(b'synthetic emission').hexdigest()
    panel = Panel(panel_id='a', segment_id='seg', layer=Layer.PRESENT, purpose=Purpose.BEAT,
                  source_blocks=[2], cast=[CastMember(entity_id='s', name='S', persona_id='p')])
    board = Storyboard(novel_id='n', chapter=1, panels=[panel], segments=[
        Segment(segment_id='seg', chapter=1, block_from=0, block_to=9, layer=Layer.PRESENT)])
    directory = tmp_path / 'novels' / 'n' / 'refs'
    directory.mkdir(parents=True)
    image = directory / 'image.png'
    image.write_bytes(b'synthetic image')
    fact = FactProvenance(fact_ref='hair', learned_at_pos=pos, valid_interval=interval, certainty=Certainty.CERTAIN)
    record = VisualAssetRecord(asset_id='a', asset_kind=VisualAssetKind.CHARACTER_PORTRAIT, self_id='s', persona_id='p',
                               story_interval=interval, source_facts=(fact,), image_path=str(image),
                               image_content_digest=hashlib.sha256(image.read_bytes()).hexdigest(), effective_cutoff=pos)
    record.save_manifest(directory / 'a_manifest.json')
    result = references_for_panel(store, board, panel, data_root=tmp_path)
    assert result['face_anchors'] == {}
    assert result['references'] == [str(image)]
    assert result['design_clauses']['s'] == 'hair color: black'
    assert result['reference_hashes'][str(image)] == hashlib.sha256(image.read_bytes()).hexdigest()
    # Historical short digests require explicit approval and return the full hash.
    manifest = directory / 'a_manifest.json'
    legacy = replace(record, image_content_digest=record.image_content_digest[:16])
    legacy.save_manifest(manifest)
    assert references_for_panel(store, board, panel, data_root=tmp_path)['references'] == []
    data = json.loads(manifest.read_text())
    data['approved'] = True
    manifest.write_text(json.dumps(data))
    verified = references_for_panel(store, board, panel, data_root=tmp_path)
    assert verified['references'] == [str(image)]
    assert verified['reference_hashes'][str(image)] == record.image_content_digest
    data['image_content_digest'] = '0' * 16
    manifest.write_text(json.dumps(data))
    assert references_for_panel(store, board, panel, data_root=tmp_path)['references'] == []
    # A parent disclosed later invalidates the child even when its own cutoff is early.
    parent = replace(record, asset_id='parent', effective_cutoff=DiscoursePosition(chapter=1, offset=8))
    parent.save_manifest(directory / 'parent_manifest.json')
    replace(record, parent_asset_ids=('parent',)).save_manifest(directory / 'a_manifest.json')
    assert references_for_panel(store, board, panel, data_root=tmp_path)['references'] == []
    # Ineligible newer sheets cannot mask an approved cast portrait for repeated panels.
    from echotales.pipeline import paths
    from echotales.pipeline.cli import build_parser
    from echotales.pipeline.commands import dispatch

    original_pick = tmp_path / 'research-pick.png'
    original_pick.write_bytes(image.read_bytes())
    fallback = replace(record, asset_id='cast', image_path=str(original_pick))
    scoped_record = tmp_path / 'reviewed-scope.json'
    fallback.save_manifest(scoped_record)
    with monkeypatch.context() as patch:
        patch.setattr(paths, 'novel_root', lambda _: directory.parent)
        args = build_parser().parse_args([
            'persona', 'refimg-register-cast', '--novel', 'n', '--record', str(scoped_record),
            '--selection', 'cast_v2:pick-03', '--approval-ref', 'Owner decision 2026-12-07',
        ])
        assert dispatch(args) == 0
    registered = directory.parent / 'cast_portraits' / 'cast_manifest.json'
    assert str(registered) in capsys.readouterr().out
    provenance = json.loads(registered.read_text())
    assert provenance['approved'] and provenance['approval_ref'] == 'Owner decision 2026-12-07'
    assert provenance['selection'] == 'cast_v2:pick-03'
    registered_pick = directory.parent / provenance['image_path']
    assert registered_pick.read_bytes() == original_pick.read_bytes()
    for candidate in (
        replace(record, effective_cutoff=DiscoursePosition(chapter=1, offset=8)),
        replace(record, persona_id='future-body'),
        replace(record, image_content_digest='f' * 64),
        replace(record, story_interval=FuzzyInterval(from_lb=2, from_ub=2, to_lb=3, to_ub=3)),
    ):
        sheet = dict(candidate.to_dict(), approved=True, presentation_status='known')
        manifest.write_text(json.dumps(sheet))
        other = panel.model_copy(update={'panel_id': 'repeat', 'source_blocks': [3]})
        for current in (panel, other):
            face = references_for_panel(store, board, current, data_root=tmp_path)['face_anchors']['s', 'p']
            assert face['asset_id'] == 'cast' and face['source_type'] == 'cast_portrait'
            assert face['traits'] == {'hair_color': 'black'}
    manifest.write_text(json.dumps(dict(record.to_dict(), presentation_status='known')))
    assert references_for_panel(store, board, panel, data_root=tmp_path)['face_anchors']['s', 'p']['asset_id'] == 'cast'
    sheet_dir = directory.parent / 'adaptations' / 'ch1' / 'v1' / 'design_sheets'
    sheet_dir.mkdir(parents=True)
    sheet = sheet_dir / manifest.name
    manifest.unlink()
    sheet.write_text(json.dumps(dict(record.to_dict(), presentation_status='known')))
    assert references_for_panel(store, board, panel, data_root=tmp_path)['face_anchors']['s', 'p']['asset_id'] == 'cast'
    sheet.write_text(json.dumps(dict(record.to_dict(), presentation_status='known', approved=True)))
    assert references_for_panel(store, board, panel, data_root=tmp_path)['face_anchors']['s', 'p']['asset_id'] == 'a'
    sheet.unlink()
    registered_pick.write_bytes(b'tampered portrait')
    assert not references_for_panel(store, board, panel, data_root=tmp_path)['face_anchors']
    registered_pick.write_bytes(original_pick.read_bytes())
    # An explicitly requested different body cannot borrow the original body's image or facts.
    panel.cast[0].persona_id = 'other'
    result = references_for_panel(store, board, panel, data_root=tmp_path)
    assert not result['references'] and not result['design_clauses'] and not result['face_anchors']
    store.close()
