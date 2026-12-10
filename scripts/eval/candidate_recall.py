"""Phase F: candidate Recall@K per channel and in union on P&P dev ch 1-20 (R025, R041, R082, R107).

Replay: every gold mention is queried in discourse order against a retriever that has only seen the frozen EGIS run's
resolved mentions strictly before it (same observe() calls the resolver makes). A gold mention is "retrievable"
when its gold entity maps to an EGIS Self (majority vote of exact-span DB mentions) AND that Self already has a
profile at query time; first appearances are reported separately because no retriever can propose an entity it has
never seen. Dev chapters 1-20 only. CPU.
"""

from __future__ import annotations

import collections
import json
import sqlite3
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/eval"))
import proposal_overlap as po  # noqa: E402
from echotales.pipeline.resolve import channels as ch  # noqa: E402
from echotales.pipeline.resolve.retrieve import CandidateRetriever  # noqa: E402
from echotales.pipeline.resolve.runner import _CONTEXT_WINDOW  # noqa: E402

DB = ROOT / "data/scratch/replan/candidate_dev.db"
OUT = ROOT / "data/eval/replan/candidate_recall_dev.json"
KS = (1, 3, 5, 10)
BASE = ("default", "surface", "context")
EXTRA = ("designation", "recent", "persona", "proposal")


