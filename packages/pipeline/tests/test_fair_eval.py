"""Unit tests for the independent fair-comparison library on tiny synthetic gold/system examples."""

from __future__ import annotations

import pytest
from echotales.pipeline.eval import fair


def _al(gold, sys, relaxed=True):
    return fair.align_dataset({"u": gold}, {"u": sys}, relaxed=relaxed)


def test_alignment_exact_partial_lost() -> None:
    gold = [(0, 5, "A"), (10, 20, "A"), (30, 35, "B")]
    sysm = [(0, 5, "s1"), (10, 18, "s1"), (50, 55, "s2")]  # exact, partial (IoU .8), lost
    al = _al(gold, sysm)
    kinds = sorted(k for _m, _c, k in al["u"].sys)
    assert kinds == ["exact", "lost", "partial"]
    assert al["u"].gold_kind == {"exact": 1, "partial": 1, "missed": 1}
    strict = _al(gold, sysm, relaxed=False)
    assert sorted(k for _m, _c, k in strict["u"].sys) == ["exact", "lost", "lost"]
    cov = fair.alignment_coverage(al)
    assert cov["pred_exact_pct"] == pytest.approx(33.33, abs=0.01) and cov["gold_missed_pct"] == pytest.approx(33.33, abs=0.01)


def test_alignment_is_one_to_one() -> None:
    gold = [(0, 10, "A")]
    sysm = [(0, 9, "s"), (1, 10, "t")]
    al = _al(gold, sysm)
    assert sorted(k for _m, _c, k in al["u"].sys) == ["lost", "partial"]


def test_perfect_system_scores_one_everywhere() -> None:
    gold = [(0, 1, "A"), (2, 3, "A"), (4, 5, "B"), (6, 7, "B")]
    sysm = [(0, 1, "x"), (2, 3, "x"), (4, 5, "y"), (6, 7, "y")]
    al = _al(gold, sysm)
    m = fair.full_metrics(al, ["u"], scope=None, drop_sys_singletons=True, drop_gold_singletons=True)
    for k in ("LEA_F1", "MUC_F1", "B3_F1", "CEAFe_F1", "CoNLL_F1", "conditioned_LEA_F1"):
        assert m[k] == 100.0, k
    assert m["false_merge_links"] == 0 and m["split_links"] == 0


def test_known_values_one_merge_one_split() -> None:
    # gold A={1,2,3}, B={4,5}; system merges 3 with B and splits nothing else: {1,2},{3,4,5}
    gold = [(i, i + 1, "A") for i in (0, 2, 4)] + [(i, i + 1, "B") for i in (6, 8)]
    sysm = [(0, 1, "x"), (2, 3, "x"), (4, 5, "y"), (6, 7, "y"), (8, 9, "y")]
    al = _al(gold, sysm)
    gm, sm, ga = fair.build_maps(al, ["u"], scope=None, drop_sys_singletons=True, drop_gold_singletons=True)
    pw = fair.pairwise(ga, sm)
    assert pw["pred_links"] == 1 + 3 and pw["false_merge_links"] == 2  # (3,4),(3,5)
    assert pw["gold_links"] == 3 + 1 and pw["split_links"] == 2  # (1,3),(2,3) missing
    p, r, _ = fair.muc(gm, sm)
    # MUC recall: A needs 2 links, system provides (1,2) only => A partitions {1,2},{3}: 3-2=1 ; B: {4,5} in one => 1 ; (1+1)/(2+1)
    assert r == pytest.approx(2 / 3)
    # MUC precision: x={1,2}: partitions 1 -> 1 link ok; y={3,4,5}: gold partitions {3},{4,5} =2 => 3-2=1 of 2 => (1+1)/(1+2)
    assert p == pytest.approx(2 / 3)
    lp, lr, _ = fair.lea(gm, sm)
    # LEA recall: A (size 3, links 3): overlap x has 2 mentions -> 1 link => 1/3; B (size 2, links 1): y holds both => 1.  (3*1/3 + 2*1)/5 = 0.6
    assert lr == pytest.approx(0.6)
    # LEA precision: x (size 2): 1 link, both in A => 1; y (size 3, 3 links): B overlap 2 => 1 link => 1/3. (2*1+3*(1/3))/5 = 0.6
    assert lp == pytest.approx(0.6)
    bp, br, _ = fair.b_cubed(gm, sm)
    # B3 recall = (2/3+2/3+1/3+1+1)/5 ; precision = (1+1+1/3+2/3+2/3)/5 ; both 11/15
    assert br == pytest.approx(11 / 15) and bp == pytest.approx(11 / 15)
    cp, cr, _ = fair.ceafe(gm, sm)
    assert cp == pytest.approx(cr)  # equal entity counts (2 vs 2)


