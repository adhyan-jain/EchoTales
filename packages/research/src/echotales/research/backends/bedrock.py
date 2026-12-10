"""AWS Bedrock (Converse API) backend for the model x architecture study, Track B.

Lives in `packages/research` on purpose: pipeline runtime code is local-only and `test_no_api_clients.py` fails if a
hosted endpoint appears there. The research runner injects `BedrockProvider` through
`echotales.pipeline.llm.base.register_provider_override`; the QA harnesses call `chat()` directly.

Three guards sit between a prompt and the network, all enforced here rather than by convention:

1. **Source allowlist.** Every request names a `source_id`. Ids not in `data/eval/arch_factorial/frontier_allowlist.json`
   are refused, and RI / LotM / ORV style ids are hard-denied even if someone adds them to the list: copyrighted
   volumes never leave the laptop without a separate owner approval.
2. **Budget.** Refuses to run unless `ECHOTALES_FRONTIER_BUDGET_USD` is set; estimates a call's cost before sending
   and refuses if the cumulative spend in `spend.json` would exceed the cap.
3. **Response cache.** Keyed by (model, prompt, system, params) at temperature 0, so re-scoring is free and a rerun
   reproduces the same answers.

Env: `ECHOTALES_BEDROCK_REGION`, `ECHOTALES_BEDROCK_PROFILE` (both optional, boto3 defaults apply).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from echotales.pipeline.llm.base import (
    LLMProvider,
    LLMRequest,
    LLMResult,
    LLMUnavailable,
    ModelCapabilities,
    SchemaT,
    parse_into,
    schema_instructions,
)

ROOT = Path(__file__).resolve().parents[6]
ARCH_DIR = ROOT / "data" / "eval" / "arch_factorial"
ALLOWLIST_PATH = ARCH_DIR / "frontier_allowlist.json"
SPEND_PATH = ARCH_DIR / "spend.json"
CACHE_DIR = ROOT / "data" / "scratch" / "arch_factorial" / "cache"

BUDGET_ENV = "ECHOTALES_FRONTIER_BUDGET_USD"

#: Denied even when allowlisted. `^ri` is followed by a negative lookahead rather than `\b` because `_` is a word
#: character, so `\b` would let `ri_ch1` through.
DENY = re.compile(r"reverend|insanity|lotm|lord.of.the.mysteries|orv|omniscient|^ri(?![a-z0-9])", re.I)


class FrontierRefused(RuntimeError):
    """A guard refused the call before any network traffic."""


# PLACEHOLDER PRICES, USD per million tokens (input, output). The owner must confirm these against the Bedrock price
# list for their region before a run: the budget guard is only as accurate as this table. Unknown model ids are refused
# rather than priced at zero.
PRICES_USD_PER_MTOK: dict[str, tuple[float, float]] = {
    "us.anthropic.claude-sonnet-4-5-20250929-v1:0": (3.00, 15.00),
    "anthropic.claude-sonnet-4-5-20250929-v1:0": (3.00, 15.00),
    "us.anthropic.claude-haiku-4-5-20251001-v1:0": (1.00, 5.00),
    "qwen.qwen3-32b-v1:0": (0.15, 0.60),
    "qwen.qwen3-235b-a22b-2507-v1:0": (0.22, 0.88),
}

# Context windows per model id (tokens) and the output cap this study uses.
CAPABILITIES: dict[str, ModelCapabilities] = {
    "us.anthropic.claude-sonnet-4-5-20250929-v1:0": ModelCapabilities(200_000, 8192),
    "anthropic.claude-sonnet-4-5-20250929-v1:0": ModelCapabilities(200_000, 8192),
    "us.anthropic.claude-haiku-4-5-20251001-v1:0": ModelCapabilities(200_000, 8192),
    "qwen.qwen3-32b-v1:0": ModelCapabilities(131_072, 8192),
    "qwen.qwen3-235b-a22b-2507-v1:0": ModelCapabilities(131_072, 8192),
}


# ---- guards -------------------------------------------------------------------------------------------------


def check_source(source_id: str) -> None:
    if not source_id or not isinstance(source_id, str):
        raise FrontierRefused("every Bedrock request needs a source_id")
    if DENY.search(source_id):
        raise FrontierRefused(f"source_id {source_id!r} is hard-denied (copyrighted volume; needs separate owner approval)")
    allowed = json.loads(ALLOWLIST_PATH.read_text())["allowed"] if ALLOWLIST_PATH.exists() else []
    if source_id not in allowed:
        raise FrontierRefused(f"source_id {source_id!r} is not in {ALLOWLIST_PATH.name}")


def budget_cap() -> float:
    raw = os.environ.get(BUDGET_ENV, "").strip()
    if not raw:
        raise FrontierRefused(f"{BUDGET_ENV} must be set before any frontier call")
    try:
        cap = float(raw)
    except ValueError as exc:
        raise FrontierRefused(f"{BUDGET_ENV}={raw!r} is not a number") from exc
    if cap <= 0:
        raise FrontierRefused(f"{BUDGET_ENV} must be positive")
    return cap


def price_for(model: str) -> tuple[float, float]:
    if model not in PRICES_USD_PER_MTOK:
        raise FrontierRefused(f"no price known for model {model!r}; add it to PRICES_USD_PER_MTOK")
    return PRICES_USD_PER_MTOK[model]


def count_tokens(text: str) -> int:
    """Pre-call estimate: ~4 chars/token. Conservative for English prose; the real usage is logged after the call."""
    return max(1, (len(text) + 3) // 4)


def estimate_cost(model: str, prompt_tokens: int, max_output_tokens: int) -> float:
    pin, pout = price_for(model)
    return (prompt_tokens * pin + max_output_tokens * pout) / 1e6


def load_spend() -> dict[str, Any]:
    if SPEND_PATH.exists():
        return json.loads(SPEND_PATH.read_text())
    return {"total_usd": 0.0, "calls": []}


def _record_spend(entry: dict[str, Any]) -> None:
    spend = load_spend()
    spend["calls"].append(entry)
    spend["total_usd"] = round(spend["total_usd"] + entry["cost_usd"], 6)
    SPEND_PATH.parent.mkdir(parents=True, exist_ok=True)
    SPEND_PATH.write_text(json.dumps(spend, indent=1))


def estimate(prompts: list[str], model: str, *, system: str = "", max_tokens: int = 512) -> dict[str, Any]:
    """Preflight for an experiment: worst-case cost of `prompts` (uncached ones only) vs remaining budget."""
    cap = budget_cap()
    total_in = total_cost = uncached = 0
    for raw in prompts:
        p = _render([{"role": "user", "content": raw}])  # the same string `chat` keys its cache on
        if _cache_file(model, p, system, max_tokens).exists():
            continue
        uncached += 1
        tokens = count_tokens(p + system)
        total_in += tokens
        total_cost += estimate_cost(model, tokens, max_tokens)
    spent = load_spend()["total_usd"]
    return {
        "calls_uncached": uncached, "input_tokens": total_in, "worst_case_usd": round(total_cost, 4),
        "spent_usd": spent, "cap_usd": cap, "fits": spent + total_cost <= cap,
    }


# ---- cache --------------------------------------------------------------------------------------------------


def _render(messages: list[dict[str, str]]) -> str:
    return "\n".join(f"{m['role']}: {m['content']}" for m in messages)


def _cache_file(model: str, prompt: str, system: str, max_tokens: int) -> Path:
    params = {"temperature": 0, "max_tokens": max_tokens}
    key = hashlib.sha256(json.dumps([model, prompt, system, params], sort_keys=True).encode()).hexdigest()
    return CACHE_DIR / f"{key}.json"


# ---- client -------------------------------------------------------------------------------------------------

_client: Any = None


def _bedrock_client() -> Any:
    global _client
    if _client is None:
        import boto3

        session = boto3.Session(profile_name=os.environ.get("ECHOTALES_BEDROCK_PROFILE") or None)
        _client = session.client("bedrock-runtime", region_name=os.environ.get("ECHOTALES_BEDROCK_REGION") or None)
    return _client


@dataclass(slots=True)
class BedrockReply:
    text: str
    prompt_tokens: int
    completion_tokens: int
    cost_usd: float
    cached: bool
    latency_ms: int = 0


def chat(
    messages: list[dict[str, str]],
    model: str,
    source_id: str,
    max_tokens: int,
    *,
    system: str = "",
    client: Any = None,
) -> BedrockReply:
    """One guarded Converse call. `messages` are `{"role", "content"}` with string content."""
    check_source(source_id)
    cap = budget_cap()
    price_for(model)
    prompt = _render(messages)

    hit = _cache_file(model, prompt, system, max_tokens)
    if hit.exists():
        d = json.loads(hit.read_text())
        return BedrockReply(d["text"], d["prompt_tokens"], d["completion_tokens"], 0.0, True)

    worst = estimate_cost(model, count_tokens(prompt + system), max_tokens)
    spent = load_spend()["total_usd"]
    if spent + worst > cap:
        raise FrontierRefused(f"spend {spent:.4f} + estimate {worst:.4f} would exceed {BUDGET_ENV}={cap}")

    kwargs: dict[str, Any] = {
        "modelId": model,
        "messages": [{"role": m["role"], "content": [{"text": m["content"]}]} for m in messages],
        "inferenceConfig": {"maxTokens": max_tokens, "temperature": 0},
    }
    if system:
        kwargs["system"] = [{"text": system}]
    t0 = time.perf_counter()
    resp = (client or _bedrock_client()).converse(**kwargs)
    latency = int((time.perf_counter() - t0) * 1000)
    text = "".join(b.get("text", "") for b in resp["output"]["message"]["content"])
    usage = resp.get("usage", {})
    tin, tout = int(usage.get("inputTokens", 0)), int(usage.get("outputTokens", 0))
    pin, pout = price_for(model)
    cost = (tin * pin + tout * pout) / 1e6

    _record_spend({"model": model, "source_id": source_id, "input_tokens": tin, "output_tokens": tout,
                   "cost_usd": round(cost, 6), "ts": time.strftime("%Y-%m-%dT%H:%M:%S")})
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    hit.write_text(json.dumps({"text": text, "prompt_tokens": tin, "completion_tokens": tout}))
    return BedrockReply(text, tin, tout, cost, False, latency)


class BedrockProvider(LLMProvider):
    """Track B provider for `register_provider_override`; one `source_id` per instance (set it per experiment)."""

    tier = "api"
    track = "B"

    def __init__(self, model: str, source_id: str, *, client: Any = None) -> None:
        self._model = model
        self.source_id = source_id
        self._client = client
        self.capabilities = CAPABILITIES.get(model)

    @property
    def model(self) -> str:
        return self._model

    def available(self) -> bool:
        return bool(os.environ.get(BUDGET_ENV))

    def complete(self, request: LLMRequest, schema: type[SchemaT]) -> LLMResult[SchemaT]:
        prompt = f"{request.prompt}\n\n{schema_instructions(schema)}"
        try:
            reply = chat([{"role": "user", "content": prompt}], self._model, self.source_id, request.max_tokens,
                         system=request.system, client=self._client)
        except FrontierRefused as exc:
            raise LLMUnavailable(str(exc)) from exc
        return LLMResult(
            value=parse_into(schema, reply.text), model=self._model, tier=self.tier,
            prompt_tokens=reply.prompt_tokens, completion_tokens=reply.completion_tokens, latency_ms=reply.latency_ms,
        )