def window(text: str, off: int) -> str:
    lo = max(0, off - _CONTEXT_WINDOW // 2)
    return text[lo : lo + _CONTEXT_WINDOW]


def main() -> None:
    t0 = time.perf_counter()
    if not DB.exists():
        import shutil

        DB.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / "data/scratch/final/dev.db", DB)
    doc, chapters = po.dev_chapters()
    gold = po.Gold(doc)
    text = {int(c[0]): c[3] for c in chapters}
    con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    labels = dict(con.execute("select id, canonical_label from self_entity"))
    rows = con.execute(
        "select chapter, offset, end_offset, text, target_id, alias_type from mention where target_id is not null"
        " and chapter<=20 order by chapter, offset"
    ).fetchall()
    dbm = [(int(r[0]), r[1], r[2], r[3], r[4], r[5]) for r in rows]
    start_target = {(c, a): t for c, a, _b, _x, t, _al in dbm}
    # gold identity -> Self, by majority of exactly matching resolved mentions
    votes: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    for k in gold.keys:
        t = start_target.get((k[0], k[1]))
        if t:
            votes[gold.ident[k]][t] += 1
    ident_self = {i: c.most_common(1)[0][0] for i, c in votes.items()}
    # f-coref co-members by (chapter, start)
    fc = json.loads(po.FC_CACHE.read_text())["chapters"]
    cluster_of: dict[tuple[int, int], list[tuple[int, int]]] = {}
    for c in fc:
        for cl in c["clusters"]:
            members = [(c["chapter"], a) for a, _b in cl]
            for m in members:
                cluster_of[m] = members

    r = CandidateRetriever()
    st = ch.ChannelState()
    qi = 0
    queries = sorted(gold.keys)
    stats: dict[str, dict] = {}

    def bucket(name: str) -> dict:
        return stats.setdefault(name, {"n": 0, "first_seen": 0, "unmapped": 0, "hits": collections.defaultdict(lambda: collections.Counter()), "size": collections.Counter()})

    channels_all = list(BASE) + list(EXTRA)
    # sets whose recall is reported: single channels, default+each extra, default+all extras, all channels
    combos = {c: (c,) for c in channels_all}
    combos.update({f"default+{e}": ("default", e) for e in EXTRA})
    combos["default+all_extras"] = ("default", *EXTRA)
    combos["all_channels"] = tuple(channels_all)
    combos.update({f"all_minus_{e}": tuple(c for c in channels_all if c != e) for e in EXTRA})
    # size-matched baseline: the default retriever alone with a 20-candidate budget (union sets average ~18)
    combos["default_top20"] = ("default20",)
    di = 0
    for k in queries:
        chap, a, b = k
        while di < len(dbm) and (dbm[di][0], dbm[di][1]) < (chap, a):
            c2, o2, _e2, t2, tid, al = dbm[di]
            r.observe(tid, t2, window(text[c2], o2), c2, label=labels.get(tid, t2), confirmed=al == "RIGID_NAME")
            st.observe(tid, c2)
            di += 1
        mtype = gold.mtype[k]
        strata = ["all", mtype, "named" if mtype == "PROP" else "non_named"]
        tgt = ident_self.get(gold.ident[k])
        surface = text[chap][a:b]
        for s in strata:
            bk = bucket(s)
            bk["n"] += 1
            if tgt is None:
                bk["unmapped"] += 1
            elif tgt not in r.profiles:
                bk["first_seen"] += 1
        if tgt is None or tgt not in r.profiles:
            continue
        ctx = window(text[chap], a)
        co = [start_target.get(m) for m in cluster_of.get((chap, a), []) if m != (chap, a)]
        ranked = {
            "default": [c.target_id for c in r.retrieve(surface, ctx, k=10)],
            "default20": [c.target_id for c in r.retrieve(surface, ctx, k=20)],
            "surface": ch.surface_channel(r, surface, 10),
            "context": ch.context_channel(r, ctx, 10),
            "designation": ch.designation_channel(r, surface, 10),
            "recent": ch.recent_channel(st, r, 10),
            "persona": ch.persona_channel(st, r, chap, 10),
            "proposal": ch.proposal_channel(r, co, 10),
        }
        for s in strata:
            bk = bucket(s)
            bk.setdefault("eligible", 0)
            bk["eligible"] += 1
            for name, members in combos.items():
                for kk in KS:
                    u = ch.union_topk([ranked[m] for m in members], 20 if members == ("default20",) and kk == 10 else kk)
                    bk["hits"][name][kk] += tgt in u
                    bk["size"][(name, kk)] += len(u)
    def pct(n, d):
        return round(100 * n / d, 2) if d else None

    res = {
        "split": "P&P dev ch1-20 (frozen EGIS run data/scratch/final/dev.db; gold = BOOKCOREF via scoreboard Gold)",
        "n_gold_mentions": len(queries),
        "ks": list(KS),
        "definition": "Recall@K = gold entity's EGIS Self in the union of each listed channel's top-K, among gold mentions whose Self already has a profile (eligible). 'first_seen' = Self not yet observed (unretrievable by any retriever); 'unmapped' = gold entity has no EGIS Self.",
        "channels": {"existing": list(BASE), "new_in_resolve/channels.py": list(EXTRA)},
        "strata": {},
    }
    for s, bk in stats.items():
        el = bk.get("eligible", 0)
        ent = {"n_gold": bk["n"], "unmapped_to_self": bk["unmapped"], "first_appearance_of_self": bk["first_seen"], "eligible": el, "recall_pct": {}, "mean_candidate_set_size": {}}
        for name in combos:
            ent["recall_pct"][name] = {str(kk): pct(bk["hits"][name][kk], el) for kk in KS}
            ent["mean_candidate_set_size"][name] = {str(kk): round(bk["size"][(name, kk)] / el, 1) if el else None for kk in KS}
        # recall counting first appearances and unmapped as misses (the ceiling the whole system sees)
        ent["recall_pct_incl_first_seen_as_miss_K10"] = {name: pct(bk["hits"][name][10], bk["n"] - bk["unmapped"]) for name in ("default", "default+all_extras", "all_channels")}
        ent["marginal_recall_pts_over_default"] = {e: {str(kk): round((ent["recall_pct"][f"default+{e}"][str(kk)] or 0) - (ent["recall_pct"]["default"][str(kk)] or 0), 2) for kk in KS} for e in EXTRA}
        ent["leave_one_out_pts_from_all_channels_K10"] = {
            e: round((ent["recall_pct"]["all_channels"]["10"] or 0) - (ent["recall_pct"][f"all_minus_{e}"]["10"] or 0), 2) for e in EXTRA
        }
        res["strata"][s] = ent
    res["wallclock_s"] = round(time.perf_counter() - t0, 1)
    OUT.write_text(json.dumps(res, indent=1))
    for s in ("named", "all"):
        e = res["strata"][s]
        print(s, "eligible", e["eligible"], "first_seen", e["first_appearance_of_self"], "unmapped", e["unmapped_to_self"])
        for name in ("default", "surface", "context", "designation", "recent", "persona", "proposal", "default+all_extras", "all_channels"):
            print("  ", name, e["recall_pct"][name], e["mean_candidate_set_size"][name]["10"])


if __name__ == "__main__":
    main()
