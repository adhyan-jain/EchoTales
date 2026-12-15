"""Bedrock backend guards, tested with a fake boto3 client (no network)."""

from __future__ import annotations

import json

import pytest
from echotales.pipeline.llm.base import LLMRequest
from echotales.research.backends import bedrock as b
from echotales.research.backends import ledger
from pydantic import BaseModel

MODEL = "us.anthropic.claude-sonnet-4-5-20250929-v1:0"


class _Fake:
    def __init__(self, text: str = "hello") -> None:
        self.calls: list[dict] = []
        self.text = text

    def converse(self, **kw):  # type: ignore[no-untyped-def]
        self.calls.append(kw)
        return {"output": {"message": {"content": [{"text": self.text}]}}, "usage": {"inputTokens": 1000, "outputTokens": 100}}


@pytest.fixture(autouse=True)
def _sandbox(tmp_path, monkeypatch):
    allow = tmp_path / "allow.json"
    allow.write_text(json.dumps({"allowed": ["litbank", "opentom", "ri_ch1_excerpt", "ri"]}))
    monkeypatch.setattr(b, "ALLOWLIST_PATH", allow)
    monkeypatch.setattr(ledger, "LEDGER_PATH", tmp_path / "ledger.jsonl")
    monkeypatch.setattr(b, "CACHE_DIR", tmp_path / "cache")
    # Placeholder prices are only usable with the manual opt-in; verified rows are covered in test_pricing.
    monkeypatch.setenv("ECHOTALES_PRICE_MANUAL_OK", "1")
    monkeypatch.setattr("echotales.research.backends.pricing.VERIFIED_PRICING_PATH", tmp_path / "none.json")
    monkeypatch.setenv("ECHOTALES_RUNTIME_PROFILE", "research")
    monkeypatch.setenv(ledger.PAID_ENV, "1")
    monkeypatch.setenv(b.BUDGET_ENV, "1.00")


def _chat(fake, source="litbank", prompt="hi", max_tokens=100):  # type: ignore[no-untyped-def]
    return b.chat([{"role": "user", "content": prompt}], MODEL, source, max_tokens, client=fake)


def test_shipped_allowlist_has_the_agreed_ids() -> None:
    ids = json.loads((b.ROOT / "data/eval/arch_factorial/frontier_allowlist.json").read_text())["allowed"]
    assert set(ids) == {"pride_and_prejudice", "litbank", "oliver_twist", "three_musketeers", "opentom", "chartom_qa",
                        "maven_arg", "detectiveqa_public"}


@pytest.mark.parametrize("sid", ["", "unlisted", "RI", "ri_ch1_excerpt", "lotm_vol1", "Lord of the Mysteries", "orv_ch1",
                                 "Omniscient Reader", "reverend_insanity"])
def test_unlisted_and_denied_ids_are_refused_before_the_network(sid) -> None:  # type: ignore[no-untyped-def]
    fake = _Fake()
    with pytest.raises(b.FrontierRefused):
        _chat(fake, sid)
    assert fake.calls == []


def test_deny_beats_allowlist() -> None:
    with pytest.raises(b.FrontierRefused, match="hard-denied"):
        _chat(_Fake(), "ri_ch1_excerpt")  # allowlisted in the sandbox file, still denied


def test_paid_ok_env_required(monkeypatch) -> None:
    monkeypatch.delenv(ledger.PAID_ENV)
    fake = _Fake()
    with pytest.raises(b.FrontierRefused, match=ledger.PAID_ENV):
        _chat(fake)
    assert fake.calls == []


def test_unknown_model_has_no_price() -> None:
    with pytest.raises(b.FrontierRefused, match="no price"):
        b.chat([{"role": "user", "content": "x"}], "mystery-model", "litbank", 10, client=_Fake())


def test_call_is_logged_then_cached_for_free() -> None:
    fake = _Fake()
    first = _chat(fake)
    assert first.text == "hello" and not first.cached and first.cost_usd == pytest.approx((1000 * 3 + 100 * 15) / 1e6)
    again = _chat(fake)
    assert again.cached and again.cost_usd == 0 and len(fake.calls) == 1
    jobs = ledger.state()["jobs"]
    assert len(jobs) == 1 and next(iter(jobs.values()))["event"] == "settled"
    assert next(iter(jobs.values()))["usd_pre_tax"] == pytest.approx(first.cost_usd)
    assert fake.calls[0]["inferenceConfig"]["temperature"] == 0


def test_cumulative_spend_cap(monkeypatch) -> None:
    monkeypatch.setenv(b.BUDGET_ENV, "0.001")
    fake = _Fake()
    with pytest.raises(b.FrontierRefused, match="exceed"):
        _chat(fake, prompt="x" * 4000, max_tokens=1000)
    assert fake.calls == []


def test_failed_call_releases_reservation() -> None:
    class Boom(_Fake):
        def converse(self, **kw):  # type: ignore[no-untyped-def]
            raise RuntimeError("throttled")

    with pytest.raises(RuntimeError):
        _chat(Boom())
    assert ledger.summary()["reserved"] == 0


def test_estimate_skips_cached_prompts() -> None:
    _chat(_Fake(), prompt="cached one")
    est = b.estimate(["cached one", "new one"], MODEL, max_tokens=100)
    assert est["calls_uncached"] == 1 and est["fits"] and est["cap_usd"] == 1.0


def test_provider_parses_schema_and_is_track_b() -> None:
    class Out(BaseModel):
        answer: str

    fake = _Fake('{"answer": "yes"}')
    p = b.BedrockProvider(MODEL, "litbank", client=fake)
    assert p.track == "B" and p.capabilities is not None and p.capabilities.context_tokens == 200_000
    res = p.complete(LLMRequest(stage="t", prompt="q", system="s", max_tokens=50), Out)
    assert res.value.answer == "yes" and res.prompt_tokens == 1000
