"""Gold-dependent run for the RI Annotation Studio export: mention detection, linking, recalibration.

Everything here is READ-ONLY on `data/gold/ri_studio/` and refuses to run on too little gold. It does not
create or alter a label; it only measures the system against what the owner confirmed.

    python scripts/eval/ri_gold_eval.py validate
    python scripts/eval/ri_gold_eval.py eval        --db data/db/reverend-insanity.db
    python scripts/eval/ri_gold_eval.py recalibrate --db data/db/reverend-insanity.db     # dev fit, test report

Split: the owner's fixed Studio list (dev 1,6,9,12,25; test 15,35,55,78,93,115,140,162,180,197). `recalibrate`
fits only on dev gold and reports on test gold, never the other way round, and writes the fitted
ScoringModel to `data/scratch/` (never over the shipped defaults; promotion needs the owner's sign-off).
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
from echotales.core.store import Store  # noqa: E402
from echotales.pipeline.eval.calibrate import (  # noqa: E402
    brier_score,
    collect_samples,
    expected_calibration_error,
    risk_coverage_curve,
)
from echotales.pipeline.eval.mention_eval import (  # noqa: E402
    evaluate_mentions,
    mentions_to_system_spans,
)
from echotales.pipeline.eval.studio_adapter import (  # noqa: E402
    load_workspace,
    to_goldset,
    validate,
    version_of,
)
from echotales.pipeline.resolve.score import ScoringModel  # noqa: E402

MIN_GOLD = 150  # below this a split is reported as "insufficient", never as a score


def _gold(ws, split):
    return to_goldset(ws, split=split, view="final", unknown_policy="exclude")


def cmd_validate(ws, store) -> int:
    text = None
    if store is not None:
        text = {c: ch.story_text for c in {m.chapter for m in ws.mentions} if (ch := store.get_chapter(ws.novel_id, c))}
    issues = validate(ws, text)
    for i in issues:
        print(f"[{i.severity}] {i.check}: {i.detail}")
    return 1 if any(i.severity == "error" for i in issues) else 0


def _linking(gold, spans) -> dict:
    gold_map = {(int(m.chapter), m.offset, m.offset + len(m.surface)): m.identity for m in gold.mentions if m.identity}
    sys_map = {(int(s.chapter), s.start, s.end): s.cluster_id for s in spans if s.cluster_id}
    clusters: dict[str, list[str]] = defaultdict(list)
    for k, cl in sys_map.items():
        if k in gold_map:
            clusters[cl].append(gold_map[k])
    linked = wrong = 0
    for gids in clusters.values():
        if len(gids) >= 2:
            linked += len(gids)
            wrong += len(gids) - Counter(gids).most_common(1)[0][1]
    n = max(len(gold_map), 1)
    return {"gold_with_identity": len(gold_map), "linked": linked, "wrong": wrong,
            "wrong_per_100_gold": round(100 * wrong / n, 2), "wrong_per_100_linked": round(100 * wrong / max(linked, 1), 2),
            "coverage_pct": round(100 * linked / n, 2)}


def cmd_eval(ws, store, out: Path) -> int:
    result = {"dataset_version": version_of(ws), "splits": {}}
    for split in ("dev", "test"):
        gold = _gold(ws, split)
        n = len(gold.mentions)
        if n < MIN_GOLD:
            result["splits"][split] = {"status": "insufficient_gold", "mentions": n, "needed": MIN_GOLD}
            continue
        chapters = sorted({m.chapter for m in gold.mentions})
        spans = mentions_to_system_spans(store, ws.novel_id, chapters=chapters)
        rep = evaluate_mentions(gold, spans)
        result["splits"][split] = {"status": "scored", "mentions": n, "detection": json.loads(json.dumps(rep, default=lambda o: getattr(o, "__dict__", str(o)))),
                                    "linking": _linking(gold, spans)}
    out.write_text(json.dumps(result, indent=1, default=str) + "\n")
    print(json.dumps({k: v.get("status") for k, v in result["splits"].items()}), "->", out)
    return 0


def _samples(db: Path, ws, split):
    gold = _gold(ws, split)
    if len(gold.mentions) < MIN_GOLD:
        return None
    scratch = ROOT / f"data/scratch/ri_recal_{split}.db"
    shutil.copy(db, scratch)  # collect_samples re-resolves in place
    st = Store(str(scratch))
    try:
        return collect_samples(ws.novel_id, st, gold)[0]
    finally:
        st.close()


def cmd_recalibrate(ws, db: Path, out: Path) -> int:
    dev, test = _samples(db, ws, "dev"), _samples(db, ws, "test")
    if not dev or not test:
        print(f"insufficient gold: dev={'ok' if dev else 'short'} test={'ok' if test else 'short'} (need {MIN_GOLD} mentions each)")
        return 2
    ex = [(s.evidence, s.is_correct) for s in dev if s.evidence is not None]
    chapters = sorted({s.chapter for s in dev})
    cut = chapters[max(0, int(len(chapters) * 0.7) - 1)]
    fit_ex = [(s.evidence, s.is_correct) for s in dev if s.evidence is not None and s.chapter <= cut]
    cal_ex = [(s.evidence, s.is_correct) for s in dev if s.evidence is not None and s.chapter > cut]
    default = ScoringModel()
    fitted = ScoringModel().fit(fit_ex).calibrate(cal_ex or ex)

    def rep(model):
        from echotales.pipeline.eval.calibrate import CalibrationSample

        ss = [CalibrationSample(model.probability(s.evidence), s.is_correct) for s in test if s.evidence is not None]
        return {"pairs": len(ss), "brier": round(brier_score(ss), 4), "ece": round(expected_calibration_error(ss), 4),
                "risk_coverage": risk_coverage_curve(ss)}

    res = {"dataset_version": version_of(ws), "fit_pairs": len(fit_ex), "platt_pairs": len(cal_ex),
           "test": {"shipped_default": rep(default), "recalibrated_on_dev": rep(fitted)}}
    out.write_text(json.dumps(res, indent=1) + "\n")
    fitted.save(ROOT / "data/scratch/ri_scoring_model_candidate.json")
    print("candidate saved to data/scratch/ri_scoring_model_candidate.json (not promoted); report ->", out)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("command", choices=["validate", "eval", "recalibrate"])
    ap.add_argument("--dir", default=str(ROOT / "data/gold/ri_studio"))
    ap.add_argument("--novel", default="reverend-insanity")
    ap.add_argument("--db", default=str(ROOT / "data/db/reverend-insanity.db"))
    ap.add_argument("--out", default="")
    a = ap.parse_args()
    ws = load_workspace(a.dir, a.novel)
    store = Store(a.db) if Path(a.db).exists() else None
    if a.command == "validate":
        return cmd_validate(ws, store)
    if cmd_validate(ws, store):
        print("validation errors: fix the annotations (or the schema) before scoring")
        return 1
    if a.command == "eval":
        return cmd_eval(ws, store, Path(a.out or ROOT / "data/eval/ri_gold_eval.json"))
    return cmd_recalibrate(ws, Path(a.db), Path(a.out or ROOT / "data/eval/ri_gold_recalibration.json"))


if __name__ == "__main__":
    sys.exit(main())
