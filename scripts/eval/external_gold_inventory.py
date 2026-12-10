"""Structure-only inventory of the locally cached external gold sets (OpenToM, NovelQA retrieval).

Why: Phase K (observer-knowledge QA) and the temporal-state QA comparison need independent gold, and the
replan requires licences to be read before use. Offline only (nothing is downloaded); reports counts, field
names, label distributions and the licence text of each dataset card, never dataset text.
"""

from __future__ import annotations

import collections
import json
import re
from pathlib import Path

HUB = Path.home() / ".cache/huggingface/hub"
OUT = Path(__file__).resolve().parents[2] / "data/eval/replan/external_gold_inventory.json"


def snap(name: str) -> Path:
    return next((HUB / name / "snapshots").iterdir())


def opentom() -> dict:
    d = snap("datasets--SeacowX--OpenToM")
    card = (d / "README.md").read_text(encoding="utf-8")
    rows = json.loads((d / "opentom.json").read_text(encoding="utf-8"))
    by_type = collections.Counter(r["question"]["type"] for r in rows)
    labels = {t: dict(collections.Counter(r["question"]["answer"] for r in rows if r["question"]["type"] == t).most_common(6)) for t in by_type}
    files = {p.name: len(json.loads(p.read_text(encoding="utf-8"))) for p in sorted((d / "opentom_data").glob("*.json"))}
    return {
        "source": "SeacowX/OpenToM (HF hub cache, offline)",
        "licence": re.search(r"\*\*License:\*\*\s*(.+)", card).group(1).strip(),
        "licence_summary": "CC BY-NC 4.0: non-commercial research use with attribution. The card forbids use for training or fine-tuning and asks that questions are not sent to hosted LLM playgrounds; local evaluation-only use is within it",
        "authorship_caveat": "card: story drafts are composed by LLMs, only some human-revised, so 'human-written' is not accurate; may contain LLM bias and low lexical diversity",
        "cached_files": {"opentom.json": len(rows), "opentom_data/": files},
        "not_cached": ["opentom_long.json (100 long stories, 2,300 questions)", "opentom_data/location_cg_so.json", "opentom_data/location_fg_so.json", "metadata.json / metadata_long.json"],
        "structure": {
            "row_fields": sorted(rows[0]),
            "question_fields": sorted(rows[0]["question"]),
            "unique_narratives": len({r["narrative"] for r in rows}),
            "questions": len(rows),
            "questions_by_type": dict(by_type),
            "label_distribution_top": labels,
            "observer_witnessed_true_share": round(sum(r["observed"] is True for r in rows) / len(rows), 3),
        },
        "use_for_replan": "Phase K independent gold: first-order (location-fo, multihop-fo, attitude) and second-order (location-so, multihop-so) belief questions with who-observed-what flags, which map to the state_of observer path. Target >= 85% (replan gate K). Narratives are short synthetic stories, so this tests the epistemic-attitude logic, not long-novel extraction",
        "limits": "binary/ternary labels are skewed (macro-F1 recommended by the card); 'Yes/No' and location answers need the plot's mover/observer roles; fine-grained location answers are free text",
    }


def novelqa() -> dict:
    import pandas as pd

    d = snap("datasets--mteb--NovelQA")
    card = (d / "README.md").read_text(encoding="utf-8")
    cfgs = {}
    for c in ("Character", "Relation", "Plot", "Setting", "Meaning"):
        q = pd.read_parquet(d / f"{c}-queries/test-00000-of-00001.parquet")
        r = pd.read_parquet(d / f"{c}-qrels/test-00000-of-00001.parquet")
        cfgs[c] = {"queries": len(q), "qrels": len(r), "relevant_per_query_mean": round(len(r) / max(len(q), 1), 2), "query_fields": list(q.columns)}
    corp = pd.read_parquet(d / "Character-corpus/test-00000-of-00001.parquet")
    same = all(len(pd.read_parquet(d / f"{c}-corpus/test-00000-of-00001.parquet", columns=["id"])) == len(corp) for c in cfgs)
    return {
        "source": "mteb/NovelQA (HF hub cache, offline); derived from KaLM-Embedding/LMEB per the card",
        "licence": re.search(r"^license:\s*(.+)$", card, re.M).group(1).strip(),
        "licence_summary": "card says 'unknown'. The corpus is long-novel text, some of it probably copyrighted; use locally for evaluation only, do not redistribute or commit corpus text, and verify the upstream NovelQA terms before any publication claim",
        "task": "text retrieval (query -> relevant passages); the original multiple-choice/answers are not in this version",
        "cached_configs": cfgs,
        "declared_but_not_cached": ["Span", "Times"],
        "corpus": {"chunks": len(corp), "fields": list(corp.columns), "title_field_populated": bool((corp["title"] != "").any()), "mean_chars": round(float(corp["text"].str.len().mean()), 1), "same_corpus_in_all_cached_configs": bool(same)},
        "use_for_replan": "Retrieval baseline for the temporal-state question comparison against RAG: queries are about characters, relations, plot, setting and meaning of long novels. It has no answers and no book boundaries (blank titles), so it measures passage retrieval only; it cannot score state_of correctness",
        "limits": "no per-book split (title blank), no gold answers, Span/Times configs absent, licence unknown",
    }


def main() -> None:
    res = {"checked": "2026-12-10, offline, structure only; no dataset text copied", "datasets": {"OpenToM": opentom(), "NovelQA_retrieval": novelqa()}}
    OUT.write_text(json.dumps(res, indent=1) + "\n")
    print(json.dumps({k: v["licence"] for k, v in res["datasets"].items()}))


if __name__ == "__main__":
    main()
