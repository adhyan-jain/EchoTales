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


def test_first_party_guard_refuses_marketplace_claude_but_passes_planned_models() -> None:
    import arch_factorial_est as E
    import pytest
    from echotales.research.backends.pricing import PriceUnverified

    E.require_first_party()  # DeepSeek, Qwen3, Grok are AmazonBedrock first-party
    with pytest.raises(PriceUnverified):
        E.require_first_party(("s55",))


def test_row_cost_clamps_output_and_flags_context_overflow() -> None:
    import arch_factorial_est as E

    r = _row("1", max_tokens=29_000)
    tk = {"ds": 1000, "q32": 40_000, "oss": 1000}
    c = E.row_cost("ds", r, tk, lambda _r: 20_000)
    assert c["worst"] == 8192 and c["exp"] == 8192 and c["truncated"] and not c["overflow"]  # DeepSeek max output 8192
    assert E.row_cost("q32", r, tk, lambda _r: 6)["overflow"]  # Qwen3 32K context
    g = E.row_cost("grok", r, tk, lambda _r: 6)
    assert g["exp"] == 6 + E.SPEC["grok"]["rs_exp"] and g["tin"] == int(1000 * 1.15) + 1  # reasoning counted as output, estimated input


def test_e4_scoring_perfect_and_garbage() -> None:
    import arch_factorial_score as S

    doc = "The army bombed the city."
    rec = {"input": doc, "output": {"json_structures": {"Attack": [{"trigger": {"start": 9, "end": 15},
           "arguments": [{"role": "Agent", "start": 0, "end": 8}, {"role": "Patient", "start": 16, "end": 24}]}]}}}
    good = S.score_e4(rec, "0|Agent|The army\n0|Patient|the city")
    assert good["tp"] == 2 and good["fp"] == 0 and good["gold_hit"] == good["gold_scoped"] == 2
    bad = S.score_e4(rec, "0|Patient|The army\n7|Agent|x")  # wrong role, unknown event
    assert bad["tp"] == 0 and bad["fp"] == 2 and bad["gold_hit"] == 0


def test_e3_marked_text_roundtrip_and_pair_parse() -> None:
    import arch_factorial_score as S

    user = "Text:\nHello <m0>Anna</m> met <m1>her</m> today.\n\nOutput one pair per marked mention, in order."
    plain, spans = S.parse_marked(user)
    assert plain == "Hello Anna met her today." and plain[slice(*spans[1])] == "her"
    assert S.answer_pairs("m0:E1 m1:E1 m2:X") == {0: "E1", 1: "E1", 2: "X"}
    u = S.to_units({"item_id": "d", "meta": {}, "messages": [{"content": user}]}, "m0:E1 m1:E1", None)
    assert u == {"d": [(6, 10, "d:E1"), (15, 18, "d:E1")]}
