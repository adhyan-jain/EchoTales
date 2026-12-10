"""Pure helpers for scripts/eval/downstream_causal.py (R046/R062/R076): context-error metrics and the error-fix intervention.

The generation context of a scene is a deterministic function of the canonical mention links (cast = the most-mentioned
entities, served names = those entities' aliases). The causal question is therefore a dose-response one: remove a random
fraction X of the canonical-link errors (substituting gold links for them) and measure how much of the context error
disappears (Y). Fixing only some error TYPES shows which kind of canonical error the context actually depends on.
"""

from __future__ import annotations

import random
from collections import Counter

TOP_K = 4  # the cast size of scripts/eval/downstream_conditions.py


def top_k(counts: Counter, k: int = TOP_K) -> set[str]:
    return {e for e, _ in sorted(counts.items(), key=lambda x: (-x[1], x[0]))[:k]}


def cast_errors(sys_cast: set[str], gold_cast: set[str]) -> int:
    """Symmetric difference: wrong people in the cast plus people missing from it."""
    return len(sys_cast ^ gold_cast)


def prf(sys_cast: set[str], gold_cast: set[str]) -> tuple[float | None, float | None]:
    tp = len(sys_cast & gold_cast)
    return (tp / len(sys_cast) if sys_cast else None, tp / len(gold_cast) if gold_cast else None)


def fix_errors(outcomes: list[str], fraction: float, rng: random.Random, kinds: set[str] | None = None) -> list[bool]:
    """Which items an intervention fixes: each item whose outcome is an error ('wrong', 'missing', 'spurious') and in
    `kinds` (None = all error kinds) is fixed with probability `fraction`. 'correct' items are never touched."""
    return [o != "correct" and (kinds is None or o in kinds) and rng.random() < fraction for o in outcomes]


def reduction(base: float, now: float) -> float | None:
    return None if base == 0 else round(100 * (base - now) / base, 2)


def paired_bootstrap(diffs: list[float], draws: int = 2000, seed: int = 7) -> dict:
    """Mean and 95% percentile CI of per-scene paired differences (resampling scenes)."""
    if not diffs:
        return {"mean": None, "ci95": None, "n": 0}
    rng = random.Random(seed)
    n = len(diffs)
    means = sorted(sum(diffs[rng.randrange(n)] for _ in range(n)) / n for _ in range(draws))
    return {"mean": round(sum(diffs) / n, 4), "ci95": [round(means[int(0.025 * draws)], 4), round(means[int(0.975 * draws)], 4)], "n": n}
