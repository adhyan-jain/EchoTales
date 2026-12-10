"""Append-only spend ledger for the frontier runs.

Replaces the single-file `spend.json` total: a total cannot say which job reserved money that never settled, and it
cannot hold the worst case of a batch job that is still running. Each line is one event for a `job_id`; state is
derived by folding the file, so a crash between reserve and settle leaves a visible outstanding reservation instead of
a silent undercount. All writers take an fcntl lock around read-check-append, so two processes cannot both pass the
budget check against the same remaining balance.

Money paths need BOTH `ECHOTALES_FRONTIER_PAID_OK=1` and a passing reservation (`reserve`). Neither alone is enough.
"""

from __future__ import annotations

import fcntl
import json
import os
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[6]
LEDGER_PATH = ROOT / "data" / "eval" / "arch_factorial" / "spend_ledger.jsonl"

PAID_ENV = "ECHOTALES_FRONTIER_PAID_OK"
TAX_ENV = "ECHOTALES_FRONTIER_TAX_RATE"
BUDGET_ENV = "ECHOTALES_FRONTIER_BUDGET_USD"
DEFAULT_TAX = 0.18  # placeholder until the owner confirms the real rate
DEFAULT_BUDGET = 15.0
RETRY_SHARE = 0.10  # of the reservation: a failed record is retried, and the retry is billed again
S3_ALLOWANCE_USD = 0.05  # flat per batch job; real S3 cost is under a cent but it is not worth modelling
EVENTS = ("estimated", "reserved", "settled", "released")


class FrontierRefused(RuntimeError):
    """A guard refused the call before any network traffic."""


def require_paid_ok() -> None:
    if os.environ.get(PAID_ENV) != "1":
        raise FrontierRefused(f"{PAID_ENV}=1 is required for any call that can spend money")


def tax_rate() -> float:
    raw = os.environ.get(TAX_ENV, "").strip()
    if not raw:
        return DEFAULT_TAX
    try:
        v = float(raw)
    except ValueError as exc:
        raise FrontierRefused(f"{TAX_ENV}={raw!r} is not a number") from exc
    if v < 0:
        raise FrontierRefused(f"{TAX_ENV} must not be negative")
    return v


def budget_usd() -> float:
    raw = os.environ.get(BUDGET_ENV, "").strip()
    if not raw:
        return DEFAULT_BUDGET
    try:
        v = float(raw)
    except ValueError as exc:
        raise FrontierRefused(f"{BUDGET_ENV}={raw!r} is not a number") from exc
    if v <= 0:
        raise FrontierRefused(f"{BUDGET_ENV} must be positive")
    return v


@contextmanager
def _locked(path: Path) -> Iterator[None]:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path.with_suffix(path.suffix + ".lock"), "w") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lk, fcntl.LOCK_UN)


def read_entries(path: Path | None = None) -> list[dict[str, Any]]:
    p = path or LEDGER_PATH
    if not p.exists():
        return []
    return [json.loads(line) for line in p.read_text().splitlines() if line.strip()]


def _append(entry: dict[str, Any], path: Path) -> None:
    with open(path, "a") as f:
        f.write(json.dumps(entry, sort_keys=True) + "\n")


def _entry(event: str, job_id: str, experiment: str, model: str, mode: str, tin: int, tout: int, pre: float, gross: float,
           **extra: Any) -> dict[str, Any]:
    return {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "event": event, "job_id": job_id, "experiment": experiment,
            "model": model, "mode": mode, "tokens_in": tin, "tokens_out": tout, "usd_pre_tax": round(pre, 6),
            "usd_gross": round(gross, 6), **extra}


def worst_case_pre_tax(price_in: float, price_out: float, input_tokens: int, max_tokens: int, records: int) -> float:
    """Counted input plus every record running to max_tokens: the most a job can bill before tax."""
    return (input_tokens * price_in + max_tokens * records * price_out) / 1e6


def reservation_gross(pre_tax_worst: float, mode: str, *, tax: float | None = None) -> float:
    t = tax_rate() if tax is None else tax
    gross = pre_tax_worst * (1 + t)
    return gross * (1 + RETRY_SHARE) + (S3_ALLOWANCE_USD if mode == "batch" else 0.0)


