"""The storyboard director: decides, per scene, the panel list a real manhwa adapter would draw.

Replaces "one 3:4 panel per text block" (DENSITY_BLOCKS_PER_PANEL) with the 11-rule grammar of
docs/results/MANHWA_DIRECTING_PATTERNS.md. Flow per chapter:

  load (blocks, spans, graph segments, roster, presence)
  ->  scene pass: one model call over the whole chapter marks place/time changes the graph does not (RI ch1 has two
      unmarked cuts); a window-level "new scene" flag was tried first and fired at every window start (measured: 4 false
      cuts, the real one at block 80 missed)
  ->  presence pass: one call per scene says who is in the room and who is only talked about, reading the raw text with
      no speaker labels (the reader's wrong labels on RI ch1 blocks 61/62/71 put Fang Yuan in the ritual otherwise)
  ->  one panel-plan call per window of <= 14 blocks, bisected on a bad answer
  ->  turn the plans into `Panel`s (source text copied by tag, never retyped)  ->  audit  ->  repair  ->  audit.

The model only chooses structure; every spoken line, every name and every speaker comes from the graph, so the validators
can state exactly what an invented panel may and may not carry.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from echotales.core.loss_audit import record_interstage_loss
from echotales.core.store import Store
from echotales.pipeline.config import get_settings
from echotales.pipeline.llm.base import LLMError, LLMParseError, capability_scale
from echotales.pipeline.llm.tasks import Task
from echotales.pipeline.paths import DATA_ROOT, storyboard_path
from echotales.pipeline.storyboard import prompts as sbp
from echotales.pipeline.storyboard.cards import (
    ANSWER_RESERVE,
    CONTEXT_TOKENS,
    Card,
    build_cards,
    estimate_tokens,
    future_brief_block,
)
from echotales.pipeline.storyboard.inputs import (
    ChapterInput,
    Line,
    RosterEntry,
    Scene,
    load_chapter,
    look_for,
    match_entry,
    presence_for,
    windows,
)
from echotales.pipeline.storyboard.plan_schema import (
    LLetter,
    LPanel,
    LPresence,
    LSceneList,
    LWindow,
)
from echotales.pipeline.storyboard.prompts import PROMPT_VERSION, fewshot_digest
from echotales.pipeline.storyboard.schema import (
    CastMember,
    Layer,
    Letter,
    LetterKind,
    Panel,
    Purpose,
    Segment,
    Shape,
    Shot,
    Storyboard,
)
from echotales.pipeline.storyboard.stage_scenes import scenes_from_analysis
from echotales.pipeline.storyboard.validators import (
    CUT_SIGNAL_PURPOSES,
    EVIDENCE_PREFIXES,
    FORESHADOW_BEATS,
    SPEECH_KINDS,
    Report,
    WPanel,
    audit,
    audit_v2,
    panel_duration,
    repair,
    repair_v2,
)

#: A cut the model proposes inside a scene is trusted only when both halves are at least this long: one flagged block in
#: a noisy window would otherwise shred a scene into single-block "scenes", each demanding its own cut panel.
MIN_SPLIT_BLOCKS = 6
_SFX_OK = re.compile(r"^[A-Za-z!?'\- ]{1,24}$")  # qwen3 once wrote `LETTERS [{...` into an sfx slot
_CARD_STOP = {"the", "and", "later", "after", "before", "same", "time", "that", "with", "from", "this"}


class PromptBudgetExceeded(ValueError):
    """A protected storyboard prompt cannot fit; split the source window before falling back."""


@dataclass(slots=True)
class _Raw:
    idx: int
    rng: tuple[int, int]
    scene: Scene
    plan: LWindow
    cut_ok: set[str]


@dataclass(slots=True)
class _Know:
    """Per-chapter knowledge the prompt is built from: cards by scene start block, and the future brief."""

    cards: dict[int, list[Card]]
    brief: dict | None
    production_safe: bool = False
    store: Any = None


#: The lookahead is two blocks of at most this many words: enough to show the model who a "pair of eyes" turns out to be
#: (RI ch1 block 79 -> 80) without spending the window's budget on text it must not draw.
LOOKAHEAD_BLOCKS = 2


def _lookahead(inp: ChapterInput, b1: int) -> str:
    nxt = [b for b in inp.block_ids if b > b1][:LOOKAHEAD_BLOCKS]
    return "\n".join(f"[b{b}] " + inp.blocks[b].strip() for b in nxt)


def set_model(model: str) -> None:
    """Point the storyboard task at another ollama model (the CLI's --model, and the model bake-off)."""
    from echotales.pipeline.llm import tasks

    tasks.TASK_PROFILES[Task.STORYBOARD] = replace(tasks.TASK_PROFILES[Task.STORYBOARD], ollama_model=model)


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40]


def cache_key(inp: ChapterInput, model: str, stage: list[Scene] | None = None) -> str:
    h = hashlib.sha1()
    for part in (
        PROMPT_VERSION, fewshot_digest(), model, inp.reviewed_contract, str(inp.presence_contract), str(inp.look_contract),
        json.dumps(sorted(inp.blocks.items())),
        json.dumps([(ln.id, ln.speaker_id, ln.kind) for ln in inp.lines]),
        json.dumps([(s.block_from, s.block_to, s.present_ids, s.referenced_ids) for s in inp.scenes]),
        # a rerun of the segment stage moves scene cuts without touching the text, so it must miss the cache
        json.dumps([(s.block_from, s.block_to, s.layer.value, s.story_time, s.cut_signal) for s in stage or []]),
    ):
        h.update(part.encode())
    return h.hexdigest()[:16]


# ---------------------------------------------------------------------------------------------------------------------
# model call
# ---------------------------------------------------------------------------------------------------------------------


def _fallback_plan(lines: list[Line]) -> LWindow:
    """Last resort when the model gives nothing parseable for a few blocks: every spoken line gets a dialogue panel and
    narration is carried by one caption panel per four blocks. Plain, but no spoken line is lost and the run completes."""
    panels: list[LPanel] = []
    narr: list[Line] = []

    def flush() -> None:
        if narr:
            panels.append(
                LPanel(
                    purpose=Purpose.BEAT, shape=Shape.STANDARD, shot=Shot.MEDIUM, layer=Layer.PRESENT,
                    letters=[LLetter(ref=n.id, kind=LetterKind.NARRATION) for n in narr], blocks=[n.block for n in narr],
                )
            )
            narr.clear()

    for ln in lines:
        if ln.kind == "narration":
            narr.append(ln)
            if len({n.block for n in narr}) >= 4:
                flush()
        else:
            flush()
            panels.append(
                LPanel(
                    purpose=Purpose.DIALOGUE, shape=Shape.STANDARD, shot=Shot.MEDIUM, layer=Layer.PRESENT,
                    letters=[LLetter(ref=ln.id, kind=LetterKind.THOUGHT if ln.kind == "thought" else LetterKind.SPEECH)],
                    blocks=[ln.block],
                )
            )
    flush()
    return LWindow(panels=panels)


