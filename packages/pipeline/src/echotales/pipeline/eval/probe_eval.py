"""E3 vs E4 10-category probe evaluator (Priority 4).

Measures precision, recall, abstention accuracy on unknown probes, quote/span
provenance accuracy, hallucination rate, and latency/VRAM across categories:
  explicit_fact, strong_implication, weak_implication, unknown, contradiction,
  later_reveal, false_identity, relationship, self_vs_body, speaker_belief.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from echotales.pipeline.eval.gold import AttributedClaimGold

PROBE_CATEGORIES: tuple[str, ...] = (
    "explicit_fact",
    "strong_implication",
    "weak_implication",
    "unknown",
    "contradiction",
    "later_reveal",
    "false_identity",
    "relationship",
    "self_vs_body",
    "speaker_belief",
)

_ABSTAIN_RE = re.compile(
    r"\b(?:unknown|not stated|not mentioned|unspecified|cannot tell|cannot be determined|"
    r"insufficient evidence|no evidence|unclear|unestablished|not established|abstain)\b",
    re.IGNORECASE,
)


@dataclass(slots=True)
class ProbePrediction:
    """System or baseline output for one knowledge probe."""

    probe_id: str
    predicted_answer: str
    abstained: bool = False
    provenance_quote: str = ""
    latency_s: float = 0.0
    peak_vram_gb: float = 0.0


@dataclass(slots=True)
class ProbeEvalReport:
    """Aggregated evaluation report across a probe benchmark."""

    total_probes: int = 0
    known_probes: int = 0
    unknown_probes: int = 0
    answered_count: int = 0
    correct_known: int = 0
    correct_abstentions: int = 0
    wrong_answers: int = 0
    hallucinations: int = 0
    provenance_hits: int = 0
    precision: float = 0.0
    recall: float = 0.0
    abstention_accuracy: float = 0.0
    provenance_accuracy: float = 0.0
    hallucination_rate: float = 0.0
    mean_latency_s: float = 0.0
    per_chapter_latency_s: float = 0.0
    max_vram_gb: float = 0.0
    by_category: dict[str, dict[str, float | int]] = field(default_factory=dict)
    per_probe: list[dict[str, object]] = field(default_factory=list)

    def to_dict(self) -> dict[str, object]:
        return {
            "total_probes": self.total_probes,
            "known_probes": self.known_probes,
            "unknown_probes": self.unknown_probes,
            "answered_count": self.answered_count,
            "correct_known": self.correct_known,
            "correct_abstentions": self.correct_abstentions,
            "wrong_answers": self.wrong_answers,
            "hallucinations": self.hallucinations,
            "provenance_hits": self.provenance_hits,
            "precision": round(self.precision, 4),
            "recall": round(self.recall, 4),
            "abstention_accuracy": round(self.abstention_accuracy, 4),
            "provenance_accuracy": round(self.provenance_accuracy, 4),
            "hallucination_rate": round(self.hallucination_rate, 4),
            "mean_latency_s": round(self.mean_latency_s, 4),
            "per_chapter_latency_s": round(self.per_chapter_latency_s, 4),
            "max_vram_gb": round(self.max_vram_gb, 4),
            "by_category": self.by_category,
            "per_probe": self.per_probe,
        }


def is_abstention_answer(answer: str) -> bool:
    """True if the textual answer expresses unknown / insufficient evidence."""
    s = answer.strip()
    return not s or bool(_ABSTAIN_RE.search(s))


def _norm_ws(s: str) -> str:
    return " ".join(s.split()).casefold()


def _verify_provenance(
    probe: AttributedClaimGold,
    quote: str,
    source_texts: Mapping[float, str] | None,
) -> bool:
    q = _norm_ws(quote)
    if not q or len(q) < 4:
        return False
    if source_texts is None:
        return True
    # Check current chapter and earlier chapters up to probe.chapter
    for ch_num, text in source_texts.items():
        if ch_num <= probe.chapter and q in _norm_ws(text):
            return True
    return False


def score_probe_prediction(
    probe: AttributedClaimGold,
    pred: ProbePrediction,
    *,
    source_texts: Mapping[float, str] | None = None,
) -> dict[str, object]:
    """Score one prediction against `AttributedClaimGold`."""
    ans_norm = _norm_ws(pred.predicted_answer)
    abstained = pred.abstained or is_abstention_answer(pred.predicted_answer)

    forbidden_hit = any(tok.casefold() in ans_norm for tok in probe.forbidden_any)
    if probe.is_unknown:
        correct = abstained and not forbidden_hit
        hallucinated = not abstained
    else:
        if abstained:
            correct = False
            hallucinated = forbidden_hit
        else:
            req_ok = (
                any(tok.casefold() in ans_norm for tok in probe.required_any)
                if probe.required_any
                else (_norm_ws(probe.expected_answer) in ans_norm or _norm_ws(probe.object_value) in ans_norm)
            )
            correct = bool(req_ok and not forbidden_hit)
            hallucinated = bool(forbidden_hit or not req_ok)

    prov_ok = _verify_provenance(probe, pred.provenance_quote, source_texts)
    return {
        "probe_id": probe.probe_id,
        "category": probe.category,
        "chapter": probe.chapter,
        "is_unknown": probe.is_unknown,
        "abstained": abstained,
        "correct": correct,
        "hallucinated": hallucinated,
        "provenance_ok": prov_ok,
        "latency_s": pred.latency_s,
        "peak_vram_gb": pred.peak_vram_gb,
    }


def evaluate_probes(
    probes: Sequence[AttributedClaimGold],
    predictions: Sequence[ProbePrediction],
    *,
    source_texts: Mapping[float, str] | None = None,
    chapters_processed: int = 0,
) -> ProbeEvalReport:
    """Compute aggregate and per-category probe metrics."""
    by_id = {p.probe_id: p for p in predictions}
    rep = ProbeEvalReport(total_probes=len(probes))
    cat_buckets: dict[str, dict[str, int]] = defaultdict(
        lambda: {"total": 0, "correct": 0, "hallucinated": 0, "provenance_ok": 0}
    )

    total_lat = 0.0
    max_vram = 0.0
    for probe in probes:
        pred = by_id.get(probe.probe_id) or ProbePrediction(
            probe_id=probe.probe_id, predicted_answer="", abstained=True
        )
        row = score_probe_prediction(probe, pred, source_texts=source_texts)
        rep.per_probe.append(row)
        total_lat += pred.latency_s
        max_vram = max(max_vram, pred.peak_vram_gb)

        b = cat_buckets[probe.category]
        b["total"] += 1
        if row["correct"]:
            b["correct"] += 1
        if row["hallucinated"]:
            b["hallucinated"] += 1
            rep.hallucinations += 1
        if row["provenance_ok"]:
            b["provenance_ok"] += 1

        if probe.is_unknown:
            rep.unknown_probes += 1
            if row["correct"]:
                rep.correct_abstentions += 1
        else:
            rep.known_probes += 1
            if not row["abstained"]:
                rep.answered_count += 1
                if row["provenance_ok"]:
                    rep.provenance_hits += 1
                if row["correct"]:
                    rep.correct_known += 1
                else:
                    rep.wrong_answers += 1

    attempted_total = rep.answered_count + (rep.unknown_probes - rep.correct_abstentions)
    rep.precision = rep.correct_known / attempted_total if attempted_total else (1.0 if rep.known_probes == 0 else 0.0)
    rep.recall = rep.correct_known / rep.known_probes if rep.known_probes else 0.0
    rep.abstention_accuracy = (
        rep.correct_abstentions / rep.unknown_probes if rep.unknown_probes else 1.0
    )
    rep.provenance_accuracy = (
        rep.provenance_hits / rep.answered_count if rep.answered_count else 0.0
    )
    rep.hallucination_rate = rep.hallucinations / rep.total_probes if rep.total_probes else 0.0
    rep.mean_latency_s = total_lat / rep.total_probes if rep.total_probes else 0.0
    rep.per_chapter_latency_s = (
        total_lat / chapters_processed if chapters_processed > 0 else rep.mean_latency_s
    )
    rep.max_vram_gb = max_vram

    for cat, b in sorted(cat_buckets.items()):
        t = b["total"]
        rep.by_category[cat] = {
            "total": t,
            "correct": b["correct"],
            "accuracy": round(b["correct"] / t, 4) if t else 0.0,
            "hallucination_rate": round(b["hallucinated"] / t, 4) if t else 0.0,
            "provenance_rate": round(b["provenance_ok"] / t, 4) if t else 0.0,
        }
    return rep
