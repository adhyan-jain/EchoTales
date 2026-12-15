"""Focused compliance gate tests: production is local-only and fail-closed; research permits mock clients."""

from __future__ import annotations

from types import SimpleNamespace

import httpx
import pytest
from echotales.pipeline import compute, runtime_policy
from echotales.pipeline.config import LLMMode, ModelBackend, Settings
from echotales.pipeline.engines.registry import ModelPolicyError, check_llm_model
from echotales.pipeline.llm.base import LLMProvider, LLMRequest, LLMResult
from echotales.pipeline.llm.client import ModelClient
from echotales.pipeline.llm.ollama import OllamaProvider
from echotales.pipeline.llm.router import LLMRouter
from echotales.pipeline.render import engine as render_engine
from echotales.pipeline.render import motion as render_motion
from echotales.pipeline.render import panels as render_panels
from echotales.pipeline.runtime_policy import RuntimePolicyError
from echotales.pipeline.video import get_video_engine
from echotales.pipeline.voice import engine as voice_engine
from pydantic import BaseModel


class _Out(BaseModel):
    ok: bool = True


class _MockFrontierProvider(LLMProvider):
    tier = "api"
    track = "B"

    def __init__(self) -> None:
        self.calls = 0

    @property
    def model(self) -> str:
        return "mock-frontier"

    def complete(self, request: LLMRequest, schema: type[_Out]) -> LLMResult[_Out]:
        self.calls += 1
        return LLMResult(
            value=schema(ok=True),
            model=self.model,
            tier=self.tier,
            prompt_tokens=10,
            completion_tokens=5,
            latency_ms=1,
        )


def test_default_runtime_profile_is_production_and_invalid_fails_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ECHOTALES_RUNTIME_PROFILE", raising=False)
    s = Settings()
    assert s.runtime_profile == "production"
    assert runtime_policy.current_runtime_profile(s) == "production"
    assert not runtime_policy.is_research_profile(s)

    from pydantic import ValidationError

    with pytest.raises((RuntimePolicyError, ValidationError)):
        Settings(runtime_profile="staging")
    with pytest.raises(RuntimePolicyError):
        runtime_policy.parse_runtime_profile("cloud")


