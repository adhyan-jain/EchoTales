"""Tests for frontier_chatgpt_driver continuity JSON extraction and loss logging (no browser)."""

from __future__ import annotations

import json

import pytest
from echotales.core.loss_audit import MustKeepFieldDroppedError, loss_collector, strict_loss_checks

from scripts.eval import frontier_chatgpt_driver as d


def test_extract_continuity_summary_preserves_full_deliverable_a_beyond_1500_chars() -> None:
    deliverable_a = {
        "characters": [{"name": f"Character_{i}", "state": "alive", "evidence": "quote " * 20} for i in range(15)],
        "events": ["event_1", "event_2"],
    }
    deliverable_b = {"scenes": [{"panel": 1, "shot": "wide"}]}
    reply = f"A)\n```json\n{json.dumps(deliverable_a)}\n```\nB)\n```json\n{json.dumps(deliverable_b)}\n```"
    assert len(json.dumps(deliverable_a)) > 1500

    with loss_collector() as events:
        summary, truncated = d.extract_continuity_summary(reply)

    assert truncated is False
    assert events == []
    parsed = json.loads(summary)
    assert parsed == deliverable_a
    assert "scenes" not in parsed
    cont = d.format_continuation_prompt(summary, truncated=truncated)
    assert "(truncated)" not in cont


def test_extract_continuity_summary_logs_when_exceeding_max_chars() -> None:
    deliverable_a = {"characters": [{"name": "Fang Yuan", "notes": "x" * 300}]}
    with loss_collector() as events:
        summary, truncated = d.extract_continuity_summary(json.dumps(deliverable_a), max_chars=120)

    assert truncated is True
    assert len(summary) == 120
    assert len(events) == 1
    assert events[0].stage == "frontier_chatgpt_driver.cont"
    assert "last_A_tail" in events[0].dropped_fields
    assert "(truncated)" in d.format_continuation_prompt(summary, truncated=truncated)

    with strict_loss_checks(must_keep=("last_A_tail",)), pytest.raises(MustKeepFieldDroppedError):
        d.extract_continuity_summary(json.dumps(deliverable_a), max_chars=120)


def test_extract_continuity_summary_logs_incomplete_json_and_handles_legacy_state() -> None:
    broken = 'A) {"characters": [{"name": "Zhou Mingrui"'
    with loss_collector() as events:
        summary, truncated = d.extract_continuity_summary(broken)

    assert truncated is True
    assert summary.startswith('{"characters"')
    assert len(events) == 1
    assert events[0].stage == "frontier_chatgpt_driver.cont"
    assert "last_A_json_parse" in events[0].dropped_fields

    # Legacy state.json written before last_A_truncated existed
    assert "(truncated)" in d.format_continuation_prompt('{"characters": [{"name": "X"', truncated=None)
    assert "(truncated)" not in d.format_continuation_prompt('{"characters": []}', truncated=None)
