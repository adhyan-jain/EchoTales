"""Learned quote-speaker attribution: a logistic model over (quote, candidate speaker) features.

Why this exists (replan WP1, `data/eval/replan/oracle_decomposition_dev.json`): handing the discourse
linker a gold speaker alone adds +11.8 LEA F1 on P&P dev, the largest single fixable stage, and the
hand-ordered attribution routes (`verb_adjacent`, `same_paragraph`, `two_party`, `alt_addressee`, ...)
are only 40-90% accurate depending on the route. This module scores *every* plausible candidate
with one set of cues instead of trusting whichever rule fired first, and lets the heuristic's own
pick and route enter as features, so it can only help where the cues disagree with the rules.

Contract: generic (no novel or character names, no gold at inference), past-only (a candidate is a
person mention in the same block before the quote's trailing attribution, or a recent speaker or
addressee), weights are a JSON file of standardised logistic coefficients so a reviewer can read what
the model uses. Fitting lives in `scripts/eval/speaker_train.py` (sklearn is an eval-side dependency,
not a pipeline one); inference here is plain Python.

Decoding is per quote and independent: the previous-turn features read the *heuristic* tables, not
this model's earlier choices, so training and inference see the same feature distribution (no
exposure bias) and a wrong pick cannot colour the next quote through this module.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

WEIGHTS_PATH = Path(__file__).with_name("speaker_model_weights.json")
NEAR_CHARS = 300  # a mention this close before/after the quote counts as "near"
CAND_WINDOW_BEFORE = 1500
CAND_WINDOW_AFTER = 300
TRAIL_CHARS = 140  # same reach as DiscourseConfig.speaker_window_chars: where an attribution clause can sit
TURN_GAP_CHARS = 90
ROUTES = (
    "verb_adjacent",
    "same_paragraph",
    "two_party",
    "alt_addressee",
    "alt_two_back",
    "override",
    "learned",
)
_SENT_STOP = re.compile(r"[.!?]\s|\n")


@dataclass(frozen=True, slots=True)
class PersonMention:
    lo: int
    hi: int
    target_id: str
    surface: str = ""


def _near(positions: list[int], pivot: int, *, before: bool, reach: int) -> int | None:
    """Distance from `pivot` to the closest position on one side within `reach`, else None."""
    best: int | None = None
    for p in positions:
        d = pivot - p if before else p - pivot
        if 0 <= d <= reach and (best is None or d < best):
            best = d
    return best


def candidate_rows(
    text: str,
    quotes: Sequence[tuple[int, int]],
    persons: Sequence[Any],
    speaker: dict[int, str],
    addressee: dict[int, str],
    src: dict[tuple[str, int], str],
    depth: dict[tuple[str, int], int],
    speech_re: re.Pattern[str],
) -> dict[int, list[tuple[str, dict[str, float]]]]:
    """Per quote index: [(candidate Self id, feature dict)]. `persons` need `.lo .hi .target_id` (the linker's `_Person`).

    Only features computable from text already read by the linker and the heuristic tables are used;
    nothing here sees a gold label.
    """
    by_target: dict[str, list[tuple[int, int]]] = {}
    for p in persons:
        if p.target_id:
            by_target.setdefault(p.target_id, []).append((p.lo, p.hi))
    out: dict[int, list[tuple[str, dict[str, float]]]] = {}
    for qi, (qa, qb) in enumerate(quotes):
        nxt = quotes[qi + 1][0] if qi + 1 < len(quotes) else len(text)
        prev_end = quotes[qi - 1][1] if qi else 0
        after_end = min(qb + TRAIL_CHARS, nxt)
        after = text[qb:after_end]
        stop = _SENT_STOP.search(after)
        if stop:
            after_end = qb + stop.end()
            after = after[: stop.end()]
        floor = max(prev_end, qa - TRAIL_CHARS)
        lead = text[floor:qa].rstrip()
        cut = max((m.end() for m in _SENT_STOP.finditer(lead)), default=0)
        lead_win = lead[cut:]
        lead_lo = floor + cut
        v_after = speech_re.search(after)
        v_lead = speech_re.search(lead_win)
        vpos_after = qb + v_after.start() if v_after else None
        vpos_lead = lead_lo + v_lead.start() if v_lead else None
        consecutive = qi > 0 and len(text[prev_end:qa].strip()) <= TURN_GAP_CHARS
        same_par = qi > 0 and "\n" not in text[prev_end:qa]
        cands: set[str] = set()
        for t, spans in by_target.items():
            if any(qa - CAND_WINDOW_BEFORE <= lo and hi <= qb + CAND_WINDOW_AFTER for lo, hi in spans):
                cands.add(t)
        for j in range(max(0, qi - 12), qi):
            for tbl in (speaker, addressee):
                if j in tbl:
                    cands.add(tbl[j])
        if qi in speaker:
            cands.add(speaker[qi])
        # Salience: mentions over the stretch before the quote's end, ranked across candidates.
        counts = {t: sum(1 for lo, _ in sp if lo < qb) for t, sp in by_target.items() if t in cands}
        ranked = sorted(counts.values(), reverse=True)
        quote_text_cands = {
            t for t in cands if any(qa <= lo and hi <= qb for lo, hi in by_target.get(t, ()))
        }
        rows: list[tuple[str, dict[str, float]]] = []
        h_sp = speaker.get(qi)
        h_ad = addressee.get(qi)
        for t in sorted(cands):
            spans = by_target.get(t, [])
            before_pos = [hi for lo, hi in spans if hi <= qa]
            after_pos = [lo for lo, hi in spans if lo >= qb]
            db = _near(before_pos, qa, before=True, reach=600)
            da = _near(after_pos, qb, before=False, reach=600)
            f: dict[str, float] = {}
            f["heur_pick"] = float(h_sp == t)
            if h_sp == t:
                r = src.get(("s", qi), "none")
                f[f"pick_route_{r}"] = 1.0
                f["pick_depth"] = float(min(depth.get(("s", qi), 0), 3))
            f["heur_none_for_quote"] = float(h_sp is None)
            f["near_before_cnt"] = math.log1p(sum(1 for hi in before_pos if qa - hi <= NEAR_CHARS))
            f["near_after_cnt"] = math.log1p(sum(1 for lo in after_pos if lo - qb <= NEAR_CHARS))
            f["dist_before"] = 0.0 if db is None else 1.0 - db / 600
            f["dist_after"] = 0.0 if da is None else 1.0 - da / 600
            f["in_quote"] = float(t in quote_text_cands)
            f["is_heur_addressee"] = float(h_ad == t)
            # Verb-adjacent subject cues: person before / after a speech verb in the trailing and the leading clause.
            for tag, vpos, wlo, whi in (
                ("trail", vpos_after, qb, after_end),
                ("lead", vpos_lead, lead_lo, floor + len(lead)),
            ):
                if vpos is None:
                    continue
                f[f"{tag}_verb_present"] = 1.0
                pre = any(wlo <= lo and hi <= vpos for lo, hi in spans)
                post = any(vpos <= lo < whi for lo, hi in spans)
                f[f"{tag}_subj_before_verb"] = float(pre)
                f[f"{tag}_subj_after_verb"] = float(post)
            ps = speaker.get(qi - 1) if qi else None
            pa = addressee.get(qi - 1) if qi else None
            f["prev_speaker"] = float(ps == t)
            f["prev_addressee"] = float(pa == t)
            f["prev_speaker_consec"] = float(ps == t and consecutive)
            f["prev_addressee_consec"] = float(pa == t and consecutive)
            f["prev_speaker_same_par"] = float(ps == t and same_par)
            sp2 = speaker.get(qi - 2) if qi > 1 else None
            f["two_back_speaker"] = float(sp2 == t)
            f["alt_pos_two_back"] = float(sp2 == t and ps not in (None, t))
            last_spoke = next((qi - j for j in range(qi - 1, -1, -1) if speaker.get(j) == t), None)
            f["turns_since_spoke"] = 0.0 if last_spoke is None else 1.0 - min(last_spoke, 6) / 6
            f["never_spoke_in_block"] = float(last_spoke is None)
            f["salience_log"] = math.log1p(counts.get(t, 0))
            f["salience_top"] = float(bool(ranked) and counts.get(t, 0) == ranked[0] and ranked[0] > 0)
            f["new_paragraph_quote"] = float(not same_par)
            f["n_cands_log"] = math.log(len(cands))
            rows.append((t, f))
        out[qi] = rows
    return out


class SpeakerModel:
    """Standardised logistic coefficients over the named features. Missing features are 0."""

    def __init__(self, names: Sequence[str], mean: Sequence[float], scale: Sequence[float], coef: Sequence[float], intercept: float, meta: dict | None = None):
        self.names = list(names)
        self.mean = list(mean)
        self.scale = [s if s else 1.0 for s in scale]
        self.coef = list(coef)
        self.intercept = float(intercept)
        self.meta = meta or {}
        self._index = {n: i for i, n in enumerate(self.names)}

    @classmethod
    def load(cls, path: Path | str = WEIGHTS_PATH) -> SpeakerModel:
        d = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls(d["features"], d["mean"], d["scale"], d["coef"], d["intercept"], d.get("meta"))

    def to_json(self) -> dict:
        return {
            "features": self.names,
            "mean": self.mean,
            "scale": self.scale,
            "coef": self.coef,
            "intercept": self.intercept,
            "meta": self.meta,
        }

    def vector(self, feats: dict[str, float]) -> list[float]:
        v = [0.0] * len(self.names)
        for k, x in feats.items():
            i = self._index.get(k)
            if i is not None:
                v[i] = x
        return v

    def prob(self, feats: dict[str, float]) -> float:
        z = self.intercept
        for k, x in feats.items():
            i = self._index.get(k)
            if i is not None:
                z += self.coef[i] * (x - self.mean[i]) / self.scale[i]
        # Features absent from `feats` are 0, which standardises to -mean/scale.
        for i, n in enumerate(self.names):
            if n not in feats:
                z += self.coef[i] * (0.0 - self.mean[i]) / self.scale[i]
        return 1.0 / (1.0 + math.exp(-max(-30.0, min(30.0, z))))

    def choose(self, rows: Sequence[tuple[str, dict[str, float]]]) -> tuple[str, float, float] | None:
        """(best candidate, its probability, margin over the runner-up) or None when there are no candidates."""
        if not rows:
            return None
        scored = sorted(((self.prob(f), t) for t, f in rows), key=lambda x: (-x[0], x[1]))
        p, t = scored[0]
        return t, p, p - (scored[1][0] if len(scored) > 1 else 0.0)


class CrossFitModel:
    """Odd/even chapter cross-fit wrapper: the model used on chapter c was fitted without chapter c's parity.

    Dev numbers must never come from a model that saw the chapter it predicts; the linker calls
    `for_chapter` when the configured model has it.
    """

    def __init__(self, odd_trained: SpeakerModel, even_trained: SpeakerModel):
        self._by_parity: dict[int, SpeakerModel] = {1: even_trained, 0: odd_trained}  # predict odd with the even-trained one

    def for_chapter(self, chapter: float) -> SpeakerModel:
        return self._by_parity[int(chapter) % 2]


def resolve_model(model: Any, chapter: float, loader: Callable[[], SpeakerModel] | None = None) -> SpeakerModel | None:
    m = model if model is not None else (loader() if loader else None)
    if m is not None and hasattr(m, "for_chapter"):
        m = m.for_chapter(chapter)
    return m