def _ask(client, inp: ChapterInput, prompt: str, schema, system: str, report: Report):  # type: ignore[no-untyped-def]
    res = client.complete(Task.STORYBOARD, prompt, schema, system=system, novel_id=inp.novel_id, chapter=inp.chapter)
    report.llm_calls += 1
    report.latency_ms += res.latency_ms
    report.prompt_tokens += res.prompt_tokens
    report.completion_tokens += res.completion_tokens
    return res.value


def _plan_range(
    client, inp: ChapterInput, sc: Scene, rng: tuple[int, int], carry: str, first: bool, opens_cut: bool, report: Report,
    know: _Know | None = None,
) -> LWindow:
    """One window's panel plan. On an unparseable answer the window is bisected and each half re-planned: qwen3:8b on RI
    ch1 blocks 31-44 ran to its token cap inside one string twice (186 s, no plan), where a half-size window answers."""
    b0, b1 = rng
    system_prompt = (
        sbp.PRODUCTION_SYSTEM if know is not None and know.production_safe else sbp.SYSTEM
    )
    lines = [ln for ln in inp.lines if b0 <= ln.block <= b1]
    # a reader label naming someone not in `sc.present_ids` (or a line addressing the named speaker
    # directly, e.g. '"Fang Yuan, quietly hand over..."') is a reader error; blanking it keeps the
    # director from drawing the wrong character or casting absent people in the room.
    present_set = set(sc.present_ids)
    cleaned_lines = []
    for ln in lines:
        sp_id = getattr(ln, "speaker_id", "") or ""
        sp_name = getattr(ln, "speaker_name", "") or ""
        is_self_addressed = bool(sp_name) and re.match(rf'^[\s"“\']*{re.escape(sp_name)}\b[\s,?!]', ln.text, re.I) is not None
        if (sp_id and sp_id not in present_set) or is_self_addressed:
            cleaned_lines.append(replace(ln, speaker_name="", speaker_id=""))
        else:
            cleaned_lines.append(ln)
    lines = cleaned_lines
    text = "\n".join(ln.text for ln in lines).lower()
    in_play = [
        r for r in inp.roster
        if r.entity_id in sc.present_ids or r.entity_id in sc.referenced_ids
        or any(ln.speaker_id == r.entity_id for ln in lines) or _name_in(r.name, text)
    ]
    by_id = {r.entity_id: r for r in inp.roster}
    present_names = [by_id[i].name if i in by_id else inp.labels.get(i, i.split(":", 1)[-1]) for i in sc.present_ids]
    ref_names = [by_id[i].name if i in by_id else inp.labels.get(i, i.split(":", 1)[-1]) for i in sc.referenced_ids]
    scene_line = f"THIS SCENE: {sc.place or 'place not stated'}; {sc.story_time or 'time not stated'}; layer {sc.layer.value}."
    if opens_cut:
        scene_line += (
            " THE PASSAGE OPENS WITH A CUT into this scene: begin with a time_place_card, a transition or an establishing panel."
        )
        if sc.cut_signal == "match":
            scene_line += " The cut is a MATCH: a simultaneous scene elsewhere; begin with a transition panel, cut_signal match."
    extra: dict = {}
    if know is not None:
        extra = {
            "cards": know.cards.get(sc.block_from, []),
            "brief_block": future_brief_block(know.brief, sc, inp),
            "lookahead": _lookahead(inp, b1),
            "facts_block": know.facts_for(b0, b1) if hasattr(know, "facts_for") else "",
            "narration_directives": know.narr_for(lines) if hasattr(know, "narr_for") else "",
            "ledger_block": know.ledger_for(sc) if hasattr(know, "ledger_for") else "",
            "budget_tokens": CONTEXT_TOKENS - ANSWER_RESERVE - estimate_tokens(system_prompt),
        }
    if know is not None and know.production_safe:
        from echotales.pipeline.storyboard.context_memory import retrieve_context

        memory, records = retrieve_context(know.store, inp, b0, b1, sc)
        for record in records:
            report.note("context_retrieval", record["scope"], json.dumps(record, ensure_ascii=False))
        extra.update(cards=[], brief_block="", context_memory=memory, lookahead="", facts_block="", ledger_block="")
        # Whole-scene metadata and roster can include facts disclosed later.
        scene_line = "DISCLOSURE CONTROL: Do not reveal identities or events not established in the passage or prior source."
        in_play, present_names, ref_names = [], [], []
    prompt = sbp.build_prompt(
        inp, lines, in_play, present_names, ref_names, chapter_start=first, fixed_presence=True, carry=carry, scene_line=scene_line,
        **extra,
    )
    if extra and sbp.last_assembly["dropped"]:
        report.note("prompt_budget", "optional prompt parts dropped", f"b{b0}-{b1}: {', '.join(sbp.last_assembly['dropped'])}")
        record_interstage_loss(
            "storyboard.prompt_budget",
            dropped_fields=list(sbp.last_assembly["dropped"]),
            reason=f"storyboard prompt exceeded CONTEXT_TOKENS budget on blocks b{b0}-{b1}",
            kind="truncation",
            context={"b0": b0, "b1": b1, "budget": extra.get("budget_tokens")},
        )
    try:
        if extra and sbp.last_assembly["tokens"] > extra["budget_tokens"]:
            raise PromptBudgetExceeded("storyboard prompt exceeds context budget with protected source and context")
        plan = _ask(client, inp, prompt, LWindow, system_prompt, report)
        if plan.panels:
            return plan
        err: Exception = LLMParseError("model returned no panels")
    except PromptBudgetExceeded as exc:
        err = exc
    except LLMParseError as exc:
        report.llm_calls += 1
        err = exc
    except LLMError as exc:  # unavailable: do not retry into a dead backend
        report.llm_failures += 1
        report.note("llm_failure", "fallback plan used", f"blocks {b0}-{b1}: {str(exc)[:120]}")
        return _fallback_plan(lines)
    story = [b for b in inp.block_ids if b0 <= b <= b1]
    if len(story) >= 6:
        mid = story[len(story) // 2]
        report.note("llm_bisect", "window re-planned in halves", f"blocks {b0}-{b1}: {str(err)[:80]}")
        left = _plan_range(client, inp, sc, (b0, story[story.index(mid) - 1]), carry, first, opens_cut, report, know)
        right = _plan_range(client, inp, sc, (mid, b1), _carry(left, 0), False, False, report, know)
        return LWindow(panels=[*left.panels, *right.panels], cut_lines=[*left.cut_lines, *right.cut_lines])
    if isinstance(err, PromptBudgetExceeded):
        report.note("prompt_budget_fallback", "source-preserving plan used", f"blocks {b0}-{b1}: {str(err)[:120]}")
    else:
        report.llm_failures += 1
        report.note("llm_failure", "fallback plan used", f"blocks {b0}-{b1}: {str(err)[:120]}")
    return _fallback_plan(lines)


def _name_in(name: str, text_lower: str) -> bool:
    return bool(name) and name.lower() in text_lower


def _carry(lw: LWindow, n_panels: int) -> str:
    last = lw.panels[-1] if lw.panels else None
    bits = [f"{n_panels} panels so far"] if n_panels else []
    if last:
        bits.append(f"last panel: {last.purpose.value}, {last.visual[:70]}")
    return "; ".join(bits)


# ---------------------------------------------------------------------------------------------------------------------
# scene pass and presence pass
# ---------------------------------------------------------------------------------------------------------------------


def _detect_scenes(client, inp: ChapterInput, report: Report) -> list[Scene]:
    """Final scenes: the graph's and the separator splits, plus the cuts one whole-chapter model read finds."""
    base = inp.scenes
    marks = []
    try:
        marks = _ask(client, inp, sbp.build_scene_prompt(inp), LSceneList, sbp.SCENE_SYSTEM, report).scenes
    except LLMError as exc:
        report.llm_calls += 1
        report.llm_failures += 1
        report.note("llm_failure", "scene pass failed; graph scenes only", str(exc)[:120])
    story = inp.block_ids
    pos = {b: i for i, b in enumerate(story)}
    forced = {sc.block_from for sc in base}
    cand = sorted(forced | {m.from_block for m in marks if m.from_block in pos})
    keep: list[int] = []
    for b in cand:
        if not keep:
            keep.append(b)
            continue
        far_prev = pos[b] - pos[keep[-1]] >= MIN_SPLIT_BLOCKS
        far_end = len(story) - pos[b] >= 5
        later_forced = [f for f in forced if f > b and pos[f] - pos[b] < MIN_SPLIT_BLOCKS]
        if b in forced:
            if not far_prev and keep[-1] not in forced:
                keep.pop()
            keep.append(b)
        elif far_prev and far_end and not later_forced and _differs(marks, keep[-1], b):
            keep.append(b)
    out: list[Scene] = []
    for i, b in enumerate(keep):
        end = (story[pos[keep[i + 1]] - 1]) if i + 1 < len(keep) else story[-1]
        graph = next((sc for sc in base if sc.block_from <= b <= sc.block_to), base[0])
        mark = next((m for m in marks if m.from_block == b), None) or next(
            (m for m in sorted(marks, key=lambda m: m.from_block, reverse=True) if m.from_block <= b), None
        )
        sc = Scene(
            b, end,
            layer=graph.layer if graph.layer is not Layer.PRESENT else (mark.layer if mark else Layer.PRESENT),
            story_time=(mark.story_time if mark else "") or graph.story_time,
            place=(mark.place if mark else "") or graph.place,
            cut_signal=(next((m.cut_signal for m in marks if m.from_block == b), "")) or graph.cut_signal,
            from_graph=b in forced,
        )
        if not sc.place and get_settings().storyboard_location_hint_keywords:
            seg_text = " ".join(ln.text for ln in inp.lines if b <= ln.block <= end)
            low = seg_text.lower()
            hints = []
            if any(w in low for w in ("village", "bamboo", "garret", "pavilion", "temple", "ancestral", "hall", "bedroom", "window")):
                hints.append("indoor hall or village quarters, night rain" if "rain" in low else "ancestral hall and village pavilion")
            elif any(w in low for w in ("mountain", "cliff", "peak")):
                hints.append("rugged mountain cliffside")
                if any(w in low for w in ("blood", "corpse", "slaughter")):
                    hints.append("blood-stained battleground under dark crimson sky")
            elif "rain" in low:
                hints.append("light rain")
            if hints:
                sc.place = ", ".join(hints)
        if b == 0 and sc.layer is Layer.PRESENT and len(keep) > 1:
            ch_low = " ".join(ln.text for ln in inp.lines).lower()
            if any(w in ch_low for w in ("500 years", "five hundred years", "reborn", "past life", "awakened")):
                sc.layer = Layer.PAST
        if b not in forced:
            report.note("scene_cut_found", "scene split by the director's scene pass", f"block {b}: {sc.place or '?'}")
        out.append(sc)
    return out


def _mark_at(marks, b: int):  # type: ignore[no-untyped-def]
    return next((m for m in sorted(marks, key=lambda m: m.from_block, reverse=True) if m.from_block <= b), None)


def _differs(marks, prev: int, b: int) -> bool:  # type: ignore[no-untyped-def]
    """A scene the model marked counts only if its place or story time differs from the scene before it. qwen3:8b on RI
    ch1 marked 15 starts (one per ~5 blocks) with the same place string; real cuts change where or when."""
    m, pm = _mark_at(marks, b), _mark_at(marks, prev)
    if m is None or pm is None:
        return True
    norm = lambda t: re.sub(r"\b(the|a|an)\b|[^a-z0-9 ]", "", t.lower()).split()  # noqa: E731
    return set(norm(m.place)) != set(norm(pm.place)) or set(norm(m.story_time)) != set(norm(pm.story_time)) or m.layer is not pm.layer


def _scene_presence(store: Store, client, inp: ChapterInput, sc: Scene, report: Report) -> None:
    """Who is in this scene and who is only talked about: the contract when it exists, else one model read of the raw text."""
    if inp.presence_contract:
        present, refd, _ = presence_for(store, inp.novel_id, inp.chapter, sc.block_from, sc.block_to, inp.lines, inp.roster)
        bad_anon = {r.entity_id for r in inp.roster if len((r.name or "").strip()) <= 1 or (r.name or "").strip().isdigit()}
        prs = [i for i in _to_ids(present, inp.roster) if i not in bad_anon]
        refs = [i for i in _to_ids(refd, inp.roster) if i not in prs and i not in bad_anon]
        # Never leave the opening scene's present cast empty when its primary actor is in refs
        if not prs and (sc.layer is Layer.PAST or sc.block_from == 0) and inp.roster and inp.roster[0].entity_id in refs:
            prs.append(inp.roster[0].entity_id)
            refs.remove(inp.roster[0].entity_id)
        sc.present_ids = prs
        sc.referenced_ids = refs
        return
    text = " ".join(inp.blocks[b] for b in inp.block_ids if sc.block_from <= b <= sc.block_to).lower()
    try:
        res = _ask(client, inp, sbp.build_presence_prompt(inp, sc), LPresence, sbp.PRESENCE_SYSTEM, report)
    except LLMError as exc:
        report.llm_calls += 1
        report.llm_failures += 1
        report.note("llm_failure", "presence pass failed; fallback presence kept", f"{sc.block_from}-{sc.block_to}: {str(exc)[:100]}")
        return
    prs_ids: list[str] = []
    ref_ids: list[str] = []
    for n in res.present:
        eid = _entity_for(n, inp.roster, text, "extra", inp.labels)
        if eid and eid not in prs_ids:
            prs_ids.append(eid)
    for n in res.referenced:
        eid = _entity_for(n, inp.roster, text, "ref", inp.labels)
        if eid and eid not in prs_ids and eid not in ref_ids and not eid.startswith("crowd:"):
            # Do not relegate the opening scene's lead protagonist to an off-stage reference.
            if (sc.layer is Layer.PAST or sc.block_from == 0) and inp.roster and eid == inp.roster[0].entity_id:
                prs_ids.append(eid)
            else:
                ref_ids.append(eid)
    if (sc.layer is Layer.PAST or sc.block_from == 0) and not any(e.startswith("crowd:") for e in prs_ids) and any(
        w in text for w in ("besieger", "righteous", "factions", "cultivator", "enemies")
    ):
        cid = "crowd:righteous-cultivator" if "righteous" in text or "cultivator" in text else "crowd:besiegers"
        inp.labels[cid] = "Righteous Cultivator" if "righteous" in cid else "Besieging Crowd"
        prs_ids.append(cid)
    elif not any(e.startswith("crowd:") for e in prs_ids) and any(
        w in text for w in ("elder", "elders", "ceremonial", "villagers", "disciples")
    ):
        cid = "crowd:clan-elder" if "elder" in text else "crowd:gathering"
        inp.labels[cid] = "Clan Elder" if "elder" in cid else "Gathering Crowd"
        prs_ids.append(cid)
    if any(w in text for w in ("elder", "elders", "clan head", "faction")):
        from echotales.pipeline.knowledge.affiliation_extract import expand_group_cast

        prs_ids = expand_group_cast(store, inp.novel_id, inp.chapter, text, prs_ids, limit=4)
    sc.present_ids, sc.referenced_ids = prs_ids, ref_ids


def _to_ids(ids: list[str], roster: list[RosterEntry]) -> list[str]:
    out = []
    for i in ids:
        hit = next((r for r in roster if r.entity_id == i), None) or match_entry(i.rsplit(":", 1)[-1], roster)
        out.append(hit.entity_id if hit else i)
    return out


def _entity_for(name: str, roster: list[RosterEntry], scene_text: str, prefix: str, label: dict[str, str]) -> str | None:
    name = name.strip()
    hit = match_entry(name, roster)
    if hit:
        return hit.entity_id
    toks = [t for t in re.findall(r"[a-z]{3,}", name.lower()) if t not in _CARD_STOP]
    # a name that appears nowhere in the scene's text is the model's invention, not a person the text mentions
    if not name or not toks or not any(t.rstrip("s") in scene_text for t in toks):
        return None
    group = name[0].islower()  # "elders", "besiegers": a crowd, never a named person
    if group:
        name = _clean_group(name)
        if not name:
            return None
    eid = f"{'crowd' if group else prefix}:{_slug(name)}"
    label[eid] = name
    return eid


_GROUP_LEAD = re.compile(r"^(the|a|an|some|many|several|over \d+|\d+)\s+|^(group|number|crowd|members?|rest) of\s+")


def _clean_group(name: str) -> str:
    """"the group of warlords" -> "warlords"; "major factions of justice" -> "major factions". The model's raw group labels
    went straight into drawn cast names on RI ch1 ("a the group of warlord"), so a group keeps only its plural head."""
    n = name.strip().lower()
    for _ in range(3):
        n = _GROUP_LEAD.sub("", n)
    n = n.split(" of ")[0].strip()
    return n if n and len(n.split()) <= 3 else ""


def _segment_for(store: Store, inp: ChapterInput, sc: Scene, seg_id: str, *, production_safe: bool = False) -> Segment:
    by_id = {r.entity_id: r for r in inp.roster}
    labels = inp.labels

    def member(eid: str, *, referenced: bool = False) -> CastMember:
        r = by_id.get(eid)
        if r is None and not eid.startswith("crowd:"):
            ent = store.get_self(eid)
            if ent is not None:
                from echotales.pipeline.storyboard.inputs import RosterEntry

                r = RosterEntry(entity_id=eid, name=ent.canonical_label)
        if r is None:
            if eid.startswith("crowd:"):
                name = labels.get(eid, eid.split(":", 1)[-1].replace("-", " ").title())
                look = "righteous faction cultivators, weapons drawn" if "righteous" in eid else (
                    "elderly Chinese clan elders, grey and white hair, long beards, weathered lined faces, dark ceremonial clan robes" if "elder" in eid else "crowd figures in period attire"
                )
                return CastMember(entity_id=eid, name=name, invented=True, look=look, look_source="dossier")
            return CastMember(
                entity_id=eid, name=labels.get(eid, eid.split(":", 1)[-1].replace("-", " ").title()),
                invented=eid.startswith("crowd:"),
            )
        if production_safe:
            return CastMember(entity_id=r.entity_id, name=r.name)
        _d, look_id, _ok = look_for(store, inp.novel_id, r, inp.chapter, sc.block_from)
        look_desc, look_src = (_d, "bible") if _d else ("", "")
        if not look_desc:
            from echotales.pipeline.storyboard.cards import dossier_look_for

            look_desc, look_src = dossier_look_for(store, inp.novel_id, r.entity_id, inp.chapter, referenced=referenced)
        return CastMember(entity_id=eid, name=r.name, look_id=look_id, look=look_desc, look_source=look_src)

    return Segment(
        segment_id=seg_id, chapter=inp.chapter, block_from=sc.block_from, block_to=sc.block_to, layer=sc.layer,
        story_time=sc.story_time, place=sc.place, cut_signal=sc.cut_signal,
        present_cast=[member(e, referenced=False) for e in sc.present_ids],
        referenced_cast=[member(e, referenced=True) for e in sc.referenced_ids],
    )


# ---------------------------------------------------------------------------------------------------------------------
# plans -> panels
# ---------------------------------------------------------------------------------------------------------------------

_THOUGHT_OK = {LetterKind.THOUGHT, LetterKind.MEMORY, LetterKind.SCREEN, LetterKind.POEM}
_NARR_OK = {LetterKind.NARRATION, LetterKind.MEMORY, LetterKind.POEM, LetterKind.THOUGHT, LetterKind.SCREEN}


def _fix_kind(ln: Line, kind: LetterKind, rep: Report) -> LetterKind:
    if ln.kind == "speech":
        ok = kind in SPEECH_KINDS or kind in (LetterKind.POEM, LetterKind.SCREEN)
        want = kind if ok else LetterKind.SPEECH
    elif ln.kind == "thought":
        ok = kind in _THOUGHT_OK
        want = kind if ok else LetterKind.THOUGHT
    else:
        ok = kind in _NARR_OK
        want = kind if ok else LetterKind.NARRATION
    if want is not kind:
        rep.conversion["letter_kind_fixed"] += 1
    return want


def _grounded(text: str, window_text: str, place: str, story_time: str) -> bool:
    toks = [t for t in re.findall(r"[a-z]{3,}", text.lower()) if t not in _CARD_STOP]
    if not toks:
        return False
    hay = f"{window_text} {place} {story_time}".lower()
    return any(t in hay or t.rstrip("s") in hay for t in toks)


_SCENIC_ONLY_RE = re.compile(
    r"\b(?:landscape|skyline|scenery|panorama|empty hall|empty room|no people|rain falls|mountains?|cliffs?|courtyard|"
    r"moonlit rooftops?|buildings down)\b",
    re.I,
)
_HUMAN_VISUAL_RE = re.compile(
    r"\b(?:eyes?|gaze|hands?|palms?|face|silhouette|figure|standing|kneeling|laughing|smirking|glaring|cultivator|elders?|man|woman|boy|youth|detonat|explod)\b",
    re.I,
)


def _persona_for_panel(
    store: Store, entity_id: str, chapter: float, seg: Segment, blocks: list[int], max_block: int
) -> str | None:
    if not entity_id or entity_id.startswith(("crowd:", "extra:", "ref:", "unresolved:", "unknown:")):
        return None
    from echotales.pipeline.persona.split import bodies_of, persona_at

    bodies = bodies_of(store, entity_id)
    if seg.layer is Layer.PAST and bodies:
        return bodies[0][0]
    blk = min(blocks) if blocks else seg.block_from
    pos = float(chapter) + (blk / max(max_block + 1, 1))
    if str(seg.segment_id).endswith("_post"):
        for _pid, _iv in bodies:
            if float(chapter) < _iv.from_lb < float(chapter) + 1.0:
                pos = max(pos, _iv.from_lb + 1e-4)
    return persona_at(store, entity_id, position=pos)


def _panel_allowed_present(
    store: Store, inp: ChapterInput, seg: Segment, blocks: list[int], cache: dict[tuple[str, int, int], set[str]]
) -> set[str]:
    allowed = {m.entity_id for m in seg.present_cast}
    if blocks:
        key = (seg.segment_id, min(blocks), max(blocks))
        if key not in cache:
            try:
                sub_pres, _sub_ref, _ok = presence_for(store, inp.novel_id, inp.chapter, key[1], key[2], inp.lines, inp.roster)
                cache[key] = set(sub_pres)
            except Exception:
                cache[key] = set()
        allowed |= cache[key]
    return allowed


def _resolve_cast(names: list[str], seg: Segment, inp: ChapterInput, store: Store, *, crowd_ok: bool = False, production_safe: bool = False) -> list[CastMember]:
    out: list[CastMember] = []
    pool = [*seg.present_cast, *seg.referenced_cast]
    pool_roster = [RosterEntry(m.entity_id, m.name) for m in pool]
    for n in names:
        n = n.strip()
        if not n:
            continue
        hit = match_entry(n, pool_roster)
        if hit:
            out.append(next(m for m in pool if m.entity_id == hit.entity_id))
            continue
        hit = match_entry(n, inp.roster)
        if hit:
            r = hit
            if production_safe:
                out.append(CastMember(entity_id=r.entity_id, name=r.name))
                continue
            _d, look_id, _ok = look_for(store, inp.novel_id, r, inp.chapter, seg.block_from)
            look_desc, look_src = (_d, "bible") if _d else ("", "")
            if not look_desc:
                from echotales.pipeline.storyboard.cards import dossier_look_for

                look_desc, look_src = dossier_look_for(store, inp.novel_id, r.entity_id, inp.chapter, referenced=False)
            out.append(CastMember(entity_id=r.entity_id, name=r.name, look_id=look_id, look=look_desc, look_source=look_src))
            continue
        if n[0].islower() or n.lower().startswith(("a ", "an ", "the ")) or "crowd" in n.lower():
            stems = {t.rstrip("s") for t in re.findall(r"[a-z]{3,}", n.lower()) if t not in _CARD_STOP}
            grp = next(
                (m for m in seg.present_cast if m.entity_id.startswith("crowd:")
                 and stems & {t.rstrip("s") for t in re.findall(r"[a-z]{3,}", m.name.lower())}), None,
            )
            if grp is not None:
                out.append(grp)
            elif crowd_ok:
                out.append(CastMember(entity_id=f"crowd:{_slug(n)}", name=n, invented=True))
            else:
                # "a slight breeze", "tall buildings": scenery the model listed as people; flagged and removed by repair
                out.append(CastMember(entity_id=f"unknown:{_slug(n)}", name=n))
        else:
            out.append(CastMember(entity_id=f"unknown:{_slug(n)}", name=n))
    uniq: dict[str, CastMember] = {}
    for m in out:
        uniq.setdefault(m.entity_id, m)
    return list(uniq.values())


def _convert(
    store: Store, inp: ChapterInput, raws: list[_Raw], segments: list[Segment], report: Report,
    cards: dict[str, list[Card]] | None = None, *, production_safe: bool = False,
) -> tuple[list[WPanel], set[str]]:
    by_id = {ln.id: ln for ln in inp.lines}
    used: set[str] = set()
    cut_ok: set[str] = set()
    wps: list[WPanel] = []
    for r in raws:
        b0, b1 = r.rng
        win_text = " ".join(inp.blocks[b] for b in inp.block_ids if b0 <= b <= b1)
        for cl in r.plan.cut_lines:
            if cl.ref in by_id and cl.reason.strip():
                cut_ok.add(cl.ref)
        pending: list[tuple[LPanel, list[int], list[Letter]]] = []
        for lp in r.plan.panels:
            blocks = [b for b in lp.blocks if b0 <= b <= b1 and b in inp.blocks]
            if len(blocks) != len(lp.blocks):
                report.conversion["block_out_of_window"] += 1
            letters: list[Letter] = []
            for ll in lp.letters:
                if ll.ref:
                    ln = by_id.get(ll.ref)
                    if ln is None or not (b0 <= ln.block <= b1):
                        report.conversion["bad_line_ref"] += 1
                        # Recover only an exact source ID from this same window;
                        # never infer a reference from generated prose or block order.
                        evidence = lp.evidence.strip()
                        candidate = by_id.get(evidence) if re.fullmatch(r"s[0-9]+", evidence) else None
                        if candidate is None or not (b0 <= candidate.block <= b1) or candidate.id in used:
                            report.conversion["ref_recovery_refused"] += 1
                            continue
                        ln = candidate
                        report.conversion["ref_recovered_from_evidence"] += 1
                    if ln.id in used:
                        report.conversion["line_used_twice"] += 1
                        continue
                    used.add(ln.id)
                    kind = _fix_kind(ln, ll.kind, report)
                    letters.append(
                        Letter(kind=kind, text=ln.text, speaker_id=ln.speaker_id if ln.kind != "narration" else None,
                               source_span_id=ln.span_id)
                    )
                    if ln.block not in blocks:
                        blocks.append(ln.block)
                else:
                    report.conversion["letter_without_ref"] += 1
            for raw in lp.sfx:
                word = raw.strip()
                if word and len(word.split()) <= 3 and _SFX_OK.match(word):
                    letters.append(Letter(kind=LetterKind.SFX, text=word.upper()))
                elif word:
                    report.conversion["sfx_malformed"] += 1
            card = lp.card.strip()
            if card:
                if len(card.split()) > 6:
                    report.conversion["card_malformed"] += 1
                elif not _grounded(card, win_text, "", ""):
                    report.conversion["card_not_grounded"] += 1
                else:
                    kind = LetterKind.TIME_PLACE if lp.purpose in (Purpose.TIME_PLACE_CARD, Purpose.TRANSITION) else LetterKind.NAME_CARD
                    letters.append(Letter(kind=kind, text=card))
            pending.append((lp, sorted(set(blocks)), letters))

        # scene for each panel: by first source block; sourceless cut panels go with the scene that follows
        scene_of: list[int | None] = []
        for _lp, blocks, _lt in pending:
            scene_of.append(_seg_index(segments, min(blocks)) if blocks else None)
        for i, si in enumerate(scene_of):
            if si is not None:
                continue
            lp = pending[i][0]
            if lp.purpose in CUT_SIGNAL_PURPOSES:
                nxt = next((scene_of[j] for j in range(i + 1, len(scene_of)) if scene_of[j] is not None), None)
                scene_of[i] = nxt if nxt is not None else (scene_of[i - 1] if i else _seg_index(segments, b0))
            else:
                scene_of[i] = scene_of[i - 1] if i and scene_of[i - 1] is not None else _seg_index(segments, b0)
        max_block = max(inp.block_ids, default=1)
        sub_pres_cache: dict[tuple[str, int, int], set[str]] = {}
        last_lead_by_seg: dict[str, CastMember] = {}
        for (lp, blocks, letters), si in zip(pending, scene_of, strict=True):
            seg = segments[si if si is not None else 0]
            allowed_present = _panel_allowed_present(store, inp, seg, blocks, sub_pres_cache)
            cast = _resolve_cast(lp.cast, seg, inp, store, crowd_ok=lp.purpose is Purpose.CROWD_INDIVIDUAL, production_safe=production_safe)
            # Ensure spoken dialogue speakers present in this scene are never omitted from cast
            for lt in letters:
                sid = getattr(lt, "speaker_id", None)
                if sid and sid in allowed_present and all(m.entity_id != sid for m in cast):
                    found = next((m for m in seg.present_cast if m.entity_id == sid), None)
                    if found is None:
                        _r = next((r for r in inp.roster if r.entity_id == sid), None)
                        if _r is not None:
                            _d, _lid, _ok = look_for(store, inp.novel_id, _r, inp.chapter, seg.block_from)
                            found = CastMember(entity_id=_r.entity_id, name=_r.name, look_id=_lid, look=_d, look_source="bible" if _d else "")
                    if found is not None:
                        cast.append(found)
            if not cast:
                # the same model left `cast` empty while naming people in `visual`: a name in the picture text means the
                # person is in the picture
                for m in seg.present_cast:
                    if m.name and re.search(re.escape(m.name), lp.visual, re.I):
                        cast.append(m)
                if cast:
                    report.conversion["cast_from_visual"] += 1
            # Note: absent non-inset cast members are left for `validators.audit`/`repair` (`referenced_in_room`),
            # while forward cast completion below fills empty character/climax panels using only `allowed_present`.
            use_forward_completion = get_settings().storyboard_forward_cast_completion
            needs_actor = (
                lp.purpose in (Purpose.DIALOGUE, Purpose.REACTION, Purpose.HERO, Purpose.EXTREME_CLOSE, Purpose.CROWD_INDIVIDUAL)
                or (_HUMAN_VISUAL_RE.search(lp.visual or "") and not _SCENIC_ONLY_RE.search(lp.visual or ""))
            )
            if use_forward_completion and not cast and lp.shape is not Shape.TEXT_ONLY and needs_actor:
                focal = last_lead_by_seg.get(seg.segment_id)
                if focal is not None and (
                    focal.entity_id.startswith("crowd:") or focal.entity_id in allowed_present
                ):
                    cast = [focal]
                else:
                    first_actor = next((m for m in seg.present_cast if m.entity_id in allowed_present), None)
                    if first_actor is not None:
                        cast = [first_actor]
                    elif seg.present_cast:
                        cast = [seg.present_cast[0]]
            if not cast and lp.shape is not Shape.TEXT_ONLY and lp.purpose in (Purpose.DIALOGUE, Purpose.CROWD_INDIVIDUAL):
                cast = [CastMember(entity_id="unresolved:pending", name="Unresolved Speaker", invented=True)]
                report.conversion["unresolved_cast"] += 1
            if lp.purpose is Purpose.REFERENCED_INSET:
                cast = [_with_card_look(m, (cards or {}).get(seg.segment_id, [])) for m in cast]
            else:
                cast = [_with_card_look(m, (cards or {}).get(seg.segment_id, [])) if not m.look else m for m in cast]
            cast = [
                m.model_copy(update={"persona_id": m.persona_id or _persona_for_panel(store, m.entity_id, inp.chapter, seg, blocks, max_block)})
                for m in cast
            ]
            if use_forward_completion:
                lead_non_crowd = next((m for m in cast if not m.entity_id.startswith(("crowd:", "extra:", "ref:", "unresolved:", "unknown:"))), None)
                if lead_non_crowd is not None and lp.purpose is not Purpose.REFERENCED_INSET and lead_non_crowd.entity_id in allowed_present:
                    last_lead_by_seg[seg.segment_id] = lead_non_crowd
            invented = lp.invented or (not any(lt.source_span_id for lt in letters) and not blocks)
            reason = lp.reason.strip()
            if invented and lp.evidence.strip().lower().startswith(EVIDENCE_PREFIXES) and not reason.lower().startswith(EVIDENCE_PREFIXES):
                reason = f"{lp.evidence.strip()} {reason}".strip()
            beat = lp.beat.strip().lower()
            if beat not in FORESHADOW_BEATS:
                beat = ""
            shape = Shape.TALL if (lp.is_hero_beat and lp.shape is Shape.STANDARD) else lp.shape
            panel = Panel(
                panel_id="", segment_id=seg.segment_id, layer=lp.layer, purpose=lp.purpose, shape=shape,
                shot=lp.shot, cast=cast, visual=lp.visual.strip(), letters=letters, source_blocks=blocks,
                invented=invented, invented_reason=reason if invented else "", emotion=lp.emotion.strip().lower(),
                withheld=lp.withheld, cut_signal="match" if lp.cut_signal.strip().lower() == "match" else "", beat=beat,
                camera_axis=lp.camera_axis.strip().lower(), camera_pitch=lp.camera_pitch.strip().lower(),
                shot_reason=lp.shot_reason.strip(), is_hero_beat=lp.is_hero_beat,
                match_cut_anchor=lp.match_cut_anchor.strip(),
            )
            panel.duration_s = panel_duration(panel)
            wps.append(WPanel(panel, peak=lp.peak, window=r.idx))
    return wps, cut_ok


def _with_card_look(m: CastMember, cards: list[Card]) -> CastMember:
    """An inset is drawn from the person's card look, so the picture carries the dossier's age and dress, not a guess."""
    card = next((c for c in cards if c.entity_id == m.entity_id), None)
    if card is None or not card.look:
        return m
    return m.model_copy(update={"look": card.look, "look_source": card.look_source or "bible"})


def lines_in_window(inp: ChapterInput, b0: int, b1: int) -> list[Line]:
    return [ln for ln in inp.lines if b0 <= ln.block <= b1]


def _seg_index(segments: list[Segment], block: int) -> int:
    for i, s in enumerate(segments):
        if s.block_from <= block <= s.block_to:
            return i
    return 0


# ---------------------------------------------------------------------------------------------------------------------
# public entry point
# ---------------------------------------------------------------------------------------------------------------------


def _load_brief(store: Store, novel_id: str, chapter: float) -> dict | None:
    from echotales.pipeline.knowledge.future_brief import load_brief

    try:
        return load_brief(store, novel_id, chapter)
    except Exception:  # no brief built for this novel: cards still work, only the matters-later hints are missing
        return None


def _stage_scenes(store: Store, inp: ChapterInput, analysis) -> list[Scene] | None:  # type: ignore[no-untyped-def]
    """Scenes from the segment stage when it has run for this chapter (an explicit analysis wins over the stored one)."""
    if inp.reviewed_contract:
        return inp.scenes
    if analysis is None:
        try:
            from echotales.pipeline.segment.scenes import load_scene_cuts

            analysis = load_scene_cuts(store, inp.novel_id, inp.chapter)
        except Exception:  # the stage is optional; the v1 scene pass is the fallback
            analysis = None
    if analysis is None or (not getattr(analysis, "cuts", None) and not getattr(analysis, "prior_loop_segments", None)):
        return None
    return scenes_from_analysis(inp, analysis)


def build_storyboard(
    store: Store, client, novel_id: str, chapter: float, *, say=print, analysis=None, scoped_graph=False, production_safe=False, window_scale=1.0
) -> tuple[Storyboard, Report, ChapterInput]:
    if not isinstance(window_scale, (int, float)) or isinstance(window_scale, bool) or not 0 < window_scale <= 1:
        raise ValueError("window_scale must be in (0, 1]")
    inp = load_chapter(store, novel_id, chapter)
    report = Report()
    scenes = _stage_scenes(store, inp, analysis)
    report.scenes_from_stage = scenes is not None
    if scenes is None:
        scenes = inp.scenes if production_safe else _detect_scenes(client, inp, report)
    for sc in scenes:
        if not production_safe:
            _scene_presence(store, client, inp, sc, report)
    say(f"  {len(scenes)} scenes: " + ", ".join(f"b{sc.block_from}-{sc.block_to}" for sc in scenes))
    brief = None if scoped_graph or production_safe else _load_brief(store, novel_id, chapter)
    from echotales.pipeline.storyboard.story_grounding import (
        classify_narration,
        extract_scene_ledger,
        extract_story_facts,
        tag_scene_speakers,
    )

    llm_grounding = client if (not production_safe and client is not None and not hasattr(client, "plans") and type(client).__name__ != "FakeClient") else None
    narration_tags = classify_narration(inp, client=llm_grounding)
    story_facts = extract_story_facts(inp, client=llm_grounding)
    speaker_tags = {}
    ledgers_by_block: dict[int, Any] = {}
    for sc in scenes:
        sc_lines = [ln for ln in inp.lines if sc.block_from <= ln.block <= sc.block_to]
        speaker_tags.update(tag_scene_speakers(inp, sc, sc_lines, client=llm_grounding))
        ledgers_by_block[sc.block_from] = extract_scene_ledger(store, inp, sc, sc_lines, client=llm_grounding)

    class _KnowP2(_Know):
        def facts_for(self, b0: int, b1: int) -> str:
            rel = [f for f in story_facts if any(b0 <= b <= b1 for b in f.source_blocks)]
            if not rel:
                return ""
            return "STORY FACTS TO CONVEY:\n" + "\n".join(
                f"  - [{'SETUP' if f.is_setup else 'fact'} b{f.source_blocks[0]}] {f.summary}" for f in rel[:10]
            )

        def narr_for(self, lines_win: list[Line]) -> str:
            tags = [f"  - {ln.id}: {narration_tags[ln.id].classification}" for ln in lines_win if ln.id in narration_tags]
            return ("NARRATION CLASSES:\n" + "\n".join(tags[:12])) if tags else ""

        def ledger_for(self, sc_obj: Scene) -> str:
            led = ledgers_by_block.get(sc_obj.block_from)
            if not led:
                return ""
            rows = []
            for c in led.characters[:6]:
                rows.append(f"  - {c.character}: age={c.age_band}, clothing={c.clothing}, posture={c.posture}")
            for pr in led.props[:6]:
                rows.append(f"  - prop {pr.name}: visible={pr.visible}, canon_uncertain={pr.canon_uncertain}")
            if led.required_environment:
                rows.append("  - env: " + ", ".join(led.required_environment[:6]))
            return ("SCENE LEDGER (strict):\n" + "\n".join(rows)) if rows else ""

    if scoped_graph or production_safe:
        from echotales.pipeline.storyboard.cards import Card

        roster = {r.entity_id: r for r in inp.roster}
        def scoped_cards(sc):
            return [Card(i, roster[i].name, status, look="" if production_safe else roster[i].look,
                         look_source="" if production_safe else ('bible' if roster[i].look else ''))
                    for status, ids in (('present', sc.present_ids), ('referenced', sc.referenced_ids))
                    for i in ids if i in roster]
        scene_cards = {sc.block_from: scoped_cards(sc) for sc in scenes}
    else:
        scene_cards = {sc.block_from: build_cards(store, inp, sc, brief) for sc in scenes}
    know = _KnowP2(scene_cards, brief, production_safe, store)
    raws: list[_Raw] = []
    carry, n_panels = "", 0
    for si, sc in enumerate(scenes):
        for wi, rng in enumerate(windows(inp, sc, capability_scale(client) * window_scale)):
            t0 = time.perf_counter()
            plan = _plan_range(client, inp, sc, rng, carry, not raws, si > 0 and wi == 0, report, know)
            say(f"  window b{rng[0]}-{rng[1]}: {len(plan.panels)} panels ({time.perf_counter() - t0:.0f}s)")
            raws.append(_Raw(len(raws), rng, sc, plan, {c.ref for c in plan.cut_lines if c.reason.strip()}))
            n_panels += len(plan.panels)
            carry = _carry(plan, n_panels)

    segments = [_segment_for(store, inp, sc, f"{novel_id}:{chapter:g}:seg{i}", production_safe=production_safe) for i, sc in enumerate(scenes)]
    seg_cards = {seg.segment_id: know.cards.get(sc.block_from, []) for seg, sc in zip(segments, scenes, strict=True)}
    ledgers_by_seg = {}
    for seg, sc in zip(segments, scenes, strict=True):
        led = ledgers_by_block.get(sc.block_from)
        if led is not None:
            led.segment_id = seg.segment_id
            ledgers_by_seg[seg.segment_id] = led
    wps, cut_ok = _convert(store, inp, raws, segments, report, seg_cards, production_safe=production_safe)

    report.before = audit(wps, segments, inp, cut_ok, contextual_opening=production_safe) + audit_v2(
        wps, segments, inp, seg_cards, brief, contextual_opening=production_safe
    )
    wps = repair(wps, segments, inp, cut_ok, report, contextual_opening=production_safe)
    wps = repair_v2(
        wps, segments, inp, seg_cards, brief,
        report, contextual_opening=production_safe, preserve_sequence_choices=production_safe,
    )
    from echotales.pipeline.storyboard.critic import run_storyboard_critic

    wps = run_storyboard_critic(
        wps, segments, inp, report,
        client=llm_grounding, store=store, story_facts=story_facts, narration_tags=narration_tags,
        speaker_tags=speaker_tags, ledgers=ledgers_by_seg, contextual_direction=production_safe,
    )
    report.after = audit(wps, segments, inp, cut_ok, contextual_opening=production_safe) + audit_v2(
        wps, segments, inp, seg_cards, brief, contextual_opening=production_safe
    )

    panels: list[Panel] = []
    for n, w in enumerate(wps):
        w.panel.panel_id = f"{novel_id}:{chapter:g}:p{n:03d}"
        panels.append(w.panel)
    model = client.model_for(Task.STORYBOARD) if hasattr(client, "model_for") else ""
    sb = Storyboard(novel_id=novel_id, chapter=chapter, model_id=model, segments=segments, panels=panels)
    from echotales.pipeline.storyboard.qa_audits import compute_phase2_metrics

    distinct_crowd = len({m.entity_id for p in panels for m in p.cast if m.entity_id.startswith("crowd:")})
    speaking_crowd = sum(
        1 for p in panels if any(m.entity_id.startswith("crowd:") for m in p.cast) and any(lt.kind.value != "narration" for lt in p.letters)
    )
    crowd_stats = {"distinct_crowd_looks": distinct_crowd, "speaking_crowd_slots": speaking_crowd}
    p2_metrics = compute_phase2_metrics(sb, inp, story_facts, ledgers_by_seg, crowd_stats=crowd_stats)
    report.phase2 = {
        "metrics": p2_metrics,
        "story_facts": [f.model_dump() for f in story_facts],
        "narration_tags_count": len(narration_tags),
        "speaker_tags_count": len(speaker_tags),
        "ledgers": {k: v.model_dump() for k, v in ledgers_by_seg.items()},
    }
    return sb, report, inp


def run_chapter(
    store: Store, client, novel_id: str, chapter: float, *, force: bool = False, data_root: Path | str = DATA_ROOT, say=print
) -> tuple[Storyboard, dict, bool]:
    """Storyboard for one chapter, cached by input hash. Returns `(storyboard, meta, from_cache)`."""
    path = storyboard_path(novel_id, chapter, data_root=data_root)
    meta_path = path.with_suffix(".meta.json")
    p2_path = path.with_name(f"ch{chapter:g}_phase2_report.json")
    model = client.model_for(Task.STORYBOARD) if hasattr(client, "model_for") else ""
    inp = load_chapter(store, novel_id, chapter)
    key = cache_key(inp, model, _stage_scenes(store, inp, None))
    if not force and path.exists() and meta_path.exists():
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        if meta.get("cache_key") == key:
            return Storyboard.model_validate_json(path.read_text(encoding="utf-8")), meta, True
    sb, report, inp = build_storyboard(store, client, novel_id, chapter, say=say)
    meta = {
        "cache_key": key, "model": model, "prompt_version": PROMPT_VERSION, "behavior_version": sbp.BEHAVIOR_VERSION,
        "presence_contract": inp.presence_contract, "look_contract": inp.look_contract, **report.as_dict(),
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(sb.model_dump_json(indent=1), encoding="utf-8")
    meta_path.write_text(json.dumps(meta, indent=1, ensure_ascii=False), encoding="utf-8")
    if report.phase2:
        p2_path.write_text(json.dumps(report.phase2, indent=1, ensure_ascii=False), encoding="utf-8")
    return sb, meta, False
