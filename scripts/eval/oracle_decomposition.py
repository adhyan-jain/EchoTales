"""Oracle decomposition on P&P dev (ch 1-20): which loss stage dominates, each oracle measured alone.

Why (Phase A / Gate 1 of the replan): the earlier ceiling (`oracle_ceiling.py`) lifted whole mention types
at once, so it could not say whether pronoun loss is *attribution* (who speaks / is addressed), *candidate
retrieval* (the right entity never offered) or *ranking*. Each oracle below reads gold on purpose, changes
exactly one stage of the frozen EGIS dev output and is a ceiling for prioritising work, never a result.

Span-level oracles (no linker re-run): gold mentions, gold identity per mention type (PRON/PROP/NOM).
Linker oracles (discourse linker re-run on a scratch copy of the frozen dev.db with `overrides`):
gold speaker, gold addressee (PDNC quotation_info mapped onto the dev text by `pdnc_map.py`), gold candidate
set (the gold Self injected into every third-person pronoun's candidate list at same-sentence salience).
Baselines are the frozen `balanced` and `experimental` operating points; the re-run without overrides is
checked against the frozen span files first.
"""

from __future__ import annotations

import collections
import json
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/eval"))
import pdnc_map  # noqa: E402
import scoreboard as sb  # noqa: E402
from echotales.core.enums import TargetKind  # noqa: E402
from echotales.core.store import Store  # noqa: E402
from echotales.pipeline.anaphora.discourse import config_for, link_pronouns_discourse  # noqa: E402
from echotales.pipeline.eval.bookcoref import (  # noqa: E402
    load_bookcoref_record,
    system_mentions_from_store,
    to_gold_set,
)
from echotales.pipeline.eval.gold import GoldSet  # noqa: E402

NOVEL = "pride-and-prejudice"
FINAL = ROOT / "data/scratch/final"
DB = FINAL / "dev.db"
WORK = ROOT / "data/scratch/final/_oracle_work.db"
OUT = ROOT / "data/eval/replan/oracle_decomposition_dev.json"
POINTS = ("balanced", "experimental")
THIRD = {"he", "him", "his", "himself", "she", "her", "hers", "herself"}
KEEP = ("LEA_P", "LEA_R", "LEA_F1", "CoNLL_F1", "wrong_per_100_gold", "wrong_per_100_linked", "linked_coverage_pct")


def split_stats(gold_map: dict, sys_map: dict) -> dict:
    """Split errors, reported apart from wrong merges: a gold entity whose linked mentions sit in >1 cluster."""
    per: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    for sp, ident in gold_map.items():
        cl = sys_map.get(sp)
        if cl is not None and not cl.startswith("__single__"):
            per[ident][cl] += 1
    sizes = collections.Counter(cl for cl in sys_map.values() if not cl.startswith("__single__"))
    split_entities = sum(1 for c in per.values() if len(c) > 1)
    excess = sum(len(c) - 1 for c in per.values())
    minority = sum(sum(c.values()) - c.most_common(1)[0][1] for c in per.values())
    return {
        "gold_entities_linked": len(per),
        "split_entities": split_entities,
        "split_excess_clusters": excess,
        "mentions_outside_entity_main_cluster": minority,
        "multi_mention_clusters": sum(1 for v in sizes.values() if v > 1),
    }


class Ctx:
    def __init__(self) -> None:
        doc = load_bookcoref_record(sb.TEST, doc_key=sb.DOC, sentences_jsonl=sb.PRED_DIR / "booknlp.jsonl")
        g, self.meta = to_gold_set(doc, novel_id=NOVEL)
        self.gold = GoldSet(novel_id=NOVEL, mentions=[m for m in g.mentions if 1 <= m.chapter <= 20])
        self.gm = {(int(m.chapter), m.offset, m.offset + len(m.surface)): m.identity for m in self.gold.mentions if m.identity}
        self.mtype = {
            (int(m.chapter), m.offset, m.offset + len(m.surface)): self.meta[m.key].mention_type
            for m in self.gold.mentions
            if m.key in self.meta
        }
        self.surface = {(int(m.chapter), m.offset, m.offset + len(m.surface)): m.surface for m in self.gold.mentions}
        self.names = {c["name"] for c in doc.characters}

    def score(self, spans: list) -> dict:
        r = sb._score(self.gold, self.meta, [tuple(x) for x in spans])
        sm = {(int(c), a, b): cl for c, a, b, cl in spans}
        out = {k: round(r[k], 2) for k in KEEP}
        out["merge_precision_pct"] = round(100 - r["wrong_per_100_linked"], 2)
        out["wrong_merged_mentions"] = r["wrong_merges"]["wrong"]
        out["linked_mentions"] = r["wrong_merges"]["linked"]
        out["split"] = split_stats(self.gm, sm)
        out["mention_R"] = round(r["mention_R"], 2)
        out["buckets_by_type"] = self.buckets(sm)
        return out

    def buckets(self, sm: dict) -> dict:
        by_cl: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
        for sp, ident in self.gm.items():
            if sp in sm:
                by_cl[sm[sp]][ident] += 1
        maj = {c: n.most_common(1)[0][0] for c, n in by_cl.items()}
        t: dict = collections.defaultdict(collections.Counter)
        for sp, ident in self.gm.items():
            mt = self.mtype.get(sp, "other")
            if sp not in sm:
                b = "undetected"
            elif sm[sp].startswith("__single__"):
                b = "unlinked"
            else:
                b = "correct" if maj.get(sm[sp]) == ident else "wrong"
            t[mt][b] += 1
        return {k: dict(v) for k, v in sorted(t.items())}


