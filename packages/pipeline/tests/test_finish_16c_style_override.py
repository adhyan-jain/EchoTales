import json
from pathlib import Path

import pytest
from echotales.core.store import Store
from echotales.pipeline.cli import main
from test_finish_16_induction import story_store as story_store
from test_finish_16_prompt import capture_requests as capture_requests
from test_finish_16_prompt import render


def test_style_store_versions_and_snapshot(tmp_path):
    db = tmp_path / 'style.db'
    with Store(db) as store:
        store.add_novel('invented', 'Invented', 'synthetic', 'generic')
        first = store.set_style_override('invented', 'Ink and jade', approved_by='Owner')
        second = store.set_style_override('invented', 'Paint and gold', approved_by='Editor')
        assert (first['version'], second['version']) == (1, 2)
        assert first['method'] == 'HUMAN' and first['approved_at']
        assert store.get_style_override('invented') == second
        assert store.bible_at('invented', 1).style_override == 'Paint and gold'
        store.clear_style_override('invented')
        assert store.get_style_override('invented') is None
        assert store.bible_at('invented', 1).style_override is None
        assert [row['text'] for row in store.list_style_overrides('invented')] == ['Ink and jade', 'Paint and gold']
        assert store.set_style_override('invented', 'Ink and jade', approved_by='Owner')['version'] == 3
    with Store(db) as store:
        assert store.get_style_override('invented')['version'] == 3


def test_override_skips_induction_and_invalidates_pixels(story_store, tmp_path, capture_requests, monkeypatch):
    from echotales.pipeline.bible import world_profile

    def fail(*args, **kwargs):
        pytest.fail('override must bypass world profile')

    monkeypatch.setattr(world_profile, 'load_or_induce_world_profile', fail)
    first = story_store.set_style_override('invented', 'Ink and jade, ancient robes', approved_by='Owner')
    result = render(tmp_path, backend='zimage', store=story_store)
    manifest = json.loads(Path(result['manifest']).read_text())
    prompt = capture_requests[0]['prompt']
    # The 2026-12-21 matched GPU run exposed the detached era keyword left by dress parsing.
    assert prompt.startswith('Ink, Warm amber-gold lantern light on faces and cloth, deep umber-black shadows overhead')
    assert 'wears ancient robes' in prompt and prompt.count('Mira') == 1
    assert 'jade' not in prompt
    assert manifest['style_source'] == 'owner_override'
    assert manifest['style_override']['version'] == first['version']
    story_store.set_style_override('invented', 'Paint and gold, silk robes', approved_by='Owner')
    result2 = render(tmp_path, backend='zimage', store=story_store, resume=True)
    manifest2 = json.loads(Path(result2['manifest']).read_text())
    assert manifest2['digest'] != manifest['digest']
    assert manifest2['panels']['p']['request_digest'] != manifest['panels']['p']['request_digest']
    assert len(capture_requests) == 2


def test_cli_style_set_file_show_clear(tmp_path, capsys):
    db = tmp_path / 'style.db'
    with Store(db) as store:
        store.add_novel('invented', 'Invented', 'synthetic', 'generic')
    base = ['--db', str(db), 'bible', 'style', '--novel', 'invented']
    with pytest.raises(SystemExit):
        main([*base, '--set', 'Ink'])
    assert main([*base, '--set', 'Ink', '--approved-by', 'Owner']) == 0
    assert main([*base, '--show']) == 0
    assert 'Ink' in capsys.readouterr().out
    path = tmp_path / 'lead.txt'
    path.write_text('{"medium": "Watercolour", "dress": "silk robes"}')
    assert main([*base, '--file', str(path), '--approved-by', 'Owner']) == 0
    assert main([*base, '--clear']) == 0
    with Store(db) as store:
        assert store.get_style_override('invented') is None
        assert len(store.list_style_overrides('invented')) == 2


def test_override_is_complete_lead_with_local_facts():
    from echotales.pipeline.bible.world_style import scene_style
    from test_finish_16_prompt import make_board

    board = make_board()
    lead = " ".join(["owner"] * 18)
    facts = {"palette": "sepia", "era": "modern", "setting": "stone walls",
             "local_facts": [{"block": 0, "wardrobe": "silk robes"}]}
    style = scene_style(board.segments[0], board.panels[0], extracted_facts=facts, style_override=lead)
    assert style["lead"] == lead
    assert style["setting"] == "stone walls"
    assert style["wardrobe"] == "silk robes"


@pytest.mark.parametrize(('failure', 'source'), [
    (None, 'induced_profile'), ('invalid_world', 'partial_profile'), ('fabricated', 'neutral'),
])
def test_manifest_reports_profile_fallback(story_store, tmp_path, capture_requests, failure, source):
    from test_finish_16_induction import FakeLLM

    result = render(tmp_path, backend='zimage', store=story_store, world_profile_client=FakeLLM(failure=failure))
    manifest = json.loads(Path(result['manifest']).read_text())
    assert manifest['style_source'] == source


def test_a_style_picked_for_one_run_leaves_the_approved_one_alone(story_store, tmp_path, capture_requests):
    approved = story_store.set_style_override('invented', 'Ink and jade, ancient robes', approved_by='Owner')
    result = render(tmp_path, backend='zimage', store=story_store, run_style='Paint and gold, silk robes')
    manifest = json.loads(Path(result['manifest']).read_text())
    assert capture_requests[0]['prompt'].startswith('Paint')
    assert manifest['style_source'] == 'run_choice'
    assert manifest['style_override']['hash'] != approved['hash']
    assert story_store.get_style_override('invented') == approved
