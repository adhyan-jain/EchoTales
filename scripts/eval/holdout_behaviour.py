"""Phase O: BEHAVIOUR-ONLY runs on public-domain Gutenberg texts that were not used in the design.

No gold exists for these books, so nothing here is an accuracy claim: only link rate, frames per type, continuity
proposals, designation types and a leak check (`compile_generation_state` at observer READER, early position, must
not expose a Self whose first appearance is later). Stub LLM, CPU, scratch DBs under data/scratch/replan/holdouts/.
Source text is never written to the output.

    ECHOTALES_LLM_MODE=stub python scripts/eval/holdout_behaviour.py [--chapters 10] [--only pg1184]
    HF_HUB_OFFLINE=1 PYTHONPATH=data/scratch/fc_site ECHOTALES_LLM_MODE=stub \
        python scripts/eval/holdout_behaviour.py --detector multichannel      # WP14: real detector + f-coref checker

The first run (heuristic detector) emitted no pronoun mentions at all, so its link rate was 0/0. `--detector multichannel`
(CPU GLiNER) detects pronouns, then runs the discourse linker, and on a second pass (discourse links retracted, as in
wp5_prepare) the f-coref proposal checker. Results go under `real_detector`; the stub run stays under `books`.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

os.environ.setdefault("ECHOTALES_LLM_MODE", "stub")
ROOT = Path(__file__).resolve().parents[2]

#: genre -> (gutenberg id, dir, why it was picked). Chosen from the local PD pool by grep for ids absent from every
#: design/prereg doc (docs/research, docs/design, data/eval). Jekyll & Hyde (pg43, the local "double" book) is excluded
#: because PD_EVENTS_NOTES used it; no Regency text exists locally that was not used (P&P is the design book).
BOOKS = {
    "social_realism": ("3322", "pd_gutenberg", "East Lynne (Victorian domestic; no unused Regency text is local)"),
    "detective": ("28164", "pd_gutenberg_v7", "The Big Bow Mystery (locked-room detective)"),
    "first_person_unreliable": ("69087", "pd_gutenberg_v7", "The Murder of Roger Ackroyd (unreliable first-person narrator)"),
    "sf": ("72", "pd_gutenberg_v7", "Thuvia, Maid of Mars (SF romance; no clone/double text is local that was unused in design; The Invisible Man pg5230 is in LitBank so skipped)"),
    "translated": ("1184", "pd_gutenberg", "The Count of Monte Cristo (French, in English translation; many assumed identities)"),
}


def strip_gutenberg(text: str) -> str:
    a = re.search(r"\*\*\* ?START OF (THE|THIS) PROJECT GUTENBERG.*\n", text)
    b = re.search(r"\*\*\* ?END OF (THE|THIS) PROJECT GUTENBERG", text)
    return text[a.end() : b.start()] if a and b else text


_HEAD = re.compile(r"^[ \t]*(?:CHAPTER|Chapter)[ \t]+([IVXLC]+|\d+)\b[^\n]*$", re.M)


def _roman(s: str) -> int:
    v = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100}
    t = [v[c] for c in s]
    return sum(-x if i + 1 < len(t) and x < t[i + 1] else x for i, x in enumerate(t))


def normalise_headings(text: str, n_ch: int) -> str:
    """The repo text adapter only recognises arabic `Chapter N`; Gutenberg uses roman numerals, which left the whole book as
    ONE chapter (first run: chapters_run=1, 600+ Selves). Rewrite headings to arabic, drop a table of contents (the numbering
    restarts at 1), and cut after chapter n_ch so the run is a bounded prefix."""
    heads: list[tuple[int, int, int]] = []
    for m in _HEAD.finditer(text):
        tok = m.group(1)
        n = int(tok) if tok.isdigit() else _roman(tok)
        if n == 1:
            heads = []
        heads.append((m.start(), m.end(), n))
    if not heads:
        return text
    pieces = []
    for i, (_a, b, n) in enumerate(heads):
        if n > n_ch:
            break
        end = heads[i + 1][0] if i + 1 < len(heads) else len(text)
        pieces.append(f"Chapter {n}\n" + text[b:end])
    return "\n".join(pieces)


def run_one(genre: str, pgid: str, folder: str, why: str, n_ch: int, detector: str = "heuristic") -> dict:
    from echotales.core.enums import OBSERVER_READER
    from echotales.core.state import compile_generation_state
    from echotales.core.store import Store
    from echotales.pipeline.anaphora.discourse import config_for, link_pronouns_discourse
    from echotales.pipeline.config import Settings
    from echotales.pipeline.ingest.text_source import ingest_text
    from echotales.pipeline.mentions.lexicon import Lexicon
    from echotales.pipeline.mentions.runner import detect_mentions
    from echotales.pipeline.resolve.continuity import propose_continuity
    from echotales.pipeline.resolve.designations import fill_designation_types
    from echotales.pipeline.resolve.runner import resolve_novel
    from echotales.pipeline.segment.runner import segment_novel

    t0 = time.time()
    raw = (ROOT / "data/raw" / folder / f"pg{pgid}.txt").read_text(encoding="utf-8", errors="replace")
    text = normalise_headings(strip_gutenberg(raw), n_ch)
    db = ROOT / f"data/scratch/replan/holdouts/pg{pgid}{'' if detector == 'heuristic' else '_' + detector}.db"
    db.parent.mkdir(parents=True, exist_ok=True)
    db.unlink(missing_ok=True)
    st = Store(str(db))
    nid = f"pg{pgid}"
    ingest_text(st, nid, why, text)
    all_ch = [c.number for c in st.iter_chapters(nid)]
    keep = sorted(all_ch)[:n_ch]
    # bounded prefix, as every other behaviour run: chapters beyond the prefix are dropped from the scratch DB only.
    st.conn.execute("DELETE FROM chapter WHERE novel_id=? AND number>?", (nid, keep[-1] if keep else 0))
    st.conn.commit()
    cfg = Settings(
        mentions_detector=detector, frame_segmentation=True, designation_typing=True,
        continuity_proposals=True, discourse_pronouns=True,
    )
    seg = segment_novel(nid, st, frames=True)
    mrep = detect_mentions(nid, st, lexicon=Lexicon(), settings=cfg)
    resolve_novel(nid, st, lexicon=Lexicon(), settings=cfg)
    chapters = [float(c.number) for c in st.iter_chapters(nid)]
    drep = link_pronouns_discourse(st, nid, chapters=chapters, config=config_for("experimental"))
    prop = None
    if detector != "heuristic":
        from echotales.pipeline.anaphora import proposal_checker as pc
        from echotales.pipeline.anaphora.discourse import retract_discourse_links
        from echotales.pipeline.anaphora.fcoref_evidence import FCorefPredictor, apply_coref_evidence

        retract_discourse_links(st, nid)
        predictor = FCorefPredictor(device="cpu")
        apply_coref_evidence(st, nid, predictor=predictor, conflict_policy="decline")
        clusters = pc.predict_chapter_clusters(st, nid, predictor, chapters)
        props, n_pron = pc.build_proposals(st, nid, clusters, chapters=chapters)
        hrep = pc.apply_proposals(st, nid, props, pc.HybridScorer.default(), min_p=0.15)  # frozen hybrid_high_coverage point
        prop = {"pronouns_unresolved_at_check": n_pron, "candidates": hrep.candidates, "rejected_by_checker": hrep.rejected_by_checker,
                "promoted": hrep.promoted, "promoted_rate_pct": round(100 * hrep.promoted / max(n_pron, 1), 1),
                "by_source": hrep.by_source, "violations": hrep.violations}
        st.conn.commit()
    des = fill_designation_types(st, nid)
    cont = propose_continuity(nid, st)
    selves = st.conn.execute("SELECT id, first_chapter FROM self_entity WHERE novel_id=?", (nid,)).fetchall()
    first = {r[0]: r[1] for r in selves}
    # Leak check: at the READER's position in chapter 2, no Self first seen later may be visible or carry allowed facts.
    pos_ch = float(keep[min(1, len(keep) - 1)]) if keep else 1.0
    leaks, compiled = 0, 0
    for sid in first:
        gs = compile_generation_state(st, nid, [sid], position=pos_ch, observer_id=OBSERVER_READER)
        compiled += 1
        if first[sid] > pos_ch and (gs.visible_identities or gs.allowed_facts):
            leaks += 1
    st.close()
    return {
        "genre": genre, "gutenberg_id": pgid, "title_note": why, "chapters_run": len(chapters),
        "chapters_available": len(all_ch), "scratch_db": str(db.relative_to(ROOT)),
        "frames_per_type": dict(seg.frames), "segments": seg.segments,
        "mentions": getattr(mrep, "mentions", None) if not isinstance(mrep, dict) else mrep,
        "detector": detector, "proposal_checker": prop,
        "discourse_pronouns_seen": drep.pronouns_seen, "discourse_linked": drep.linked,
        "link_rate_pct": round(100 * drep.linked / max(drep.pronouns_seen, 1), 1),
        "designation_types": des.by_type, "designation_bindings_seen": des.bindings_seen,
        "continuity_proposals": cont.proposed, "continuity_by_kind": cont.by_kind,
        "selves": len(first), "leak_check": {"observer": OBSERVER_READER, "position_chapter": pos_ch,
                                            "selves_compiled": compiled, "leaks": leaks},
        "seconds": round(time.time() - t0, 1),
    }


def main() -> None:
    sys.path.insert(0, str(ROOT / "scripts/eval"))
    ap = argparse.ArgumentParser()
    ap.add_argument("--chapters", type=int, default=10)
    ap.add_argument("--only")
    ap.add_argument("--detector", default="heuristic", choices=["heuristic", "multichannel", "fast"])
    a = ap.parse_args()
    out_p = ROOT / "data/eval/replan/holdout_behaviour.json"
    out = json.loads(out_p.read_text()) if out_p.exists() else {}
    out["label"] = "NO GOLD, BEHAVIOUR ONLY: not an accuracy claim; nothing here is scored against labels"
    real = a.detector != "heuristic"
    if real:
        import fastcoref_compat

        fastcoref_compat.apply()
    key = "real_detector" if real else "books"
    out.setdefault("settings_by_run", {})[key] = (f"stub LLM, CPU, {a.detector} detector (GLiNER), discourse linker (experimental) then f-coref proposal checker (min_p 0.15) after retracting discourse links"
                                                  if real else "stub LLM, CPU, heuristic detector (emits no pronoun mentions: link rate 0/0), discourse linker")
    out["settings"] = "see settings_by_run; common: stub LLM, CPU, frame_segmentation + designation_typing + continuity_proposals + discourse linker (experimental point)"
    lb = {p.name.split("_")[0] for p in (ROOT / "data/external/litbank/original").glob("*.txt")}
    out["litbank_overlap"] = {g: (v[0] in lb) for g, v in BOOKS.items()}
    out["litbank_note"] = "True means the book is among LitBank's 100 (possible training contamination for models trained on it); all chosen books should be False"
    out["golemcoref"] = "not available locally; no download without a licence check (recorded, not run)"
    out.setdefault(key, {})
    for genre, (pgid, folder, why) in BOOKS.items():
        if a.only and a.only != f"pg{pgid}":
            continue
        r = run_one(genre, pgid, folder, why, a.chapters, a.detector)
        out[key][genre] = r
        print(genre, {k: r[k] for k in ("chapters_run", "link_rate_pct", "continuity_proposals")}, r["leak_check"], flush=True)
        out_p.write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
