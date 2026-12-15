"""The Python-only provider seam for the research Track B (plan "Model x architecture", Step 0.2)."""

from __future__ import annotations

import pytest
from echotales.core.store import Store
from echotales.pipeline.commands import _build_client
from echotales.pipeline.engines.registry import ModelPolicyError, check_llm_model
from echotales.pipeline.llm.base import LLMProvider, LLMRequest, LLMResult, ModelCapabilities
from echotales.pipeline.llm.client import (
    ModelClient,
    clear_provider_override,
    register_provider_override,
)
from echotales.pipeline.llm.tasks import Task
from pydantic import BaseModel


class _Out(BaseModel):
    ok: bool = True


class _Fake(LLMProvider):
    tier = "api"
    track = "B"
    capabilities = ModelCapabilities(context_tokens=200_000, max_output_tokens=8192)

    @property
    def model(self) -> str:
        return "fake-frontier"

    def complete(self, request: LLMRequest, schema):  # type: ignore[no-untyped-def]
        return LLMResult(value=schema(), prompt_tokens=1, completion_tokens=1, latency_ms=0, model=self.model, tier=self.tier)


@pytest.fixture(autouse=True)
def _clean():
    clear_provider_override()
    yield
    clear_provider_override()


def test_defaults_are_track_a_with_no_capabilities() -> None:
    from echotales.pipeline.llm.stub import StubProvider

    assert StubProvider().track == "A" and StubProvider().capabilities is None


def test_override_beats_stub_backend_in_build_client(monkeypatch) -> None:
    from echotales.pipeline.config import get_settings

    monkeypatch.setenv("ECHOTALES_RUNTIME_PROFILE", "research")
    monkeypatch.setenv("ECHOTALES_MODEL_BACKEND", "stub")
    monkeypatch.setenv("ECHOTALES_LLM_PROVIDER", "stub")
    get_settings(reload=True)
    store = Store(":memory:")
    assert _build_client(store) is None  # unchanged: stub means deterministic
    register_provider_override(_Fake())
    client = _build_client(store)
    assert client is not None and client.model_for(Task.READER) == "fake-frontier"
    assert isinstance(client, ModelClient)
    res = client.complete(Task.READER, "hi", _Out)
    assert res.value.ok
    clear_provider_override()
    assert _build_client(store) is None


def test_ceiling_skipped_only_for_track_b() -> None:
    with pytest.raises(ModelPolicyError):
        check_llm_model("llama3:70b", provider="ollama")
    with pytest.raises(ModelPolicyError):
        check_llm_model("llama3:70b", provider="ollama", track="A")
    check_llm_model("llama3:70b", provider="ollama", track="B")
