"""Three-way decision gate via conformal prediction (docs/design/plans.md Section 6 Phase 6, step 4).

The gate returns LINK / NEW / **DEFER**. The third option is the important one:
without it, every ambiguous mention forces a guess, and a wrong guess made at
chapter 40 poisons every later decision about that entity. Deferring costs one
unresolved mention and buys the chance to decide correctly at chapter 90 with
more evidence.

**Conformal prediction** is used rather than a hand-picked threshold because it
gives a distribution-free coverage guarantee: calibrate on held-out scores and
at most alpha of auto-linked decisions are wrong, with no assumption about the
score distribution being well-behaved. With alpha = 0.05, "at most 5% of
automatic links are errors" is a claim the calibration procedure actually
supports.

Until calibration data exists the gate falls back to conservative fixed
thresholds. That fallback is deliberately cautious -- an uncalibrated gate
should defer too much rather than link too much, because the deferred queue is
recoverable and a false merge is not.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from echotales.core.enums import Decision, ResolutionMethod
from echotales.core.models import Candidate, MentionCandidateRecord
from echotales.pipeline.config import get_settings

#: Uncalibrated fallbacks. Wide DEFER band on purpose.
FALLBACK_LINK_THRESHOLD = 0.80
FALLBACK_NEW_THRESHOLD = 0.35


def _link_fallback() -> float:
    """`Settings.resolve_link_threshold` (default = FALLBACK_LINK_THRESHOLD), read at call time for the gate ablation."""
    return get_settings().resolve_link_threshold


def _new_fallback() -> float:
    return get_settings().resolve_new_threshold


@dataclass(frozen=True, slots=True)
class GateDecision:
    """What the gate decided, and which rung of the ladder decided it.

    `method` is the honest answer to "how was this settled", and it exists
    because the previous 3-tuple had no room for it: `runner.py` hardcoded
    `ResolutionMethod.SCORED` at both `_apply_link` call sites, so
    `ResolveReport.by_method` reported 100% SCORED on every run by
    construction -- including for the gazetteer hits that carry essentially
    every real link and never reach the scorer at all. That made the
    project's "% resolved by gazetteer vs declaration vs scorer" claim
    unmeasurable from its own output (EVOLUTION 4.77).

    `SCORED` is the right default: every path that reaches the scorer, and
    every NEW-entity path, genuinely went through it or through no candidate
    at all.
    """

    decision: Decision
    candidate: Candidate | None
    rationale: str
    method: ResolutionMethod = ResolutionMethod.SCORED


@dataclass(slots=True)
class ConformalGate:
    """Calibrated three-way gate.

    `link_threshold` is the score above which a link is made automatically;
    `new_threshold` the score below which the mention is treated as a new
    entity. Between them is the deferred zone.
    """

    alpha: float = 0.05
    link_threshold: float = field(default_factory=_link_fallback)
    new_threshold: float = field(default_factory=_new_fallback)
    calibrated: bool = False
    #: Nonconformity scores from calibration, retained for auditing.
    calibration_size: int = 0
    #: Hard pre-filter gates to switch off, for ablation only (see
    #: `score.PREFILTER_GATES`). Empty on every production path. Lives on the
    #: gate rather than being passed per call because an ablation condition
    #: holds for a whole run, and a per-call parameter would have to be
    #: threaded through `resolve_group` and `retry_deferred` identically.
    disabled_prefilters: frozenset[str] = frozenset()

    def calibrate(
        self,
        examples: list[tuple[float, bool]],
        *,
        alpha: float | None = None,
    ) -> ConformalGate:
        """Set thresholds from held-out (probability, is_correct) pairs.

        The link threshold is the (1-alpha) quantile of the probabilities
        assigned to *incorrect* pairs: linking only above it means at most
        alpha of the incorrect population could have slipped through.

        The new threshold is the alpha quantile over *correct* pairs, so
        declaring NEW below it rarely discards a genuine match.
        """
        if not examples:
            return self
        a = alpha if alpha is not None else self.alpha

        incorrect = sorted((p for p, ok in examples if not ok), reverse=True)
        correct = sorted(p for p, ok in examples if ok)

        if incorrect:
            index = min(int(a * len(incorrect)), len(incorrect) - 1)
            # No 0.5 floor. `ScoringModel.probability` is a logistic over
            # hand-set weights with a large negative bias -- its output is a
            # *score*, not a calibrated likelihood, so reading 0.5 as "even
            # odds" is a category error. Measured on RI vol 1 against
            # confirmed gold, the scorer's entire observed range is
            # 0.049-0.349: a 0.5 floor sits above every value it can produce,
            # which made calibration a no-op and left `FALLBACK_LINK_THRESHOLD`
            # (0.80) in force. That is Section 4.1's blocker, and this floor was the
            # mechanism.
            #
            # The separation itself is real and the reason this is safe:
            # correct pairs sit at median 0.217 (min 0.169), incorrect at
            # median 0.061 (p90 0.161). The conformal quantile lands in the
            # gap between them, which is the whole point of calibrating
            # rather than picking a number.
            self.link_threshold = incorrect[index]
        if correct:
            index = min(int(a * len(correct)), len(correct) - 1)
            self.new_threshold = min(correct[index], self.link_threshold - 0.05)

        # A degenerate calibration set can invert the band; fall back rather
        # than emit a gate that links everything.
        if self.new_threshold >= self.link_threshold:
            self.link_threshold = _link_fallback()
            self.new_threshold = _new_fallback()
            self.calibrated = False
            return self

        self.alpha = a
        self.calibrated = True
        self.calibration_size = len(examples)
        return self

    def decide(
        self,
        candidates: list[Candidate],
        *,
        blocked_target_ids: frozenset[str] = frozenset(),
    ) -> GateDecision:
        """Choose between linking to the best candidate, creating, or deferring.

        Hard pre-filters run first. A blocked candidate is removed from
        consideration entirely rather than being outvoted, and a
        declaration/exact-alias match links immediately without scoring.

        Returns a `GateDecision` rather than a bare tuple since 2026-09-23:
        the pre-filter already knew which rung of the ladder settled the case
        and that fact was being flattened into `rationale` and then discarded,
        so every link in the database claimed to be `SCORED` (EVOLUTION 4.77).
        """
        from echotales.pipeline.resolve.score import PrefilterVerdict, prefilter

        if not candidates:
            return GateDecision(Decision.NEW, None, "no candidates retrieved")

        allowed: list[Candidate] = []
        for candidate in candidates:
            result = prefilter(
                candidate.evidence,
                disabled_prefilters=self.disabled_prefilters,
                hard_cannot_link=candidate.target_id in blocked_target_ids,
            )
            if result.verdict is PrefilterVerdict.FORCE_LINK:
                candidate.probability = max(candidate.probability, result.confidence)
                return GateDecision(
                    Decision.LINK, candidate, result.reason, method=result.method
                )
            if result.verdict is PrefilterVerdict.BLOCK:
                continue
            allowed.append(candidate)

        if not allowed:
            return GateDecision(Decision.NEW, None, "every candidate blocked by a hard filter")

        candidates = allowed
        best = max(candidates, key=lambda c: c.probability)

        if best.probability >= self.link_threshold:
            # A near-tie between two candidates is not a confident link, even
            # when both score highly: picking one arbitrarily is exactly the
            # false merge the deferred queue exists to avoid.
            runner_up = sorted((c.probability for c in candidates), reverse=True)
            if len(runner_up) > 1 and runner_up[0] - runner_up[1] < 0.05:
                return GateDecision(
                    Decision.DEFER,
                    best,
                    f"top two candidates within {runner_up[0] - runner_up[1]:.3f}",
                )
            return GateDecision(
                Decision.LINK, best, f"p={best.probability:.3f} >= {self.link_threshold:.3f}"
            )

        if best.probability <= self.new_threshold:
            return GateDecision(
                Decision.NEW, None, f"p={best.probability:.3f} <= {self.new_threshold:.3f}"
            )

        return GateDecision(Decision.DEFER, best, f"p={best.probability:.3f} in deferred band")

    def save(self, path: Path | str) -> None:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text(
            json.dumps(
                {
                    "alpha": self.alpha,
                    "link_threshold": self.link_threshold,
                    "new_threshold": self.new_threshold,
                    "calibrated": self.calibrated,
                    "calibration_size": self.calibration_size,
                },
                indent=2,
            ),
            encoding="utf-8",
        )

    @classmethod
    def load(cls, path: Path | str) -> ConformalGate:
        p = Path(path)
        if not p.exists():
            return cls()
        data = json.loads(p.read_text(encoding="utf-8"))
        return cls(
            alpha=data.get("alpha", 0.05),
            link_threshold=data.get("link_threshold", _link_fallback()),
            new_threshold=data.get("new_threshold", _new_fallback()),
            calibrated=data.get("calibrated", False),
            calibration_size=data.get("calibration_size", 0),
        )


@dataclass(slots=True)
class DeferredCase:
    """A mention group held for re-resolution.

    Kept with its candidates so the retry can compare what changed rather than
    recomputing from scratch, and with `attempts` so a case that never becomes
    decidable is eventually escalated instead of looping forever.
    """

    group_id: str
    chapter: float
    surface: str
    context: str
    candidates: list[Candidate] = field(default_factory=list)
    reason: str = ""
    attempts: int = 0
    #: What the LLM adjudicator said when it also could not decide; shown to the reviewer.
    adjudication: str = ""
    block_index: int = 0
    offset: int = 0
    mention_type: str = "unknown"


class DeferredQueue:
    """Holds undecided cases for later re-resolution (step 6).

    The queue is what turns a hard decision at chapter 40 into an easy one at
    chapter 90: by then the gazetteer has grown, the entity profiles carry more
    context, and a reveal may have happened. When backed by `store`, persists
    `MentionCandidateRecord` probabilities in `deferred_mention_candidate`.
    """

    def __init__(
        self,
        max_attempts: int = 3,
        *,
        store: object | None = None,
        novel_id: str = "",
    ) -> None:
        self._cases: dict[tuple[float, str], DeferredCase] = {}
        self.max_attempts = max_attempts
        self._store = store
        self._novel_id = novel_id

    def _mention_key(self, case: DeferredCase) -> str:
        return f"{self._novel_id}:{case.chapter:g}:{case.group_id}"

    def add(self, case: DeferredCase) -> None:
        # Keyed by chapter too: local group ids ("g19") restart in every chapter, and keying on the id alone let
        # a later chapter silently overwrite an earlier deferred case (3 of 13 on Lord of the Mysteries).
        self._cases[(case.chapter, case.group_id)] = case
        upsert = getattr(self._store, "upsert_deferred_candidate", None)
        if upsert is not None and self._novel_id:
            cand_payload = [
                {
                    "entity_id": c.target_id,
                    "label": c.label,
                    "probability": round(float(c.probability), 4),
                }
                for c in case.candidates
            ]
            max_prob = max((float(c.probability) for c in case.candidates), default=0.0)
            upsert(
                MentionCandidateRecord(
                    mention_id=self._mention_key(case),
                    novel_id=self._novel_id,
                    chapter=case.chapter,
                    block_index=case.block_index,
                    offset=case.offset,
                    surface=case.surface,
                    mention_type=case.mention_type,
                    candidates=cand_payload,
                    unresolved_probability=round(max(0.0, 1.0 - max_prob), 4),
                    context={"snippet": case.context[:160], "reason": case.reason},
                    status="provisional",
                )
            )

    def pop_ready(self) -> list[DeferredCase]:
        """Take every case still worth retrying."""
        ready = [c for c in self._cases.values() if c.attempts < self.max_attempts]
        for case in ready:
            case.attempts += 1
        return ready

    def exhausted(self) -> list[DeferredCase]:
        """Cases that have run out of retries and need escalation."""
        return [c for c in self._cases.values() if c.attempts >= self.max_attempts]

    def cases(self) -> list[DeferredCase]:
        return list(self._cases.values())

    def remove(
        self,
        case: DeferredCase,
        *,
        resolved_target_id: str | None = None,
        status: str = "resolved",
    ) -> None:
        self._cases.pop((case.chapter, case.group_id), None)
        resolve_fn = getattr(self._store, "resolve_deferred_candidate", None)
        if resolve_fn is not None and self._novel_id:
            resolve_fn(self._mention_key(case), resolved_target_id, status=status)

    def __len__(self) -> int:
        return len(self._cases)
