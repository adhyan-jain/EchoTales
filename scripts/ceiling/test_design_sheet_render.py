"""CPU-only design sheet job tests with invented inputs."""
import json
import sys

from scripts.ceiling import design_sheet_render as sheets


def fixture():
    return [{'id': 'char-1', 'display_name': 'Zelda', 'epochs': [{
        'label': '1', 'attested_traits': {
            'hair': {'value': 'Zelda has blue hair', 'source_fact_id': 1},
            'outfit': {'value': 'linen coat', 'source_fact_id': 2},
        }, 'filled_slots': {'posture': 'upright posture', 'palette': 'ochre'}, 'status': 'ok'}]}]


def test_priority_and_name():
    prompt = sheets.build_jobs(fixture())[0]['prompt']
    assert prompt.index('linen coat') < prompt.index('blue hair') < prompt.index('upright posture')
    assert 'colour palette: ochre' in prompt
    assert 'Zelda' not in prompt


def test_budget_drops_invented_first(monkeypatch):
    monkeypatch.setattr(sheets, '_token_count', lambda text: len(text.split()))
    data = fixture()
    data[0]['epochs'][0]['filled_slots']['posture'] = 'invented ' * 100
    prompt = sheets.build_jobs(data)[0]['prompt']
    assert 'blue hair' in prompt and 'linen coat' in prompt
    assert 'invented' not in prompt


def test_jobs_and_render_flag(tmp_path, monkeypatch):
    bible = tmp_path / 'bible.json'
    bible.write_text(json.dumps(fixture()))
    # Any accidental import of the renderer in planning is a failure.
    monkeypatch.setitem(sys.modules, 'scripts.ceiling.zimage_runner', None)
    sheets.main(['--bible', str(bible), '--out-dir', str(tmp_path)])
    jobs = json.loads((tmp_path / 'jobs.json').read_text())
    assert len(jobs) == 3
    assert set(jobs[0]) == {'character_id', 'epoch', 'candidate_index', 'seed', 'prompt',
                            'negative', 'width', 'height'}
    assert len({j['seed'] for j in jobs}) == 3
    assert jobs == sheets.build_jobs(fixture())
    assert not (tmp_path / 'manifest.json').exists()
