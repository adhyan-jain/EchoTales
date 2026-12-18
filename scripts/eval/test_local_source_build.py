"""Safety checks for the scratch-only source-build runner."""
from pathlib import Path

import local_source_build as build
import pytest


def test_existing_database_is_never_overwritten(tmp_path, monkeypatch):
    target = tmp_path / 'existing.db'
    target.write_bytes(b'owner data')
    monkeypatch.setattr(build, 'require_model_lock', lambda *a: pytest.fail('must refuse before admission'))
    with pytest.raises(ValueError, match='existing data preserved'):
        build.run('original', 1, target, Path('sources.toml'), tmp_path / 'trace.json')
    assert target.read_bytes() == b'owner data'


def test_new_canonical_path_is_refused_before_model_loading(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(build, 'require_model_lock', lambda *a: pytest.fail('must refuse before admission'))
    with pytest.raises(ValueError, match='scratch database'):
        build.run('original', 1, Path('data/db/new.db'), Path('sources.toml'), Path('trace.json'))
    assert not Path('data/db/new.db').exists()
