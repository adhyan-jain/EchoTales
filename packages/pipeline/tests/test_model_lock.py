from __future__ import annotations

from pathlib import Path

from echotales.pipeline.runtime.model_lock import (
    build_model_lock,
    verify_model_lock,
    write_model_lock,
)


def test_model_lock_round_trip_and_tamper_detection(tmp_path: Path) -> None:
    lock_path = tmp_path / "config.models.lock.json"
    written = write_model_lock(lock_path, include_disk_status=False)
    assert written["hardware_policy"]["max_vram_mib"] == 7680
    assert verify_model_lock(lock_path, verify_disk=False)["ok"] is True

    tampered = build_model_lock(include_disk_status=False)
    tampered["hardware_policy"]["max_vram_mib"] = 16384
    res = verify_model_lock(tampered, verify_disk=False)
    assert res["ok"] is False
    assert "lock_digest mismatch" in res["errors"]
    assert "hardware_policy violates runtime admission bounds" in res["errors"]


def test_failed_verification_preserves_existing_lock(tmp_path, monkeypatch):
    import pytest
    from echotales.pipeline.runtime import model_lock

    target = tmp_path / 'lock.json'
    target.write_text('existing freeze')
    monkeypatch.setattr(model_lock, 'verify_models', lambda: {'ok': False})
    with pytest.raises(ValueError, match='existing lock preserved'):
        write_model_lock(target, include_disk_status=True)
    assert target.read_text() == 'existing freeze'
    lock = build_model_lock()
    lock['disk_verification'] = {'ok': False}
    lock['lock_digest'] = model_lock._canonical_digest(lock)
    assert not verify_model_lock(lock)['ok']


def test_required_artifacts_are_bound_to_actual_bytes(tmp_path):
    from echotales.pipeline.runtime import model_lock

    files = {}
    for name in model_lock.REQUIRED_FILES['narrator_default']:
        weight = tmp_path / name
        weight.write_bytes(b'checkpoint one')
        files[name] = model_lock._file_hash(weight)
    lock = build_model_lock()
    lock['artifacts']['narrator_default'] = {'root': str(tmp_path), 'files': files}
    lock['lock_digest'] = model_lock._canonical_digest(lock)
    assert verify_model_lock(lock, required_roles=('narrator_default',))['ok']
    weight.write_bytes(b'checkpoint two')
    assert not verify_model_lock(lock, required_roles=('narrator_default',))['ok']
    assert not verify_model_lock(build_model_lock(), required_roles=('asr_guard',))['ok']


def test_lock_creation_command_returns_failure_for_failed_disk_check(tmp_path, monkeypatch, capsys):
    from argparse import Namespace

    from echotales.pipeline.commands import cmd_models
    from echotales.pipeline.runtime import model_lock

    monkeypatch.setattr(model_lock, 'verify_models', lambda: {'ok': False})
    assert cmd_models(Namespace(action='lock', lock_file=str(tmp_path / 'lock.json'), verify_disk=True)) == 1
    assert '"ok": false' in capsys.readouterr().out
    assert not (tmp_path / 'lock.json').exists()


def test_config_only_inventory_cannot_claim_model_completeness(tmp_path):
    from echotales.pipeline.runtime import model_lock

    config = tmp_path / 'config.json'
    config.write_text('{}')
    lock = build_model_lock()
    lock['artifacts']['asr_guard'] = {'root': str(tmp_path), 'files': {
        'config.json': model_lock._file_hash(config)}}
    lock['lock_digest'] = model_lock._canonical_digest(lock)
    result = verify_model_lock(lock, required_roles=('asr_guard',))
    assert not result['ok']
    assert not result['release_inventory_complete']
