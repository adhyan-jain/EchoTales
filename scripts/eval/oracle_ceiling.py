"""Upper bound per mention type: how much dev LEA F1 would rise if one mention type were resolved perfectly.

Oracle = for every gold mention of the chosen type, put a system span there in the entity that most
often carries that gold identity (majority over already-linked mentions). It reads gold on purpose and is
therefore a *ceiling for prioritising work*, never a result; it is not a system and is not reported as one.
Dev only (P&P ch 1-20).
"""

from __future__ import annotations

import collections
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/eval"))
import scoreboard as sb  # noqa: E402
from echotales.core.store import Store  # noqa: E402
from echotales.pipeline.anaphora.discourse import config_for, link_pronouns_discourse  # noqa: E402
from echotales.pipeline.eval.bookcoref import (  # noqa: E402
    load_bookcoref_record,
    system_mentions_from_store,
    to_gold_set,
)

NOVEL = "pride-and-prejudice"
DB = ROOT / "data/scratch/scoreboard/egis_full_dev.db"
WORK = ROOT / "data/scratch/scoreboard/_ceiling.db"


def main() -> None:
    doc = load_bookcoref_record(sb.TEST, doc_key=sb.DOC, sentences_jsonl=sb.PRED_DIR / "booknlp.jsonl")
    g, meta = to_gold_set(doc, novel_id=NOVEL)
    shutil.copy(DB, WORK)
    st = Store(str(WORK))
    link_pronouns_discourse(st, NOVEL, chapters=[float(i) for i in range(1, 21)], config=config_for("experimental"))
    base = system_mentions_from_store(st, NOVEL, persons_only=True)
    st.close()
    by_span = {(int(c), s, e): cl for c, s, e, cl in base}
    votes: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    for m in g.mentions:
        k = (int(m.chapter), m.offset, m.offset + len(m.surface))
        if m.identity and k in by_span and not by_span[k].startswith("__single__"):
            votes[m.identity][by_span[k]] += 1
    ent = {i: c.most_common(1)[0][0] for i, c in votes.items()}
    out = {"baseline": sb.run({"x": base}, "dev", 0)["systems"]["x"]["point"]}
    out = {"baseline": {k: round(v, 2) for k, v in out["baseline"].items() if k in ("LEA_F1", "CoNLL_F1")}}
    for mtype in ("PRON", "PROP", "NOM"):
        spans = {(c, s, e): cl for c, s, e, cl in base}
        n = 0
        for m in g.mentions:
            mt = meta.get(m.key)
            if m.chapter > 20 or not m.identity or mt is None or mt.mention_type != mtype or m.identity not in ent:
                continue
            spans[(float(m.chapter), m.offset, m.offset + len(m.surface))] = ent[m.identity]
            n += 1
        sc = sb.run({"x": [(c, s, e, cl) for (c, s, e), cl in spans.items()]}, "dev", 0)["systems"]["x"]["point"]
        out[f"oracle_{mtype}"] = {"gold_mentions_set": n, "LEA_F1": round(sc["LEA_F1"], 2), "CoNLL_F1": round(sc["CoNLL_F1"], 2)}
        print(mtype, out[f"oracle_{mtype}"], flush=True)
    (ROOT / "data/eval/oracle_ceiling_dev.json").write_text(json.dumps(out, indent=1) + "\n")


if __name__ == "__main__":
    main()
