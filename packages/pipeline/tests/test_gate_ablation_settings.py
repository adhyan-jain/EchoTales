"""Gate-ablation Settings fields default to the constants they replaced (plan "Model x architecture", Step 0.4)."""

from __future__ import annotations

from echotales.pipeline.config import Settings, get_settings
from echotales.pipeline.reader import facts_pass
from echotales.pipeline.resolve import gate, score


def test_defaults_equal_the_old_constants() -> None:
    s = Settings()
    assert s.resolve_link_threshold == gate.FALLBACK_LINK_THRESHOLD == 0.80
    assert s.resolve_new_threshold == gate.FALLBACK_NEW_THRESHOLD == 0.35
    assert s.resolve_surface_similarity_floor == score.SURFACE_SIMILARITY_FLOOR == 0.80
    assert s.resolve_name_containment_floor == score.NAME_CONTAINMENT_FLOOR == 0.86
    assert s.speaker_contextual_cap == 0.65 and s.speaker_contextual_floor == 0.5
    assert s.speaker_use_model_confidence is False
    assert s.facts_confidence == facts_pass.FACT_CONFIDENCE == 0.8
    assert s.facts_use_model_confidence is False and s.mentions_llm_may_propose is False


def test_gate_reads_settings_at_call_time(monkeypatch) -> None:
    cfg = get_settings()
    monkeypatch.setattr(cfg, "resolve_link_threshold", 0.6)
    monkeypatch.setattr(cfg, "resolve_new_threshold", 0.2)
    g = gate.ConformalGate()
    assert (g.link_threshold, g.new_threshold) == (0.6, 0.2)


def test_contextual_speaker_cap_and_model_confidence(monkeypatch) -> None:
    from echotales.core.enums import SpanType
    from echotales.core.models import Span
    from echotales.pipeline.speakers.contextual import (
        ContextualAttributionResponse,
        attribute_contextual,
    )

    class _Client:
        def complete(self, task, prompt, schema, **kw):  # type: ignore[no-untyped-def]
            from types import SimpleNamespace

            return SimpleNamespace(value=ContextualAttributionResponse(speaker="Anna", confidence=0.95))

    span = Span.model_construct(id="s", span_type=SpanType.DIALOGUE, text="hi")
    call = lambda: attribute_contextual(  # noqa: E731
        span, preceding="", following="", known_names=frozenset({"Anna"}), roster=["Anna"], client=_Client()
    )
    assert call().confidence == 0.65
    monkeypatch.setattr(get_settings(), "speaker_use_model_confidence", True)
    assert call().confidence == 0.95
