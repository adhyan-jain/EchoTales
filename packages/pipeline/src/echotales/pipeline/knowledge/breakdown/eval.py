"""Per-field evaluator and local model bake-off harness for `SceneBreakdown` against `data/gold/breakdowns/`."""

from __future__ import annotations

import argparse
import itertools
import json
import re
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from echotales.pipeline.knowledge.breakdown.context_pack import (
    SceneContextPack,
    build_context_pack,
    open_readonly_store,
)
from echotales.pipeline.knowledge.breakdown.generator import (
    GenerationMetrics,
    LocalBreakdownClient,
    generate_scene_breakdown,
)
from echotales.pipeline.knowledge.breakdown.schema import (
    GroupSpec,
    SceneBreakdown,
    SpeakerConstraintRule,
    SpeakerSlot,
    Utterance,
)
from echotales.pipeline.knowledge.breakdown.validators import validate_breakdown

DEFAULT_GOLD_DIR = Path("data/gold/breakdowns")
DEFAULT_CACHE_DIR = Path("data/scratch/breakdown_cache/context_packs")
DEFAULT_BAKEOFF_MODELS = ["ministral-3:8b", "qwen3.5:9b", "qwen3:8b", "qwen2.5:7b"]

_NOVEL_DB_MAP: dict[str, Path] = {
    "reverend-insanity": Path("data/db/reverend-insanity.db"),
    "lord-of-the-mysteries": Path("data/db/lord-of-the-mysteries.db"),
    "pnp-e2e": Path("data/projects/pnp-e2e.db"),
}

_STOP = frozenset({
    "the", "and", "with", "that", "this", "from", "into", "were", "was", "have", "has",
    "like", "very", "such", "piece", "kind", "literal", "room", "person", "member", "all",
    "in", "on", "of", "to", "at", "by", "as", "is", "an", "or", "are", "for",
})


