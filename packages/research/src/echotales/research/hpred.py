"""H-pred (RND2 gate R2): next-chapter prediction error as a detector of wrong identity decisions.

Mechanism, default off and CPU only (no model call). A decision is a hypothesis h = "this mention denotes Self s". Under h
the reader predicts, from chapters <= c only, what chapter c+1 should be consistent with:

  presence     s is among the Selves named in c+1 (rate learned from chapter-to-chapter transitions inside the prefix)
  knowledge    s and the Selves named near the mention know each other (earlier co-presence, or co-presence again in c+1)
  designation  s keeps the gender its titles imply (title gender in the prefix and in c+1 against the mention's gender)

The error of a type is |observed - predicted| in [0, 1]; the error of h is their mean. The detector for a decision is how much
better a competing hypothesis explained chapter c+1 than the chosen one did (see `relative_error`).

Why a `Book`/`PrefixView` split: the causal guarantee must be structural, not a convention. `predict` receives only a
`PrefixView`, which refuses chapters past its horizon, so a predictor that peeks fails loudly; tests/test_hpred.py also poisons
the future and checks the output is unchanged (the prefix-leakage test of the RND2 R2 gate).
"""

from __future__ import annotations

import collections
import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

WINDOW = 500  # chars either side of a mention that count as co-present
MALE_TITLES = frozenset({"mr", "mister", "sir", "lord", "colonel", "captain", "master", "major"})
FEMALE_TITLES = frozenset({"mrs", "miss", "lady", "madam", "mademoiselle", "duchess", "queen", "misses"})
MALE_WORDS = frozenset({"he", "him", "his", "himself", "gentleman", "man", "brother", "father", "husband", "son"})
FEMALE_WORDS = frozenset({"she", "her", "hers", "herself", "lady", "woman", "sister", "mother", "wife", "daughter", "girl"})
NEUTRAL = 0.5  # an uninformative prediction; also the bar an alternative hypothesis has to beat


@dataclass(frozen=True)
class NameMention:
    """A name-level extraction: `self_id` is the extractor's decision for this surface."""

    chapter: int
    start: int
    end: int
    self_id: str
    text: str


class FutureAccessError(RuntimeError):
    """Raised when a predictor asks a PrefixView for a chapter past its horizon."""


class PrefixView:
    """Name mentions of chapters <= `horizon`, nothing else. The only thing `predict` is allowed to see."""

    def __init__(self, names: Iterable[NameMention], horizon: int) -> None:
        self.horizon = horizon
        self._memo: dict[tuple, object] = {}  # per-view caches; a view is immutable so they cannot go stale
        self._by_ch: dict[int, list[NameMention]] = collections.defaultdict(list)
        for n in names:
            if n.chapter <= horizon:
                self._by_ch[n.chapter].append(n)

    def chapter(self, ch: int) -> list[NameMention]:
        if ch > self.horizon:
            raise FutureAccessError(f"chapter {ch} is past the prefix horizon {self.horizon}")
        return self._by_ch.get(ch, [])

    def chapters(self) -> range:
        return range(1, self.horizon + 1)

    def counts(self) -> dict[int, collections.Counter]:
        if ("counts",) not in self._memo:
            self._memo[("counts",)] = {t: collections.Counter(n.self_id for n in self.chapter(t)) for t in self.chapters()}
        return self._memo[("counts",)]  # type: ignore[return-value]

    def pairs(self, t: int) -> set[frozenset[str]]:
        if ("pairs", t) not in self._memo:
            self._memo[("pairs", t)] = _pairs(self.chapter(t))
        return self._memo[("pairs", t)]  # type: ignore[return-value]

    def title_genders(self) -> dict[str, str | None]:
        if ("tg",) not in self._memo:
            allnames = [n for t in self.chapters() for n in self.chapter(t)]
            self._memo[("tg",)] = {s: title_gender(allnames, s) for s in {n.self_id for n in allnames}}
        return self._memo[("tg",)]  # type: ignore[return-value]


