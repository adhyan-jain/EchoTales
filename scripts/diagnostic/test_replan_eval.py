"""Unit tests for replan_eval timing aggregation."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.diagnostic import replan_eval as reval


def test_arm_timing_counts_only_manifest_frames_and_latest_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    log_p = tmp_path / "run_log.jsonl"
    rows = [
        # Archived v1 run (should be superseded by v2 for frames in manifest)
        {"arm": "REPLAN", "book": "ri", "phase": "image", "sid": "s01", "k": 0, "seconds": 100.0, "peak_alloc_gib": 5.5, "peak_reserved_gib": 7.0},
        {"arm": "REPLAN", "book": "ri", "phase": "image", "sid": "s02", "k": 0, "seconds": 120.0, "peak_alloc_gib": 5.5, "peak_reserved_gib": 7.0},
        # Non-image row and other-arm row
        {"arm": "REPLAN", "phase": "encode", "n": 2, "seconds": 50.0},
        {"arm": "OFF", "book": "ri", "phase": "image", "sid": "s01", "k": 0, "seconds": 99.0, "peak_alloc_gib": 5.0, "peak_reserved_gib": 6.0},
        # Current v2 run
        {"arm": "REPLAN", "book": "ri", "phase": "image", "sid": "s01", "k": 0, "seconds": 20.0, "peak_alloc_gib": 5.2, "peak_reserved_gib": 7.1},
        {"arm": "REPLAN", "book": "ri", "phase": "image", "sid": "s02", "k": 0, "seconds": 30.0, "peak_alloc_gib": 5.6, "peak_reserved_gib": 7.2},
        # Stale frame not in current manifest
        {"arm": "REPLAN", "book": "ri", "phase": "image", "sid": "s99_old", "k": 0, "seconds": 200.0, "peak_alloc_gib": 6.0, "peak_reserved_gib": 8.0},
    ]
    log_p.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    monkeypatch.setattr(reval, "RUN_LOG", log_p)

    manifest_keys = {("ri", "s01", 0), ("ri", "s02", 0)}
    timing = reval._arm_timing("REPLAN", manifest_keys)
    assert timing["n"] == 2
    assert timing["mean_s"] == 25.0
    assert timing["median_s"] == 30.0
    assert timing["peak_alloc_gib"] == 5.6
    assert timing["peak_reserved_gib"] == 7.2
