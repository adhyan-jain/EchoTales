"""QA harnesses key extraction caches by model, but keep the old filename for the default (plan Step 0.5)."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts" / "eval"))
import state_qa_compare as W  # noqa: E402


@pytest.fixture(autouse=True)
def _restore():
    old = (W.BACKEND, W.LLM, W.SOURCE_ID)
    yield
    W.BACKEND, W.LLM, W.SOURCE_ID = old


def _ns(**kw) -> argparse.Namespace:  # type: ignore[no-untyped-def]
    return argparse.Namespace(backend=kw.get("backend", "ollama"), model=kw.get("model", "qwen3:8b"))


def test_default_model_keeps_the_old_cache_filename() -> None:
    W.apply_backend_args(_ns(), "opentom")
    assert W.model_tag() == ""
    assert W.cache_path("dev", "extract_b1").name == "dev_extract_b1.json"


def test_other_models_get_their_own_cache_but_share_embeddings() -> None:
    W.apply_backend_args(_ns(model="qwen3:14b"), "opentom")
    assert W.cache_path("dev", "extract_b1").name == "dev_extract_b1__qwen3-14b.json"
    assert W.cache_path("dev", "embed_a1").name == "dev_embed_a1.json"
    W.apply_backend_args(_ns(backend="bedrock", model="us.anthropic/claude x"), "opentom")
    assert "bedrock" in W.model_tag() and "/" not in W.model_tag() and " " not in W.model_tag()
