"""On-demand Converse runner: the ONLY paid mode for the factorial study.

One pack row in, one answer out. Guards before any network traffic: allowlisted source id, ECHOTALES_FRONTIER_PAID_OK=1,
verified on-demand prices (plus cache prices when a cachePoint is used) and a ledger reservation of the worst case. The
reservation is released on any failure and settled with the usage Bedrock reports, so cache reads and writes are billed at
their own rates in the ledger.

Prompt caching never changes the prompt: the same user text is sent as two blocks with a cachePoint between them
(`cache_split` from the pack), and the caller sends rows that share a prefix consecutively (5 minute TTL, >= 1,024 token
prefix). Answers are cached on disk keyed by the full request so a rerun is free and a crash resumes.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from echotales.research.backends import ledger
from echotales.research.backends.bedrock import check_source
from echotales.research.backends.pricing import require_verified
from echotales.research.backends.tokens import Counter, LocalEstimate

ROOT = Path(__file__).resolve().parents[6]
ANSWER_DIR = ROOT / "data" / "scratch" / "arch_factorial" / "answers"
CACHE_MIN_TOKENS = 1024


def request_key(model: str, row: dict[str, Any]) -> str:
    blob = json.dumps([model, row["system"], row["messages"], effective_max_tokens(model, row), row.get("thinking"), bool(row.get("reasoning_probe"))], sort_keys=True)
    return hashlib.sha256(blob.encode()).hexdigest()[:24]


# Reasoning tokens are generated text billed at the output rate and count against Converse maxTokens, so for models that reason by
# default (Grok 4.7 always, gpt-oss and Qwen3 by default) the answer's max_tokens alone would let reasoning eat the whole cap and truncate
# the answer. The explicit cap sent AND reserved in the ledger is answer max_tokens + this allowance, clamped to the model's output limit.
# Values mirror the estimator's worst-case allowances (scripts/eval/arch_factorial_est.py SPEC); the dedicated reasoning field name per
# model is unverified until the pilot, so maxTokens is the one cap every model enforces.
REASONING_ALLOWANCE = {"global.xai.grok-4.7": 4000, "qwen.qwen3-32b-v1:0": 3000, "openai.gpt-oss-120b-1:0": 3000}
PROBE_ALLOWANCE = 4000  # DeepSeek V3.2 reasoning-enabled probe rows (row["reasoning_probe"])
MODEL_MAX_OUT = {"deepseek.v3.2": 8192, "qwen.qwen3-32b-v1:0": 8192, "openai.gpt-oss-120b-1:0": 16384}


def effective_max_tokens(model: str, row: dict[str, Any]) -> int:
    if "anthropic" in model or row.get("thinking"):
        return int(row["max_tokens"])  # Anthropic budgets thinking inside max_tokens via thinking.budget_tokens
    extra = REASONING_ALLOWANCE.get(model, PROBE_ALLOWANCE if row.get("reasoning_probe") else 0)
    return min(int(row["max_tokens"]) + extra, MODEL_MAX_OUT.get(model, 10**9))


def build_kwargs(model: str, row: dict[str, Any], *, use_cache: bool) -> dict[str, Any]:
    u = row["messages"][0]["content"]
    i = row.get("cache_split")
    blocks: list[dict[str, Any]] = [{"text": u}]
    if use_cache and i:
        blocks = [{"text": u[:i]}, {"cachePoint": {"type": "default"}}, {"text": u[i:]}]
    kw: dict[str, Any] = {"modelId": model, "messages": [{"role": "user", "content": blocks}],
                          "inferenceConfig": {"maxTokens": effective_max_tokens(model, row)}}
    if row.get("system"):
        kw["system"] = [{"text": row["system"]}]
    if row.get("thinking") and "anthropic" in model:
        # Extended thinking requires the default temperature, so none is sent on the ceiling arm; every other arm is 0.
        kw["additionalModelRequestFields"] = {"thinking": row["thinking"]}
    else:
        kw["inferenceConfig"]["temperature"] = 0
    return kw


def run_row(row: dict[str, Any], model: str, client: Any, *, use_cache: bool = False, counter: Counter | None = None,
            answer_dir: Path | None = None) -> dict[str, Any]:
    check_source(row["source_id"])
    ledger.require_paid_ok()
    d = (answer_dir or ANSWER_DIR) / model.replace(":", "_").replace("/", "_")
    d.mkdir(parents=True, exist_ok=True)
    key = request_key(model, row)
    hit = d / f"{key}.json"
    if hit.exists():
        return {**json.loads(hit.read_text()), "cached": True}
    p_in = require_verified(model, "on_demand")
    price_in = p_in.usd_per_mtok_in
    p_r = p_w = None
    if use_cache and row.get("cache_split"):
        p_w, p_r = require_verified(model, "cache_write"), require_verified(model, "cache_read")
        price_in = max(price_in, p_w.usd_per_mtok_in)  # worst case: the whole prefix is written, nothing read
    tin = (counter or LocalEstimate()).count(row["messages"], model, system=row.get("system", "")).tokens
    job = f"od-{key}"
    ledger.reserve(job, row["task"], model, "on_demand", price_in=price_in, price_out=p_in.usd_per_mtok_out, input_tokens=tin,
                   max_tokens=effective_max_tokens(model, row), records=1)
    try:
        resp = client.converse(**build_kwargs(model, row, use_cache=use_cache))
    except Exception:
        ledger.release(job)
        raise
    u = resp.get("usage", {})
    tin_r, tout = int(u.get("inputTokens", 0)), int(u.get("outputTokens", 0))
    cr, cw = int(u.get("cacheReadInputTokens", 0)), int(u.get("cacheWriteInputTokens", 0))
    pre = (tin_r * p_in.usd_per_mtok_in + tout * p_in.usd_per_mtok_out) / 1e6
    if p_r and p_w:
        pre += (cr * p_r.usd_per_mtok_in + cw * p_w.usd_per_mtok_in) / 1e6
    gross = ledger.settle(job, price_in=p_in.usd_per_mtok_in, price_out=p_in.usd_per_mtok_out, tokens_in=tin_r + cr + cw,
                          tokens_out=tout, pre_tax_override=pre)
    text = "".join(b["text"] for b in resp["output"]["message"]["content"] if "text" in b)  # reasoning blocks have no "text"
    out = {"id": row["id"], "text": text, "tokens_in": tin_r, "cache_read": cr, "cache_write": cw, "tokens_out": tout,
           "usd_gross": round(gross, 6), "model": model, "stop_reason": resp.get("stopReason")}
    hit.write_text(json.dumps(out))
    return {**out, "cached": False}
