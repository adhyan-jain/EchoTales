"""Do coreference systems make complementary errors on P&P dev (ch 1-20)? Decides whether an ensemble is justified.

Why (Phase B of the replan): the plan is to repair a strong proposal system with EchoTales checks rather than
out-coreference it. That only pays if the sources fail on *different* mentions. For every gold mention in dev
each system gets one outcome under the scoreboard's majority-gold proxy:
  correct   exact-span match, in a cluster with >=2 gold mentions whose majority gold entity is the mention's
  wrong     same, but the majority entity differs
  unlinked  no exact-span match, a singleton, or a cluster with <2 gold mentions (no majority to judge)
Systems: EGIS (frozen dev operating points), BookNLP, Maverick-XL, longdoc, dualcache (precomputed BOOKCOREF
predictions, CC BY-NC, research ceilings only) and f-coref run here on dev chapters (MIT, runnable).

Agreement between two systems is *gold-free* (usable in a real ensemble): they agree on a mention when their
clusters share >=2 mention starts and the shared set covers >=50% of the smaller cluster.

`python scripts/eval/proposal_overlap.py fcoref` first caches f-coref clusters (needs
`HF_HUB_OFFLINE=1 PYTHONPATH=data/scratch/fc_site`); `... run` does the analysis.
"""

from __future__ import annotations

import collections
import itertools
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/eval"))
import scoreboard as sb  # noqa: E402
from echotales.pipeline.anaphora.discourse import pronoun_category  # noqa: E402
from echotales.pipeline.eval.bookcoref import (  # noqa: E402
    load_bookcoref_record,
    split_into_chapters,
    to_gold_set,
)

FINAL = ROOT / "data/scratch/final"
FC_CACHE = FINAL / "fcoref_dev_clusters.json"
OUT = ROOT / "data/eval/replan/proposal_overlap_dev.json"
PRED = sb.PRED_DIR
NOVEL = sb.NOVEL
PRONOUNS = {"i", "me", "my", "mine", "myself", "you", "your", "yours", "yourself", "he", "she", "him", "his", "hers", "her", "himself", "herself"}
EGIS_POINTS = ("none", "high_precision", "balanced", "experimental")
SETS = {
    "research_all": ["egis_experimental", "booknlp", "maverick_xl", "longdoc", "dualcache", "fcoref"],
    "runnable_egis_fcoref": ["egis_experimental", "fcoref"],
    "runnable_egis_fcoref_booknlp": ["egis_experimental", "fcoref", "booknlp"],
    "external_only": ["booknlp", "maverick_xl", "longdoc", "dualcache", "fcoref"],
}


def dev_chapters():
    doc = load_bookcoref_record(sb.TEST, doc_key=sb.DOC, sentences_jsonl=PRED / "booknlp.jsonl")
    return doc, [c for c in split_into_chapters(doc.tokens) if c[0] <= 20]


def run_fcoref() -> None:
    import fastcoref_compat

    fastcoref_compat.apply()
    from echotales.pipeline.anaphora.fcoref_evidence import FCorefPredictor

    _, chapters = dev_chapters()
    pred = FCorefPredictor(device="cpu")
    t0 = time.perf_counter()
    out = []
    for ch_num, _lo, _hi, text, _sp in chapters:
        cl = pred.predict_clusters([text])[0]
        out.append({"chapter": int(ch_num), "clusters": [[list(map(int, m)) for m in c] for c in cl]})
        print("chapter", int(ch_num), len(cl), f"{time.perf_counter() - t0:.0f}s", flush=True)
    FC_CACHE.write_text(json.dumps({"wallclock_s": round(time.perf_counter() - t0, 1), "device": "cpu", "chapters": out}))


