"""Subset determinism and cache-aware costing in scripts/eval/arch_factorial.py, on synthetic rows (no data, no network)."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts" / "eval"))
import arch_factorial as A  # noqa: E402
from echotales.research.backends.tokens import LocalEstimate  # noqa: E402


def _row(i: str, arm: str = "D", **kw):  # type: ignore[no-untyped-def]
    r = {"id": f"{arm}{i}", "task": "e1_chartom", "arm": arm, "item_id": i, "system": "s", "max_tokens": 6, "thinking": None,
         "messages": [{"role": "user", "content": "e" * 5000 + "\n\nQuestion: q"}], "meta": {"stratum": "belief" if int(i) % 2 else "emotion"},
         "evidence": "exposed_test", "optional": False}
    r.update(kw)
    return r


def test_subset_is_deterministic_stratified_and_shared_across_arms() -> None:
    rows = [_row(str(i), a) for i in range(40) for a in ("D", "R")]
    k1, k2 = A.select_items(rows, 0.5, "e1_chartom"), A.select_items(rows, 0.5, "e1_chartom")
    assert k1 == k2 and len(k1) == 20
    sub = A.apply_subset(rows, k1)
    assert {r["item_id"] for r in sub if r["arm"] == "D"} == {r["item_id"] for r in sub if r["arm"] == "R"} == k1
    assert A.select_items(rows, 0.25, "e1_chartom") <= k1 or len(A.select_items(rows, 0.25, "e1_chartom")) == 10


def test_cache_used_only_for_shared_long_prefix() -> None:
    pr = A.Prices(A.S55)
    shared = [_row(str(i), cache_split=5000, cache_group="g") for i in range(3)]
    single = [_row("9", cache_split=5000, cache_group="h")]
    short = [_row(str(i), cache_split=200, cache_group="k") for i in range(3)]
    c = A.cost_rows(shared, pr, LocalEstimate(), 0.18)
    assert c["cached_records"] == 3 and c["mode"] == "on_demand+cache"
    assert A.cost_rows(single, pr, LocalEstimate(), 0.18)["cached_records"] == 0
    assert A.cost_rows(short, pr, LocalEstimate(), 0.18)["cached_records"] == 0
    assert c["gross"] < A.cost_rows([dict(r, cache_group=None) for r in shared], pr, LocalEstimate(), 0.18)["gross"]
