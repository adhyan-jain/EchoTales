"""WP13: Phase G structured scorers and Phase H bounded collective inference (invented names only)."""

from __future__ import annotations

import random

from echotales.core.enums import AliasType, ReferenceMode, SpanType
from echotales.core.models import Mention
from echotales.core.store import Store
from echotales.pipeline.anaphora import collective as col
from echotales.pipeline.anaphora import learned_scorer as ls
from echotales.pipeline.anaphora import proposal_checker as pc
from echotales.pipeline.anaphora.speaker_model import SpeakerModel


def _mention(i: int, text: str, off: int, ch: float = 1.0) -> Mention:
    return Mention(
        id=f"n:{int(ch)}:m{i}", novel_id="n", segment_id="s", chapter=ch, offset=off, text=text,
        alias_type=AliasType.GENERIC_DESCRIPTOR, span_type=SpanType.NARRATION_ACTION, reference_mode=ReferenceMode.PRESENT,
        block_index=0, entity_label="character", end_offset=off + len(text),
    )


def _prop(i: int, text: str, off: int, self_id: str, sources: list[str], dist: float = 0.1) -> pc.Proposal:
    return pc.Proposal(_mention(i, text, off), self_id, {"dist_prev_log": dist}, sources)


def test_packet_competition_features():
    a = _prop(1, "she", 10, "s:ann", ["fcoref:1:0", "discourse:third"], dist=0.1)
    b = _prop(1, "she", 10, "s:bo", ["fcoref:1:1"], dist=0.5)
    c = _prop(2, "I", 50, "s:ann", ["discourse:two_party"])
    f = ls.packet_features([a, b, c])
    assert f[0]["n_cands"] == 2.0 and f[1]["n_cands"] == 2.0 and f[2]["n_cands"] == 1.0
    assert f[0]["rank_recency_top"] == 1.0 and f[1]["rank_recency_top"] == 0.0
    assert f[0]["margin_sources"] == 1.0 and f[1]["margin_sources"] == -1.0
    assert f[0]["src_fcoref"] == 1.0 and f[0]["src_discourse"] == 1.0 and f[2]["src_booknlp"] == 0.0


def test_packet_skips_rejected_candidates_in_competition():
    a = _prop(1, "he", 10, "s:ann", ["fcoref:1:0"])
    b = _prop(1, "he", 10, "s:bo", ["discourse:third"])
    b.violations = ["gender"]
    f = ls.packet_features([a, b])
    assert f[0]["n_cands"] == 1.0


def test_cannot_link_between_competitors_is_counted():
    from echotales.core.enums import TargetKind
    from echotales.core.models import DiscoursePosition, Self

    st = Store(":memory:")
    st.add_novel("n", "N", "n.epub", "generic")
    for sid in ("s:ann", "s:bo"):
        st.add_self(Self(id=sid, novel_id="n", kind=TargetKind.SELF, canonical_label=sid, first_attested_pos=DiscoursePosition(chapter=1)))
    from echotales.core.models import CannotLinkConstraint

    st.add_cannot_link(CannotLinkConstraint(id="c1", novel_id="n", self_a="s:ann", self_b="s:bo", reason="test"))
    a = _prop(1, "she", 10, "s:ann", ["fcoref:1:0"])
    b = _prop(1, "she", 10, "s:bo", ["fcoref:1:1"])
    f = ls.packet_features([a, b], st, "n")
    assert f[0]["cl_with_competitor"] == 1.0


def _toy_rows(n: int = 400, seed: int = 3):
    rnd = random.Random(seed)
    rows = []
    for _ in range(n):
        x = rnd.random()
        y = int(rnd.random() < (0.9 if x > 0.5 else 0.1))
        rows.append(({"x": x, "noise": rnd.random()}, y))
    return rows


def test_structured_scorers_calibrated_and_monotone():
    rows = _toy_rows()
    for kind in ("logistic", "gbdt"):
        sc = ls.fit_structured(rows, kind)
        assert 0.0 <= sc.prob({"x": 0.1, "noise": 0.5}) < sc.prob({"x": 0.9, "noise": 0.5}) <= 1.0
        assert sc.prob({"x": 0.9}) > 0.6 and sc.prob({"x": 0.05}) < 0.4
        assert len(sc.prob_many([{"x": 0.2}, {"x": 0.8}])) == 2


def test_degenerate_fold_returns_constant():
    sc = ls.fit_structured([({"x": 1.0}, 0)] * 10, "logistic")
    assert sc.prob({"x": 5.0}) == 0.0


def test_structured_scorer_plugs_into_apply_proposals_like_speaker_model():
    sm = SpeakerModel(["dist_prev_log"], [0.0], [1.0], [0.0], 0.0)
    assert sm.prob({"dist_prev_log": 1.0}) == 0.5  # the interface a StructuredScorer must match: prob(feats) -> float