@pytest.mark.parametrize("mode", ["cloud", "runpod", "remote"])
def test_production_blocks_cloud_compute_presets(mode: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ECHOTALES_RUNTIME_PROFILE", raising=False)
    with pytest.raises(RuntimePolicyError):
        compute.parse_mode(mode)


@pytest.mark.parametrize("provider", ["anthropic", "openai", "gemini", "openrouter", "runpod", "gateway"])
def test_production_blocks_hosted_llm_providers_before_network(provider: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ECHOTALES_RUNTIME_PROFILE", raising=False)
    called = False

    def _boom(*args: object, **kwargs: object) -> None:
        nonlocal called
        called = True
        raise AssertionError("network call should never be reached")

    monkeypatch.setattr(httpx, "get", _boom)
    monkeypatch.setattr(httpx, "post", _boom)

    s = SimpleNamespace(
        runtime_profile="production",
        compute="local-low",
        llm_provider=provider,
        image_provider="",
        model_backend=ModelBackend.STUB,
        preview_scenes=3,
        full_scenes=70,
        low_compute_num_ctx=4096,
        low_compute_director_model="",
        low_compute_min_free_ram_mb=3000,
        local_image_engine="noobai",
    )
    with pytest.raises(RuntimePolicyError):
        compute.policy(s)
    assert not called


def test_production_blocks_remote_ollama_host_before_client_call(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ECHOTALES_RUNTIME_PROFILE", raising=False)
    called = False

    def _boom(*args: object, **kwargs: object) -> None:
        nonlocal called
        called = True
        raise AssertionError("httpx.get must not run for remote host")

    monkeypatch.setattr(httpx, "get", _boom)

    with pytest.raises(RuntimePolicyError):
        OllamaProvider(model="qwen2.5:7b", host="https://remote-llm.example.com")

    s = Settings(model_backend=ModelBackend.OLLAMA, llm_local_host="https://remote-llm.example.com")
    client = ModelClient(settings=s)
    with pytest.raises(RuntimePolicyError):
        client.preflight()
    assert not called


def test_production_blocks_api_override_and_hybrid_mode_before_request(monkeypatch: pytest.MonkeyPatch) -> None:
    from echotales.pipeline.llm.tasks import Task

    monkeypatch.delenv("ECHOTALES_RUNTIME_PROFILE", raising=False)
    mock_api = _MockFrontierProvider()

    client = ModelClient(settings=Settings(model_backend=ModelBackend.STUB), provider_override=mock_api)
    with pytest.raises(RuntimePolicyError):
        client.complete(Task.READER, "hi", _Out)
    assert mock_api.calls == 0

    router = LLMRouter(settings=Settings(llm_mode=LLMMode.HYBRID), api=mock_api)
    with pytest.raises(RuntimePolicyError):
        router.complete(LLMRequest(stage="test", prompt="hi"), _Out)
    assert mock_api.calls == 0


def test_production_blocks_unknown_tier_and_invalid_track_before_complete(monkeypatch: pytest.MonkeyPatch) -> None:
    from echotales.pipeline.llm.tasks import Task

    monkeypatch.delenv("ECHOTALES_RUNTIME_PROFILE", raising=False)

    class _DefaultTierProvider(LLMProvider):
        def __init__(self) -> None:
            self.calls = 0

        @property
        def model(self) -> str:
            return "default-unknown-tier"

        def complete(self, request: LLMRequest, schema: type[_Out]) -> LLMResult[_Out]:
            self.calls += 1
            return LLMResult(
                value=schema(ok=True),
                model=self.model,
                tier=self.tier,
                prompt_tokens=1,
                completion_tokens=1,
                latency_ms=1,
            )

    provider = _DefaultTierProvider()
    assert provider.tier == "unknown"
    assert provider.track == "A"

    client = ModelClient(settings=Settings(model_backend=ModelBackend.STUB), provider_override=provider)
    with pytest.raises(RuntimePolicyError):
        client.complete(Task.READER, "hi", _Out)
    assert provider.calls == 0

    with pytest.raises(RuntimePolicyError):
        runtime_policy.require_llm_provider_instance(SimpleNamespace(tier="local", track="C", model="x"))
    with pytest.raises(RuntimePolicyError):
        runtime_policy.require_llm_provider_instance(SimpleNamespace(tier="local", track="", model="x"))

    runtime_policy.require_llm_provider_instance(SimpleNamespace(tier="local", track="A", model="x"))
    runtime_policy.require_llm_provider_instance(SimpleNamespace(tier="stub", track="A", model="x"))

    research_client = ModelClient(
        settings=Settings(model_backend=ModelBackend.STUB, runtime_profile="research"),
        provider_override=provider,
    )
    res = research_client.complete(Task.READER, "hi", _Out)
    assert res.value.ok is True
    assert provider.calls == 1


@pytest.mark.parametrize("provider", ["runpod", "gemini", "openrouter", "fal", "replicate"])
def test_production_blocks_hosted_image_providers(provider: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ECHOTALES_RUNTIME_PROFILE", raising=False)
    s = SimpleNamespace(
        runtime_profile="production",
        compute="local-low",
        llm_provider="",
        image_provider=provider,
        model_backend=ModelBackend.STUB,
        preview_scenes=3,
        full_scenes=70,
        low_compute_num_ctx=4096,
        low_compute_director_model="",
        low_compute_min_free_ram_mb=3000,
        local_image_engine="noobai",
    )
    with pytest.raises(RuntimePolicyError):
        compute.policy(s)
    with pytest.raises(RuntimePolicyError):
        render_panels.get_engine(provider)
    with pytest.raises(RuntimePolicyError):
        render_engine.renderer_spec(provider)
    with pytest.raises(RuntimePolicyError):
        render_engine.render_batch([], backend=provider)


@pytest.mark.parametrize("provider", ["elevenlabs", "openai", "azure", "polly"])
def test_production_blocks_hosted_audio_providers(provider: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ECHOTALES_RUNTIME_PROFILE", raising=False)
    with pytest.raises(RuntimePolicyError):
        voice_engine.get_engine(provider)


@pytest.mark.parametrize("provider", ["runpod", "fal", "replicate", "runway", "sora"])
def test_production_blocks_hosted_video_providers(provider: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ECHOTALES_RUNTIME_PROFILE", raising=False)
    with pytest.raises(RuntimePolicyError):
        get_video_engine(provider)
    with pytest.raises(RuntimePolicyError):
        render_motion.get_engine(provider)


def test_production_keeps_stubs_local_cpu_and_size_rules_intact(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ECHOTALES_RUNTIME_PROFILE", raising=False)
    assert voice_engine.get_engine("stub") is not None
    assert voice_engine.get_engine("pocket") is not None
    assert render_panels.get_engine("stub") is not None
    assert get_video_engine("stub") is not None
    assert render_motion.get_engine("stub") is not None
    assert OllamaProvider(model="qwen2.5:7b", host="http://127.0.0.1:11434") is not None

    with pytest.raises(ModelPolicyError):
        check_llm_model("llama3:70b", provider="ollama")


def test_research_mode_permits_mock_clients(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ECHOTALES_RUNTIME_PROFILE", "research")
    mock_api = _MockFrontierProvider()

    from echotales.pipeline.llm.tasks import Task

    client = ModelClient(
        settings=Settings(model_backend=ModelBackend.STUB, runtime_profile="research"),
        provider_override=mock_api,
    )
    res = client.complete(Task.READER, "hi", _Out)
    assert res.value.ok is True
    assert mock_api.calls == 1

    router = LLMRouter(
        settings=Settings(llm_mode=LLMMode.API, runtime_profile="research"),
        api=mock_api,
    )
    res2 = router.complete(LLMRequest(stage="test", prompt="hi"), _Out)
    assert res2.value.ok is True
    assert mock_api.calls == 2


def test_production_blocks_research_bedrock_before_client_call(monkeypatch: pytest.MonkeyPatch) -> None:
    from echotales.research.backends import bedrock as bedrock_backend
    from echotales.research.backends.ledger import FrontierRefused

    monkeypatch.delenv("ECHOTALES_RUNTIME_PROFILE", raising=False)
    monkeypatch.setenv("ECHOTALES_FRONTIER_PAID_OK", "1")
    called = False

    class _FakeBoto:
        def converse(self, **kwargs: object) -> dict:
            nonlocal called
            called = True
            return {}

    with pytest.raises(FrontierRefused, match="ECHOTALES_RUNTIME_PROFILE=research"):
        bedrock_backend.chat(
            [{"role": "user", "content": "hi"}],
            "us.anthropic.claude-sonnet-4-5-20250929-v1:0",
            "litbank",
            100,
            client=_FakeBoto(),
        )
    assert not called