def state(path: Path | None = None) -> dict[str, Any]:
    """Fold events by job. A job's latest event decides: reserved counts as outstanding, settled as spent."""
    jobs: dict[str, dict[str, Any]] = {}
    for e in read_entries(path):
        if e["event"] == "estimated":
            continue
        jobs[e["job_id"]] = e
    return {"jobs": jobs}


def summary(path: Path | None = None) -> dict[str, float]:
    jobs = state(path)["jobs"]
    settled = sum(j["usd_gross"] for j in jobs.values() if j["event"] == "settled")
    reserved = sum(j["usd_gross"] for j in jobs.values() if j["event"] == "reserved")
    cap = budget_usd()
    return {"settled": round(settled, 6), "reserved": round(reserved, 6), "budget": cap,
            "remaining": round(cap - settled - reserved, 6)}


def log_estimate(job_id: str, experiment: str, model: str, mode: str, tin: int, tout: int, pre: float, gross: float,
                 path: Path | None = None, **extra: Any) -> None:
    p = path or LEDGER_PATH
    with _locked(p):
        _append(_entry("estimated", job_id, experiment, model, mode, tin, tout, pre, gross, **extra), p)


def reserve(job_id: str, experiment: str, model: str, mode: str, *, price_in: float, price_out: float, input_tokens: int,
            max_tokens: int, records: int, path: Path | None = None, **extra: Any) -> float:
    """Hold the worst case against the budget. Raises FrontierRefused, writing nothing, if it does not fit."""
    require_paid_ok()
    p = path or LEDGER_PATH
    pre = worst_case_pre_tax(price_in, price_out, input_tokens, max_tokens, records)
    gross = reservation_gross(pre, mode)
    with _locked(p):
        jobs = state(p)["jobs"]
        if job_id in jobs and jobs[job_id]["event"] in ("reserved", "settled"):
            raise FrontierRefused(f"job {job_id!r} already {jobs[job_id]['event']}")
        s = summary(p)
        if s["settled"] + s["reserved"] + gross > s["budget"] + 1e-9:
            raise FrontierRefused(f"reservation {gross:.4f} + settled {s['settled']:.4f} + reserved {s['reserved']:.4f} "
                                  f"would exceed budget {s['budget']:.2f}")
        _append(_entry("reserved", job_id, experiment, model, mode, input_tokens, max_tokens * records, pre, gross, **extra), p)
    return gross


def settle(job_id: str, *, price_in: float, price_out: float, tokens_in: int, tokens_out: int,
           path: Path | None = None, pre_tax_override: float | None = None) -> float:
    """Replace the reservation with the usage the service reported. Returns gross USD."""
    p = path or LEDGER_PATH
    with _locked(p):
        prev = state(p)["jobs"].get(job_id)
        if not prev or prev["event"] != "reserved":
            raise FrontierRefused(f"job {job_id!r} has no open reservation to settle")
        # Cached calls bill cache reads/writes at their own rates; the caller prices those and passes the total.
        pre = pre_tax_override if pre_tax_override is not None else (tokens_in * price_in + tokens_out * price_out) / 1e6
        gross = pre * (1 + tax_rate()) + (S3_ALLOWANCE_USD if prev["mode"] == "batch" else 0.0)
        _append(_entry("settled", job_id, prev["experiment"], prev["model"], prev["mode"], tokens_in, tokens_out, pre, gross), p)
    return gross


def release(job_id: str, path: Path | None = None) -> None:
    """Free a reservation whose job never billed (refused at submit, failed, cancelled)."""
    p = path or LEDGER_PATH
    with _locked(p):
        prev = state(p)["jobs"].get(job_id)
        if not prev or prev["event"] != "reserved":
            raise FrontierRefused(f"job {job_id!r} has no open reservation to release")
        _append(_entry("released", job_id, prev["experiment"], prev["model"], prev["mode"], 0, 0, 0.0, 0.0), p)
