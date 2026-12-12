"""Tests for the shared inter-stage loss helper and core `_fold_target` drop detection."""

from __future__ import annotations

import logging

import pytest
from echotales.core.enums import (
    OBSERVER_READER,
    AssertedBy,
    AttributeCertainty,
    TargetKind,
    TruthStatus,
)
from echotales.core.loss_audit import (
    MustKeepFieldDroppedError,
    loss_collector,
    record_interstage_loss,
    strict_loss_checks,
)
from echotales.core.models import (
    ClaimSummary,
    OfficeOccupancy,
    StateOfResult,
)
from echotales.core.state import _fold_target
from echotales.core.store import Store


def test_record_interstage_loss_defaults_non_fatal(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING, logger="echotales.loss_audit"), loss_collector() as events:
        evt = record_interstage_loss(
            "test.stage",
            dropped_fields=["attribute_certainty"],
            dropped_clauses=["misty cliffside"],
            reason="CLIP budget exceeded",
            context={"chapter": 1},
        )
    assert evt is not None
    assert len(events) == 1
    assert events[0].dropped_fields == ("attribute_certainty",)
    assert events[0].dropped_clauses == ("misty cliffside",)
    assert "interstage_loss stage=test.stage" in caplog.text


def test_strict_loss_checks_fails_on_must_keep_and_env_var(monkeypatch: pytest.MonkeyPatch) -> None:
    # Unrelated dropped field does not fail when must_keep names a different field.
    with strict_loss_checks(must_keep=("hair_color",)):
        record_interstage_loss("test.stage", dropped_fields=["minor_tag"], reason="fit")

    with (
        strict_loss_checks(must_keep=("attribute_certainty",)),
        pytest.raises(MustKeepFieldDroppedError, match="attribute_certainty"),
    ):
        record_interstage_loss("test.stage", dropped_fields=["attribute_certainty"], reason="dropped")

    monkeypatch.setenv("ECHOTALES_FAIL_ON_MUST_KEEP", "1")
    with pytest.raises(MustKeepFieldDroppedError, match="any"):
        record_interstage_loss("test.stage", dropped_clauses=["any_clause"], reason="overflow")


def test_fold_target_logs_dropped_egis_and_secondary_persona_fields() -> None:
    store = Store(":memory:")
    store.add_novel("n", "Novel", "n.epub", "generic")
    obs_res = StateOfResult(
        target_kind=TargetKind.SELF,
        target_id="self_1",
        timeline_id="main",
        position=1.0,
        observer_id=OBSERVER_READER,
        attributes={"hair_color": "black"},
        persona_ids=["p1", "p2"],
        roles=["clan elder"],
        office_occupancy=[
            OfficeOccupancy(
                id="occ_1",
                novel_id="n",
                office_id="off_1",
                office_name="Elder",
                holder_self_id="self_1",
            )
        ],
        claims=[
            ClaimSummary(
                key="rank",
                value="Rank 3",
                truth_status=TruthStatus.TRUE,
                asserted_by=AssertedBy.NARRATOR,
                observer_id=OBSERVER_READER,
            )
        ],
        attribute_certainty={"hair_color": AttributeCertainty.ESTABLISHED},
        unresolved_references=["the masked youth"],
    )

    with loss_collector() as events:
        fold = _fold_target("self_1", obs_res, store, 1, None)

    assert fold.target.self_attributes == (("hair_color", "black"),)
    assert len(events) == 1
    assert set(events[0].dropped_fields) == {
        "roles",
        "office_occupancy",
        "claims",
        "attribute_certainty",
        "unresolved_references",
        "persona_ids[1:]",
    }

    with (
        strict_loss_checks(must_keep=("attribute_certainty", "claims")),
        pytest.raises(MustKeepFieldDroppedError, match="attribute_certainty"),
    ):
        _fold_target("self_1", obs_res, store, 1, None)
