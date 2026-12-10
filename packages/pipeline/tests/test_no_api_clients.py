"""Owner rule 2026-12-05 (D71): EchoTales runs only local models, at runtime and in every gate.

Why a test and not a convention: the hosted paths (Anthropic, OpenAI-compatible gateways, Gemini, OpenRouter, RunPod,
ElevenLabs) were mock-tested only and sat one env var away from being selected. A grep plus a registry check makes
re-adding one a CI failure instead of a code-review catch.
"""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from echotales.pipeline import compute
from echotales.pipeline.engines import registry

ROOT = Path(__file__).resolve().parents[3]

#: Runtime code only. Tests, docs, the research package (frozen history, never imported by the pipeline) and
#: scripts/diagnostic (dated measurement history) are out of scope by the owner's definition.
RUNTIME_ROOTS = [
    *sorted(p / "src" for p in (ROOT / "packages").iterdir() if p.name != "research" and (p / "src").is_dir()),
    ROOT / "scripts" / "ceiling",
]

CLIENT_IMPORT = re.compile(
    r"^\s*(?:import|from)\s+(anthropic|openai|fal_client|fal|google\.genai|google\.generativeai|runpod|replicate)\b",
    re.M,
)
ENDPOINTS = re.compile(
    r"api\.anthropic\.com|api\.openai\.com|generativelanguage\.googleapis\.com|api\.runpod\.(?:ai|io)|"
    r"openrouter\.ai|fal\.run|fal\.ai|queue\.fal|bytedance|byteplus|volces\.com|seedance|api\.elevenlabs\.io|"
    r"api\.replicate\.com|api\.groq\.com|bedrock",
    re.I,
)


def _runtime_files() -> list[Path]:
    out: list[Path] = []
    for base in RUNTIME_ROOTS:
        for p in base.rglob("*.py"):
            if "__pycache__" in p.parts or p.name.startswith("test_"):
                continue
            out.append(p)
    return out


def test_scan_actually_covers_runtime_code():
    # A scan over zero files passes vacuously; the denominator is part of the claim.
    files = _runtime_files()
    assert len(files) > 100
    assert any(p.name == "compute.py" for p in files)


def test_no_hosted_client_import_or_endpoint_in_runtime_code():
    hits: list[str] = []
    for p in _runtime_files():
        text = p.read_text(encoding="utf-8", errors="replace")
        for rx in (CLIENT_IMPORT, ENDPOINTS):
            for m in rx.finditer(text):
                hits.append(f"{p.relative_to(ROOT)}: {m.group(0).strip()}")
    assert not hits, "hosted client or endpoint reachable from runtime code:\n" + "\n".join(hits)


def test_registry_has_no_hosted_engine():
    hosted = [e.name for e in registry.ENGINES if e.where == "hosted" or e.tier == "cloud"]
    assert hosted == []


def test_cloud_preset_is_not_a_compute_mode():
    assert "cloud" not in compute.MODES
    with pytest.raises(ValueError):
        compute.parse_mode("cloud")
    with pytest.raises(ValueError):
        compute.parse_mode("runpod")


@pytest.mark.parametrize("name", ["anthropic", "openai", "gemini", "runpod", "gateway", "openrouter"])
def test_hosted_providers_are_refused_by_policy(name):
    base = dict(compute="local-low", llm_provider="", image_provider="", model_backend="stub")
    with pytest.raises(ValueError):
        compute.policy(_settings(**{**base, "llm_provider": name}))
    with pytest.raises(ValueError):
        compute.policy(_settings(**{**base, "image_provider": name}))


def test_provider_choices_are_local_or_stub_only():
    assert set(compute.LLM_PROVIDERS) <= {"ollama", "stub"}
    assert set(compute.IMAGE_PROVIDERS) <= {"local", "stub"}


def test_model_client_never_builds_a_non_local_provider():
    from echotales.pipeline.config import ModelBackend

    assert {b.value for b in ModelBackend} <= {"stub", "ollama"}


def _settings(**kw):
    """The attributes `compute.policy` reads, without loading .env (a developer's keys must not change the verdict)."""
    d = dict(
        model_backend=SimpleNamespace(value=kw.pop("model_backend", "stub")),
        preview_scenes=3, full_scenes=70, low_compute_num_ctx=4096, low_compute_director_model="",
        low_compute_min_free_ram_mb=3000, llm_local_num_ctx=4096, render_director_model="",
        local_image_engine="noobai",
    )
    d.update(kw)
    return SimpleNamespace(**d)


def test_bedrock_is_a_banned_endpoint_in_runtime_code_but_boto3_is_not():
    # Track B (research only) lives in packages/research, which is outside RUNTIME_ROOTS; `share.py` keeps boto3 for S3.
    assert ENDPOINTS.search("client = boto3.client('bedrock-runtime')")
    assert not CLIENT_IMPORT.search("import boto3")