def _scored(specs):
    """specs: (mention idx, pronoun, offset, [(self_id, p, sources)]) -> {mention id: [(p, proposal)]}"""
    out = {}
    for i, text, off, cands in specs:
        lst = [(p, _prop(i, text, off, sid, src)) for sid, p, src in cands]
        out[lst[0][1].mention.id] = lst
    return out


def test_independent_chooser_equals_per_mention_rule():
    scored = _scored([(1, "she", 10, [("s:a", 0.8, ["fcoref:1:0"]), ("s:b", 0.3, ["discourse:third"])]),
                      (2, "he", 40, [("s:b", 0.4, ["fcoref:1:1"])])])
    pick = col.make_chooser("independent")(scored, 0.5)
    assert pick["n:1:m1"][1].self_id == "s:a" and pick["n:1:m2"] is None


def test_unresolved_and_new_entity_never_link():
    scored = _scored([(1, "she", 10, [("s:a", 0.2, ["fcoref:1:0"])])])
    for mode in ("independent", "greedy", "beam"):
        assert col.make_chooser(mode)(scored, 0.5)["n:1:m1"] is None
    n = col.build_nodes(scored)[0]
    sc = col.Scorer([n], col.Weights(), 0.5, None, "n")
    assert {col.UNRESOLVED, col.NEW_ENTITY} <= set(sc.options(0))
    assert sc.unary[0][col.NEW_ENTITY] < sc.unary[0][col.UNRESOLVED]


def test_exclusion_factor_separates_first_and_second_person():
    # "I" and "you" 40 characters apart both prefer s:a; "you" has a near-tied alternative s:b.
    scored = _scored([(1, "I", 100, [("s:a", 0.90, ["discourse:two_party"])]),
                      (2, "you", 140, [("s:a", 0.62, ["discourse:two_party"]), ("s:b", 0.58, ["fcoref:1:3"])])])
    ind = col.make_chooser("independent")(scored, 0.5)
    assert ind["n:1:m2"][1].self_id == "s:a"
    for mode in ("greedy", "beam"):
        pick = col.make_chooser(mode, weights=col.Weights(w_exclude=2.0))(scored, 0.5)
        assert pick["n:1:m1"][1].self_id == "s:a" and pick["n:1:m2"][1].self_id == "s:b"


def test_beam_matches_greedy_here_and_never_worse_than_independent():
    scored = _scored([(1, "I", 100, [("s:a", 0.90, ["discourse:x"])]),
                      (2, "you", 140, [("s:a", 0.62, ["discourse:x"]), ("s:b", 0.58, ["fcoref:1:3"])])])
    n = col.build_nodes(scored)
    comps, _alone = col.components(n, col.Weights(), 0.5)
    sc = col.Scorer(comps[0], col.Weights(w_exclude=2.0), 0.5, None, "n")
    ind, gr, bm = col.decode_independent(sc), col.decode_greedy(sc), col.decode_beam(sc)
    assert sc.total(gr) >= sc.total(ind) and sc.total(bm) >= sc.total(ind)


def test_components_are_capped_at_twenty_nodes():
    specs = [(i, "she", 100 + i * 5, [("s:a", 0.55, ["fcoref:1:0"]), ("s:b", 0.52, ["fcoref:1:0"])]) for i in range(1, 46)]
    nodes = col.build_nodes(_scored(specs))
    comps, alone = col.components(nodes, col.Weights(window=2000), 0.5, max_nodes=20)
    assert comps and max(len(c) for c in comps) <= 20 and sum(len(c) for c in comps) + len(alone) == 45


def test_confident_single_candidate_is_decided_alone():
    scored = _scored([(1, "she", 10, [("s:a", 0.99, ["fcoref:1:0"])])])
    comps, alone = col.components(col.build_nodes(scored), col.Weights(), 0.5)
    assert not comps and len(alone) == 1


def test_chain_agreement_counts_once_per_pair_and_cannot_link_penalises():
    scored = _scored([(1, "she", 10, [("s:a", 0.9, ["fcoref:1:7"])]),
                      (2, "her", 30, [("s:a", 0.55, ["fcoref:1:7"]), ("s:b", 0.56, ["fcoref:1:7"])])])
    n = col.build_nodes(scored)
    sc = col.Scorer(n, col.Weights(w_agree=1.0), 0.5, None, "n")
    assert sc.pair(0, 1, "s:a", "s:a") == 1.0 and sc.pair(0, 1, "s:a", "s:b") == -1.0
    assert sc.pair(0, 1, col.UNRESOLVED, "s:a") == 0.0


def test_support_uses_independent_contexts_once_per_segment():
    scored = _scored([(1, "she", 900, [("s:a", 0.6, ["fcoref:1:0"]), ("s:b", 0.6, ["fcoref:1:1"])])])
    ctx = {"s:a": [(1.0, 0), (1.0, 0), (1.0, 1)], "s:b": [(1.0, 0), (1.0, 0)]}  # a: repeated segment counts once
    n = col.build_nodes(scored, name_contexts=lambda _c, sid, _lo, _hi: ctx[sid])[0]
    assert n.support == {"s:a": 2, "s:b": 1}
