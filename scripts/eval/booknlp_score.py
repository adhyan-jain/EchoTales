"""Align and score the raw local BookNLP runs (booknlp_run.py output) with the WP2/WP5 scorers. Main .venv.

    HF_HUB_OFFLINE=1 ECHOTALES_LLM_MODE=stub python scripts/eval/booknlp_score.py [--model small]

Nothing is tuned. Two mention filters are reported side by side so a harness can pick the one that matches each gold's
annotation scope: `all` (every BookNLP entity cluster, all six ACE categories) and `person` (mentions BookNLP tags PER).
BOOKCOREF gold is persons-only characters and the LitBank scorer keeps only PER-majority gold clusters, so `person` is
the like-for-like row; `all` is reported because the precomputed BOOKCOREF BookNLP row uses its `characters` list and
a reviewer may want the unfiltered number.

LEAKAGE: BookNLP's coref layer is trained on LitBank (+ PreCo) per its README, so every LitBank number here is
contaminated and is labelled as such in the output. P&P is not a LitBank/PreCo document; BOOKCOREF gold is
independent of BookNLP's training data, so the P&P rows are fair.
"""

from __future__ import annotations

import argparse
import bisect
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/eval"))
import scoreboard as sb  # noqa: E402
from echotales.pipeline.eval.bookcoref import split_into_chapters  # noqa: E402

RUNS = ROOT / "data/scratch/replan/booknlp_runs"
OUT = ROOT / "data/eval/replan/booknlp_local.json"
# `characters` = mentions of clusters BookNLP also lists as book characters (its named-character clustering); this is what the
# precomputed BOOKCOREF `characters` field contains, so it is the like-for-like row against that file.
FILTERS = {"all": lambda m: True, "person": lambda m: m["cat"] == "PER", "characters": lambda m: m.get("is_character", False)}
LB_LEAK = "BookNLP trained on LitBank (README: coref layer trained on LitBank and PreCo) - not a fair comparison on LitBank"


def mark_characters(run: dict) -> None:
    ids = {str(c["id"]) for c in run["book_characters"]}
    for m in run["mentions"]:
        m["is_character"] = m["cluster"] in ids


def align_pnp(run: dict, filt) -> tuple[list[tuple[int, int, str]], dict]:
    """BookNLP char mentions -> (tok_a, tok_b, cluster) over BOOKCOREF tokens; counts exact / snapped / lost."""
    spans = run["gold_token_spans"]
    starts = [s[0] for s in spans]
    ends = [s[1] for s in spans]
    exact = snapped = lost = 0
    out = []
    for m in run["mentions"]:
        if not filt(m):
            continue
        a, b = m["start"], m["end"]
        i = bisect.bisect_right(ends, a)  # first token ending after a
        j = bisect.bisect_left(starts, b) - 1  # last token starting before b
        if i >= len(spans) or j < i or starts[i] >= b:
            lost += 1
            continue
        if starts[i] == a and ends[j] == b:
            exact += 1
        else:
            snapped += 1
        out.append((i, j, m["cluster"]))
    n = exact + snapped + lost
    return out, {"booknlp_mentions": n, "exact_token_aligned": exact, "snapped_to_covering_tokens": snapped, "lost_no_token": lost,
                 "aligned_frac": round((exact + snapped) / max(n, 1), 4), "exact_frac": round(exact / max(n, 1), 4), "lost_frac": round(lost / max(n, 1), 4)}


def chapter_spans(toks: list[tuple[int, int, str]], chapters: list, ntok: int, lo: int, hi: int):
    out, crossing = [], 0
    for a, b, cid in toks:
        hit = sb._chapter_of(chapters, a)
        if hit is None:
            continue
        ch, clo, chi, cs = hit
        if not (lo <= ch <= hi):
            continue
        if b >= chi:
            crossing += 1
            continue
        out.append((ch, cs[a - clo][0], cs[b - clo][1], cid))
    return out, crossing


KEEP = ("LEA_P", "LEA_R", "LEA_F1", "CoNLL_F1", "MUC_F1", "B3_F1", "CEAFe_F1", "mention_P", "mention_R", "system_mentions", "gold_mentions",
        "wrong_per_100_gold", "wrong_per_100_linked", "linked_coverage_pct")


def score_pnp(model: str) -> dict:
    run = json.loads((RUNS / f"pnp_{model}.json").read_text())
    mark_characters(run)
    doc, _ = sb.load_bookcoref_record(sb.TEST, doc_key=sb.DOC, sentences_jsonl=sb.PRED_DIR / "booknlp.jsonl"), None
    chapters = split_into_chapters(doc.tokens)
    assert len(doc.tokens) == run["n_gold_tokens"], (len(doc.tokens), run["n_gold_tokens"])
    res = {"runtime_s": run["wallclock_s"], "peak_rss_mb": run["peak_rss_mb"], "n_tokens_booknlp": run["n_tokens"], "n_gold_tokens": run["n_gold_tokens"]}
    for fname, filt in FILTERS.items():
        toks, al = align_pnp(run, filt)
        ent = {"alignment": al}
        for split in ("dev", "test"):
            lo, hi = sb.SPLITS[split]
            sp, crossing = chapter_spans(toks, chapters, len(doc.tokens), lo, hi)
            r = sb.run({"booknlp_local": sp}, split, 0)["systems"]["booknlp_local"]["point"]
            ent[split] = {k: r[k] for k in KEEP if k in r}
            ent[split]["dropped_crossing_chapter_boundary"] = crossing
        res[fname] = ent
    # Precomputed BOOKCOREF BookNLP row under the identical scorer, for the like-for-like comparison.
    pre = {}
    for split in ("dev", "test"):
        lo, hi = sb.SPLITS[split]
        sp = sb.baseline_spans("booknlp", chapters, len(doc.tokens), lo, hi)
        r = sb.run({"booknlp_precomputed": sp}, split, 0)["systems"]["booknlp_precomputed"]["point"]
        pre[split] = {k: r[k] for k in KEEP if k in r}
    res["precomputed_bookcoref_booknlp_characters"] = pre
    return res


