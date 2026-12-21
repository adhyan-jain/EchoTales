"""On-demand runner with a fake client: guards, cachePoint split, thinking, settle/release, answer cache."""

from __future__ import annotations

import json

import pytest
from echotales.research.backends import ledger, pricing
from echotales.research.backends import ondemand as od
from echotales.research.backends.pricing import PriceRow

M = "global.test"


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):  # type: ignore[no-untyped-def]
    monkeypatch.setattr(ledger, "LEDGER_PATH", tmp_path / "l.jsonl")
    monkeypatch.setenv(ledger.PAID_ENV, "1")
    allow = tmp_path / "a.json"
    allow.write_text(json.dumps({"allowed": ["chartom_qa"]}))
    monkeypatch.setattr("echotales.research.backends.bedrock.ALLOWLIST_PATH", allow)
    vp = tmp_path / "v.json"
    pricing.write_rows([PriceRow(M, m, "r", i, o, "aws_price_list_bulk_api", "s", "t") for m, i, o in
                        [("on_demand", 3, 15), ("cache_write_5m", 3.75, 0), ("cache_read", 0.3, 0)]], vp)
    monkeypatch.setattr(pricing, "VERIFIED_PRICING_PATH", vp)


ROW = {"id": "r1", "task": "t", "source_id": "chartom_qa", "system": "s", "max_tokens": 10, "thinking": None,
       "messages": [{"role": "user", "content": "PREFIX\n\nQuestion: q"}], "cache_split": 6}


class C:
    def __init__(self, fail=False):  # type: ignore[no-untyped-def]
        self.calls, self.fail = [], fail

    def converse(self, **kw):  # type: ignore[no-untyped-def]
        if self.fail:
            raise RuntimeError("throttle")
        self.calls.append(kw)
        return {"output": {"message": {"content": [{"reasoningContent": {}}, {"text": "A"}]}}, "stopReason": "end_turn",
                "usage": {"inputTokens": 10, "outputTokens": 1, "cacheReadInputTokens": 1000, "cacheWriteInputTokens": 0}}


def test_cache_split_keeps_prompt_bytes(tmp_path) -> None:  # type: ignore[no-untyped-def]
    c = C()
    r = od.run_row(ROW, M, c, use_cache=True, answer_dir=tmp_path / "a")
    blocks = c.calls[0]["messages"][0]["content"]
    assert "".join(b.get("text", "") for b in blocks) == ROW["messages"][0]["content"]
    assert {"cachePoint": {"type": "default"}} in blocks and c.calls[0]["inferenceConfig"]["temperature"] == 0
    assert r["text"] == "A" and r["usd_gross"] == pytest.approx((10 * 3 + 15 + 1000 * 0.3) / 1e6 * 1.18, rel=1e-3)
    assert ledger.summary()["reserved"] == 0


def test_answer_cache_and_no_second_call(tmp_path) -> None:  # type: ignore[no-untyped-def]
    c = C()
    od.run_row(ROW, M, c, answer_dir=tmp_path / "a")
    assert od.run_row(ROW, M, c, answer_dir=tmp_path / "a")["cached"] and len(c.calls) == 1


def test_thinking_omits_temperature_and_failure_releases(tmp_path) -> None:  # type: ignore[no-untyped-def]
    t = dict(ROW, thinking={"type": "enabled", "budget_tokens": 4000}, max_tokens=6000)
    kw = od.build_kwargs("global.anthropic.test", t, use_cache=False)
    assert "temperature" not in kw["inferenceConfig"] and kw["additionalModelRequestFields"]["thinking"]["budget_tokens"] == 4000
    with pytest.raises(RuntimeError):
        od.run_row(ROW, M, C(fail=True), answer_dir=tmp_path / "a")
    assert ledger.summary()["reserved"] == 0


def test_guards(monkeypatch, tmp_path) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(ledger.FrontierRefused):
        od.run_row(dict(ROW, source_id="ri"), M, C(), answer_dir=tmp_path)
    monkeypatch.delenv(ledger.PAID_ENV)
    c = C()
    with pytest.raises(ledger.FrontierRefused):
        od.run_row(ROW, M, c, answer_dir=tmp_path)
    assert c.calls == []
