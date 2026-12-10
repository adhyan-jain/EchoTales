"""Scorers for the two factorial experiments that are not simple accuracy: E3 coreference and E4 argument extraction.

Both reuse the project's existing scorers instead of re-implementing metrics:
  E3  fair_compare.Run + pipeline/eval/fair.py (LEA, CoNLL, false-merge; HEADLINE view = shared_person, the gold-free shared NER
      rule), with the evidence label carried per split: pp_test = exposed_test, pp_dev and LitBank-80 = development (EGIS was
      tuned on them, so they are never pooled with the primary split).
  E4  maven_arg_eval.overlaps (containment either way) with the gold role names the prompt already lists.
Round-1 only: E3 cross-block links are not built yet, so entity ids are scoped per block and the scorer never rewards a
link the model was not shown.
"""

from __future__ import annotations

import collections
import json
import re
from typing import Any

import arch_factorial_packs as P  # noqa: F401  (sys.path side effects for the sibling scripts)
import fair_compare as F
import maven_arg_eval as M

KEYS = ("LEA_P", "LEA_R", "LEA_F1", "CoNLL_F1", "false_merge_per_100_pred_links", "split_per_100_gold_links", "pred_links", "linking_coverage_pct")
_MARK = re.compile(r"<m(\d+)>(.*?)</m>", re.S)
_PAIR = re.compile(r"m(\d+)\s*:\s*(E\d+|X)\b")


# ---------------------------------------------------------------------------------------------------- E3
def parse_marked(user: str) -> tuple[str, dict[int, tuple[int, int]]]:
    """Recover the unmarked text and each candidate's (start, end) from the prompt, so scoring needs no extra state."""
    body = user.split("Text:\n", 1)[1].rsplit("\n\nOutput one pair", 1)[0]
    plain, spans, last = [], {}, 0
    n = 0
    for m in _MARK.finditer(body):
        plain.append(body[last:m.start()])
        n += len(body[last:m.start()])
        spans[int(m.group(1))] = (n, n + len(m.group(2)))
        plain.append(m.group(2))
        n += len(m.group(2))
        last = m.end()
    plain.append(body[last:])
    return "".join(plain), spans


def answer_pairs(text: str) -> dict[int, str]:
    return {int(i): e for i, e in _PAIR.findall(text)}


def to_units(row: dict, text: str, chapter_len: dict[int, int] | None = None) -> dict[Any, list[tuple[int, int, str]]]:
    """One answered E3 row -> {unit: [(start, end, cluster)]} (unit = LitBank doc, or P&P chapter). `X` mentions are dropped."""
    _, spans = parse_marked(row["messages"][0]["content"])
    pairs = answer_pairs(text)
    out: dict[Any, list] = collections.defaultdict(list)
    chapters = row["meta"].get("chapters")
    for i, ent in pairs.items():
        if ent == "X" or i not in spans:
            continue
        a, b = spans[i]
        label = f"{row['item_id']}:{ent}"
        if not chapters:
            out[row["item_id"]].append((a, b, label))
            continue
        off = 0
        for ch in chapters:  # block text = chapters joined with a blank line, so map back to chapter-local offsets
            if a < off + chapter_len[ch] + 2:
                out[int(ch)].append((a - off, b - off, label))
                break
            off += chapter_len[ch] + 2
    return out


def _metrics(run: Any, name: str) -> dict[str, Any]:
    res = {}
    for v in ("shared_person", "strict", "gold_anchored"):
        if run.scopes[name].get(v) is None and v == "shared_person":
            continue
        m = run.full(name, v)
        res[v] = {k: m[k] for k in KEYS if k in m}
    return {"headline_view": run.headline, "views": res}