def external_spans(name: str, doc, chapters) -> list:
    """(chapter, start, end, cluster) for a precomputed BOOKCOREF prediction, dev chapters only."""
    ntok = len(doc.tokens)
    if name in ("booknlp", "maverick_xl"):
        return sb.baseline_spans(name, chapters, ntok, 1, 20)
    rec = None
    with (PRED / f"{name}.jsonl").open(encoding="utf-8") as fh:
        for line in fh:
            if '"doc_key": "pride_and_prejudice_1342"' in line or '"doc_key":"pride_and_prejudice_1342"' in line:
                rec = json.loads(line)
                break
    smap = rec["subtoken_map"]
    out = []
    for cid, cl in enumerate(rec["predicted_clusters"]):
        for a, b in cl:
            ta, tb = smap[a], smap[b]
            if ta is None or tb is None or ta < 0 or tb >= ntok or ta > tb:
                continue
            for ch_num, lo, hi, _t, spans in chapters:
                if lo <= ta < hi:
                    if tb < hi:
                        out.append((int(ch_num), spans[ta - lo][0], spans[tb - lo][1], f"{name}{cid}"))
                    break
    return out


def fcoref_spans() -> list | None:
    if not FC_CACHE.exists():
        return None
    out = []
    for c in json.loads(FC_CACHE.read_text())["chapters"]:
        for i, cl in enumerate(c["clusters"]):
            for a, b in cl:
                out.append((c["chapter"], a, b, f"fc{c['chapter']}_{i}"))
    return out


class Gold:
    def __init__(self, doc) -> None:
        g, meta = to_gold_set(doc, novel_id=NOVEL)
        ms = [m for m in g.mentions if 1 <= m.chapter <= 20 and m.identity]
        self.keys = [(int(m.chapter), m.offset, m.offset + len(m.surface)) for m in ms]
        self.ident = {k: m.identity for k, m in zip(self.keys, ms, strict=True)}
        self.mtype = {k: meta[m.key].mention_type if m.key in meta else "other" for k, m in zip(self.keys, ms, strict=True)}
        self.cat = {}
        for k, m in zip(self.keys, ms, strict=True):
            low = m.surface.casefold()
            self.cat[k] = pronoun_category(low) if self.mtype[k] == "PRON" and low in PRONOUNS else None


def outcomes(gold: Gold, spans: list) -> tuple[dict, dict]:
    """Per gold mention 'c'/'w'/'u' under the majority-gold proxy, plus the cluster id of each mention."""
    sm = {(int(c), a, b): cl for c, a, b, cl in spans}
    votes: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    for k in gold.keys:
        cl = sm.get(k)
        if cl is not None and not cl.startswith("__single__"):
            votes[cl][gold.ident[k]] += 1
    maj = {cl: sorted(c.items(), key=lambda kv: (-kv[1], kv[0]))[0][0] for cl, c in votes.items() if sum(c.values()) >= 2}
    res, cid = {}, {}
    for k in gold.keys:
        cl = sm.get(k)
        if cl is None or cl.startswith("__single__") or cl not in maj:
            res[k] = "u"
        else:
            res[k] = "c" if maj[cl] == gold.ident[k] else "w"
            cid[k] = cl
    return res, cid


def cluster_starts(spans: list) -> dict[str, frozenset]:
    d: dict[str, set] = collections.defaultdict(set)
    for c, a, _b, cl in spans:
        if not cl.startswith("__single__"):
            d[cl].add((int(c), a))
    return {k: frozenset(v) for k, v in d.items()}


def agree(sa: frozenset, sb_: frozenset) -> bool:
    inter = len(sa & sb_)
    return inter >= 2 and inter / min(len(sa), len(sb_)) >= 0.5


def rate(n: int, d: int) -> float | None:
    return round(100 * n / d, 2) if d else None


def slice_keys(gold: Gold) -> dict[str, list]:
    s: dict[str, list] = {"ALL": list(gold.keys)}
    for t in ("PRON", "PROP", "NOM"):
        s[f"type_{t}"] = [k for k in gold.keys if gold.mtype[k] == t]
    for c in sorted({v for v in gold.cat.values() if v}):
        s[f"pron_{c}"] = [k for k in gold.keys if gold.cat[k] == c]
    s["pron_other"] = [k for k in gold.keys if gold.mtype[k] == "PRON" and gold.cat[k] is None]
    return s


