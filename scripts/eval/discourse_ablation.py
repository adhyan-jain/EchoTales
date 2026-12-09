"""Dev-only (P&P chapters 1-20) ablation of the discourse pronoun linker.

Starts from the prefix-only EGIS database written by `egis_spans.py --mode egis_full
--max-chapter 20` (so no future chapter or gold label reaches the system), copies it per
configuration, applies `link_pronouns_discourse` with one rule disabled, and scores the
result with the shared scoreboard. Never run on test chapters: tuning on them is forbidden.
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import error_decomposition as ed
import scoreboard as sb
from echotales.core.store import Store
from echotales.pipeline.anaphora.discourse import DiscourseConfig, link_pronouns_discourse
from echotales.pipeline.eval.bookcoref import system_mentions_from_store

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "data/scratch/scoreboard/egis_full_dev.db"
WORK = ROOT / "data/scratch/scoreboard/_ablate.db"
OUT = ROOT / "data/eval/pronoun_discourse_ablation_dev.json"

CONFIGS: dict[str, dict] = {
    "none (no discourse layer)": {"_skip": True},
    "full": {},
    "-first_person": {"first_person": False},
    "-second_person": {"second_person": False},
    "-third_person": {"third_person": False},
    "-alternation": {"alternation": False},
    "-use_resolved_pronouns": {"use_resolved_pronouns": False},
    "-two_party": {"two_party": False},
    "-continuation": {"continuation": False},
    "-exclude_participants_in_quote": {"exclude_participants_in_quote": False},
    "+subject_bonus": {"subject_bonus": True},
    "-continuity_bonus": {"continuity_bonus": False},
    "-binding_penalty": {"binding_penalty": False},
    "min_margin=0.10": {"min_margin": 0.10},
    "min_margin=0.40": {"min_margin": 0.40},
    "window_sentences=1": {"window_sentences": 1},
    "window_sentences=3": {"window_sentences": 3},
}


def main() -> None:
    rows = {}
    for name, kw in CONFIGS.items():
        shutil.copy(SRC, WORK)
        store = Store(WORK)
        linked = 0
        if not kw.get("_skip"):
            rep = link_pronouns_discourse(
                store,
                "pride-and-prejudice",
                chapters=[float(i) for i in range(1, 21)],
                config=DiscourseConfig(**kw),
            )
            linked = rep.linked
        spans = system_mentions_from_store(store, "pride-and-prejudice", persons_only=True)
        store.close()
        r = sb.run({"x": spans}, "dev", 0)["systems"]["x"]["point"]
        d = ed.decompose(spans, 1, 20)
        rows[name] = {
            **{
                k: r[k]
                for k in (
                    "LEA_P",
                    "LEA_R",
                    "LEA_F1",
                    "CoNLL_F1",
                    "wrong_per_100_gold",
                    "wrong_per_100_linked",
                    "linked_coverage_pct",
                )
            },
            "pronoun_buckets": d["by_mention_type"]["PRON"],
            "pronouns_linked": linked,
        }
        print(
            f"{name:34s} LEA_F1 {r['LEA_F1']:5.2f} CoNLL {r['CoNLL_F1']:5.2f} wrong/100g {r['wrong_per_100_gold']:5.2f} cov {r['linked_coverage_pct']:5.1f}"
        )
    OUT.write_text(
        json.dumps({"split": "dev chapters 1-20 (prefix-only run)", "rows": rows}, indent=2)
    )


if __name__ == "__main__":
    main()