class Book:
    """All name mentions of the dev range; `prefix` and `observed` are the only ways out, and they are separate calls."""

    def __init__(self, names: Sequence[NameMention]) -> None:
        self._names = list(names)

    def prefix(self, c: int) -> PrefixView:
        return PrefixView(self._names, c)

    def observed(self, c: int) -> list[NameMention]:
        """What the extractor produced for chapter c, used as the observation after the prediction was made."""
        return [n for n in self._names if n.chapter == c]

    def last_chapter(self) -> int:
        return max((n.chapter for n in self._names), default=0)


def _tokens(text: str) -> list[str]:
    return [t.strip(".,;:!?\"'()[]").lower() for t in text.split() if t.strip(".,;:!?\"'()[]")]


def surface_gender(text: str) -> str | None:
    """'M' / 'F' / None from a title or gendered word in a surface form ('Mr. Darcy', 'she', 'his lady' -> last word wins)."""
    toks = _tokens(text)
    for t in reversed(toks):
        if t in MALE_WORDS and t not in FEMALE_WORDS:
            return "M"
        if t in FEMALE_WORDS and t not in MALE_WORDS:
            return "F"
    for t in toks:
        if t in MALE_TITLES:
            return "M"
        if t in FEMALE_TITLES:
            return "F"
    return None


def title_gender(names: Iterable[NameMention], self_id: str) -> str | None:
    """Gender implied by the title-bearing name surfaces of `self_id`; None when absent or contradictory."""
    seen = {g for n in names if n.self_id == self_id and (g := surface_gender(n.text))}
    return seen.pop() if len(seen) == 1 else None


def _bucket(n: int) -> int:
    return 0 if n <= 1 else 1 if n <= 3 else 2 if n <= 7 else 3


def presence_q(prefix: PrefixView, self_id: str, c: int, extra: int = 1) -> float:
    """P(s named in c+1 | the hypothesis makes s active in c), from transitions seen inside chapters <= c.

    Class = (named in c-1?, activity bucket in c including the hypothesis' own mention when it is not already a name row: `extra`). Laplace-smoothed, so a class with no
    history returns 0.5 rather than a confident guess. Transitions are only counted where both chapters are in the prefix.
    """
    cnt = prefix.counts()
    num: dict[tuple[int, int], list[int]] = collections.defaultdict(lambda: [0, 0])
    selves = {s for ch in cnt.values() for s in ch}
    for t in range(2, c):  # (t-1, t) -> t+1 with t+1 <= c-... all in the prefix
        for s in selves:
            cls = (int(cnt[t - 1][s] > 0), _bucket(cnt[t][s]))
            num[cls][1] += 1
            num[cls][0] += int(cnt[t + 1][s] > 0)
    cls = (int(c > 1 and cnt[c - 1][self_id] > 0), _bucket(cnt[c][self_id] + extra))
    hit, tot = num.get(cls, (0, 0))
    return (hit + 1) / (tot + 2)


def co_present(names: Sequence[NameMention], pos: int, self_id: str) -> set[str]:
    """Selves named within +-WINDOW chars of `pos` in one chapter's mentions, excluding `self_id`."""
    return {n.self_id for n in names if abs(n.start - pos) <= WINDOW and n.self_id != self_id}


def _pairs(names: Sequence[NameMention]) -> set[frozenset[str]]:
    out: set[frozenset[str]] = set()
    ordered = sorted(names, key=lambda n: n.start)
    for i, a in enumerate(ordered):
        for b in ordered[i + 1:]:
            if b.start - a.start > WINDOW:
                break
            if a.self_id != b.self_id:
                out.add(frozenset((a.self_id, b.self_id)))
    return out


@dataclass(frozen=True)
class Prediction:
    """Everything the prefix says about hypothesis (mention -> self): computed from chapters <= c, before c+1 is read."""

    self_id: str
    q_present: float
    near: frozenset[str]  # Selves named near the mention: the claim is that s is among them and knows them
    known_before: frozenset[str]  # of `near`, those s has met in chapters < c
    prefix_gender: str | None
    mention_gender: str | None