def analyse(gold, out: dict, cids: dict, starts: dict, names: list[str], keys: list) -> dict:
    n = len(keys)
    single = {}
    for s in names:
        c = sum(out[s][k] == "c" for k in keys)
        w = sum(out[s][k] == "w" for k in keys)
        single[s] = {"correct": c, "wrong": w, "unlinked": n - c - w, "precision_pct": rate(c, c + w), "recall_pct": rate(c, n), "wrong_per_100_gold": rate(w, n)}
    best = max(names, key=lambda s: single[s]["recall_pct"] or 0)
    union = sum(any(out[s][k] == "c" for s in names) for k in keys)
    # error overlap: share of mentions each system gets wrong or leaves unlinked that another still gets right
    miss = {s: [k for k in keys if out[s][k] != "c"] for s in names}
    rescue = {s: rate(sum(any(out[t][k] == "c" for t in names if t != s) for k in miss[s]), len(miss[s])) for s in names}
    wrong_sets = {s: {k for k in keys if out[s][k] == "w"} for s in names}
    pair = {}
    for a, b in itertools.combinations(names, 2):
        both_w = len(wrong_sets[a] & wrong_sets[b])
        uni_w = len(wrong_sets[a] | wrong_sets[b])
        wrong_a_b_right = sum(1 for k in wrong_sets[a] if out[b][k] == "c")
        pair[f"{a}|{b}"] = {
            "both_wrong": both_w,
            "wrong_jaccard": round(both_w / uni_w, 3) if uni_w else None,
            "a_wrong_b_correct": wrong_a_b_right,
            "b_wrong_a_correct": sum(1 for k in wrong_sets[b] if out[a][k] == "c"),
            "pair_union_recall_pct": rate(sum(out[a][k] == "c" or out[b][k] == "c" for k in keys), n),
        }
    # agreement (gold-free co-membership) among the systems that link the mention
    buckets: dict[str, list[float]] = collections.defaultdict(lambda: [0, 0])  # label -> [mentions, correct]
    for k in keys:
        linkers = [s for s in names if k in cids[s]]
        if not linkers:
            buckets["no_system_links"][0] += 1
            continue
        parent = {s: s for s in linkers}

        def find(x, parent=parent):
            while parent[x] != x:
                x = parent[x]
            return x

        for a, b in itertools.combinations(linkers, 2):
            if agree(starts[a][cids[a][k]], starts[b][cids[b][k]]):
                parent[find(a)] = find(b)
        groups = collections.defaultdict(list)
        for s in linkers:
            groups[find(s)].append(s)
        top = max(groups.values(), key=len)
        ok = sum(out[s][k] == "c" for s in top) * 2 > len(top)
        label = "one_linker" if len(linkers) == 1 else (f"agree_{len(top)}_unanimous" if len(groups) == 1 else f"agree_{len(top)}_with_disagreement")
        buckets[label][0] += 1
        buckets[label][1] += int(ok)
    two_plus = [sum(v[0] for lb, v in buckets.items() if lb.startswith("agree_") and not lb.startswith("agree_1")), sum(v[1] for lb, v in buckets.items() if lb.startswith("agree_") and not lb.startswith("agree_1"))]
    one_group = [sum(v[0] for lb, v in buckets.items() if lb.endswith("unanimous")), sum(v[1] for lb, v in buckets.items() if lb.endswith("unanimous"))]
    disagree = [sum(v[0] for lb, v in buckets.items() if lb.endswith("with_disagreement")), sum(v[1] for lb, v in buckets.items() if lb.endswith("with_disagreement"))]
    return {
        "n_gold": n,
        "single": single,
        "best_single_by_recall": best,
        "union_recall_pct": rate(union, n),
        "union_gain_over_best_single_pts": round(100 * union / n - (single[best]["recall_pct"] or 0), 2) if n else None,
        "share_of_each_systems_misses_rescued_by_another_pct": rescue,
        "agreement_buckets": {lb: {"mentions": v[0], "group_correct": v[1], "precision_pct": rate(v[1], v[0])} for lb, v in sorted(buckets.items())},
        "precision_pct_when_2plus_agree": rate(two_plus[1], two_plus[0]),
        "precision_pct_unanimous_among_linkers_2plus": rate(one_group[1], one_group[0]),
        "precision_pct_when_linkers_disagree_top_group": rate(disagree[1], disagree[0]),
        "mentions_2plus_agree": two_plus[0],
        "pairwise": pair,
    }