def score_e3(answered: list[tuple[dict, str]]) -> dict[str, Any]:
    """answered: [(pack row, model answer text)] for ONE model. Returns metrics per split with its evidence label."""
    groups: dict[str, list[tuple[dict, str]]] = collections.defaultdict(list)
    for r, t in answered:
        groups[r["item_id"].split("_b")[0] if r["item_id"].startswith("pp_") else "litbank"].append((r, t))
    out: dict[str, Any] = {}
    for split, items in groups.items():
        if split == "litbank":
            docs = sorted({r["item_id"] for r, _ in items})
            gold, parsed = F.lb_gold(docs, "person")
            sysu: dict = collections.defaultdict(list)
            for r, t in items:
                for u, v in to_units(r, t).items():
                    sysu[u] += v
            tag = F.make_tagger(parsed, F.ner_ents(parsed, "ner_lb_80.json"))
            run = F.Run(gold, docs, singleton_rule=True, tag=tag)
        else:
            lo, hi = (1, 20) if split == "pp_dev" else (21, 61)
            doc, gold = F.pp_gold(lo, hi)
            chapters = F.split_into_chapters(doc.tokens)
            clen = {int(c[0]): len(c[3]) for c in chapters}
            texts = {int(c[0]): c[3] for c in chapters if lo <= int(c[0]) <= hi}
            sysu = collections.defaultdict(list)
            for r, t in items:
                for u, v in to_units(r, t, clen).items():
                    sysu[u] += v
            done = sorted({int(c) for r, _ in items for c in r["meta"]["chapters"]} & set(gold))
            tag = F.make_tagger(texts, F.ner_ents(texts, f"ner_{split}.json"))
            run = F.Run(gold, done, singleton_rule=False, tag=tag)
        run.add("m", dict(sysu))
        out[split] = {"evidence": items[0][0]["evidence"], "n_units": len(run.units), **_metrics(run, "m")}
    return out


# ---------------------------------------------------------------------------------------------------- E4
def parse_args_lines(text: str) -> list[tuple[int, str, str]]:
    out = []
    for ln in text.splitlines():
        p = [x.strip() for x in ln.split("|", 2)]
        if len(p) == 3 and p[0].rstrip(".").isdigit():
            out.append((int(p[0].rstrip(".")), p[1], p[2]))
    return out


def _occurrences(doc: str, span: str) -> list[tuple[int, int]]:
    out, i = [], doc.find(span) if span else -1
    while i >= 0:
        out.append((i, i + len(span)))
        i = doc.find(span, i + 1)
    return out


def score_e4(rec: dict, text: str) -> dict[str, int]:
    """One MAVEN-Arg doc. Event numbering mirrors P.e4 (types in MAPPING, document order)."""
    evs = [(typ, ev) for typ, es in rec["output"]["json_structures"].items() if typ in M.MAPPING for ev in es]
    doc = rec["input"]
    gold_hit: dict[tuple[int, int], bool] = {}
    tp = fp = 0
    for n, role, span in parse_args_lines(text):
        if n >= len(evs):
            fp += 1
            continue
        typ, ev = evs[n]
        ok = False
        for k, g in enumerate(ev["arguments"]):
            if g["role"] == role and g["role"] in M.MAPPING[typ][1] and any(M.overlaps(o, (g["start"], g["end"])) for o in _occurrences(doc, span)):
                gold_hit[(n, k)] = True
                ok = True
        tp += ok
        fp += not ok
    scoped = sum(g["role"] in M.MAPPING[typ][1] for typ, ev in evs for g in ev["arguments"])
    return {"tp": tp, "fp": fp, "gold_scoped": scoped, "gold_hit": len(gold_hit)}


def summarize_e4(per_doc: list[dict[str, int]]) -> dict[str, Any]:
    c: collections.Counter = collections.Counter()
    for d in per_doc:
        c.update(d)
    p = c["tp"] / max(1, c["tp"] + c["fp"])
    r = c["gold_hit"] / max(1, c["gold_scoped"])
    return {"docs": len(per_doc), "arg_precision": round(p, 4), "arg_recall": round(r, 4), "arg_f1": round(2 * p * r / max(1e-9, p + r), 4), **dict(c)}


def load_maven() -> list[dict]:
    return [json.loads(ln) for ln in M.DATA.open()]
