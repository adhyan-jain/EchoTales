"""Qualitative behaviour check of the discourse linker on LotM, ORV and RI. NOT an accuracy result.

Their gold is silver (model-drafted, a handful of identities) or still being annotated by hand, so nothing here
scores correctness. It checks that the linker (a) runs on other genres and on multi-block chapters, (b) abstains
sensibly, (c) never touches alias bindings, and writes a spot-check sheet (surface, chosen entity, route,
confidence, context) so a human can judge links. Works on a sqlite-backup copy; the source DB is not modified.
"""

from __future__ import annotations

import json
import random
import sqlite3
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
from echotales.core.enums import ResolutionMethod  # noqa: E402
from echotales.core.store import Store  # noqa: E402
from echotales.pipeline.anaphora.discourse import (  # noqa: E402
    OPERATING_POINTS,
    config_for,
    link_pronouns_discourse,
    retract_discourse_links,
)
from echotales.pipeline.anaphora.fcoref_evidence import (  # noqa: E402
    FCorefPredictor,
    apply_coref_evidence,
)
from echotales.pipeline.config import Settings  # noqa: E402
from echotales.pipeline.mentions.lexicon import Lexicon  # noqa: E402
from echotales.pipeline.mentions.runner import detect_mentions  # noqa: E402
from echotales.pipeline.resolve.runner import resolve_novel  # noqa: E402

DBS = {"lotm": "lord-of-the-mysteries.db", "orv": "omniscient-readers-viewpoint.db", "ri": "reverend-insanity.db"}
MAX_CHAPTER = 6.0  # bounded: behaviour checks, not full-volume runs (multichannel detection is the cost)


def copy_db(src: Path, dst: Path) -> None:
    dst.unlink(missing_ok=True)
    a, b = sqlite3.connect(f"file:{src}?mode=ro", uri=True), sqlite3.connect(dst)
    a.backup(b)
    a.close()
    b.close()


def main() -> None:
    sys.path.insert(0, str(ROOT / "scripts/eval"))
    import fastcoref_compat

    fastcoref_compat.apply()
    out: dict = {"note": "behaviour only, not accuracy; gold for these novels is silver or in progress", "novels": {}}
    rng = random.Random(3)
    for key, name in DBS.items():
        src = ROOT / "data/db" / name
        if not src.exists():
            continue
        work = ROOT / f"data/scratch/behavior_{key}.db"
        copy_db(src, work)
        st = Store(str(work))
        nid = st.conn.execute("SELECT id FROM novel LIMIT 1").fetchone()[0]
        # The shipped DBs predate EGIS and hold no pronoun mentions at all, so re-detect (multichannel) and
        # re-resolve a chapter prefix on the scratch copy, exactly as the P&P runs do.
        st.conn.execute("DELETE FROM mention WHERE novel_id=?", (nid,))
        st.conn.execute("DELETE FROM alias_binding WHERE novel_id=?", (nid,))
        st.conn.commit()
        cfg = Settings(mentions_detector="multichannel")
        detect_mentions(nid, st, lexicon=Lexicon(), settings=cfg)
        resolve_novel(nid, st, lexicon=Lexicon(), settings=cfg)
        apply_coref_evidence(st, nid, predictor=FCorefPredictor(device="cpu"), conflict_policy="decline")
        st.conn.commit()
        chapters = [float(r["number"]) for r in st.conn.execute("SELECT number FROM chapter WHERE novel_id=? AND number<=? ORDER BY number", (nid, MAX_CHAPTER))]
        pre_alias = st.conn.execute("SELECT COUNT(*) FROM alias_binding WHERE novel_id=?", (nid,)).fetchone()[0]  # after re-resolve, before the linker
        entry: dict = {"novel_id": nid, "chapters": len(chapters), "points": {}}
        sample = []
        for point in OPERATING_POINTS:
            retract_discourse_links(st, nid)
            rep = link_pronouns_discourse(st, nid, chapters=chapters, config=config_for(point))
            entry["points"][point] = {
                "pronouns_seen": rep.pronouns_seen, "linked": rep.linked,
                "link_rate_pct": round(100 * rep.linked / max(rep.pronouns_seen, 1), 1),
                "by_rule": dict(rep.by_rule), "abstained_low_confidence": rep.abstained_low_confidence,
                "abstained_no_speaker": rep.abstained_no_speaker, "abstained_ambiguous": rep.abstained_ambiguous,
            }
        # sample from the experimental point for the human spot-check sheet
        links = [m for m in st.get_mentions(nid) if m.method == ResolutionMethod.PRONOUN_DISCOURSE and m.chapter in chapters]
        for m in rng.sample(links, min(15, len(links))):
            ch = st.get_chapter(nid, m.chapter)
            text = ch.blocks[m.block_index].text if ch and m.block_index < len(ch.blocks) else ""
            # snippet only: source text is never committed
            sample.append({"chapter": m.chapter, "pronoun": m.text, "entity": m.target_id, "confidence": m.confidence,
                           "evidence": json.loads(m.evidence_json), "context": text[max(0, m.offset - 60): m.offset + 10].replace("\n", " / ")})
        entry["alias_bindings_unchanged"] = st.conn.execute("SELECT COUNT(*) FROM alias_binding WHERE novel_id=?", (nid,)).fetchone()[0] == pre_alias
        entry["method_counts"] = dict(Counter(m.method.value for m in st.get_mentions(nid) if m.method))
        entry["spot_check_sample"] = sample
        out["novels"][key] = entry
        st.close()
        work.unlink(missing_ok=True)
        print(key, {p: (v["linked"], v["link_rate_pct"]) for p, v in entry["points"].items()}, entry["alias_bindings_unchanged"], flush=True)
    (ROOT / "data/eval/discourse_behavior_other_novels.json").write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