def _toks(text: str) -> set[str]:
    return {t for t in re.findall(r"[a-z0-9]+", text.lower()) if len(t) >= 3 and t not in _STOP}


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _norm_id(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", s.lower()).strip("_")


def _build_alias_table(gold: SceneBreakdown, pred: SceneBreakdown) -> dict[str, set[str]]:
    """Map normalized entity IDs to comparable alias token sets built from labels & context only."""
    table: dict[str, set[str]] = {}
    for p in gold.participants.named:
        al = {_norm_id(p.entity_id), _norm_id(p.label)}
        # Include meaningful individual words of title/name (e.g. 'darcy', 'bingley', 'bo', 'yuan')
        words = [w for w in re.split(r"[^a-z0-9]+", p.label.lower()) if len(w) >= 3 and w not in {"mr", "mrs", "miss", "gu", "yue", "the", "old", "side"}]
        if "/" in p.label:
            for part in p.label.split("/"):
                al.add(_norm_id(part))
        if "(" in p.label:
            base, _, paren = p.label.partition("(")
            al.add(_norm_id(base))
            al.add(_norm_id(paren.rstrip(")")))
        table[p.entity_id] = al | set(words)
    return table


def _same_named_entity(pred_ref: str, gold_id: str, pred: SceneBreakdown, alias_table: dict[str, set[str]]) -> bool:
    np = _norm_id(pred_ref)
    if np == _norm_id(gold_id):
        return True
    # Also resolve pred participant's label if pred used a generated entity_id like 'clan_head' vs gold 'gu_yue_bo'
    pred_p = next((p for p in pred.participants.named if _norm_id(p.entity_id) == np), None)
    cand_keys = {np}
    if pred_p is not None:
        cand_keys.add(_norm_id(pred_p.label))
        cand_keys |= _toks(pred_p.label)
    gold_keys = alias_table.get(gold_id, {_norm_id(gold_id)})
    return bool(cand_keys & gold_keys)


def _match_groups(gold_groups: list[GroupSpec], pred_groups: list[GroupSpec]) -> dict[str, GroupSpec]:
    """Return mapping `gold_group_id -> best matching pred GroupSpec`."""
    mapping: dict[str, GroupSpec] = {}
    used_pred: set[int] = set()
    for gg in gold_groups:
        g_name = _toks(f"{gg.group_id} {gg.label}")
        gt = _toks(f"{gg.group_id} {gg.label} {gg.composition} {' '.join(gg.factions)} {gg.evidence.quote}")
        best_i, best_s = None, 0.0
        for pi, pg in enumerate(pred_groups):
            if pi in used_pred:
                continue
            p_name = _toks(f"{pg.group_id} {pg.label}")
            pt = _toks(f"{pg.group_id} {pg.label} {pg.composition} {' '.join(pg.factions)} {pg.evidence.quote}")
            score = max(_jaccard(gt, pt), _jaccard(g_name, p_name))
            # Small bonus when evidence falls near the same block or agrees on exact group size
            if abs(gg.evidence.block_index - pg.evidence.block_index) <= 4:
                score += 0.12
            if gg.size_min is not None and gg.size_min == pg.size_min:
                score += 0.10
            if score > best_s:
                best_s = score
                best_i = pi
        if best_i is not None and (best_s >= 0.22 or (best_s >= 0.18 and abs(gg.evidence.block_index - pred_groups[best_i].evidence.block_index) <= 2)):
            mapping[gg.group_id] = pred_groups[best_i]
            used_pred.add(best_i)
    return mapping


def _optimal_slot_bijection(
    gold_utts: list[Any],
    pred_by_line: dict[str, Any],
    gold_slot_ids: list[str],
    pred_slot_ids: list[str],
) -> dict[str, str]:
    """Find best 1-to-1 alignment `pred_slot_id -> gold_slot_id` maximizing matched lines (no many-to-1 cheating)."""
    if not gold_slot_ids or not pred_slot_ids:
        return {}
    counts: dict[tuple[str, str], int] = {}
    for gu in gold_utts:
        if gu.speaker_ref not in gold_slot_ids:
            continue
        pu = pred_by_line.get(gu.line_id)
        if pu is not None and pu.speaker_ref in pred_slot_ids:
            counts[(pu.speaker_ref, gu.speaker_ref)] = counts.get((pu.speaker_ref, gu.speaker_ref), 0) + 1

    # Greedy optimal for large slot counts, exact permutation search for <= 6
    if len(pred_slot_ids) <= 6 and len(gold_slot_ids) <= 8:
        best_score = -1
        best_map: dict[str, str] = {}
        k = min(len(pred_slot_ids), len(gold_slot_ids))
        for g_perm in itertools.permutations(gold_slot_ids, k):
            for p_sub in itertools.combinations(pred_slot_ids, k):
                sc = sum(counts.get((ps, gs), 0) for ps, gs in zip(p_sub, g_perm, strict=True))
                if sc > best_score:
                    best_score = sc
                    best_map = dict(zip(p_sub, g_perm, strict=True))
        return best_map

    mapping: dict[str, str] = {}
    used_g: set[str] = set()
    used_p: set[str] = set()
    for (ps, gs), _c in sorted(counts.items(), key=lambda kv: -kv[1]):
        if ps not in used_p and gs not in used_g:
            mapping[ps] = gs
            used_p.add(ps)
            used_g.add(gs)
    return mapping


@dataclass(slots=True)
class SceneEvalScore:
    scene_id: str
    speaker_correct: int
    speaker_total: int
    unnamed_tp: int
    unnamed_pred: int
    unnamed_gold: int
    groups_found: int
    groups_total: int
    group_size_ok: int
    group_size_total: int
    figurative_caught: int
    figurative_total: int
    literal_similes: int
    participants_found: int
    participants_total: int
    spatial_hits: float
    spatial_total: int
    verbatim_ok: int
    verbatim_total: int
    review_flags: int = 0
    misses: list[str] = field(default_factory=list)


def _toks_stem(text: str) -> set[str]:
    """Lowercase stemmed alphabetic tokens (length >= 3) for slot/group noun matching."""
    out: set[str] = set()
    for raw in re.findall(r"[a-z]+", text.lower()):
        if len(raw) >= 3 and raw not in _STOP:
            out.add(raw[:-1] if len(raw) >= 5 and raw.endswith("s") else raw)
    return out


def _matches_speaker_constraint(
    rule: SpeakerConstraintRule,
    pu: Utterance,
    gold: SceneBreakdown,
    pred: SceneBreakdown,
    pred_by_line: dict[str, Utterance],
    pred_slots_by_id: dict[str, SpeakerSlot],
    grp_map: dict[str, GroupSpec],
    alias_table: dict[str, set[str]],
) -> tuple[bool, str]:
    """Evaluate a constraint-based gold speaker rule (any-of group, not-equal pairs, chorus)."""
    spk = pu.speaker_ref
    for f_id in rule.forbidden_refs:
        if _same_named_entity(spk, f_id, pred, alias_table):
            return False, f"violated forbidden_ref {f_id}"
    for other_lid in rule.not_equal_lines:
        other_u = pred_by_line.get(other_lid)
        if other_u is not None and _norm_id(other_u.speaker_ref) == _norm_id(spk):
            return False, f"violated {rule.line_id} != {other_lid} (both {spk})"
    if rule.allowed_group_id:
        for gp in gold.participants.named:
            if _same_named_entity(spk, gp.entity_id, pred, alias_table):
                return False, f"attributed to named {gp.entity_id} instead of group {rule.allowed_group_id}"
        gg = next((g for g in gold.participants.groups if g.group_id == rule.allowed_group_id), None)
        pg = grp_map.get(rule.allowed_group_id)
        if pg is None:
            return False, f"group {rule.allowed_group_id} not detected"
        g_tokens = _toks_stem(f"{gg.group_id} {gg.label} {gg.composition}") if gg else _toks_stem(rule.allowed_group_id)
        slot = pred_slots_by_id.get(spk)
        is_exact_group = _norm_id(spk) in {_norm_id(f"GROUP:{pg.group_id}"), _norm_id(pg.group_id)}
        if rule.chorus_only:
            is_plural_group_slot = (
                slot is not None
                and _norm_id(slot.member_of or "") == _norm_id(pg.group_id)
                and bool(re.search(r"\b(?:chorus|collectively|all\b|elders|crowd|group)\b", f"{slot.label} {slot.distinguishing_cue}", re.I))
            )
            is_tok_group = spk.startswith("GROUP:") and bool(_toks_stem(spk) & g_tokens)
            if not (is_exact_group or is_plural_group_slot or is_tok_group):
                return False, f"expected chorus GROUP:{pg.group_id}, got {spk}"
            return True, ""
        # Any individual member of allowed group OR group ref (provided not-equal constraints passed)
        slot_in_group = slot is not None and (
            _norm_id(slot.member_of or "") == _norm_id(pg.group_id)
            or bool(_toks_stem(f"{slot.slot_id} {slot.label}") & g_tokens)
        )
        is_tok_group = spk.startswith("GROUP:") and bool(_toks_stem(spk) & g_tokens)
        if not (is_exact_group or slot_in_group or is_tok_group):
            return False, f"not in group {rule.allowed_group_id}: {spk}"
    return True, ""


def evaluate_breakdown(
    pred: SceneBreakdown,
    gold: SceneBreakdown,
    pack: SceneContextPack,
) -> SceneEvalScore:
    """Compute per-field metrics comparing `pred` against `gold` on `pack`."""
    vrep = validate_breakdown(pred.model_copy(deep=True), pack, sanitize_similes=False)
    alias_table = _build_alias_table(gold, pred)

    # 1. Group matching
    grp_map = _match_groups(gold.participants.groups, pred.participants.groups)
    g_size_total = sum(1 for g in gold.participants.groups if g.size_min is not None or g.size_max is not None)
    g_size_ok = 0
    for gg in gold.participants.groups:
        if gg.size_min is None and gg.size_max is None:
            continue
        pg = grp_map.get(gg.group_id)
        if pg is not None and (pg.size_min == gg.size_min or (pg.size_text and gg.size_text and _toks(pg.size_text) & _toks(gg.size_text))):
            g_size_ok += 1

    # 2. Unnamed speaker slot bijection, constraint rules & speaker attribution
    pred_by_line = {u.line_id: u for u in pred.utterances}
    constraints_by_line = {c.line_id: c for c in gold.speaker_constraints}
    gold_slot_ids = [s.slot_id for s in gold.participants.speaker_slots]
    pred_slots_by_id = {s.slot_id: s for s in pred.participants.speaker_slots}
    pred_slot_ids = list(pred_slots_by_id.keys())
    non_constr_gold_utts = [u for u in gold.utterances if u.line_id not in constraints_by_line]
    slot_map = _optimal_slot_bijection(non_constr_gold_utts, pred_by_line, gold_slot_ids, pred_slot_ids)
    # Also resolve any slot_id predicted by group membership if lines aren't 1-to-1 partitioned into distinct slots
    gold_slot_group = {s.slot_id: s.member_of for s in gold.participants.speaker_slots}
    pred_slot_group = {s.slot_id: s.member_of for s in pred.participants.speaker_slots}

    spk_ok = 0
    u_tp = u_pred = u_gold = 0
    misses: list[str] = []
    for u in pred.utterances:
        if u.speaker_ref in pred_slot_ids or u.speaker_ref.startswith("GROUP:"):
            u_pred += 1

    for gu in gold.utterances:
        pu = pred_by_line.get(gu.line_id)
        c_rule = constraints_by_line.get(gu.line_id)
        is_gold_unnamed = (
            gu.speaker_ref in gold_slot_ids
            or gu.speaker_ref.startswith("GROUP:")
            or (c_rule is not None and bool(c_rule.allowed_group_id))
        )
        if is_gold_unnamed:
            u_gold += 1
        if pu is None:
            misses.append(f"line {gu.line_id}: missing utterance (expected {gu.speaker_ref})")
            continue
        matched = False
        fail_note = ""
        if c_rule is not None:
            matched, fail_note = _matches_speaker_constraint(
                c_rule, pu, gold, pred, pred_by_line, pred_slots_by_id, grp_map, alias_table
            )
            if matched and is_gold_unnamed:
                u_tp += 1
        elif is_gold_unnamed:
            if slot_map.get(pu.speaker_ref) == gu.speaker_ref:
                matched = True
            elif pu.speaker_ref in pred_slot_ids and gold_slot_group.get(gu.speaker_ref):
                gg_id = gold_slot_group[gu.speaker_ref]
                pg = grp_map.get(gg_id) if gg_id else None
                if pg is not None and _norm_id(pred_slot_group.get(pu.speaker_ref) or "") == _norm_id(pg.group_id):
                    # Count toward unnamed group detection, though unique slot didn't align cleanly
                    u_tp += 1
                    continue
            if matched:
                u_tp += 1
        elif _same_named_entity(pu.speaker_ref, gu.speaker_ref, pred, alias_table):
            matched = True
        if matched:
            spk_ok += 1
        else:
            why = f" ({fail_note})" if fail_note else ""
            misses.append(f"line {gu.line_id}: got {pu.speaker_ref}, expected {gu.speaker_ref}{why}")

    # 3. Participant recall
    p_found = 0
    for gp in gold.participants.named:
        if any(_same_named_entity(pp.entity_id, gp.entity_id, pred, alias_table) for pp in pred.participants.named):
            p_found += 1

    # 4. Figurative catch & literal simile leak check
    fig_caught = 0
    lit_similes = 0
    mns_text = " ".join(m.item + " " + m.reason for m in pred.must_not_show).lower()
    pred_obj_text = " ".join(o.name + " " + o.state_description for o in pred.object_states)
    pred_loc_details = " ".join(pred.location.visual_details)

    for gf in gold.figurative_spans:
        g_veh_toks = _toks(gf.non_literal_vehicle) - _toks(gf.literal_subject)
        g_span_toks = _toks(gf.span_text)
        matched_fig = any(
            abs(pf.evidence.block_index - gf.evidence.block_index) <= 1
            and (_toks(pf.span_text + " " + pf.non_literal_vehicle) & (g_veh_toks | g_span_toks))
            for pf in pred.figurative_spans
        )
        guarded_mns = bool(g_veh_toks and (g_veh_toks & _toks(mns_text)))
        if matched_fig or guarded_mns:
            fig_caught += 1

        # Literal simile leak: figurative vehicle promoted into literal object_states or location details WITHOUT guard
        leaked_obj = any(
            (g_veh_toks & _toks(o.name + " " + o.state_description))
            and not (g_veh_toks & _toks(mns_text))
            for o in pred.object_states
        )
        leaked_loc = bool(g_veh_toks & _toks(pred_loc_details)) and not matched_fig and not guarded_mns
        if leaked_obj or leaked_loc or (not matched_fig and not guarded_mns and g_veh_toks & _toks(pred_obj_text)):
            lit_similes += 1
            misses.append(f"literal_simile leaked/uncaught: {gf.non_literal_vehicle!r} (block {gf.evidence.block_index})")

    # 5. Spatial score (location name + spatial placements)
    loc_hit = 1.0 if (_toks(gold.location.name) & _toks(pred.location.name)) else 0.0
    sp_hits = loc_hit
    sp_total = 1 + len(gold.spatial_layout)
    for gsp in gold.spatial_layout:
        ok = any(
            (_same_named_entity(psp.subject_ref, gsp.subject_ref, pred, alias_table) or bool(_toks(psp.subject_ref) & _toks(gsp.subject_ref)))
            and bool(_toks(psp.relative_to + " " + psp.posture_or_action) & _toks(gsp.relative_to + " " + gsp.posture_or_action))
            for psp in pred.spatial_layout
        )
        if ok:
            sp_hits += 1.0

    return SceneEvalScore(
        scene_id=gold.scene_id,
        speaker_correct=spk_ok,
        speaker_total=len(gold.utterances),
        unnamed_tp=u_tp,
        unnamed_pred=u_pred,
        unnamed_gold=u_gold,
        groups_found=len(grp_map),
        groups_total=len(gold.participants.groups),
        group_size_ok=g_size_ok,
        group_size_total=g_size_total,
        figurative_caught=fig_caught,
        figurative_total=len(gold.figurative_spans),
        literal_similes=lit_similes,
        participants_found=p_found,
        participants_total=len(gold.participants.named),
        spatial_hits=sp_hits,
        spatial_total=sp_total,
        verbatim_ok=vrep.verbatim_ok,
        verbatim_total=vrep.verbatim_total,
        review_flags=len(pred.review_flags),
        misses=misses,
    )


def aggregate_scores(scores: list[SceneEvalScore]) -> dict[str, Any]:
    spk_ok = sum(s.speaker_correct for s in scores)
    spk_tot = sum(s.speaker_total for s in scores)
    utp = sum(s.unnamed_tp for s in scores)
    upred = sum(s.unnamed_pred for s in scores)
    ugold = sum(s.unnamed_gold for s in scores)
    u_prec = utp / upred if upred else 1.0
    u_rec = utp / ugold if ugold else 1.0
    u_f1 = (2 * u_prec * u_rec / (u_prec + u_rec)) if (u_prec + u_rec) else 0.0

    grp_ok = sum(s.groups_found for s in scores)
    grp_tot = sum(s.groups_total for s in scores)
    gsz_ok = sum(s.group_size_ok for s in scores)
    gsz_tot = sum(s.group_size_total for s in scores)
    fig_ok = sum(s.figurative_caught for s in scores)
    fig_tot = sum(s.figurative_total for s in scores)
    lit_tot = sum(s.literal_similes for s in scores)
    part_ok = sum(s.participants_found for s in scores)
    part_tot = sum(s.participants_total for s in scores)
    sp_ok = sum(s.spatial_hits for s in scores)
    sp_tot = sum(s.spatial_total for s in scores)
    v_ok = sum(s.verbatim_ok for s in scores)
    v_tot = sum(s.verbatim_total for s in scores)

    spk_acc = round(spk_ok / spk_tot, 4) if spk_tot else 1.0
    grp_rate = round(grp_ok / grp_tot, 4) if grp_tot else 1.0

    return {
        "speaker_accuracy": spk_acc,
        "speaker_counts": f"{spk_ok}/{spk_tot}",
        "unnamed_speaker_f1": round(u_f1, 4),
        "unnamed_precision_recall": f"P={u_prec:.3f}, R={u_rec:.3f} ({utp}/{ugold})",
        "group_detection": grp_rate,
        "group_counts": f"{grp_ok}/{grp_tot}",
        "group_size_accuracy": round(gsz_ok / gsz_tot, 4) if gsz_tot else 1.0,
        "figurative_catch_rate": round(fig_ok / fig_tot, 4) if fig_tot else 1.0,
        "figurative_counts": f"{fig_ok}/{fig_tot}",
        "literal_similes": lit_tot,
        "participant_recall": round(part_ok / part_tot, 4) if part_tot else 1.0,
        "participant_counts": f"{part_ok}/{part_tot}",
        "spatial_score": round(sp_ok / sp_tot, 4) if sp_tot else 1.0,
        "verbatim_evidence_rate": round(v_ok / v_tot, 4) if v_tot else 1.0,
        "targets_met": bool(spk_acc >= 0.90 and grp_rate >= 1.0 and lit_tot == 0),
    }


def _mem_snapshot() -> dict[str, float]:
    """Read current free/used host RAM + swap from `/proc/meminfo` (MiB)."""
    info: dict[str, int] = {}
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            k, _, rest = line.partition(":")
            parts = rest.strip().split()
            if parts and parts[0].isdigit():
                info[k] = int(parts[0])
    except OSError:
        return {}
    return {
        "ram_used_gib": round((info.get("MemTotal", 0) - info.get("MemAvailable", 0)) / 1048576, 2),
        "ram_avail_gib": round(info.get("MemAvailable", 0) / 1048576, 2),
        "swap_used_gib": round((info.get("SwapTotal", 0) - info.get("SwapFree", 0)) / 1048576, 2),
    }


def load_gold_cases(
    gold_dir: Path = DEFAULT_GOLD_DIR,
    *,
    cache_dir: Path | None = DEFAULT_CACHE_DIR,
) -> list[tuple[SceneBreakdown, SceneContextPack]]:
    stores = {nid: open_readonly_store(dbp) for nid, dbp in _NOVEL_DB_MAP.items() if dbp.exists()}
    cases: list[tuple[SceneBreakdown, SceneContextPack]] = []
    ordered_gold = sorted(gold_dir.glob("*.json"))
    prev_summary_by_novel: dict[str, str] = {}
    for p in ordered_gold:
        gold = SceneBreakdown.model_validate_json(p.read_text(encoding="utf-8"))
        st = stores[gold.novel_id]
        canon_notes = [c for obj in gold.object_states for c in obj.later_canon_constraints]
        pack = build_context_pack(
            st,
            gold.novel_id,
            gold.chapter,
            gold.scene_id,
            gold.block_from,
            gold.block_to,
            previous_scene_summary=prev_summary_by_novel.get(gold.novel_id, ""),
            author_canon_constraints=canon_notes,
            cache_dir=cache_dir,
        )
        cases.append((gold, pack))
        prev_summary_by_novel[gold.novel_id] = f"{gold.scene_id}: {gold.location.name} ({gold.time.story_time})"
    return cases


def run_bakeoff(
    models: list[str],
    *,
    gold_dir: Path = DEFAULT_GOLD_DIR,
    out_dir: Path = Path("data/scratch/breakdown_bakeoff"),
    cache_dir: Path | None = DEFAULT_CACHE_DIR,
    num_samples: int = 3,
    adaptive: bool = True,
    limit: int | None = None,
) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    cases = load_gold_cases(gold_dir, cache_dir=cache_dir)[:limit]
    unique_chapters = {(g.novel_id, g.chapter) for g, _ in cases}
    num_chapters = max(1, len(unique_chapters))
    bakeoff_summary: dict[str, Any] = {"models": {}, "num_chapters": num_chapters, "adaptive": adaptive}

    for model in models:
        tag = re.sub(r"[^a-zA-Z0-9._-]+", "_", model)
        m_dir = out_dir / tag
        m_dir.mkdir(parents=True, exist_ok=True)
        client = LocalBreakdownClient(model=model)
        mem_before = _mem_snapshot()
        peak_ram_gib = mem_before.get("ram_used_gib", 0.0)
        peak_swap_gib = mem_before.get("swap_used_gib", 0.0)
        scene_scores: list[SceneEvalScore] = []
        gen_stats: list[dict[str, Any]] = []
        t_start = time.perf_counter()

        try:
            met_dir = m_dir / "_metrics"
            met_dir.mkdir(parents=True, exist_ok=True)
            for gold, pack in cases:
                pred_p = m_dir / f"{gold.scene_id}.json"
                met_p = met_dir / f"{gold.scene_id}.json"
                if pred_p.exists():
                    pred = SceneBreakdown.model_validate_json(pred_p.read_text(encoding="utf-8"))
                    if met_p.exists():
                        m_data = json.loads(met_p.read_text(encoding="utf-8"))
                        m_data.pop("scene_id", None)
                        met = GenerationMetrics(**m_data)
                    else:
                        met = GenerationMetrics(model=model, samples_requested=num_samples, samples_parsed=num_samples, seconds=0.0)
                else:
                    try:
                        pred, met = generate_scene_breakdown(pack, client, num_samples=num_samples, adaptive=adaptive)
                        pred_p.write_text(pred.model_dump_json(indent=2), encoding="utf-8")
                        met_p.write_text(json.dumps(asdict(met), indent=2), encoding="utf-8")
                    except Exception as exc:
                        print(f"[bakeoff] {model} failed on {gold.scene_id}: {exc}", flush=True)
                        gen_stats.append({"scene_id": gold.scene_id, "error": str(exc)})
                        continue
                mem_now = _mem_snapshot()
                peak_ram_gib = max(peak_ram_gib, mem_now.get("ram_used_gib", 0.0))
                peak_swap_gib = max(peak_swap_gib, mem_now.get("swap_used_gib", 0.0))
                sc = evaluate_breakdown(pred, gold, pack)
                scene_scores.append(sc)
                gen_stats.append({"scene_id": gold.scene_id, **asdict(met)})
                print(
                    f"[{model}] {gold.scene_id}: spk={sc.speaker_correct}/{sc.speaker_total} "
                    f"grp={sc.groups_found}/{sc.groups_total} lit={sc.literal_similes} ({met.seconds}s)",
                    flush=True,
                )
        finally:
            client.unload()
            client.close()

        agg = aggregate_scores(scene_scores) if scene_scores else {"error": "0 scenes completed"}
        wall_sec = round(time.perf_counter() - t_start, 2)
        gen_secs = sum(float(g.get("seconds", 0.0) or 0.0) for g in gen_stats)
        active_secs = gen_secs if gen_secs > 0 else wall_sec
        min_per_chapter = round((active_secs / 60.0) / num_chapters, 2)
        sec_per_scene = round(active_secs / max(1, len(scene_scores)), 1)
        escalated_cnt = sum(1 for g in gen_stats if g.get("escalated"))
        bakeoff_summary["models"][model] = {
            "scenes_completed": f"{len(scene_scores)}/{len(cases)}",
            "wall_seconds": wall_sec,
            "sec_per_scene": sec_per_scene,
            "min_per_chapter": min_per_chapter,
            "speed_target_met": bool(min_per_chapter < 10.0),
            "escalated_scenes": f"{escalated_cnt}/{len(scene_scores)}",
            "peak_ram_gib": peak_ram_gib,
            "peak_swap_gib": peak_swap_gib,
            "aggregate": agg,
            "per_scene": [asdict(s) for s in scene_scores],
            "generation": gen_stats,
        }

    (out_dir / "bakeoff_report.json").write_text(json.dumps(bakeoff_summary, indent=2), encoding="utf-8")
    md_lines = [
        "# SceneBreakdown Model Bake-Off Scorecard",
        "",
        "| Model | Scenes | Speaker Acc (>=90%) | Unnamed F1 | Group Det (100%) | Literal Similes (0) | Part. Recall | Spatial | Verbatim Evid | Min/Ch (<10m) | Escalated | Peak RAM / Swap | Targets Met |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|",
    ]
    for m, info in bakeoff_summary["models"].items():
        ag = info["aggregate"]
        if "error" in ag:
            md_lines.append(f"| `{m}` | {info['scenes_completed']} | ERROR | - | - | - | - | - | - | {info['min_per_chapter']} | - | {info['peak_ram_gib']}/{info['peak_swap_gib']} GiB | False |")
            continue
        md_lines.append(
            f"| `{m}` | {info['scenes_completed']} | {ag['speaker_accuracy']:.1%} ({ag['speaker_counts']}) | "
            f"{ag['unnamed_speaker_f1']:.1%} | {ag['group_detection']:.1%} ({ag['group_counts']}) | "
            f"**{ag['literal_similes']}** | {ag['participant_recall']:.1%} | {ag['spatial_score']:.1%} | "
            f"{ag['verbatim_evidence_rate']:.1%} | {info['min_per_chapter']} | {info['escalated_scenes']} | "
            f"{info['peak_ram_gib']}/{info['peak_swap_gib']} GiB | **{ag['targets_met']}** |"
        )
    (out_dir / "bakeoff_scorecard.md").write_text("\n".join(md_lines) + "\n", encoding="utf-8")
    print("\n" + "\n".join(md_lines))
    return bakeoff_summary


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Evaluate SceneBreakdown and run multi-model local bake-off.")
    ap.add_argument("--gold-dir", default=str(DEFAULT_GOLD_DIR))
    ap.add_argument("--out-dir", default="data/scratch/breakdown_bakeoff")
    ap.add_argument("--cache-dir", default=str(DEFAULT_CACHE_DIR))
    ap.add_argument("--models", nargs="+", default=list(DEFAULT_BAKEOFF_MODELS))
    ap.add_argument("--samples", type=int, default=3)
    ap.add_argument("--no-adaptive", action="store_true", help="Always run full --samples per scene without adaptive early stop")
    ap.add_argument("--limit", type=int, default=None)
    args = ap.parse_args(argv)
    run_bakeoff(
        args.models,
        gold_dir=Path(args.gold_dir),
        out_dir=Path(args.out_dir),
        cache_dir=Path(args.cache_dir) if args.cache_dir else None,
        num_samples=args.samples,
        adaptive=not args.no_adaptive,
        limit=args.limit,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
