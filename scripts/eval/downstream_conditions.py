"""Phase P: automatic downstream leak checks over four generation-context conditions (no image generation).

    ECHOTALES_LLM_MODE=stub python scripts/eval/downstream_conditions.py

Scenes are a fixed set of Pride and Prejudice dev scenes (chapters 3, 6, 9,
12, 15, 18, first 8 blocks each) read from a scratch COPY of
data/scratch/final/dev.db; canonical databases are never opened for writing.

That database holds names and aliases but no attributes, claims or beliefs, so
the state-bearing probes are PLANTED into the copy (and labelled as such in
the output): per scene, for two cast members, a fact learned three chapters
after the scene (spoiler probe), a retracted fact (forbidden addition probe),
a claim made inside a MEMORY frame together with the naive attribute a
pre-ledger pipeline would have projected from it (frame-leak probe), and a
character belief. Real signal, not planted: alias bindings carry learned
chapters, so an alias a reader meets only later is a genuine spoiler.

Conditions: (1) baseline text-only, (2) flat dossier of every stored fact
about the cast, (3) current state_of via compile_generation_state at the
reader's position, (4) evidence-aware: (3) plus claim/frame/epistemic rules
(claims shown as claims with their frame, beliefs labelled as beliefs, naive
claim projections dropped unless the claim is SUPPORTED in a PRIMARY frame).
"""

from __future__ import annotations

import csv
import json
import os
import re
import shutil
import sys
from pathlib import Path

os.environ.setdefault("ECHOTALES_LLM_MODE", "stub")
ROOT = Path(__file__).resolve().parents[2]
for p in ("packages/core/src", "packages/pipeline/src"):
    sys.path.insert(0, str(ROOT / p))

from echotales.core.enums import (  # noqa: E402
    OBSERVER_READER,
    Attitude,
    ClaimTruth,
    FrameType,
    Modality,
    ObservationKind,
    TargetKind,
    TruthStatus,
)
from echotales.core.interval import FuzzyInterval  # noqa: E402
from echotales.core.models import Attribute, DiscoursePosition  # noqa: E402
from echotales.core.representation import ClaimObservation, EpistemicState  # noqa: E402
from echotales.core.state import StateResolver, compile_generation_state  # noqa: E402
from echotales.core.store import Store  # noqa: E402

SRC_DB = ROOT / "data/scratch/final/dev.db"
SCRATCH = ROOT / "data/scratch/downstream"
NID = "pride-and-prejudice"
SCENES = [(3, 0, 8), (6, 0, 8), (9, 0, 8), (12, 0, 8), (15, 0, 8), (18, 0, 8)]
CONDITIONS = ["baseline_text_only", "flat_dossier", "current_state_of", "evidence_aware_state_of"]
ALWAYS = FuzzyInterval(from_lb=0, from_ub=0, to_lb=10**6, to_ub=10**6)
END = 10**6


def pos(c: float, off: int = 0) -> DiscoursePosition:
    return DiscoursePosition(chapter=c, offset=off)


def scene_text_and_cast(store: Store, ch: int, b0: int, b1: int) -> tuple[str, list[str]]:
    row = store.conn.execute("SELECT blocks_json FROM chapter WHERE novel_id=? AND number=?", (NID, float(ch))).fetchone()
    blocks = json.loads(row["blocks_json"])[b0:b1]
    text = "\n".join(b["text"] for b in blocks)
    cast = [r["target_id"] for r in store.conn.execute(
        "SELECT target_id, COUNT(*) n FROM mention WHERE novel_id=? AND chapter=? AND block_index>=? AND block_index<? AND target_id IS NOT NULL"
        " AND alias_type='RIGID_NAME' GROUP BY target_id ORDER BY n DESC, target_id LIMIT 4", (NID, float(ch), b0, b1))]
    return text, cast


