"""Does the chapter bootstrap behave on cross-chapter coreference? Compare it with duplicate-free resampling.

Concern: coreference clusters span chapters, and the chapter bootstrap re-draws chapters *with replacement*.
A duplicated chapter adds the same mentions to the same book-wide gold/system clusters, which (a) inflates
cluster sizes and (b) breaks independence between mentions. Checks, on P&P dev (BookNLP and EGIS+discourse):
  - centring: bootstrap mean vs the full-data point estimate (a biased scheme sits off-centre)
  - half-sampling without replacement (no duplicates, cross-chapter links among the kept chapters intact),
    variance rescaled by m/n, as a second interval
  - paired difference computed under identical resamples in both schemes
It is a diagnostic of the interval, not a new claim about the systems.
"""

from __future__ import annotations

import json
import random
import shutil
import statistics as stat
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/eval"))
import scoreboard as sb  # noqa: E402
from echotales.core.store import Store  # noqa: E402
from echotales.pipeline.anaphora.discourse import config_for, link_pronouns_discourse  # noqa: E402
from echotales.pipeline.eval.bookcoref import system_mentions_from_store  # noqa: E402
from echotales.pipeline.eval.gold import GoldSet  # noqa: E402

N = 60
KEY = "LEA_F1"


def _egis_spans() -> list:
    db = ROOT / "data/scratch/scoreboard/egis_full_dev.db"
    w = ROOT / "data/scratch/scoreboard/_boot.db"
    shutil.copy(db, w)
    st = Store(str(w))
    link_pronouns_discourse(st, "pride-and-prejudice", chapters=[float(i) for i in range(1, 21)], config=config_for("experimental"))
    out = system_mentions_from_store(st, "pride-and-prejudice", persons_only=True)
    st.close()
    return out


def _subset(gold, spans, keep: set[int]):
    g = GoldSet(novel_id=gold.novel_id, mentions=[m for m in gold.mentions if int(m.chapter) in keep])
    return g, [s for s in spans if int(s[0]) in keep]


def main() -> None:
    doc = sb.load_bookcoref_record(sb.TEST, doc_key=sb.DOC, sentences_jsonl=sb.PRED_DIR / "booknlp.jsonl")
    gold_all, meta = sb.to_gold_set(doc, novel_id=sb.NOVEL)
    lo, hi = sb.SPLITS["dev"]
    gold = GoldSet(novel_id=sb.NOVEL, mentions=[m for m in gold_all.mentions if lo <= m.chapter <= hi])
    chs = sorted({int(m.chapter) for m in gold.mentions})
    systems = {
        "booknlp": sb.baseline_spans("booknlp", *_chapters(doc, lo, hi)),
        "egis_discourse": _egis_spans(),
    }
    point = {k: sb._score(gold, meta, v)[KEY] for k, v in systems.items()}
    rng = random.Random(11)
    boot: dict[str, list[float]] = {k: [] for k in systems}
    half: dict[str, list[float]] = {k: [] for k in systems}
    for _ in range(N):
        chosen = [rng.choice(chs) for _ in chs]
        sample = rng.sample(chs, len(chs) // 2)
        for k, sp in systems.items():
            g, s = sb._remap(gold, sp, chosen)
            boot[k].append(sb._score(g, meta, s)[KEY])
            g2, s2 = _subset(gold, sp, set(sample))
            half[k].append(sb._score(g2, meta, s2)[KEY])
    out = {"metric": KEY, "n_draws": N, "n_chapters": len(chs), "point": point, "schemes": {}}
    for name, d in (("chapter_bootstrap_with_replacement", boot), ("half_sampling_without_replacement", half)):
        rows = {}
        for k in systems:
            mean, sd = stat.mean(d[k]), stat.stdev(d[k])
            scale = 1.0 if name.startswith("chapter") else (0.5**0.5)  # Var_n ~ (m/n) Var_m for m = n/2
            rows[k] = {"mean": round(mean, 2), "offset_from_point": round(mean - point[k], 2), "sd": round(sd * scale, 2)}
        diff = [a - b for a, b in zip(d["egis_discourse"], d["booknlp"], strict=True)]
        rows["paired_egis_minus_booknlp"] = {"mean": round(stat.mean(diff), 2), "sd": round(stat.stdev(diff) * (1.0 if name.startswith("chapter") else 0.5**0.5), 2)}
        out["schemes"][name] = rows
    out["point_diff_egis_minus_booknlp"] = round(point["egis_discourse"] - point["booknlp"], 2)
    out["limitations"] = [
        "effective sample is the number of chapters (20 dev, 41 test), and chapters share characters, so they are not independent",
        "with-replacement resampling duplicates mentions inside book-wide clusters: see offset_from_point for the resulting bias",
        "half-sampling keeps real cross-chapter links but with only 10 of 20 chapters per draw its spread is rescaled by m/n, an approximation",
        "intervals cover sampling of chapters only, not the tuning done on dev; dev intervals are not evidence of generalisation",
    ]
    p = ROOT / "data/eval/bootstrap_check_dev.json"
    p.write_text(json.dumps(out, indent=1) + "\n")
    print(json.dumps(out["schemes"], indent=1), out["point_diff_egis_minus_booknlp"])


def _chapters(doc, lo, hi):
    chapters = sb.split_into_chapters(doc.tokens)
    return chapters, len(doc.tokens), lo, hi


if __name__ == "__main__":
    main()
