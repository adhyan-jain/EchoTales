"""LitBank event-trigger proxy for the event rules (replan Phase C / Gate 3).

LitBank's events layer annotates *triggers only* (realis events, ~2k words x 100 books): there are no participants, so
this measures trigger recall and precision of `knowledge/events.py::trigger_candidates` and NOTHING about participant
(agent/patient/recipient) accuracy, which stays owner-dependent (needs a participant-annotated gold). LitBank marks
every realis event (any verb), the rules cover 9 chosen classes, so recall is bounded by class coverage by design;
the informative numbers are precision, recall within covered lemmas, and the lemma coverage ceiling.

Run: python scripts/eval/litbank_event_triggers.py
"""

from __future__ import annotations

import json
from pathlib import Path

from echotales.pipeline.knowledge.events import _LEXICON, load_nlp, trigger_candidates

ROOT = Path(__file__).resolve().parents[2]
BRAT = ROOT / "data/external/litbank/events/brat"
OUT = ROOT / "data/eval/replan/litbank_event_triggers.json"


def main() -> None:
    nlp = load_nlp()
    gold_n = pred_n = tp = covered = covered_tp = 0
    unfiltered_pred = unfiltered_tp = 0
    by_class: dict[str, list[int]] = {}
    for txt in sorted(BRAT.glob("*.txt")):
        text = txt.read_text()
        gold: dict[int, tuple[int, str]] = {}
        for line in txt.with_suffix(".ann").read_text().splitlines():
            parts = line.split("\t")
            if len(parts) >= 3 and parts[1].startswith("EVENT"):
                _, s, e = parts[1].split()
                gold[int(s)] = (int(e), parts[2])
        doc = nlp(text)
        gold_starts = set(gold)
        preds = {tok.idx: classes for tok, classes, _ in trigger_candidates(doc)}
        raw = {t.idx for t in doc if t.pos_ == "VERB" and t.lemma_.lower() in _LEXICON}
        gold_n += len(gold)
        pred_n += len(preds)
        tp += len(set(preds) & gold_starts)
        unfiltered_pred += len(raw)
        unfiltered_tp += len(raw & gold_starts)
        cov = {t.idx for t in doc if t.idx in gold_starts and t.lemma_.lower() in _LEXICON}
        covered += len(cov)
        covered_tp += len(cov & set(preds))
        for idx, classes in preds.items():
            for c in classes:
                d = by_class.setdefault(c, [0, 0])
                d[0] += 1
                d[1] += idx in gold_starts
    out = {
        "documents": len(list(BRAT.glob("*.txt"))),
        "gold_events": gold_n,
        "predicted_triggers": pred_n,
        "precision": tp / pred_n if pred_n else None,
        "recall": tp / gold_n if gold_n else None,
        "lemma_coverage_ceiling": covered / gold_n if gold_n else None,
        "recall_within_covered_lemmas": covered_tp / covered if covered else None,
        "unfiltered_lexicon_precision": unfiltered_tp / unfiltered_pred if unfiltered_pred else None,
        "unfiltered_lexicon_recall": unfiltered_tp / gold_n if gold_n else None,
        "precision_by_class": {k: {"predicted": v[0], "precision": v[1] / v[0]} for k, v in sorted(by_class.items())},
        "caveat": "triggers only; participant accuracy is not measured (no participant gold)",
    }
    OUT.write_text(json.dumps(out, indent=2))
    print(json.dumps({k: (round(v, 3) if isinstance(v, float) else v) for k, v in out.items() if k != "precision_by_class"}, indent=1))
    for k, v in out["precision_by_class"].items():
        print(f"  {k:24s} n={v['predicted']:5d} P={v['precision']:.3f}")


if __name__ == "__main__":
    main()