def majority_entity(ctx: Ctx, spans: list) -> dict[str, str]:
    votes: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    sm = {(int(c), a, b): cl for c, a, b, cl in spans}
    for sp, ident in ctx.gm.items():
        cl = sm.get(sp)
        if cl is not None and not cl.startswith("__single__"):
            votes[ident][cl] += 1
    return {i: c.most_common(1)[0][0] for i, c in votes.items()}


def oracle_gold_mentions(ctx: Ctx, spans: list) -> list:
    """Perfect mention detection: system spans = gold spans; undetected ones enter as unlinked singletons."""
    sm = {(int(c), a, b): cl for c, a, b, cl in spans}
    out = []
    for sp in ctx.gm:
        out.append((float(sp[0]), sp[1], sp[2], sm.get(sp, f"__single__gm{sp}")))
    return out


def oracle_identity(ctx: Ctx, spans: list, mtype: str) -> list:
    """Every gold mention of `mtype` is placed in the entity that most often carries its gold identity."""
    ent = majority_entity(ctx, spans)
    sm = {(float(c), a, b): cl for c, a, b, cl in spans}
    for sp, ident in ctx.gm.items():
        if ctx.mtype.get(sp) == mtype and ident in ent:
            sm[(float(sp[0]), sp[1], sp[2])] = ent[ident]
    return [(c, a, b, cl) for (c, a, b), cl in sm.items()]


def self_map(ctx: Ctx, store: Store) -> dict[str, str]:
    """BOOKCOREF identity -> EGIS Self id by majority over already-linked gold mentions (dev.db is the no-discourse state)."""
    votes: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    for m in store.get_mentions(NOVEL):
        if m.target_kind == TargetKind.SELF and m.target_id and m.chapter <= 20:
            ident = ctx.gm.get((int(m.chapter), m.offset, m.offset + len(m.text)))
            if ident:
                votes[ident][m.target_id] += 1
    return {i: c.most_common(1)[0][0] for i, c in votes.items()}


def build_overrides(ctx: Ctx, smap: dict[str, str]) -> tuple[dict, dict]:
    pm = pdnc_map.build()
    assigned = pdnc_map.assign(pm)
    n_sys_quotes = sum(len(v) for v in pm["sys_quotes"].values())
    speaker, addr = {}, {}
    st = collections.Counter()
    for (ch, qi), q in assigned.items():
        ident = pdnc_map.NAME_MAP.get(q["speaker"], q["speaker"])
        if ident in smap:
            speaker[(float(ch), 0, qi)] = smap[ident]
        else:
            st["speaker_no_self"] += 1
        ads = q["addressees"]
        if len(ads) == 1:
            aid = pdnc_map.NAME_MAP.get(ads[0], ads[0])
            if aid in smap:
                addr[(float(ch), 0, qi)] = smap[aid]
            else:
                st["addressee_no_self"] += 1
        else:
            st["addressee_not_single"] += 1
    cov = {
        **pm["stats"],
        "system_quotes_dev": n_sys_quotes,
        "system_quotes_with_gold_speaker_mapped": len(assigned),
        "system_quotes_speaker_override": len(speaker),
        "system_quotes_addressee_override": len(addr),
        **dict(st),
    }
    return {"speaker": speaker, "addressee": addr}, cov


def relink(ctx: Ctx, point: str, overrides: dict | None, trace: list | None = None) -> list:
    shutil.copy(DB, WORK)
    st = Store(str(WORK))
    link_pronouns_discourse(
        st, NOVEL, chapters=[float(i) for i in range(1, 21)], config=config_for(point), trace=trace, overrides=overrides
    )
    sp = system_mentions_from_store(st, NOVEL, persons_only=True)
    st.close()
    return sp