def run() -> None:
    t0 = time.perf_counter()
    doc, chapters = dev_chapters()
    gold = Gold(doc)
    spans: dict[str, list] = {}
    for p in EGIS_POINTS:
        spans[f"egis_{p}"] = [tuple(x) for x in json.loads((FINAL / f"dev_{p}.json").read_text()) if 1 <= int(x[0]) <= 20]
    for n in ("booknlp", "maverick_xl", "longdoc", "dualcache"):
        spans[n] = external_spans(n, doc, chapters)
    fc = fcoref_spans()
    note = {}
    if fc is None:
        note["fcoref"] = "not available: run the fcoref subcommand first"
    else:
        spans["fcoref"] = fc
        note["fcoref"] = f"run on dev chapters on CPU, wallclock {json.loads(FC_CACHE.read_text())['wallclock_s']}s, chapter-local clusters"
    out, cids, starts = {}, {}, {}
    for s, sp in spans.items():
        out[s], cids[s] = outcomes(gold, sp)
        starts[s] = cluster_starts(sp)
    slices = slice_keys(gold)
    res: dict = {
        "split": "P&P dev ch1-20, majority-gold proxy (scoreboard definition; clusters with <2 gold mentions count as unlinked)",
        "n_gold": len(gold.keys),
        "systems": sorted(spans),
        "notes": {**note, "licence": "maverick_xl, longdoc, dualcache predictions are CC BY-NC research ceilings, not runnable in the product; booknlp and f-coref are MIT",
                  "booknlp_persons_only": "BookNLP exposes person clusters only; others cover all entity types", "span_matching": "exact (chapter,start,end) as in the scoreboard; a system whose boundary differs counts the mention as unlinked"},
        "per_system_all_egis_points": {s: analyse(gold, out, cids, starts, [s], slices["ALL"])["single"][s] for s in spans},
        "per_system_by_slice": {sl: {s: analyse(gold, out, cids, starts, [s], ks)["single"][s] for s in spans} for sl, ks in slices.items()},
        "sets": {},
    }
    for sname, members in SETS.items():
        have = [m for m in members if m in spans]
        if len(have) < 2:
            continue
        res["sets"][sname] = {"members": have, "slices": {sl: analyse(gold, out, cids, starts, have, ks) for sl, ks in slices.items()}}
    # Gate 'B proposals': union recall +5 over best single AND precision on agreement > best single precision.
    gate = {}
    for sname, body in res["sets"].items():
        a = body["slices"]["ALL"]
        bp = max((v["precision_pct"] or 0) for v in a["single"].values())
        bsp = a["single"][a["best_single_by_recall"]]["precision_pct"]
        gate[sname] = {
            "union_recall_gain_pts": a["union_gain_over_best_single_pts"],
            "precision_when_2plus_agree": a["precision_pct_when_2plus_agree"],
            "best_single_precision": bp,
            "best_recall_single_precision": bsp,
            "meets_union_gain_5pts": (a["union_gain_over_best_single_pts"] or 0) >= 5,
            "agreement_precision_above_best_single": (a["precision_pct_when_2plus_agree"] or 0) > bp,
        }
    res["gate_B_proposals"] = gate
    res["wallclock_s"] = round(time.perf_counter() - t0, 1)
    OUT.write_text(json.dumps(res, indent=1) + "\n")
    print(json.dumps(res["gate_B_proposals"], indent=1))
    for s, v in res["per_system_all_egis_points"].items():
        print(s, v)


if __name__ == "__main__":
    {"fcoref": run_fcoref, "run": run}[sys.argv[1] if len(sys.argv) > 1 else "run"]()
