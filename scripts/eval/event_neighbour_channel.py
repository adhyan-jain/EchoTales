"""Gate 3 probe: does an event-neighbour candidate channel add candidate recall for third-person pronouns? (P&P dev ch1-20)

Channel definitions, per gold third-person pronoun p:
  A recency   : entities (EGIS Self) of resolved non-pronoun mentions in the previous W characters of the chapter.
  B event     : entities that are co-arguments, in a ledger event, of some non-pronoun mention in that same window
                (i.e. "the gold antecedent shares an event with a nearby mention"). Built only from
                mention-bound `ledger_observation` rows (`knowledge/events.py`); entity = today's mention target.
  B_new = B \\ A is what the channel could add. Recall = share of pronouns whose gold antecedent Self is in the set.
Gold antecedent: BookCoref identity mapped to an EGIS Self by `oracle_decomposition.self_map` (same split, ch1-20,
no chapter 21+ text read). The channel is a candidate-recall probe, NOT wired into ranking.

Run: python scripts/eval/event_neighbour_channel.py
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/eval"))
import oracle_decomposition as od  # noqa: E402
from echotales.core.store import Store  # noqa: E402
from echotales.pipeline.knowledge.events import extract_events  # noqa: E402

WORK = ROOT / "data/scratch/replan/pnp_dev_events.db"
OUT = ROOT / "data/eval/replan/event_neighbour_channel.json"
PRON = od.THIRD | {"i", "you", "we", "they", "me", "us", "my", "your", "it", "one"}


def main() -> None:
    WORK.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(od.DB, WORK)
    st = Store(str(WORK))
    rep = extract_events(od.NOVEL, st)
    ctx = od.Ctx()
    smap = od.self_map(ctx, st)
    mentions = {m.id: m for m in st.get_mentions(od.NOVEL)}
    by_ch: dict[float, list] = {}
    for m in mentions.values():
        if m.text.casefold() not in PRON:
            by_ch.setdefault(m.chapter, []).append(m)
    events: dict[float, list[list[str]]] = {}
    for o in st.list_ledger_observations(od.NOVEL):
        ids = [a.mention_id for a in o.arguments if a.mention_id]
        if len(ids) >= 2:
            events.setdefault(o.chapter_from, []).append(ids)
    gold = [
        (sp, smap[ident])
        for sp, ident in ctx.gm.items()
        if ctx.mtype.get(sp) == "PRON" and ctx.surface[sp].casefold() in od.THIRD and ident in smap
    ]
    out: dict = {"events_written": rep.events, "by_class": rep.by_class, "pronouns_with_gold_self": len(gold), "windows": {}}
    for w in (300, 800, 2000):
        n = a_hit = b_hit = ab_hit = new_hit = 0
        a_size = b_size = new_size = 0
        for (ch, s, _e), ant in gold:
            near = [m for m in by_ch.get(float(ch), []) if s - w <= m.offset < s]
            near_ids = {m.id for m in near}
            rec = {m.target_id for m in near if m.target_id}
            ev: set[str] = set()
            for ids in events.get(float(ch), []):
                if near_ids & set(ids):
                    ev |= {mentions[i].target_id for i in ids if mentions[i].target_id}
            new = ev - rec
            n += 1
            a_hit += ant in rec
            b_hit += ant in ev
            ab_hit += ant in (rec | ev)
            new_hit += ant in new
            a_size += len(rec)
            b_size += len(ev)
            new_size += len(new)
        out["windows"][str(w)] = {
            "recency_recall": a_hit / n, "event_channel_recall": b_hit / n, "union_recall": ab_hit / n,
            "recall_added_by_event_channel": new_hit / n, "pronouns_gained": new_hit,
            "mean_candidates_recency": a_size / n, "mean_candidates_event": b_size / n, "mean_new_candidates": new_size / n,
        }
    OUT.write_text(json.dumps(out, indent=2))
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