def main() -> None:
    t0 = time.perf_counter()
    ctx = Ctx()
    shutil.copy(DB, WORK)
    st = Store(str(WORK))
    smap = self_map(ctx, st)
    st.close()
    ov, cov = build_overrides(ctx, smap)
    cand = {}
    for sp, ident in ctx.gm.items():
        if ctx.mtype.get(sp) == "PRON" and ctx.surface[sp].casefold() in THIRD and ident in smap:
            cand[(float(sp[0]), 0, sp[1])] = smap[ident]
    cov["third_person_pronouns_with_gold_self"] = len(cand)
    cov["gold_identities_with_self"] = len(smap)
    result: dict = {
        "split": "P&P dev ch1-20 (no chapter 21+ text or label read)",
        "n_gold": len(ctx.gm),
        "label": "oracles read gold on purpose: ceilings for prioritising work, not results",
        "pdnc_mapping_coverage": cov,
        "definitions": {
            "merge_precision_pct": "100 - wrong_per_100_linked (share of linked gold mentions in a cluster whose majority gold entity is theirs)",
            "split": "gold entities whose linked mentions sit in more than one non-singleton cluster; reported apart from wrong merges",
            "gold_candidate_set": "gold Self injected into each third-person pronoun candidate list at same-sentence salience; existing scorer, gender/margin rules still decide; first/second person unaffected",
            "speaker_addressee": "quote override applied before turn alternation; only quotes with a PDNC gold speaker (or a single gold addressee) that maps to an EGIS Self are overridden",
        },
        "points": {},
    }
    for point in POINTS:
        frozen = [tuple(x) for x in json.loads((FINAL / f"dev_{point}.json").read_text())]
        trace: list = []
        base_spans = relink(ctx, point, None, trace)
        same = {(int(c), a, b, cl) for c, a, b, cl in frozen} == {(int(c), a, b, cl) for c, a, b, cl in base_spans}
        # Cluster ids are Self ids / mention ids, so exact equality is a strong reproducibility check.
        res = {"rerun_equals_frozen_spans": same, "baseline": ctx.score(frozen), "oracles": {}}
        base = res["baseline"]
        # Speaker accuracy of the unmodified linker on mapped quotes (cross-check of the PDNC mapping).
        acc = collections.defaultdict(lambda: [0, 0])
        for t in trace:
            k = (float(t["chapter"]), t["block"], t["quote"])
            if k in ov["speaker"] and t["speaker"] is not None:
                a = acc[t["speaker_src"] or "none"]
                a[0] += 1
                a[1] += int(t["speaker"] == ov["speaker"][k])
        res["baseline_speaker_accuracy_vs_pdnc"] = {s: {"n": n, "correct": c, "pct": round(100 * c / n, 1)} for s, (n, c) in sorted(acc.items())}
        oracles = {
            "gold_mentions": oracle_gold_mentions(ctx, frozen),
            "gold_identity_PRON": oracle_identity(ctx, frozen, "PRON"),
            "gold_identity_PROP": oracle_identity(ctx, frozen, "PROP"),
            "gold_identity_NOM": oracle_identity(ctx, frozen, "NOM"),
            "gold_speaker": relink(ctx, point, {"speaker": ov["speaker"]}),
            "gold_addressee": relink(ctx, point, {"addressee": ov["addressee"]}),
            "gold_speaker_and_addressee": relink(ctx, point, ov),
            "gold_candidate_set": relink(ctx, point, {"candidates": cand}),
            "gold_attribution_and_candidates": relink(ctx, point, {**ov, "candidates": cand}),
        }
        for name, spans in oracles.items():
            sc = ctx.score(spans)
            sc["delta_vs_baseline"] = {k: round(sc[k] - base[k], 2) for k in KEEP}
            res["oracles"][name] = sc
            print(point, name, {k: sc[k] for k in ("LEA_F1", "CoNLL_F1", "wrong_per_100_gold", "linked_coverage_pct")}, flush=True)
        result["points"][point] = res
    result["summary_LEA_F1_delta"] = {
        pt: {n: o["delta_vs_baseline"]["LEA_F1"] for n, o in r["oracles"].items()} for pt, r in result["points"].items()
    }
    result["wallclock_s"] = round(time.perf_counter() - t0, 1)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(result, indent=1) + "\n")
    print("wrote", OUT)


if __name__ == "__main__":
    main()
