"""Token counting for budget estimates.

Two counters behind one `count(messages, model)` interface. `BedrockCountTokens` is exact (the Bedrock CountTokens call
is free) but needs a configured profile, so the estimator falls back to `LocalEstimate`, which is deliberately high: a
tokenizer that is not the model's own undercounts by a few percent, and an undercounted reservation is how a cap gets
broken. Estimated counts are flagged so reports never present them as measured.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

SAFETY_FACTOR = 1.15
CHARS_PER_TOKEN = 3.2  # fallback when tiktoken is absent; English prose is ~4, dense JSON and names are lower


@dataclass(frozen=True, slots=True)
class TokenCount:
    tokens: int
    estimated: bool


class Counter(Protocol):
    def count(self, prompt_messages: list[dict[str, Any]], model: str, *, system: str = "") -> TokenCount: ...


def _flatten(messages: list[dict[str, Any]], system: str) -> str:
    parts = [system] if system else []
    for m in messages:
        c = m["content"]
        parts.append(c if isinstance(c, str) else "".join(b.get("text", "") for b in c))
    return "\n".join(parts)


class LocalEstimate:
    def __init__(self) -> None:
        try:
            import tiktoken

            self._enc: Any = tiktoken.get_encoding("cl100k_base")
        except Exception:  # tiktoken missing, or its vocab file needs a download we must not attempt
            self._enc = None

    def count(self, prompt_messages: list[dict[str, Any]], model: str, *, system: str = "") -> TokenCount:
        text = _flatten(prompt_messages, system)
        raw = len(self._enc.encode(text)) if self._enc is not None else len(text) / CHARS_PER_TOKEN
        # +4 per message approximates role/turn framing the raw text lacks.
        return TokenCount(int((raw + 4 * len(prompt_messages)) * SAFETY_FACTOR) + 1, True)


class BedrockCountTokens:
    """Wraps bedrock-runtime `count_tokens`. Never called in tests; the owner runs it after the free checks."""

    def __init__(self, client: Any) -> None:
        self._client = client

    def count(self, prompt_messages: list[dict[str, Any]], model: str, *, system: str = "") -> TokenCount:
        body: dict[str, Any] = {"messages": [
            {"role": m["role"], "content": [{"text": m["content"]}] if isinstance(m["content"], str) else m["content"]}
            for m in prompt_messages]}
        if system:
            body["system"] = [{"text": system}]
        resp = self._client.count_tokens(modelId=model, input={"converse": body})
        return TokenCount(int(resp["inputTokens"]), False)


def best_counter(client: Any | None = None) -> Counter:
    return BedrockCountTokens(client) if client is not None else LocalEstimate()
