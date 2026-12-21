"""Record status, provenance stamping and the v1 -> v2 workspace migration."""

from __future__ import annotations

import json

import pytest
from echotales.pipeline.eval import annotation_records as ar
from echotales.pipeline.eval.studio_adapter import load_workspace


def _v1() -> dict:
    return {
        "schema_version": 1,
        "novel_id": "n",
        "annotator": "owner",
        "updated_at": 5.0,
        "mentions": [{"id": "m1", "chapter": 1.0, "offset": 0, "surface": "A"}],
        "claims": [{"id": "c1"}],
    }


def test_v1_migrates_to_human_independent_without_touching_input() -> None:
    src = _v1()
    out = ar.migrate_workspace(src)
    assert out["schema_version"] == 2 and out["migrated_from"] == 1
    assert out["mentions"][0]["status"] == ar.STATUS_INDEPENDENT
    assert out["mentions"][0]["review"]["reviewer"] == "owner"
    assert "status" not in src["mentions"][0]
    assert ar.migrate_workspace(out) == out  # idempotent


def test_v1_file_is_never_rewritten_and_v2_wins(tmp_path) -> None:
    v1 = ar.workspace_v1_path(tmp_path, "n")
    v1.write_text(json.dumps(_v1()))
    before = v1.read_bytes()
    assert ar.load_workspace_data(tmp_path, "n")["schema_version"] == 2
    ws = load_workspace(tmp_path, "n")
    assert ws.schema_version == 1 and ws.mentions[0].status == ar.STATUS_INDEPENDENT
    v2 = _v1() | {"annotator": "other"}
    ar.workspace_v2_path(tmp_path, "n").write_text(json.dumps(v2))
    assert load_workspace(tmp_path, "n").annotator == "other"
    assert v1.read_bytes() == before


def test_edit_diff_ignores_metadata() -> None:
    old = {"id": "x", "surface": "A", "identity": "a", "status": "machine_candidate", "cand_id": "k"}
    new = {"id": "y", "surface": "A", "identity": "b", "status": "human_verified"}
    assert ar.edit_diff(old, new) == {"identity": ["a", "b"]}


def test_split_and_require_human() -> None:
    recs = [{"id": 1, "status": ar.STATUS_MACHINE}, {"id": 2, "status": ar.STATUS_VERIFIED}, {"id": 3}]
    kept, dropped = ar.split_human(recs)
    assert [r["id"] for r in kept] == [2, 3] and dropped == 1
    with pytest.raises(ar.MachineRecordError):
        ar.require_human(recs)
    ar.require_human(kept)


def test_candidates_roundtrip(tmp_path) -> None:
    ar.write_candidates(tmp_path, "n", [{"cand_id": "a", "status": ar.STATUS_MACHINE}])
    assert ar.read_candidates(tmp_path, "n")[0]["cand_id"] == "a"


def test_speakers_layer_migrates_and_never_reaches_gold_mentions(tmp_path) -> None:
    """A `speakers` row is human-stamped on migration but is not a mention the adapter scores."""
    assert "speakers" in ar.LAYERS
    ws = _v1() | {"speakers": [{"id": "s1", "chapter": 1.0, "evidence_start": 0, "evidence_end": 3,
                                "evidence_quote": "Hey", "speaker": "A", "span_type": "speech"}]}
    out = ar.migrate_workspace(ws)
    assert out["speakers"][0]["status"] == ar.STATUS_INDEPENDENT
    ar.workspace_v2_path(tmp_path, "n").write_text(json.dumps(ws))
    assert [m.id for m in load_workspace(tmp_path, "n").mentions] == ["m1"]
