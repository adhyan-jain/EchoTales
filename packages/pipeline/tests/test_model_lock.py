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
