import json

from echotales.core.enums import OBSERVER_READER, TargetKind
from echotales.core.interval import FuzzyInterval
from echotales.core.models import Attribute, DiscoursePosition, Self
from echotales.core.store import Store
from echotales.pipeline.llm.base import clear_provider_override, register_provider_override
from echotales.pipeline.llm.stub import StubProvider

from scripts.ceiling.design_bible import main


def fixture_db(path):
    store = Store(path)
    store.add_self(Self(id='a', novel_id='n', canonical_label='Ada',
                        first_attested_pos=DiscoursePosition(chapter=1)))
    for chapter, value in [(1, 'black hair'), (3, 'red hair')]:
        store.add_attribute('n', Attribute(
            target_kind=TargetKind.PERSONA, target_id='a', key='hair', value=value,
            interval=FuzzyInterval.open_ended(chapter),
            learned_at_pos=DiscoursePosition(chapter=chapter), observer_id=OBSERVER_READER))
    store.conn.execute(
        "INSERT INTO mention(id,novel_id,segment_id,chapter,offset,text,alias_type,span_type,"
        "reference_mode,target_kind,target_id) VALUES ('m','n','s',1,0,'Ada','NAME','NAME','NAME','SELF','a')"
    )
    store.conn.commit()
    store.conn.close()


def test_cli_prefix_and_fill(tmp_path, monkeypatch):
    monkeypatch.setenv('ECHOTALES_LLM_MODE', 'stub')
    db, out = tmp_path / 'test.db', tmp_path / 'out.json'
    fixture_db(db)
    args = ['--db', str(db), '--novel', 'n', '--through-chapter', '1', '--top', '2', '--out', str(out)]
    main(args)
    record = json.loads(out.read_text())[0]
    assert record['display_name'] == 'Ada'
    assert record['epochs'][0]['attested_traits']['hair']['value'] == 'black hair'
    assert 'red hair' not in out.read_text()
    main([*args, '--fill'])
    assert json.loads(out.read_text())[0]['status'] == 'ok'


def test_contradiction_retry(tmp_path, monkeypatch):
    monkeypatch.setenv('ECHOTALES_LLM_MODE', 'stub')
    db, out = tmp_path / 'test.db', tmp_path / 'out.json'
    fixture_db(db)
    stub = StubProvider()
    stub.register('panel_direction', lambda request, schema: json.dumps(
        {key: 'red hair' for key in schema.model_fields}))
    register_provider_override(stub)
    try:
        main(['--db', str(db), '--novel', 'n', '--through-chapter', '1', '--top', '1',
              '--out', str(out), '--fill'])
    finally:
        clear_provider_override()
    assert len(stub.calls) == 2
    assert 'contradicts attested hair' in stub.calls[1].prompt
    assert json.loads(out.read_text())[0]['status'] == 'contradiction'


def test_distinctness_retry(tmp_path, monkeypatch):
    monkeypatch.setenv('ECHOTALES_LLM_MODE', 'stub')
    db, out = tmp_path / 'test.db', tmp_path / 'out.json'
    fixture_db(db)
    store = Store(db)
    store.add_self(Self(id='b', novel_id='n', canonical_label='Bea',
                        first_attested_pos=DiscoursePosition(chapter=1)))
    store.conn.execute(
        "INSERT INTO mention(id,novel_id,segment_id,chapter,offset,text,alias_type,span_type,"
        "reference_mode,target_kind,target_id) VALUES ('m2','n','s',1,1,'Bea','NAME','NAME','NAME','SELF','b')"
    )
    store.conn.commit()
    store.conn.close()
    stub = StubProvider()

    def respond(request, schema):
        changed = 'Change these conflicting slots' in request.prompt
        values = {'palette': 'blue green white' if changed else 'gold grey red',
                  'silhouette': 'broad upright' if changed else 'narrow stoop',
                  'signature_item': 'lantern' if changed else 'brooch', 'posture': 'upright'}
        return json.dumps({key: values[key] for key in schema.model_fields})

    stub.register('panel_direction', respond)
    register_provider_override(stub)
    try:
        main(['--db', str(db), '--novel', 'n', '--through-chapter', '1', '--top', '2',
              '--out', str(out), '--fill'])
    finally:
        clear_provider_override()
    records = json.loads(out.read_text())
    assert len(stub.calls) == 3
    assert 'Must differ from these' in stub.calls[1].prompt
    assert 'palette' in stub.calls[2].prompt and 'signature_item' in stub.calls[2].prompt
    assert len(records) == 2 and all(not r['conflict_report'] for r in records)