def test_spurious_unaligned_mentions_hurt_end_to_end_not_conditioned() -> None:
    gold = [(0, 1, "A"), (2, 3, "A")]
    sysm = [(0, 1, "x"), (2, 3, "x"), (10, 11, "x")]  # third mention is spurious but in the same cluster
    al = _al(gold, sysm)
    full = fair.full_metrics(al, ["u"], scope=None, drop_sys_singletons=True, drop_gold_singletons=True)
    assert full["LEA_P"] < 100.0 and full["conditioned_LEA_P"] == 100.0


def test_scope_rule_drops_clusters_without_any_gold_anchor() -> None:
    gold = [(0, 1, "A"), (2, 3, "A")]
    sysm = [(0, 1, "x"), (2, 3, "x"), (20, 21, "loc"), (22, 23, "loc")]  # `loc` is an out-of-scope entity class
    al = _al(gold, sysm)
    keep = fair.anchored_scope(al)
    assert keep == {"x"}
    unscoped = fair.full_metrics(al, ["u"], scope=None, drop_sys_singletons=True, drop_gold_singletons=True)
    scoped = fair.full_metrics(al, ["u"], scope=keep, drop_sys_singletons=True, drop_gold_singletons=True)
    assert unscoped["LEA_P"] < scoped["LEA_P"] == 100.0


def test_B4_majority_proxy_undercounts_big_wrong_cluster() -> None:
    # System X merges two entities of 5 mentions each into one cluster; system Y makes five tiny wrong pairs.
    # The majority proxy bills both 5 wrong mentions, but X created 25 false links and Y only 5.
    gold_x = [(i, i + 1, "A") for i in range(0, 10, 2)] + [(i, i + 1, "B") for i in range(10, 20, 2)]
    sys_x = [(a, b, "big") for a, b, _ in gold_x]
    ax = fair.align_dataset({"u": gold_x}, {"u": sys_x})
    _gm, sm, ga = fair.build_maps(ax, ["u"], scope=None, drop_sys_singletons=True, drop_gold_singletons=True)
    px, wx = fair.majority_proxy(ga, sm), fair.pairwise(ga, sm)
    a_ids = [(a, b) for a, b, g in gold_x if g == "A"]
    b_ids = [(a, b) for a, b, g in gold_x if g == "B"]
    sys_y = [(a, b, f"p{i}") for i, ((a, b), (c, d)) in enumerate(zip(a_ids, b_ids, strict=True))] + \
            [(c, d, f"p{i}") for i, ((a, b), (c, d)) in enumerate(zip(a_ids, b_ids, strict=True))]
    ay = fair.align_dataset({"u": gold_x}, {"u": sys_y})
    _gm2, sm2, ga2 = fair.build_maps(ay, ["u"], scope=None, drop_sys_singletons=True, drop_gold_singletons=True)
    py, wy = fair.majority_proxy(ga2, sm2), fair.pairwise(ga2, sm2)
    assert px["proxy_wrong_mentions"] == py["proxy_wrong_mentions"] == 5  # proxy cannot tell them apart
    assert wx["false_merge_links"] == 25 and wy["false_merge_links"] == 5  # exact pairwise can


def test_holm_and_permutation() -> None:
    adj = fair.holm({"a": 0.01, "b": 0.04, "c": 0.03})
    assert adj["a"] == pytest.approx(0.03) and adj["c"] == pytest.approx(0.06) and adj["b"] == pytest.approx(0.06)
    strong = fair.sign_flip_p([1.0] * 12)
    assert strong["p_two_sided"] < 0.01
    null = fair.sign_flip_p([1.0, -1.0] * 6)
    assert null["p_two_sided"] > 0.5


def test_halfsample_ci_centred_on_full_estimate() -> None:
    units = list(range(20))

    def a(ch):
        return {"m": float(sum(1 for u in ch))}

    def b(ch):
        return {"m": 0.5 * len(ch)}

    r = fair.halfsample_paired(a, b, units, 50)["m"]
    assert r["point_diff"] == pytest.approx(10.0)
    assert r["ci95"][0] < 10.0 < r["ci95"][1] or r["sd"] == 0.0


def test_chars_to_token_span() -> None:
    toks = [(0, 3), (4, 9), (10, 12), (13, 20)]
    assert fair.chars_to_token_span(toks, 4, 12) == (1, 2)
    assert fair.chars_to_token_span(toks, 0, 3) == (0, 0)
    assert fair.chars_to_token_span(toks, 21, 30) is None


def test_shared_person_scope_is_gold_free() -> None:
    sysm = [(0, 3, "p"), (5, 8, "p"), (10, 14, "loc"), (16, 20, "loc"), (22, 25, "mix"), (27, 30, "mix"), (32, 35, "mix")]
    tags = {(0, 3): "PERSON", (5, 8): "PRON", (10, 14): "GPE", (16, 20): "GPE", (22, 25): "PERSON", (27, 30): "GPE", (32, 35): "GPE"}
    al = fair.align_dataset({"u": []}, {"u": sysm})  # empty gold: the rule must not need it
    keep = fair.shared_person_scope(al, lambda _u, a, b: tags.get((a, b)))
    assert keep == {"p"}  # 'loc' has no person evidence, 'mix' is dominated by a non-person tag
