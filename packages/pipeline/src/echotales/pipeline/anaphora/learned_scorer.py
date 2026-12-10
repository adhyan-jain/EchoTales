"""Phase G (WP13): calibrated structured scorers for (pronoun, candidate Self) proposals.

The shipped scorer is a fixed logistic (`proposal_checker.HybridScorer`). This module adds the two cheaper learned
baselines the replan asks for before any LLM adjudicator is considered: a calibrated logistic and a calibrated gradient
boosted tree (sklearn `HistGradientBoostingClassifier`) over the same features plus a "packet": the competition among
the candidates of one mention, which systems back the candidate, and cannot-link between competitors.

Nothing here writes to the store. A `StructuredScorer` has the same `prob(feats)` interface as `SpeakerModel`, so it can
be passed to `proposal_checker.apply_proposals` unchanged. Off by default: `Settings.learned_pronoun_scorer`.

Why a packet and not raw text: the dev measurement (data/eval/replan/scorer_comparison.json) is on features that exist
for every proposal without a model call; the text cross-encoder is a separate, GPU-gated arm in the comparison script.
"""

from __future__ import annotations

import collections
from collections.abc import Callable, Sequence
from typing import Any

from echotales.core.store import Store

_SOURCES = ("fcoref", "discourse", "booknlp")
SENTENCE_END = ".!?\n\"“”"


def packet_features(
    proposals: Sequence[Any],
    store: Store | None = None,
    novel_id: str = "",
    text_of: Callable[[float], str] | None = None,
) -> list[dict[str, float]]:
    """Extra structured features per proposal, parallel to `proposals`; the proposals themselves are not touched.

    Only unviolated proposals compete (a checker-rejected candidate is never scored). `text_of(chapter)` is optional
    chapter story text for the two surface cues; without it they are 0.
    """
    by_m: dict[str, list[int]] = collections.defaultdict(list)
    for i, p in enumerate(proposals):
        if not p.violations:
            by_m[p.mention.id].append(i)
    out: list[dict[str, float]] = [{} for _ in proposals]
    for i, p in enumerate(proposals):
        srcs = {s.split(":")[0] for s in p.sources}
        f = out[i]
        for s in _SOURCES:
            f["src_" + s] = float(s in srcs)
        f["n_sources"] = float(len(srcs))
        text = text_of(float(p.mention.chapter)) if text_of else ""
        o = p.mention.offset
        before = text[max(0, o - 3):o].rstrip() if text else ""
        f["surf_sentence_start"] = float(bool(text) and (not before or before[-1] in SENTENCE_END))
        f["surf_len_log"] = float(len(p.mention.text)) / 10.0
    for ids in by_m.values():
        n = len(ids)
        recency = sorted(ids, key=lambda k: proposals[k].feats.get("dist_prev_log", 1.0))
        nsrc = {k: out[k]["n_sources"] for k in ids}
        for k in ids:
            others = [j for j in ids if j != k]
            f = out[k]
            f["n_cands"] = float(n)
            f["rank_recency"] = float(recency.index(k))
            f["rank_recency_top"] = float(recency.index(k) == 0)
            f["margin_sources"] = nsrc[k] - max((nsrc[j] for j in others), default=0.0)
            f["cl_with_competitor"] = float(
                sum(1 for j in others if store is not None and store.is_cannot_link(novel_id, proposals[k].self_id, proposals[j].self_id))
            )
    return out


def augment(proposals: Sequence[Any], store: Store | None = None, novel_id: str = "", text_of: Callable[[float], str] | None = None) -> None:
    """Merge the packet into each proposal's `feats` in place, so `apply_proposals` scores the extended vector."""
    for p, extra in zip(proposals, packet_features(proposals, store, novel_id, text_of), strict=True):
        p.feats.update(extra)


class StructuredScorer:
    """`prob(feats)` over a fixed feature list with an sklearn probabilistic estimator (calibrated)."""

    def __init__(self, names: list[str], est: Any, kind: str) -> None:
        self.names, self.est, self.kind = names, est, kind

    def vector(self, feats: dict[str, float]) -> list[float]:
        return [float(feats.get(n, 0.0)) for n in self.names]

    def prob(self, feats: dict[str, float]) -> float:
        return float(self.est.predict_proba([self.vector(feats)])[0, 1])

    def prob_many(self, rows: Sequence[dict[str, float]]) -> list[float]:
        if not rows:
            return []
        return [float(v) for v in self.est.predict_proba([self.vector(r) for r in rows])[:, 1]]


def fit_structured(rows: Sequence[tuple[dict[str, float], int]], kind: str, *, seed: int = 0) -> StructuredScorer:
    """Fit and calibrate. `kind`: `logistic` (standardised L2, sigmoid-calibrated) or `gbdt` (HistGradientBoosting, isotonic).

    Calibration is internal 3-fold, so the estimator never sees its own calibration rows. Depth and iterations are small
    on purpose: the dev set is a few thousand proposals and the first GBDT variants overfit the LitBank documents.
    """
    from sklearn.calibration import CalibratedClassifierCV
    from sklearn.ensemble import HistGradientBoostingClassifier
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    names = sorted({k for f, _y in rows for k in f})
    x = [[float(f.get(n, 0.0)) for n in names] for f, _y in rows]
    y = [int(v) for _f, v in rows]
    if kind == "logistic":
        base = make_pipeline(StandardScaler(), LogisticRegression(C=0.5, max_iter=2000, random_state=seed))
        method = "sigmoid"
    elif kind == "gbdt":
        base = HistGradientBoostingClassifier(max_depth=3, max_iter=120, learning_rate=0.06, min_samples_leaf=25,
                                              l2_regularization=1.0, random_state=seed)
        method = "isotonic" if len(y) >= 1500 else "sigmoid"
    else:
        raise ValueError(f"unknown scorer kind {kind!r}")
    pos = sum(y)
    if pos < 3 or len(y) - pos < 3:  # degenerate fold: an uncalibrated fit still returns probabilities
        return StructuredScorer(names, base.fit(x, y), kind) if 0 < pos < len(y) else _Constant(names, kind, pos / max(1, len(y)))
    cv = min(3, pos, len(y) - pos)
    return StructuredScorer(names, CalibratedClassifierCV(base, method=method, cv=cv).fit(x, y), kind)


class _Constant(StructuredScorer):
    def __init__(self, names: list[str], kind: str, p: float) -> None:
        super().__init__(names, None, kind)
        self.p = p

    def prob(self, feats: dict[str, float]) -> float:
        return self.p

    def prob_many(self, rows: Sequence[dict[str, float]]) -> list[float]:
        return [self.p] * len(rows)
