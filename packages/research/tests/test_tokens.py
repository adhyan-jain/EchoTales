from __future__ import annotations

from echotales.research.backends import tokens as t

MSG = [{"role": "user", "content": "x" * 3200}]


def test_local_estimate_is_flagged_and_padded(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    c = t.LocalEstimate()
    c._enc = None  # force the chars/3.2 path regardless of tiktoken
    r = c.count(MSG, "m")
    assert r.estimated and r.tokens == int((1000 + 4) * t.SAFETY_FACTOR) + 1


def test_bedrock_counter_uses_service_value() -> None:
    class Fake:
        def count_tokens(self, **kw):  # type: ignore[no-untyped-def]
            assert kw["input"]["converse"]["system"] == [{"text": "s"}]
            return {"inputTokens": 42}

    r = t.BedrockCountTokens(Fake()).count(MSG, "m", system="s")
    assert r == t.TokenCount(42, False)
