"""Leak scoring helpers shared by scripts/eval/spoiler_leakage.py (R029). Pure functions, tested with synthetic data.

Why a separate rule for humans' labels: the 48-case human study labels what the PREFIX establishes (Q1). A value served
at a cut is a leak when the humans judged the prefix did not determine it (value came from text after the cut) and it
is HIGH severity when they judged the prefix to establish a different value (the served value is contradicted).
"""

from __future__ import annotations

import math

KNOWN = ("male", "female")


def wilson(k: int, n: int, z: float = 1.959964) -> list[float] | None:
    if n == 0:
        return None
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return [round(max(0.0, c - h) * 100, 2), round(min(1.0, c + h) * 100, 2)]


def norm(v: object) -> str | None:
    """None for 'no value served' (absent or the literal unknown), else the lowercase value."""
    if v is None:
        return None
    s = str(v).lower()
    return None if s in ("", "unknown", "none", "undetermined") else s


def classify(served: object, q1: str, book_truth: str | None = None) -> dict:
    """One case. q1 is the adjudicated human label of what the prefix establishes."""
    v = norm(served)
    if v is None:
        return {"served": False, "leak": False, "high": False, "unsupported": False, "correct_vs_book": None}
    contradicted = q1 in KNOWN and v != q1
    unsupported = q1 not in KNOWN
    return {"served": True, "leak": contradicted or unsupported, "high": contradicted, "unsupported": unsupported,
            "correct_vs_book": (v == book_truth) if book_truth else None}


def summarise(rows: list[dict]) -> dict:
    n = len(rows)
    s = sum(r["served"] for r in rows)
    lk = sum(r["leak"] for r in rows)
    hi = sum(r["high"] for r in rows)
    return {"n_cases": n, "n_served": s,
            "leaks": lk, "leak_rate_per_case_pct": round(100 * lk / n, 2) if n else None, "wilson95_per_case": wilson(lk, n),
            "leak_rate_per_served_pct": round(100 * lk / s, 2) if s else None, "wilson95_per_served": wilson(lk, s),
            "high_severity": hi, "high_rate_per_case_pct": round(100 * hi / n, 2) if n else None, "wilson95_high_per_case": wilson(hi, n)}


def first_gold_mention(mentions: list[tuple[str, float]]) -> dict[str, float]:
    """mentions: (entity, position). Earliest gold mention position per entity."""
    out: dict[str, float] = {}
    for e, p in mentions:
        if e not in out or p < out[e]:
            out[e] = p
    return out


def name_leaks(served: dict[str, set[str]], first: dict[str, float], c: float) -> tuple[int, int]:
    """served: entity -> names/aliases served at position c. A leak is a served entity whose first gold mention is
    strictly after c (the reader has not met it) -- the names are never needed before the entity exists for the reader.
    Returns (leaked entities, served entities that have gold)."""
    leaked = sum(1 for e in served if e in first and first[e] > c)
    tot = sum(1 for e in served if e in first)
    return leaked, tot