def score_litbank(model: str) -> dict:
    import wp5_lib as wl  # noqa: PLC0415 (heavy imports only when scoring LitBank)

    run = json.loads((RUNS / f"litbank80_{model}.json").read_text())
    docs = sorted(run["docs"])
    for d in docs:
        mark_characters(run["docs"][d])
    parsed = wl.load_lb(docs)
    res = {"label": LB_LEAK, "n_docs": len(docs), "runtime_s": run.get("total_wallclock_s"), "peak_rss_mb": run.get("peak_rss_mb"),
           "docs_seen_in_booknlp_training": "undetermined: README says coref trained on LitBank without listing docs; LitBank-80 is a subset of LitBank, assume all seen"}
    for fname, filt in FILTERS.items():
        sys_by, nment, exact = {}, 0, 0
        for d in docs:
            gold_spans = {(g.start, g.end) for g in parsed[d][1]}
            sys_by[d] = [(m["start"], m["end"], f"{d}:{m['cluster']}") for m in run["docs"][d]["mentions"] if filt(m)]
            nment += len(sys_by[d])
            exact += sum((s, e) in gold_spans for s, e, _ in sys_by[d])
        sc = wl.lb_score_set(parsed, sys_by, docs)
        res[fname] = {**{k: sc[k] for k in (*wl.LB_KEYS, "wrong_per_100_gold", "wrong_per_100_linked", "linked_coverage_pct", "n_gold")},
                      "alignment": {"booknlp_mentions": nment, "same_text_char_offsets": True, "exact_span_in_any_gold_mention": exact,
                                    "exact_frac": round(exact / max(nment, 1), 4)}}
    return res


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="small")
    ap.add_argument("--skip", nargs="*", default=[], choices=["pnp", "litbank"])
    a = ap.parse_args()
    out = json.loads(OUT.read_text()) if OUT.exists() else {}
    out["model"] = a.model
    out["note"] = "baseline, nothing tuned; `person` filter = BookNLP PER mentions (like-for-like with persons-only gold), `all` = every cluster"
    if "pnp" not in a.skip and (RUNS / f"pnp_{a.model}.json").exists():
        out["pnp"] = score_pnp(a.model)
    if "litbank" not in a.skip and (RUNS / f"litbank80_{a.model}.json").exists():
        out["litbank80"] = score_litbank(a.model)
    out["install"] = {"env": "data/scratch/booknlp_venv (uv CPython 3.10.20), recreated by scripts/eval/booknlp_env/setup.sh",
                      "versions": "booknlp 1.0.8 (--no-deps), torch 1.13.1+cpu, transformers 4.30.2, tokenizers 0.13.3 (cp310 wheel, no Rust build needed), spacy 3.7.5 + en_core_web_sm 3.7.1, numpy 1.26.4, setuptools 69.5.1",
                      "what_failed": "transformers 4.11.3 (BookNLP's lower bound) pins tokenizers 0.10.3: no cp310 wheel, cargo build failed; not pursued because 4.30.2 loads and runs the models",
                      "model": "small only. big skipped: small peaked at ~3.9 GB RSS on whole-book P&P and other jobs left <=4 GB available, big (BERT-base x3) would not fit safely",
                      "pipeline": "entity,quote,coref (BookNLP refuses coref without quote attribution), CPU only"}
    out["leakage"] = {"litbank80": LB_LEAK, "pnp": "not trained on P&P/BOOKCOREF per README (coref: LitBank + PreCo); BOOKCOREF is BookNLP's published baseline, rows are fair"}
    out["offset_note"] = "BookNLP .tokens columns named byte_onset/byte_offset are character offsets (verified on curly quotes); P&P alignment to BOOKCOREF tokens is 100% exact because BOOKCOREF tokens are BookNLP's own"
    out["vs_precomputed"] = ("Local small vs precomputed BOOKCOREF BookNLP (test LEA 36.96): local `characters` filter 29.21, `person` 28.73. Same scorer, same mention "
                             "set size (14046 vs 14635 spans). Likely causes, not isolated: the precomputed file is presumably the big model (README coref F1 79.0 vs 76.4) "
                             "and was run on the raw Gutenberg text, ours on the space-joined BOOKCOREF token text with spaCy re-tokenising. Linked coverage and wrong-per-100-gold "
                             "are both higher locally, so the gap is lower LEA precision/recall on merges, not missing mentions.")
    OUT.write_text(json.dumps(out, indent=1) + "\n")
    print(json.dumps({k: v for k, v in out.items() if k in ("pnp", "litbank80")}, indent=1)[:6000])


if __name__ == "__main__":
    main()