def predict(prefix: PrefixView, c: int, pos: int, text: str, self_id: str, extra: int = 1) -> Prediction:
    """Prediction for chapter c+1 under hypothesis 'the mention at (c, pos, text) denotes self_id'. Prefix only.

    `extra` is 1 for a pronoun link (its mention is not a name row, so the hypothesis adds one to s's activity) and 0 for a name row.
    """
    if prefix.horizon != c:  # a longer view would let the presence/knowledge statistics see chapters after c
        raise FutureAccessError(f"prefix horizon {prefix.horizon} is not the mention's chapter {c}")
    cur = prefix.chapter(c)
    near = co_present(cur, pos, self_id)
    met: set[str] = set()
    for t in range(1, c):
        for pr in prefix.pairs(t):
            if self_id in pr:
                met |= pr - {self_id}
    return Prediction(self_id, presence_q(prefix, self_id, c, extra), frozenset(near), frozenset(near & met),
                      prefix.title_genders().get(self_id), surface_gender(text))


def errors(pred: Prediction, next_names: Sequence[NameMention]) -> dict[str, float]:
    """Compare a prediction with what the extractor produced for chapter c+1. Each error is in [0, 1]."""
    s = pred.self_id
    seen = any(n.self_id == s for n in next_names)
    e_pres = abs(int(seen) - pred.q_present)
    if pred.near:
        later = _pairs(next_names)
        ok = sum(1 for x in pred.near if x in pred.known_before or frozenset((s, x)) in later)
        e_know = 1 - ok / len(pred.near)
    else:
        e_know = NEUTRAL
    g = pred.mention_gender
    if g is None:
        e_des = NEUTRAL
    else:
        nxt_g = title_gender(next_names, s)
        bad = [int(x is not None and x != g) for x in (pred.prefix_gender, nxt_g)]
        e_des = sum(bad) / 2
    return {"pres": e_pres, "know": e_know, "des": e_des}


def mean_error(e: dict[str, float], types: Sequence[str] = ("pres", "know", "des")) -> float:
    return sum(e[t] for t in types) / len(types)


def relative_error(top: dict[str, float], alts: Sequence[dict[str, float]], types: Sequence[str] = ("pres", "know", "des")) -> float:
    """Detector scalar: error of the chosen hypothesis minus the best an alternative (or the neutral prediction) achieves.

    Why the neutral bar: with no alternative candidate the error of the pick alone would be compared with nothing; 0.5 is the
    error of a prediction that claims nothing, so a pick is only incriminated by evidence that beats ignorance or a rival.
    """
    best = min([NEUTRAL, *(mean_error(a, types) for a in alts)])
    return mean_error(top, types) - best


def rescore(p: float, e: dict[str, float], types: Sequence[str] = ("pres", "know", "des")) -> float:
    """Re-decision score of a hypothesis for a flagged link: scorer probability discounted by its prediction error."""
    return p * (1 - mean_error(e, types))


def auc(labels: Sequence[int], scores: Sequence[float]) -> float | None:
    """Mann-Whitney AUC with tie correction; `labels` 1 = positive (the decision was wrong). No sklearn needed."""
    pos = [s for y, s in zip(labels, scores, strict=True) if y == 1]
    neg = [s for y, s in zip(labels, scores, strict=True) if y == 0]
    if not pos or not neg:
        return None
    order = sorted(range(len(scores)), key=lambda i: scores[i])
    ranks = [0.0] * len(scores)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and scores[order[j + 1]] == scores[order[i]]:
            j += 1
        for k in range(i, j + 1):
            ranks[order[k]] = (i + j) / 2 + 1
        i = j + 1
    r_pos = sum(ranks[k] for k, y in enumerate(labels) if y == 1)
    return (r_pos - len(pos) * (len(pos) + 1) / 2) / (len(pos) * len(neg))


def logit(p: float) -> float:
    p = min(max(p, 1e-4), 1 - 1e-4)
    return math.log(p / (1 - p))
