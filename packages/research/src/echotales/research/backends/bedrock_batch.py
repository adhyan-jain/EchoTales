"""UNUSED (2026-12-11): batch needs an S3 bucket and a service role the study's AWS user does not have, so on-demand
Converse (`ondemand.py`) is the only paid mode. Kept, tested with fakes, in case the owner grants those rights later.

Bedrock batch inference (CreateModelInvocationJob) and cached on-demand Converse for the factorial study.

Every function here that can bill requires ECHOTALES_FRONTIER_PAID_OK=1 (via `ledger.reserve`) and a passing ledger
reservation, a verified price row, and an allowlisted source id. Clients are injected, so tests use fakes and nothing in
this module touches AWS at import time.

Two rules the experiment depends on:
- A job below the verified minimum record count is refused, never padded. Padding with filler records would change
  what the batch contains; if a small job is needed the caller may merge jobs whose prompts and settings are untouched.
- The record's `modelInput` is exactly the pack's prompt and settings. The submitter never edits a prompt.
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from echotales.research.backends import ledger
from echotales.research.backends.bedrock import check_source
from echotales.research.backends.ledger import FrontierRefused
from echotales.research.backends.pricing import require_verified
from echotales.research.backends.tokens import Counter, LocalEstimate

ROOT = Path(__file__).resolve().parents[6]
VERIFIED_BEDROCK_PATH = ROOT / "data" / "eval" / "arch_factorial" / "verified_bedrock.json"
ANTHROPIC_VERSION = "bedrock-2023-05-31"
TERMINAL = {"Completed", "PartiallyCompleted", "Failed", "Stopped", "Expired"}
CACHE_MIN_PREFIX_TOKENS = 1024


def build_record(record_id: str, *, system: str, messages: list[dict[str, Any]], max_tokens: int,
                 thinking_budget: int | None = None) -> dict[str, Any]:
    """One `{recordId, modelInput}` line in Anthropic Messages format."""
    mi: dict[str, Any] = {"anthropic_version": ANTHROPIC_VERSION, "max_tokens": max_tokens, "messages": messages}
    if system:
        mi["system"] = system
    if thinking_budget:
        if thinking_budget >= max_tokens:
            raise ValueError("thinking budget_tokens must be below max_tokens")
        # Extended thinking requires temperature 1 (API rule), so the ceiling arm is the one place it is not 0.
        mi["thinking"] = {"type": "enabled", "budget_tokens": thinking_budget}
    else:
        mi["temperature"] = 0
    return {"recordId": record_id, "modelInput": mi}


def record_from_pack_row(row: dict[str, Any]) -> dict[str, Any]:
    msgs = row["messages"]
    return build_record(row["id"], system=row.get("system", ""), messages=msgs, max_tokens=row["max_tokens"],
                        thinking_budget=(row.get("thinking") or {}).get("budget_tokens"))


def to_jsonl(records: list[dict[str, Any]]) -> str:
    return "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records)


def min_records(model: str, path: Path | None = None) -> int:
    """Verified per-model minimum; absent means unverified, which blocks submission."""
    p = path or VERIFIED_BEDROCK_PATH
    if not p.exists():
        raise FrontierRefused(f"{p.name} missing: minimum records per batch job is unverified")
    d = json.loads(p.read_text())
    per_model = d.get("models", {}).get(model, {}).get("min_records_per_job")
    top = d.get("min_records_per_job")
    val = per_model if per_model is not None else (top.get("value") if isinstance(top, dict) else None)
    if val is None:
        raise FrontierRefused(f"min_records_per_job for {model} is UNVERIFIED in {p.name}; batch submission is blocked "
                              "until the owner confirms it (Service Quotas)")
    return int(val)


def count_records_tokens(records: list[dict[str, Any]], model: str, counter: Counter | None = None) -> tuple[int, bool]:
    c = counter or LocalEstimate()
    total, est = 0, False
    for r in records:
        mi = r["modelInput"]
        n = c.count(mi["messages"], model, system=mi.get("system", ""))
        total += n.tokens
        est = est or n.estimated
    return total, est


def _bucket_cfg() -> tuple[str, str]:
    bucket = os.environ.get("ECHOTALES_BEDROCK_S3_BUCKET", "")
    role = os.environ.get("ECHOTALES_BEDROCK_ROLE_ARN", "")
    if not bucket or not role:
        raise FrontierRefused("ECHOTALES_BEDROCK_S3_BUCKET and ECHOTALES_BEDROCK_ROLE_ARN are required for batch jobs")
    return bucket, role


def submit_batch(records: list[dict[str, Any]], *, model: str, job_id: str, experiment: str, source_ids: set[str],
                 bedrock: Any, s3: Any, counter: Counter | None = None, minimum_path: Path | None = None) -> dict[str, Any]:
    """Reserve, upload, create. On any failure after the reservation the hold is released and S3 input deleted."""
    ledger.require_paid_ok()
    for sid in sorted(source_ids):
        check_source(sid)
    need = min_records(model, minimum_path)
    if len(records) < need:
        raise FrontierRefused(f"batch job has {len(records)} records, verified minimum for {model} is {need}; "
                              "merge jobs with untouched prompts/settings, never pad")
    price = require_verified(model, "batch")
    bucket, role = _bucket_cfg()
    tin, _ = count_records_tokens(records, model, counter)
    max_tokens = max(r["modelInput"]["max_tokens"] for r in records)
    ledger.reserve(job_id, experiment, model, "batch", price_in=price.usd_per_mtok_in, price_out=price.usd_per_mtok_out,
                   input_tokens=tin, max_tokens=max_tokens, records=len(records))
    key_in = f"arch_factorial/{job_id}/input.jsonl"
    uploaded = False
    try:
        s3.put_object(Bucket=bucket, Key=key_in, Body=to_jsonl(records).encode())
        uploaded = True
        resp = bedrock.create_model_invocation_job(
            jobName=job_id[:63], roleArn=role, modelId=model,
            inputDataConfig={"s3InputDataConfig": {"s3Uri": f"s3://{bucket}/{key_in}"}},
            outputDataConfig={"s3OutputDataConfig": {"s3Uri": f"s3://{bucket}/arch_factorial/{job_id}/out/"}})
    except Exception:
        if uploaded:
            s3.delete_object(Bucket=bucket, Key=key_in)
        ledger.release(job_id)
        raise
    return {"job_id": job_id, "job_arn": resp["jobArn"], "bucket": bucket, "records": len(records), "model": model}


def poll(bedrock: Any, job_arn: str, *, sleep: Callable[[float], None] = time.sleep, interval: float = 60.0,
         max_polls: int = 24 * 60) -> dict[str, Any]:
    for _ in range(max_polls):
        d = bedrock.get_model_invocation_job(jobIdentifier=job_arn)
        if d["status"] in TERMINAL:
            return d
        sleep(interval)
    raise TimeoutError(f"{job_arn} not terminal after {max_polls} polls")


def parse_output_line(line: str) -> dict[str, Any]:
    d = json.loads(line)
    out = d.get("modelOutput") or {}
    usage = out.get("usage", {})
    text = "".join(b.get("text", "") for b in out.get("content", []) if b.get("type") == "text")
    return {"id": d["recordId"], "text": text, "tokens_in": int(usage.get("input_tokens", 0)),
            "tokens_out": int(usage.get("output_tokens", 0)), "error": d.get("error")}


def collect_batch(job: dict[str, Any], *, s3: Any, out_path: Path, delete: bool = True) -> list[dict[str, Any]]:
    """Download output JSONL, write parsed rows, settle the ledger with reported usage, delete S3 objects."""
    bucket, prefix = job["bucket"], f"arch_factorial/{job['job_id']}/"
    keys = [o["Key"] for o in s3.list_objects_v2(Bucket=bucket, Prefix=prefix).get("Contents", [])]
    rows: list[dict[str, Any]] = []
    for k in keys:
        if k.endswith(".jsonl.out"):
            body = s3.get_object(Bucket=bucket, Key=k)["Body"].read().decode()
            rows.extend(parse_output_line(ln) for ln in body.splitlines() if ln.strip())
    price = require_verified(job["model"], "batch")
    ledger.settle(job["job_id"], price_in=price.usd_per_mtok_in, price_out=price.usd_per_mtok_out,
                  tokens_in=sum(r["tokens_in"] for r in rows), tokens_out=sum(r["tokens_out"] for r in rows))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
    if delete:
        for k in keys:
            s3.delete_object(Bucket=bucket, Key=k)
    return rows


def cache_beats_batch(prefix_tokens: int, reuse_k: int, price_in_on_demand: float, price_in_batch: float,
                      write_mult: float = 1.25, read_mult: float = 0.10) -> bool:
    """Per-question input price with a cached prefix vs batch; needs prefix >= 1024 tokens (below that nothing caches)."""
    if prefix_tokens < CACHE_MIN_PREFIX_TOKENS or reuse_k < 2:
        return False
    per_q = (write_mult + read_mult * (reuse_k - 1)) / reuse_k * price_in_on_demand
    return per_q < price_in_batch


def converse_cached(*, model: str, source_id: str, job_id: str, experiment: str, prefix: str, question: str, max_tokens: int,
                    system: str = "", client: Any, counter: Counter | None = None) -> dict[str, Any]:
    """On-demand Converse with a cachePoint after the shared prefix (long-context probe: several questions per prefix)."""
    check_source(source_id)
    ledger.require_paid_ok()
    p_in = require_verified(model, "on_demand")
    p_w = require_verified(model, "cache_write")
    p_r = require_verified(model, "cache_read")
    c = counter or LocalEstimate()
    messages = [{"role": "user", "content": [{"text": prefix}, {"cachePoint": {"type": "default"}}, {"text": question}]}]
    tin = c.count([{"role": "user", "content": prefix + "\n" + question}], model, system=system).tokens
    # Worst case: nothing is read from cache and the whole prefix is written at the dearer write rate.
    ledger.reserve(job_id, experiment, model, "on_demand", price_in=max(p_in.usd_per_mtok_in, p_w.usd_per_mtok_in),
                   price_out=p_in.usd_per_mtok_out, input_tokens=tin, max_tokens=max_tokens, records=1)
    kwargs: dict[str, Any] = {"modelId": model, "messages": messages,
                              "inferenceConfig": {"maxTokens": max_tokens, "temperature": 0}}
    if system:
        kwargs["system"] = [{"text": system}]
    try:
        resp = client.converse(**kwargs)
    except Exception:
        ledger.release(job_id)
        raise
    u = resp.get("usage", {})
    tin_r, tout = int(u.get("inputTokens", 0)), int(u.get("outputTokens", 0))
    cr, cw = int(u.get("cacheReadInputTokens", 0)), int(u.get("cacheWriteInputTokens", 0))
    pre = (tin_r * p_in.usd_per_mtok_in + cr * p_r.usd_per_mtok_in + cw * p_w.usd_per_mtok_in + tout * p_in.usd_per_mtok_out) / 1e6
    ledger.settle(job_id, price_in=p_in.usd_per_mtok_in, price_out=p_in.usd_per_mtok_out, tokens_in=tin_r + cr + cw,
                  tokens_out=tout, pre_tax_override=pre)
    text = "".join(b.get("text", "") for b in resp["output"]["message"]["content"])
    return {"text": text, "tokens_in": tin_r, "cache_read": cr, "cache_write": cw, "tokens_out": tout}
