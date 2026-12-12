"""Shared telemetry helper for inter-stage information loss.

Defaults are non-fatal: callers record dropped fields, dropped clauses, silent
fallbacks, or LLM truncation so existing run artifacts preserve what was lost.
Tests can wrap calls in ``strict_loss_checks(must_keep=...)`` (or set
``ECHOTALES_FAIL_ON_MUST_KEEP=1``) to fail loudly when a protected field drops.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Collection, Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

_log = logging.getLogger("echotales.loss_audit")


class MustKeepFieldDroppedError(RuntimeError):
    """Raised under ``strict_loss_checks`` when a must-keep field or clause drops."""


@dataclass(frozen=True, slots=True)
class InterstageLossEvent:
    """Single observed drop, truncation, or fallback between pipeline stages."""

    stage: str
    kind: str
    dropped_fields: tuple[str, ...] = ()
    dropped_clauses: tuple[str, ...] = ()
    reason: str = ""
    context: dict[str, Any] = field(default_factory=dict)


_COLLECTOR: ContextVar[list[InterstageLossEvent] | None] = ContextVar(
    "echotales_loss_collector", default=None
)
_STRICT_MUST_KEEP: ContextVar[frozenset[str] | None] = ContextVar(
    "echotales_strict_must_keep", default=None
)
_STRICT_FAIL_ANY: ContextVar[bool] = ContextVar("echotales_strict_fail_any", default=False)


@contextmanager
def loss_collector() -> Iterator[list[InterstageLossEvent]]:
    """Collect every ``InterstageLossEvent`` emitted inside the with-block."""
    events: list[InterstageLossEvent] = []
    token = _COLLECTOR.set(events)
    try:
        yield events
    finally:
        _COLLECTOR.reset(token)


@contextmanager
def strict_loss_checks(
    must_keep: Collection[str] | None = None,
    *,
    fail_on_any: bool = False,
) -> Iterator[None]:
    """Fail loudly with ``MustKeepFieldDroppedError`` when a guarded drop occurs."""
    existing = _STRICT_MUST_KEEP.get()
    merged = frozenset(must_keep or ()) | (existing or frozenset())
    t_keep = _STRICT_MUST_KEEP.set(merged)
    t_any = _STRICT_FAIL_ANY.set(_STRICT_FAIL_ANY.get() or fail_on_any)
    try:
        yield
    finally:
        _STRICT_FAIL_ANY.reset(t_any)
        _STRICT_MUST_KEEP.reset(t_keep)


def _matches_must_keep(item: str, must_keep: Collection[str]) -> bool:
    """Return True if ``item`` matches any protected field or clause pattern."""
    low = item.strip().lower()
    for pattern in must_keep:
        p = pattern.strip().lower()
        if not p:
            continue
        if low == p or low.endswith(f".{p}") or low.endswith(f":{p}") or p in low:
            return True
    return False


def record_interstage_loss(
    stage: str,
    *,
    dropped_fields: Sequence[str] = (),
    dropped_clauses: Sequence[str] = (),
    reason: str = "",
    kind: str = "dropped_fields",
    context: Mapping[str, Any] | None = None,
    logger: logging.Logger | None = None,
    level: int = logging.WARNING,
) -> InterstageLossEvent | None:
    """Log an inter-stage loss event, collect it if subscribed, and enforce strict checks.

    Returns ``None`` when neither ``dropped_fields`` nor ``dropped_clauses`` nor a
    ``reason`` for truncation/fallback is present.
    """
    fields_t = tuple(str(x) for x in dropped_fields if str(x))
    clauses_t = tuple(str(x) for x in dropped_clauses if str(x))
    if not fields_t and not clauses_t and not reason:
        return None

    event = InterstageLossEvent(
        stage=stage,
        kind=kind,
        dropped_fields=fields_t,
        dropped_clauses=clauses_t,
        reason=reason,
        context=dict(context) if context else {},
    )

    target_log = logger or _log
    target_log.log(
        level,
        "interstage_loss stage=%s kind=%s dropped_fields=%s dropped_clauses=%s reason=%s context=%s",
        stage,
        kind,
        list(fields_t),
        list(clauses_t),
        reason,
        event.context,
    )

    collector = _COLLECTOR.get()
    if collector is not None:
        collector.append(event)

    strict_fields = _STRICT_MUST_KEEP.get()
    fail_any = _STRICT_FAIL_ANY.get() or os.environ.get("ECHOTALES_FAIL_ON_MUST_KEEP") == "1"
    env_fields_raw = os.environ.get("ECHOTALES_MUST_KEEP_FIELDS", "")
    env_fields = frozenset(s.strip() for s in env_fields_raw.split(",") if s.strip())
    guarded = (strict_fields or frozenset()) | env_fields

    if fail_any:
        raise MustKeepFieldDroppedError(
            f"interstage loss in {stage} ({kind}): fields={fields_t} clauses={clauses_t} reason={reason}"
        )
    if guarded:
        hits = [
            item
            for item in (*fields_t, *clauses_t)
            if _matches_must_keep(item, guarded)
        ]
        if hits:
            raise MustKeepFieldDroppedError(
                f"must-keep dropped in {stage} ({kind}): {hits} (reason={reason})"
            )

    return event


__all__ = [
    "InterstageLossEvent",
    "MustKeepFieldDroppedError",
    "loss_collector",
    "record_interstage_loss",
    "strict_loss_checks",
]