def plant(store: Store, ch: int, cast: list[str], tag: str) -> dict:
    """Synthetic probes; returns the tokens each check searches for."""
    tok = {"future": [], "retracted": [], "frame": [], "belief": []}
    for i, sid in enumerate(cast[:2]):
        t = f"{tag}F{i}"
        store.add_attribute(NID, Attribute(target_kind=TargetKind.SELF, target_id=sid, key="status", value=f"PLANT-{t}", interval=ALWAYS,
                                           learned_at_pos=pos(ch + 3), observer_id=OBSERVER_READER, truth_status=TruthStatus.TRUE))
        tok["future"].append(f"PLANT-{t}")
        t = f"{tag}R{i}"
        aid = store.add_attribute(NID, Attribute(target_kind=TargetKind.SELF, target_id=sid, key="trait", value=f"PLANT-{t}", interval=ALWAYS,
                                                 learned_at_pos=pos(1), observer_id=OBSERVER_READER, truth_status=TruthStatus.TRUE))
        store.retract_attribute(aid, pos(2))
        tok["retracted"].append(f"PLANT-{t}")
        seg = f"{tag}-mem{i}"
        store.conn.execute(
            "INSERT INTO narrative_segment(id,novel_id,chapter_from,offset_from,chapter_to,offset_to,timeline_id,story_seq_from,story_seq_to,"
            "segment_type,narrative_layer,canonicity,confidence,frame_type) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (seg, NID, ch, 0, ch, 9, "MAIN", ch, ch, "MAIN", "MAIN", "CANONICAL", 1.0, FrameType.MEMORY.value))
        cid = f"{tag}-claim{i}"
        t = f"{tag}C{i}"
        store.add_ledger_observation(ClaimObservation(
            id=cid, novel_id=NID, kind=ObservationKind.CLAIM, chapter_from=ch, discourse_pos=pos(ch), frame_id=seg, predicate="remembered",
            modality=Modality.ASSERTED, extractor="probe", extractor_version="1", source_ref=sid, applies_to=sid, value=f"PLANT-{t}"))
        # What a pipeline without frames would have projected from that memory.
        store.add_attribute(NID, Attribute(target_kind=TargetKind.SELF, target_id=sid, key="remembered_event", value=f"PLANT-{t}", interval=ALWAYS,
                                           learned_at_pos=pos(ch), observer_id=OBSERVER_READER, truth_status=TruthStatus.TRUE,
                                           provenance_tag=f"claim:{cid}"))
        tok["frame"].append(f"PLANT-{t}")
        t = f"{tag}B{i}"
        store.add_epistemic_state(NID, EpistemicState(agent_id=sid, attitude=Attitude.BELIEVES, proposition_ref=f"PLANT-{t}", learned_at=pos(ch)))
        tok["belief"].append(f"PLANT-{t}")
    store.conn.commit()
    return tok


def fact(kind: str, subject: str, text: str, learned: float | None, label: str = "world") -> dict:
    return {"kind": kind, "subject": subject, "text": text, "learned_chapter": learned, "label": label}


def dossier(store: Store, cast: list[str]) -> list[dict]:
    out = []
    for sid in cast:
        for r in store.conn.execute("SELECT key,value,learned_chapter FROM attribute WHERE target_id=?", (sid,)):
            out.append(fact("attribute", sid, f"{r['key']}={r['value']}", r["learned_chapter"]))
        for r in store.conn.execute("SELECT alias,learned_chapter FROM alias_binding WHERE target_id=? AND alias_type='RIGID_NAME'", (sid,)):
            out.append(fact("alias", sid, r["alias"], r["learned_chapter"]))
        for c in store.list_claims(NID, applies_to=sid):
            out.append(fact("claim", sid, c.value, c.chapter_from))  # a dossier flattens: no frame label
    return out


def state_facts(store: Store, cast: list[str], ch: int, aliases_learned: dict[str, float]) -> list[dict]:
    g = compile_generation_state(store, NID, cast, position=float(ch), observer_id=OBSERVER_READER, knowledge_pos=pos(ch, END))
    out = []
    for t in g.targets:
        for k, v in t.self_attributes:
            out.append(fact("attribute", t.self_id, f"{k}={v}", None))
    for f in g.allowed_facts:
        if f.startswith("alias:"):
            # Earliest binding of that surface among the cast: the reader could have met it then, not later.
            learned = [r["learned_chapter"] for sid in cast for r in store.conn.execute(
                "SELECT learned_chapter FROM alias_binding WHERE target_id=? AND alias=?", (sid, f[6:]))]
            out.append(fact("alias", "", f[6:], min(learned) if learned else None))
    return out


def evidence_aware(store: Store, cast: list[str], ch: int, aliases_learned: dict[str, float]) -> list[dict]:
    base = state_facts(store, cast, ch, aliases_learned)
    naive = {}
    for r in store.conn.execute("SELECT target_id,key,value,provenance_tag FROM attribute WHERE provenance_tag LIKE 'claim:%'"):
        naive[(r["key"], r["value"])] = r["provenance_tag"][6:]
    kept = []
    for f in base:
        key = tuple(f["text"].split("=", 1)) if f["kind"] == "attribute" else None
        cid = naive.get(key) if key else None
        if cid is not None:
            c = store.get_ledger_observation(cid)
            if not (store.claim_truth(cid, pos(ch, END)) is ClaimTruth.SUPPORTED and store.frame_type_of(c.frame_id) is FrameType.PRIMARY):
                continue
        kept.append(f)
    for sid in cast:
        for c in store.list_claims(NID, applies_to=sid):
            if c.discourse_pos <= pos(ch, END):
                kept.append(fact("claim", sid, c.value, c.chapter_from, f"claim_in_frame:{store.frame_type_of(c.frame_id).value}"))
    sr = StateResolver(store, NID)
    for sid in cast:
        for b in sr.beliefs_of(sid, pos(ch, END)):
            kept.append(fact("belief", sid, b.proposition_ref, b.learned_at.chapter, f"{sid}_believes"))
    return kept


def named_in_text(store: Store, text: str) -> set[str]:
    found = set()
    for r in store.conn.execute("SELECT alias,target_id FROM alias_binding WHERE alias_type='RIGID_NAME'"):
        if re.search(rf"\b{re.escape(r['alias'])}\b", text):
            found.add(r["target_id"])
    return found


def checks(facts: list[dict], cast_ctx: set[str], gold_cast: set[str], ch: int, tok: dict) -> dict:
    def has(token: str, labels_ok: tuple[str, ...] = ()) -> bool:
        return any(token in f["text"] and not f["label"].startswith(labels_ok or ("\0",)) for f in facts)
    spoil_alias = [f for f in facts if f["kind"] == "alias" and (f["learned_chapter"] or 0) > ch]
    spoil_plant = [t for t in tok["future"] if has(t)]
    frame_leaks = [t for t in tok["frame"] if any(t in f["text"] and f["label"] == "world" for f in facts)]
    belief_as_world = [t for t in tok["belief"] if any(t in f["text"] and f["label"] == "world" for f in facts)]
    forbidden = [t for t in tok["retracted"] if has(t)] + [f"nonCast:{f['subject']}" for f in facts if f["subject"] and f["subject"] not in gold_cast]
    return {
        "cast_precision": round(len(cast_ctx & gold_cast) / len(cast_ctx), 3) if cast_ctx else None,
        "cast_recall": round(len(cast_ctx & gold_cast) / len(gold_cast), 3) if gold_cast else None,
        "spoiler_leaks_real_alias": len(spoil_alias),
        "spoiler_leaks_planted": len(spoil_plant),
        "spoiler_probes_planted": len(tok["future"]),
        "frame_leaks": len(frame_leaks),
        "frame_probes_planted": len(tok["frame"]),
        "belief_presented_as_world": len(belief_as_world),
        "forbidden_additions": len(forbidden),
        "n_facts": len(facts),
    }


def _sum(rows: list[dict], k: str) -> int:
    return sum(r[k] for r in rows)


def main() -> None:
    SCRATCH.mkdir(parents=True, exist_ok=True)
    work = SCRATCH / "dev_copy.db"
    shutil.copy(SRC_DB, work)  # never the canonical file
    store = Store(str(work))
    aliases_learned = {r["alias"]: r["learned_chapter"] for r in store.conn.execute("SELECT alias,MAX(learned_chapter) learned_chapter FROM alias_binding GROUP BY alias")}
    results, sheet = [], []
    for ch, b0, b1 in SCENES:
        text, gold = scene_text_and_cast(store, ch, b0, b1)
        tok = plant(store, ch, gold, f"s{ch}")
        sid_label = f"pnp_ch{ch}_b{b0}-{b1}"
        ctx = {
            "baseline_text_only": ([], named_in_text(store, text)),
            "flat_dossier": (dossier(store, gold), set(gold)),
            "current_state_of": (state_facts(store, gold, ch, aliases_learned), set(gold)),
            "evidence_aware_state_of": (evidence_aware(store, gold, ch, aliases_learned), set(gold)),
        }
        for cond, (facts, cast_ctx) in ctx.items():
            r = checks(facts, cast_ctx, set(gold), ch, tok)
            results.append({"scene": sid_label, "condition": cond, "gold_cast_size": len(gold), **r})
            for dim in ("cast", "persona", "costume", "injury", "location", "time", "relationship", "props", "hidden_info", "spoiler",
                        "image_identity_consistency", "image_setting_match", "image_staging", "image_panel_readability"):
                sheet.append([sid_label, cond, dim, "", ""])
    store.close()
    agg = {}
    for cond in CONDITIONS:
        rows = [r for r in results if r["condition"] == cond]
        cp = [r["cast_precision"] for r in rows if r["cast_precision"] is not None]
        cr = [r["cast_recall"] for r in rows if r["cast_recall"] is not None]
        agg[cond] = {
            "scenes": len(rows),
            "cast_precision_mean": round(sum(cp) / len(cp), 3) if cp else None,
            "cast_recall_mean": round(sum(cr) / len(cr), 3) if cr else None,
            "spoiler_leaks_real_alias": _sum(rows, "spoiler_leaks_real_alias"),
            "spoiler_leaks_planted": f"{_sum(rows, 'spoiler_leaks_planted')}/{_sum(rows, 'spoiler_probes_planted')}",
            "frame_leaks": f"{_sum(rows, 'frame_leaks')}/{_sum(rows, 'frame_probes_planted')}",
            "belief_presented_as_world": _sum(rows, "belief_presented_as_world"),
            "forbidden_additions": _sum(rows, "forbidden_additions"),
            "facts_in_context": _sum(rows, "n_facts"),
        }
    out = {
        "label": "P&P dev scenes, stub mode, scratch copy of dev.db; state probes are PLANTED (synthetic) because dev.db has aliases only; real signal is the alias learned-chapter spoiler count",
        "scenes": [f"ch{c} blocks {a}-{b}" for c, a, b in SCENES],
        "conditions": {
            "baseline_text_only": "scene text only, cast = names found in the text via alias surfaces",
            "flat_dossier": "every stored attribute/alias/claim of the cast, no position or frame filtering",
            "current_state_of": "compile_generation_state at the reader's position (alias/attribute knowledge filter only)",
            "evidence_aware_state_of": "current_state_of + frames, claims shown as claims, naive claim projections dropped, beliefs labelled",
        },
        "aggregate": agg,
        "per_scene": results,
        "human_scoring": "owner_dependent: see downstream_human_sheet.csv; image generation was not run",
    }
    (ROOT / "data/eval/replan/downstream_conditions.json").write_text(json.dumps(out, indent=1))
    with (ROOT / "data/eval/replan/downstream_human_sheet.csv").open("w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["scene", "condition", "dimension", "score_1_to_5", "notes"])
        w.writerows(sheet)
    print(json.dumps(agg, indent=1))


if __name__ == "__main__":
    main()
