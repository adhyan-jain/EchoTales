"""Two-pass (`think=True` checklist -> structured JSON) `SceneBreakdown` generator with 3-sample self-consistency vote."""

from __future__ import annotations

import contextlib
import json
import os
import re
import time
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

import httpx
from echotales.core.loss_audit import record_interstage_loss
from echotales.pipeline.knowledge.breakdown.context_pack import SceneContextPack
from echotales.pipeline.knowledge.breakdown.few_shots import (
    PUBLIC_DOMAIN_FEW_SHOTS,
    build_attribution_few_shot_messages,
    build_structure_few_shot_messages,
)
from echotales.pipeline.knowledge.breakdown.schema import (
    EvidenceSpan,
    FigurativeSpan,
    GroupSpec,
    MustNotShow,
    NamedParticipant,
    ObjectState,
    ParticipantBundle,
    ReviewFlag,
    SceneBreakdown,
    SpatialPlacement,
    SpeakerSlot,
    Utterance,
)
from echotales.pipeline.knowledge.breakdown.validators import (
    _SIMILE_RE,
    ValidationReport,
    is_evidence_verbatim,
    validate_breakdown,
)
from echotales.pipeline.llm.base import heal_json
from echotales.pipeline.llm.ollama import DEFAULT_HOST, split_think

_CHECKLIST_SYSTEM = (
    "You are a painstaking literary analyst preparing a visual & narrative scene breakdown for comic adaptation.\n"
    "Think strictly from the given scene text and context pack. Never invent unseen events or objects.\n"
    "Complete this 7-point checklist concisely:\n"
    "1. TIME & TRANSITION: story time, time of day, relation to prior scene + exact verbatim quote.\n"
    "2. LOCATION & LIGHTING: concrete setting, parent location, weather/lighting, visible props + exact verbatim quote.\n"
    "3. NAMED PARTICIPANTS: list EVERY named character present OR mentioned in dialogue/memories in `participants.named`, EVEN IF missing from Candidate Dossiers (Candidate Dossiers are incomplete!). Use ONLY characters with proper names here; unnamed descriptions ('300-year-old foe', 'an elder', 'warrior') ALWAYS go in `speaker_slots`, NEVER `participants.named`! "
    "If a named character adopts an alias/title in-scene ('address me as X', 'Call me Captain'), merge BOTH into ONE `named` entry (`label: 'Real Name / X'`) — NEVER split their alias/title into a separate `speaker_slot`!\n"
    "4. GROUPS & UNNAMED SPEAKERS: detect EVERY collective group/crowd/circle/pair — including named or numbered small parties/pairs/trios gathered together (e.g. 'the three at the table', 'party of five', 'two guards') AND background crowds/audiences/assemblies/company/factions (even when silent or when some members are also in `participants.named`!) (size bounds/text, composition, moods, factions). "
    "NEVER omit a cohesive small group OR a background social gathering crowd just because members are already named or silent! "
    "NEVER create a `speaker_slot` for a named character or their alias! "
    "NEVER lump multiple individual unnamed speakers into one shared group ID unless they speak in chorus; give EACH distinct speaker their OWN `slot_<block>_<role>` with `member_of` pointing to their group.\n"
    "5. QUOTES & WRITTEN INSCRIPTIONS: Consider ONLY the `[block.q]` items listed in `Pre-Extracted Quoted Spans` (NEVER treat unquoted narration as utterances!). "
    "For each listed span, determine speaker and addressee (never same as speaker for spoken dialogue!). If a quote begins with calling someone's name in vocative ('John, hand over...' or 'Old bastard X,...'), that named person is the ADDRESSEE, NEVER the speaker! "
    "If text was written earlier in a notebook/letter/sign read by someone (e.g. 'The dark ink wrote: ...'), set kind='inscription' and speaker_ref to the WRITER (never the reader!).\n"
    "6. FIGURATIVE & SCARE-QUOTE METAPHORS: Catch EVERY simile ('like a ...', 'as though ...') AND visual scare-quote metaphor "
    "('crimson veil', 'black velvet curtain', 'water wall'); record in figurative_spans AND forbid its non-literal vehicle in must_not_show.\n"
    "7. SPATIAL LAYOUT, CHRONOLOGICAL BEATS & OBJECT CANON: Always include concrete spatial_layout positions, sequential beats covering "
    "[block_from..block_to], important object_states, and later_canon_constraints. If a present scene contains a brief flashback/reminiscence, set scene narrative_layer='mixed', keep participants.named[].epoch/appearance_cues in the PRESENT body/role, and tag ONLY the flashback beat(s) with narrative_layer:'memory'|'past' and epoch_overrides."
)

_STRUCTURED_SYSTEM = (
    "Output ONLY one compact JSON object for the Target Scene structure (OMIT `utterances` — dialogue attribution runs separately).\n"
    "REQUIRED TOP-LEVEL KEYS:\n"
    "- novel_id, chapter, scene_id, block_from, block_to, narrative_layer ('past'|'present'|'dream'|'memory'|'mixed')\n"
    "- time: {story_time, time_of_day, relation_to_previous, evidence:{block_index, quote}}\n"
    "- location: {name, scale:'room_or_site'|'building_or_compound'|'settlement_or_region'|'vehicle_or_vessel'|'realm_or_abstract', parent_location, lighting_weather, visual_details:[str], evidence}\n"
    "- participants: {named:[{entity_id,label,epoch,role_in_scene,entry_block,referenced_only,appearance_cues:[str],evidence}], "
    "groups:[{group_id,label,size_min,size_max,size_text,composition:str,moods:[str],factions:[str],evidence}], "
    "speaker_slots:[{slot_id,label,member_of,gender:'male'|'female'|'unknown',distinguishing_cue,evidence}]}\n"
    "- spatial_layout: [{subject_ref,posture_or_action,position_relation,relative_to,evidence}] (non-empty!)\n"
    "- beats: [{beat_index,block_from,block_to,summary,narrative_layer:'present'|'past'|'memory'|'dream',epoch_overrides:{entity_id:epoch},reveal_withheld_until_block,evidence}] (non-empty!, max 5)\n"
    "- object_states: [{object_id,name,holder_or_location,state_description,later_canon_constraints:[str],evidence}] (max 6)\n"
    "- figurative_spans: [{span_text,device:'simile'|'metaphor'|'idiom'|'hyperbole',literal_subject,non_literal_vehicle,why_not_physical,evidence}]\n"
    "- must_not_show: [{item,reason,applies_to_blocks:[int],evidence}]\n"
    "- implied_facts: [{conclusion,clues:[str],show_instead,keep_implied,evidence}] (answer: what do the stated clues imply, and what must stay implied? "
    "Draw the clues, never the act; empty list when nothing is implied)\n"
    "HARD RULES:\n"
    "1. Analyze ONLY Target Scene; NEVER copy entity names, quotes, or figurative phrases from Demo Examples.\n"
    "2. Every evidence.quote MUST be an exact 4-to-12 word verbatim substring from ONE single block `blocks[block_index]` — NEVER paraphrase or splice blocks.\n"
    "3. ALL plural crowds, audiences, spectators, social assemblies/company, factions, cohesive seated trios/parties, or silent groups belong in `participants.groups` (even if individual members also appear in `participants.named` or say nothing!), NEVER in `speaker_slots`. `speaker_slots` is ONLY for distinct unnamed INDIVIDUALS who speak — never duplicate `participants.named` or adopt an in-scene codename/title as a new slot (unify 'Real Name / Codename' into ONE `named` entity).\n"
    "4. NEVER put a figurative simile/metaphor vehicle inside `object_states`; put it in BOTH `figurative_spans` and `must_not_show`.\n"
    "5. Use `applies_to_blocks: []` for whole-scene prohibitions — NEVER expand 0..71 integers."
)

_ATTRIBUTION_SYSTEM = (
    "Output ONLY one valid compact JSON object attributing the listed `Pre-Extracted Quoted Spans`.\n"
    "SCHEMA:\n"
    '{"new_speaker_slots":[{"slot_id":"slot_<bidx>_<role>","label":"...","member_of":"<group_id or null>","gender":"male|female|unknown","distinguishing_cue":"...","evidence":{"block_index":int,"quote":"exact substring"}}],'
    '"utterances":[{"line_id":"<block>.<q>","kind":"speech|thought|inscription|telepathy","speaker_ref":"<entity_id or slot_id>","addressee_ref":"<entity_id or slot_id or self>","gender":"male|female|unknown","gender_quote":"exact verbatim cue in scene","tone":"short tone"}]}\n'
    "HARD RULES:\n"
    "1. Emit ONE utterance entry for EVERY `line_id` in `Pre-Extracted Quoted Spans` — ZERO extra unquoted sentences!\n"
    "2. `speaker_ref` must NEVER equal `addressee_ref` when `kind == 'speech'`.\n"
    "3. Written diary/notebook/letter/plaque quotes read by someone use `kind='inscription'` and `speaker_ref` = WRITER (declare an unnamed/prior writer in `new_speaker_slots` if not in `participants.named` — NEVER blame the reader!).\n"
    "4. Reuse `entity_id`s for named characters (including any in-scene title/codename they adopt!). Never combine two characters into a joint ID like 'a_and_b'. If a quote begins addressing someone by name ('X, hand over...'), X is the `addressee_ref`, NEVER the speaker! When multiple group members speak together in chorus (e.g. 'We ...'), set `speaker_ref = 'GROUP:<group_id>'`! Otherwise give EACH distinct unnamed individual speaker their OWN individual `slot_<bidx>_<role>` ID (setting `member_of = '<group_id>'` if part of a group, and never reusing one crowd slot across consecutive unattributed remarks!).\n"
    "5. Characters NEVER refer to themselves in 3rd person ('X is only C grade', 'X's fists', 'When X was young', 'X probably did not...') or narration tags like 'Some people shrugged' / 'The speaking Gu Master' — attribute those to crowd/other speakers, NEVER X!"
)


@dataclass(slots=True)
class GenerationMetrics:
    model: str
    samples_requested: int
    samples_parsed: int
    seconds: float
    samples_executed: int = 0
    escalated: bool = False
    escalation_reasons: list[str] = field(default_factory=list)
    prompt_tokens: int = 0
    completion_tokens: int = 0
    notes: list[str] = field(default_factory=list)


_COLLECTIVE_CUE_RE = re.compile(
    r"\b(guests|company|assembly|spectators|audience|crowd|bystanders)\b",
    re.IGNORECASE,
)


def _evaluate_sample_confidence(
    bd: SceneBreakdown,
    rep: ValidationReport,
    pack: SceneContextPack,
) -> list[str]:
    """Return adaptive self-consistency escalation triggers if validator/confidence signals are shaky."""
    reasons: list[str] = []
    if rep.errors:
        reasons.append(f"validator_errors({len(rep.errors)})")
    if any(u.speaker_ref == "UNKNOWN" for u in bd.utterances):
        reasons.append("unknown_speaker")
    if rep.verbatim_total > 0 and (rep.verbatim_ok / rep.verbatim_total) < 0.92:
        reasons.append(f"low_verbatim_rate({rep.verbatim_ok}/{rep.verbatim_total})")
    if not bd.spatial_layout or not bd.beats:
        reasons.append("missing_spatial_or_beats")
    if pack.candidate_dossiers and not bd.participants.named and not bd.participants.groups:
        reasons.append("empty_participants_with_dossiers")
    scene_txt = "\n".join(pack.blocks_by_index.values())
    if not bd.participants.groups and (len(bd.participants.named) >= 3 or len(pack.blocks_by_index) >= 20):
        reasons.append("missing_group_in_multiperson_scene")
    elif len(bd.participants.groups) < 2 and len(bd.participants.named) >= 4 and _COLLECTIVE_CUE_RE.search(scene_txt):
        reasons.append("possible_missed_crowd_group")
    if not bd.figurative_spans and _SIMILE_RE.search(scene_txt):
        reasons.append("uncaptured_simile_cue")
    unlinked_slots = [sl for sl in bd.participants.speaker_slots if not sl.member_of and sl.gender == "unknown"]
    if len(bd.utterances) >= 6 and len(bd.participants.speaker_slots) >= 4 and len(unlinked_slots) >= 3:
        reasons.append("ambiguous_unlinked_slots")
    return reasons


class LocalBreakdownClient:
    """Direct Ollama client supporting separate `think=True` checklist + schema-constrained JSON calls."""

    def __init__(
        self,
        model: str = "qwen3:8b",
        host: str | None = None,
        *,
        num_ctx: int = 12288,
        timeout: float = 300.0,
    ) -> None:
        self.model = model
        self.host = (host or os.environ.get("OLLAMA_HOST") or DEFAULT_HOST).rstrip("/")
        self.num_ctx = num_ctx
        self.timeout = timeout
        self._client = httpx.Client(timeout=timeout)

    def _supports_think_flag(self) -> bool:
        m = self.model.lower()
        return m.startswith("qwen3")

    def generate_text(
        self,
        prompt: str = "",
        *,
        system: str,
        messages: list[dict[str, str]] | None = None,
        think: bool = False,
        temperature: float = 0.2,
        max_tokens: int = 3072,
        json_schema: dict[str, Any] | str | None = None,
    ) -> tuple[str, int, int]:
        approx_chars = len(system) + (
            sum(len(m.get("content", "")) for m in messages) if messages is not None else len(prompt)
        )
        req_ctx = 8192 if approx_chars < 20000 else self.num_ctx
        opts = {
            "temperature": temperature,
            "num_ctx": req_ctx,
            "num_predict": max_tokens,
        }
        if messages is not None:
            body: dict[str, Any] = {
                "model": self.model,
                "messages": [{"role": "system", "content": system}, *messages],
                "stream": False,
                "options": opts,
            }
            endpoint = f"{self.host}/api/chat"
        else:
            body = {
                "model": self.model,
                "prompt": prompt,
                "system": system,
                "stream": False,
                "options": opts,
            }
            endpoint = f"{self.host}/api/generate"

        if json_schema is not None:
            body["format"] = json_schema
        if self._supports_think_flag():
            body["think"] = think
            if think:
                body.pop("format", None)

        resp = self._client.post(endpoint, json=body)
        resp.raise_for_status()
        data = resp.json()
        prompt_tokens = int(data.get("prompt_eval_count", 0))
        eval_tokens = int(data.get("eval_count", 0))
        done_reason = str(data.get("done_reason", "") or "")
        hit_length = done_reason == "length"
        hit_ctx = req_ctx > 0 and prompt_tokens >= req_ctx
        if hit_length or hit_ctx:
            dropped: list[str] = []
            if hit_length:
                dropped.append("completion")
            if hit_ctx:
                dropped.append("prompt_context")
            record_interstage_loss(
                "breakdown.llm",
                dropped_fields=dropped,
                reason=f"done_reason={done_reason!r} prompt_tokens={prompt_tokens} req_ctx={req_ctx}",
                kind="truncation",
                context={
                    "model": self.model,
                    "done_reason": done_reason,
                    "prompt_tokens": prompt_tokens,
                    "eval_tokens": eval_tokens,
                    "req_ctx": req_ctx,
                    "max_tokens": max_tokens,
                },
            )
        raw_resp = data["message"]["content"] if messages is not None else data.get("response", "")
        if not think:
            _trace, answer = split_think(raw_resp)
        else:
            thinking = (data["message"].get("thinking", "") if messages is not None else data.get("thinking", ""))
            answer = raw_resp.strip() or thinking.strip()
        return answer, prompt_tokens, eval_tokens

    def unload(self) -> None:
        with contextlib.suppress(Exception):
            self._client.post(f"{self.host}/api/generate", json={"model": self.model, "keep_alive": 0}, timeout=15.0)

    def close(self) -> None:
        self._client.close()


def _coerce_slot_gender(val: Any) -> str:
    s = str(val or "unknown").strip().lower()
    if s in ("male", "man", "boy", "m"):
        return "male"
    if s in ("female", "woman", "girl", "f"):
        return "female"
    return "unknown"


def _coerce_str(val: Any) -> str:
    if isinstance(val, list):
        return ", ".join(str(x) for x in val if x is not None)
    return "" if val is None else str(val)


def _coerce_str_list(val: Any) -> list[str]:
    if isinstance(val, list):
        return [str(x) for x in val if x is not None]
    if isinstance(val, str) and val.strip():
        return [val.strip()]
    return []


def _parse_json_dict(raw: str) -> dict[str, Any]:
    cleaned = raw.strip()
    m = re.search(r"```(?:json)?\s*(.*?)\s*```", cleaned, re.DOTALL)
    if m:
        cleaned = m.group(1).strip()
    try:
        val = json.loads(cleaned)
        if isinstance(val, dict):
            return val
        record_interstage_loss(
            "breakdown.parse_json",
            dropped_fields=["scene_breakdown"],
            reason=f"parsed JSON was {type(val).__name__}, fell back to empty dict",
            kind="fallback",
        )
        return {}
    except Exception:
        pass
    # Heal truncated JSON by walking back candidate truncation points if needed
    for end_cut in [len(cleaned), *[i for i, ch in enumerate(cleaned) if ch in (",", "}", "]")][-12:][::-1]]:
        sub = cleaned[:end_cut].rstrip().rstrip(",")
        if not sub:
            continue
        try:
            healed = heal_json(sub, None)
            val = json.loads(healed)
            if isinstance(val, dict):
                record_interstage_loss(
                    "breakdown.parse_json",
                    dropped_fields=["json_tail"],
                    dropped_clauses=[f"trimmed_{len(cleaned) - len(sub)}_chars"],
                    reason="repaired truncated breakdown JSON via heal_json",
                    kind="truncation",
                    context={"raw_len": len(cleaned), "kept_len": len(sub)},
                )
                return val
        except Exception:
            continue
    record_interstage_loss(
        "breakdown.parse_json",
        dropped_fields=["scene_breakdown"],
        reason="JSON parse and heal failed, fell back to empty dict",
        kind="fallback",
        context={"raw_len": len(cleaned)},
    )
    return {}


_PLURAL_COLLECTIVE_RE = re.compile(
    r"\b(?:gentlemen|ladies|assembly|audience|spectators|crowd|bystanders|attendees|guests|company|faction|factions|whisperers|masters|warlords|warriors|students|elders|people|onlookers|villagers|townspeople)\b",
    re.I,
)
_PURE_CROWD_PROMOTE_RE = re.compile(
    r"\b(?:gentlemen|ladies|assembly|audience|spectators|crowd|bystanders|attendees|guests|company)\b",
    re.I,
)
_SINGULAR_SLOT_MARKER_RE = re.compile(
    r"(?:\b(?:a|an|one|first|second|third|individual|member\s+of|speaker\s+#?\d+)\b|#\d+)",
    re.I,
)


def _is_plural_collective_label(label: str) -> bool:
    """Return True when a label describes a plural crowd/collective rather than one individual."""
    return bool(_PLURAL_COLLECTIVE_RE.search(label)) and not bool(_SINGULAR_SLOT_MARKER_RE.search(label))


def _char_vote_tokens(text: str) -> set[str]:
    """Normalized identifying tokens for unifying titled characters across `named` and `speaker_slots`."""
    stop = {"speaker", "slot", "mr", "mrs", "miss", "sir", "the", "a", "an", "of", "in", "at", "unseen"}
    return {t for t in _vote_key(text).split() if not t.isdigit() and t not in stop}


def _coerce_breakdown_dict(data: dict[str, Any], pack: SceneContextPack, model_id: str) -> dict[str, Any]:
    """Normalize common minor 8B schema drift (`list` vs `str`, `"neutral"` slot gender, truncated tail items)."""
    d = dict(data)
    d["schema_version"] = "1.0"
    d["novel_id"] = pack.novel_id
    d["chapter"] = pack.chapter
    d["scene_id"] = pack.scene_id
    d["block_from"] = pack.block_from
    d["block_to"] = pack.block_to
    d["model_id"] = model_id

    nl_map = {
        "flashback": "past",
        "past": "past",
        "present_day": "present",
        "present": "present",
        "memory_montage": "memory",
        "memory": "memory",
        "vision_dream": "dream",
        "vision": "dream",
        "dream": "dream",
        "mixed": "mixed",
    }
    d["narrative_layer"] = nl_map.get(str(d.get("narrative_layer", "present")).strip().lower(), "present")

    def _safe_int(val: Any, fallback: int) -> int:
        if val is None or isinstance(val, bool):
            return fallback
        try:
            return int(val)
        except (TypeError, ValueError):
            return fallback

    def _has_ev(item: Any) -> bool:
        ev = item.get("evidence") if isinstance(item, dict) else None
        return (
            isinstance(ev, dict)
            and isinstance(ev.get("block_index"), int)
            and ev["block_index"] >= 0
            and isinstance(ev.get("quote"), str)
            and bool(ev["quote"].strip())
        )

    # Coerce TimeSpec & LocationSpec safely
    t = d.get("time")
    if not isinstance(t, dict) or not _has_ev(t):
        d["time"] = {
            "story_time": str(t.get("story_time", "unknown")) if isinstance(t, dict) else "unknown",
            "time_of_day": "unknown",
            "relation_to_previous": "unknown",
            "evidence": {"block_index": pack.block_from, "quote": pack.blocks_by_index.get(pack.block_from, "")[:40]},
        }
    else:
        t["story_time"] = _coerce_str(t.get("story_time")) or "unknown"
        t["time_of_day"] = _coerce_str(t.get("time_of_day")) or "unknown"
        t["relation_to_previous"] = _coerce_str(t.get("relation_to_previous")) or "unknown"

    loc = d.get("location")
    valid_scales = {"room_or_site", "building_or_compound", "settlement_or_region", "vehicle_or_vessel", "realm_or_abstract"}
    if not isinstance(loc, dict) or not _has_ev(loc):
        d["location"] = {
            "name": "unknown location",
            "scale": "room_or_site",
            "parent_location": "",
            "lighting_weather": "",
            "visual_details": [],
            "evidence": {"block_index": pack.block_from, "quote": pack.blocks_by_index.get(pack.block_from, "")[:40]},
        }
    else:
        loc["name"] = _coerce_str(loc.get("name")) or "unknown location"
        if loc.get("scale") not in valid_scales:
            loc["scale"] = "room_or_site"
        loc["parent_location"] = _coerce_str(loc.get("parent_location"))
        loc["lighting_weather"] = _coerce_str(loc.get("lighting_weather"))
        loc["visual_details"] = _coerce_str_list(loc.get("visual_details"))

    # Coerce participants bundle
    parts = d.get("participants")
    if not isinstance(parts, dict):
        parts = {}
    named_clean: list[dict[str, Any]] = []
    named_labels_norm: set[str] = set()
    demoted_slots: list[dict[str, Any]] = []
    generic_role_words = frozenset({
        "unnamed", "unknown", "foe", "enemy", "antagonist", "warrior", "warriors", "elder",
        "elders", "voice", "stranger", "man", "woman", "boy", "girl", "youth", "crowd",
        "soldier", "guard", "scholar", "merchant", "servant", "year", "old", "young", "past",
        "former", "victim", "speaker", "leader", "member",
    })
    for p in parts.get("named", []) if isinstance(parts.get("named"), list) else []:
        if not _has_ev(p) or not p.get("entity_id"):
            continue
        lbl_str = _coerce_str(p.get("label")) or str(p["entity_id"])
        words = re.findall(r"[A-Za-z]+", lbl_str)
        # Demote generic non-name descriptors (e.g. '300-year-old foe', 'unnamed elder') to speaker_slots
        has_proper_name = any(w[0].isupper() and w.lower() not in generic_role_words for w in words)
        if not has_proper_name:
            demoted_slots.append({
                "slot_id": str(p["entity_id"]),
                "label": lbl_str,
                "member_of": None,
                "gender": _coerce_slot_gender(p.get("gender")),
                "distinguishing_cue": _coerce_str(p.get("role_in_scene")),
                "evidence": p["evidence"],
            })
            continue
        p["label"] = lbl_str
        raw_eid = str(p["entity_id"])
        if ":" in raw_eid:
            p["entity_id"] = _vote_key(p["label"]).replace(" ", "_") or raw_eid
        p["epoch"] = _coerce_str(p.get("epoch")) or "default"
        p["role_in_scene"] = _coerce_str(p.get("role_in_scene")) or "participant"
        p["appearance_cues"] = _coerce_str_list(p.get("appearance_cues"))
        p["referenced_only"] = bool(p.get("referenced_only", False))
        p["entry_block"] = _safe_int(p.get("entry_block"), _safe_int(p["evidence"].get("block_index"), pack.block_from))
        named_clean.append(p)
        named_labels_norm.add(_vote_key(p["label"]))

    groups_clean: list[dict[str, Any]] = []
    group_labels_norm: set[str] = set()
    for g in parts.get("groups", []) if isinstance(parts.get("groups"), list) else []:
        if not _has_ev(g) or not g.get("group_id"):
            continue
        g["label"] = _coerce_str(g.get("label")) or str(g["group_id"])
        g["size_text"] = _coerce_str(g.get("size_text"))
        g["composition"] = _coerce_str(g.get("composition"))
        for sz_k in ("size_min", "size_max"):
            v = g.get(sz_k)
            try:
                g[sz_k] = int(v) if (v is not None and int(v) >= 1) else None
            except (TypeError, ValueError):
                g[sz_k] = None
        if g.get("size_min") and g.get("size_max") and g["size_max"] < g["size_min"]:
            g["size_max"] = g["size_min"]
        g["moods"] = _coerce_str_list(g.get("moods"))
        g["factions"] = _coerce_str_list(g.get("factions"))
        groups_clean.append(g)
        group_labels_norm.add(_vote_key(g["label"]))
        group_labels_norm.add(_vote_key(str(g["group_id"])))

    slots_clean: list[dict[str, Any]] = [*demoted_slots]
    grp_match_stop = {"speaker", "slot", "the", "and", "of", "in", "at", "to", "for", "with", "member", "members"}
    for sl in parts.get("speaker_slots", []) if isinstance(parts.get("speaker_slots"), list) else []:
        if not _has_ev(sl) or not sl.get("slot_id"):
            continue
        sl["label"] = _coerce_str(sl.get("label")) or str(sl["slot_id"])
        sl_norm = _vote_key(sl["label"])
        # Drop duplicate slots mirroring a named participant or collective group label
        if sl_norm in named_labels_norm or sl_norm in group_labels_norm or _vote_key(str(sl["slot_id"])) in group_labels_norm:
            continue
        sl["member_of"] = sl.get("member_of") or None
        sl["gender"] = _coerce_slot_gender(sl.get("gender"))
        sl["distinguishing_cue"] = _coerce_str(sl.get("distinguishing_cue"))
        # Move plural gathering/crowd descriptors emitted as unlinked speaker_slots into groups
        if _is_plural_collective_label(sl["label"]):
            if (
                _PURE_CROWD_PROMOTE_RE.search(sl["label"])
                and sl["member_of"] is None
            ):
                sl_toks = {t for t in sl_norm.split() if len(t) >= 4 and t not in grp_match_stop}
                existing_match = None
                for eg in groups_clean:
                    eg_toks = {t for t in _vote_key(f"{eg['group_id']} {eg['label']}").split() if len(t) >= 4 and t not in grp_match_stop}
                    if sl_toks & eg_toks:
                        existing_match = eg
                        break
                if existing_match is None:
                    gid = str(sl["slot_id"]).removeprefix("speaker_slot_") or _vote_key(sl["label"]).replace(" ", "_")
                    groups_clean.append({
                        "group_id": gid,
                        "label": sl["label"],
                        "size_min": None,
                        "size_max": None,
                        "size_text": "",
                        "composition": sl["distinguishing_cue"] or sl["label"],
                        "moods": [],
                        "factions": [],
                        "evidence": sl["evidence"],
                    })
                    group_labels_norm.add(sl_norm)
                    group_labels_norm.add(_vote_key(gid))
                elif sl["label"] not in existing_match["label"]:
                    existing_match["label"] = f"{existing_match['label']}; {sl['label']}"
            continue
        slots_clean.append(sl)

    d["participants"] = {"named": named_clean, "groups": groups_clean, "speaker_slots": slots_clean}

    # Filter list fields cleanly for incomplete truncated items
    spatial_clean: list[dict[str, Any]] = []
    for sp in d.get("spatial_layout", []) if isinstance(d.get("spatial_layout"), list) else []:
        if not _has_ev(sp) or not sp.get("subject_ref"):
            continue
        sp["subject_ref"] = _coerce_str(sp.get("subject_ref"))
        sp["posture_or_action"] = _coerce_str(sp.get("posture_or_action")) or "present"
        sp["position_relation"] = _coerce_str(sp.get("position_relation")) or "in_scene"
        sp["relative_to"] = _coerce_str(sp.get("relative_to")) or "scene"
        spatial_clean.append(sp)
    d["spatial_layout"] = spatial_clean

    obj_clean: list[dict[str, Any]] = []
    for ob in d.get("object_states", []) if isinstance(d.get("object_states"), list) else []:
        if not _has_ev(ob) or not (ob.get("object_id") or ob.get("name")):
            continue
        ob["name"] = _coerce_str(ob.get("name")) or _coerce_str(ob.get("object_id"))
        ob["object_id"] = _coerce_str(ob.get("object_id")) or _vote_key(ob["name"]).replace(" ", "_")
        ob["holder_or_location"] = _coerce_str(ob.get("holder_or_location")) or "in_scene"
        ob["state_description"] = _coerce_str(ob.get("state_description")) or "present"
        obj_clean.append(ob)
    d["object_states"] = obj_clean

    beats_clean: list[dict[str, Any]] = []
    beat_nl_map = {
        "flashback": "past",
        "past": "past",
        "present_day": "present",
        "present": "present",
        "memory_montage": "memory",
        "memory": "memory",
        "vision_dream": "dream",
        "vision": "dream",
        "dream": "dream",
    }
    for idx, bt in enumerate(d.get("beats", []) if isinstance(d.get("beats"), list) else [], 1):
        if not _has_ev(bt) or "summary" not in bt:
            continue
        bt["beat_index"] = _safe_int(bt.get("beat_index"), idx)
        bt["block_from"] = _safe_int(bt.get("block_from"), _safe_int(bt["evidence"].get("block_index"), pack.block_from))
        bt["block_to"] = _safe_int(bt.get("block_to"), bt["block_from"])
        bt["summary"] = _coerce_str(bt.get("summary"))
        bt["narrative_layer"] = beat_nl_map.get(str(bt.get("narrative_layer", "present")).strip().lower(), "present")
        raw_eo = bt.get("epoch_overrides")
        bt["epoch_overrides"] = (
            {str(k): _coerce_str(v) for k, v in raw_eo.items() if _coerce_str(v)}
            if isinstance(raw_eo, dict)
            else {}
        )
        beats_clean.append(bt)
    d["beats"] = beats_clean

    figs_clean: list[dict[str, Any]] = []
    valid_dev = {"simile", "metaphor", "idiom", "hyperbole"}
    for fg in d.get("figurative_spans", []) if isinstance(d.get("figurative_spans"), list) else []:
        if not _has_ev(fg) or not fg.get("span_text"):
            continue
        if fg.get("device") not in valid_dev:
            fg["device"] = "metaphor"
        fg["literal_subject"] = _coerce_str(fg.get("literal_subject"))
        fg["non_literal_vehicle"] = _coerce_str(fg.get("non_literal_vehicle")) or _coerce_str(fg.get("span_text"))
        fg["why_not_physical"] = _coerce_str(fg.get("why_not_physical")) or "figurative comparison only"
        figs_clean.append(fg)
    d["figurative_spans"] = figs_clean

    mns_clean: list[dict[str, Any]] = []
    for mn in d.get("must_not_show", []) if isinstance(d.get("must_not_show"), list) else []:
        if not _has_ev(mn) or not mn.get("item"):
            continue
        raw_b = mn.get("applies_to_blocks", [])
        mn["applies_to_blocks"] = [int(b) for b in (raw_b if isinstance(raw_b, list) else []) if isinstance(b, int) or str(b).isdigit()]
        mn["reason"] = _coerce_str(mn.get("reason")) or "prohibited visual detail"
        mns_clean.append(mn)
    d["must_not_show"] = mns_clean

    imp_clean: list[dict[str, Any]] = []
    for im in d.get("implied_facts", []) if isinstance(d.get("implied_facts"), list) else []:
        if not isinstance(im, dict) or not _has_ev(im) or not _coerce_str(im.get("conclusion")):
            continue
        im["conclusion"] = _coerce_str(im.get("conclusion"))
        im["clues"] = _coerce_str_list(im.get("clues"))
        im["show_instead"] = _coerce_str(im.get("show_instead"))
        im["keep_implied"] = _coerce_str(im.get("keep_implied"))
        imp_clean.append(im)
    d["implied_facts"] = imp_clean

    for o in d["object_states"]:
        o["later_canon_constraints"] = _coerce_str_list(o.get("later_canon_constraints"))

    if not isinstance(d.get("utterances"), list):
        d["utterances"] = []
    return d


def _parse_breakdown(raw: str, pack: SceneContextPack, model_id: str) -> SceneBreakdown:
    cleaned = raw.strip()
    m = re.search(r"```(?:json)?\s*(.*?)\s*```", cleaned, re.DOTALL)
    if m:
        cleaned = m.group(1).strip()
    try:
        bd = SceneBreakdown.model_validate_json(cleaned)
    except Exception:
        data = _parse_json_dict(cleaned)
        if not data:
            healed = heal_json(cleaned, SceneBreakdown)
            bd = SceneBreakdown.model_validate_json(healed)
        else:
            bd = SceneBreakdown.model_validate(_coerce_breakdown_dict(data, pack, model_id))
    bd.novel_id = pack.novel_id
    bd.chapter = pack.chapter
    bd.scene_id = pack.scene_id
    bd.block_from = pack.block_from
    bd.block_to = pack.block_to
    bd.model_id = model_id
    return bd


def _vote_key(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def _split_plural_crowd_slots(bd: SceneBreakdown) -> None:
    """Split any plural-collective `SpeakerSlot` reused across multiple distinct blocks into one slot per block."""
    slots_by_id = {sl.slot_id: sl for sl in bd.participants.speaker_slots}
    named_ids = {p.entity_id for p in bd.participants.named}
    blocks_per_slot: dict[str, set[int]] = {}
    for u in bd.utterances:
        if u.speaker_ref in slots_by_id:
            blocks_per_slot.setdefault(u.speaker_ref, set()).add(u.block_index)

    multi_plural = {
        sid
        for sid, bidxs in blocks_per_slot.items()
        if len(bidxs) >= 2
        and (
            _is_plural_collective_label(slots_by_id[sid].label)
            or _is_plural_collective_label(sid.replace("_", " "))
        )
    }
    if not multi_plural:
        return

    for u in bd.utterances:
        if u.speaker_ref not in multi_plural:
            continue
        orig_sid = u.speaker_ref
        orig_sl = slots_by_id[orig_sid]
        base_slug = re.sub(r"^(?:speaker_slot|slot)_\d+_", "", orig_sid).strip("_") or orig_sid
        new_sid = f"slot_{u.block_index}_{base_slug}"
        if new_sid in named_ids:
            new_sid = f"{new_sid}_spk"
        if new_sid not in slots_by_id:
            new_sl = SpeakerSlot(
                slot_id=new_sid,
                label=f"{orig_sl.label} (block {u.block_index})",
                member_of=orig_sl.member_of,
                gender=u.gender if u.gender != "unknown" else orig_sl.gender,
                distinguishing_cue=orig_sl.distinguishing_cue or f"speaker at block {u.block_index}",
                evidence=u.evidence,
            )
            bd.participants.speaker_slots.append(new_sl)
            slots_by_id[new_sid] = new_sl
        u.speaker_ref = new_sid

    bd.participants.speaker_slots = [sl for sl in bd.participants.speaker_slots if sl.slot_id not in multi_plural]


def merge_breakdown_samples(
    samples: list[SceneBreakdown],
    pack: SceneContextPack,
    model_id: str,
) -> SceneBreakdown:
    """3-sample self-consistency merge: majority wins, disagreements emit ReviewFlags."""
    if not samples:
        raise ValueError("Cannot merge empty sample list")
    if len(samples) == 1:
        bd = samples[0].model_copy(deep=True)
        bd.model_id = model_id
        validate_breakdown(bd, pack, sanitize_similes=True)
        return bd

    scored = []
    for s in samples:
        rep = validate_breakdown(s.model_copy(deep=True), pack, sanitize_similes=True)
        scored.append((len(rep.errors), -rep.verbatim_ok, s))
    scored.sort(key=lambda item: (item[0], item[1]))
    base = scored[0][2].model_copy(deep=True)
    flags: list[ReviewFlag] = []

    n = len(samples)
    maj = max(1, (n // 2) + 1)

    # Time & Location majority vote
    time_votes = Counter(_vote_key(s.time.story_time) for s in samples)
    top_t_key, top_t_cnt = time_votes.most_common(1)[0]
    if top_t_cnt < n:
        flags.append(ReviewFlag(
            field="time.story_time",
            severity="disagreement",
            message=f"Sample split on story_time ({top_t_cnt}/{n})",
            sample_variants=[s.time.story_time for s in samples],
        ))
    chosen_t = next((s.time for s in samples if _vote_key(s.time.story_time) == top_t_key), base.time)

    loc_votes = Counter(_vote_key(s.location.name) for s in samples)
    top_l_key, top_l_cnt = loc_votes.most_common(1)[0]
    if top_l_cnt < n:
        flags.append(ReviewFlag(
            field="location.name",
            severity="disagreement",
            message=f"Sample split on location ({top_l_cnt}/{n})",
            sample_variants=[s.location.name for s in samples],
        ))
    chosen_loc = next((s.location for s in samples if _vote_key(s.location.name) == top_l_key), base.location)

    # Named participants by consensus (unifying identical titled labels across `named` and `speaker_slots`)
    named_buckets: dict[str, list[tuple[int, NamedParticipant]]] = {}
    for s_idx, s in enumerate(samples):
        for p in s.participants.named:
            if not is_evidence_verbatim(p.evidence, pack.blocks_by_index):
                continue
            named_buckets.setdefault(_vote_key(p.entity_id), []).append((s_idx, p))

    all_valid_slots: list[tuple[int, SpeakerSlot]] = [
        (s_idx, sl)
        for s_idx, s in enumerate(samples)
        for sl in s.participants.speaker_slots
        if is_evidence_verbatim(sl.evidence, pack.blocks_by_index)
    ]
    raw_spk_votes: Counter[str] = Counter(u.speaker_ref for s in samples for u in s.utterances)
    slot_to_entity_remap: dict[str, str] = {}

    merged_named: list[NamedParticipant] = []
    merged_named_norms: set[str] = set()
    for key, pairs in named_buckets.items():
        named_sids = {s_idx for s_idx, _ in pairs}
        best_p = max((p for _, p in pairs), key=lambda x: len(x.appearance_cues))
        p_norm = _vote_key(best_p.label)
        p_toks = _char_vote_tokens(best_p.label) or _char_vote_tokens(best_p.entity_id)
        matched_slots = [
            (s_idx, sl)
            for s_idx, sl in all_valid_slots
            if _vote_key(sl.label) == p_norm
            or (len(p_toks) >= 2 and (_char_vote_tokens(sl.label) == p_toks or _char_vote_tokens(sl.slot_id) == p_toks))
        ]
        slot_sids = {s_idx for s_idx, _ in matched_slots}
        utt_support = raw_spk_votes[best_p.entity_id] + sum(raw_spk_votes[sl.slot_id] for _, sl in matched_slots)
        if len(named_sids | slot_sids) >= maj or len(samples) < 3 or utt_support >= maj:
            merged_named.append(best_p)
            merged_named_norms.add(p_norm)
            for _, sl in matched_slots:
                slot_to_entity_remap[sl.slot_id] = best_p.entity_id
        else:
            flags.append(ReviewFlag(
                field=f"participants.named:{key}",
                severity="disagreement",
                message=f"Appeared in only {len(named_sids)}/{n} samples",
                sample_variants=[it.label for _, it in pairs],
            ))

    # Groups clustered by token/block similarity (never merging two groups from the same sample)
    grp_stop = {"the", "and", "of", "in", "at", "to", "for", "with", "group", "crowd", "room", "hall", "people", "member", "members"}
    group_clusters: list[tuple[list[GroupSpec], set[int]]] = []
    group_id_remap: dict[str, str] = {}
    for s_idx, s in enumerate(samples):
        for g in s.participants.groups:
            if not is_evidence_verbatim(g.evidence, pack.blocks_by_index):
                continue
            g_toks = set(_vote_key(f"{g.group_id} {g.label}").split()) - grp_stop
            if not g_toks:
                g_toks = set(_vote_key(f"{g.group_id} {g.label} {g.composition}").split()) - grp_stop
            matched_idx = None
            for ci, (c_items, c_samples) in enumerate(group_clusters):
                if s_idx in c_samples:
                    continue
                rep = c_items[0]
                r_toks = set(_vote_key(f"{rep.group_id} {rep.label}").split()) - grp_stop
                if not r_toks:
                    r_toks = set(_vote_key(f"{rep.group_id} {rep.label} {rep.composition}").split()) - grp_stop
                if len(g_toks & r_toks) >= 2 or (len(g_toks & r_toks) >= 1 and abs(g.evidence.block_index - rep.evidence.block_index) <= 4):
                    matched_idx = ci
                    break
            if matched_idx is None:
                group_clusters.append(([g], {s_idx}))
            else:
                group_clusters[matched_idx][0].append(g)
                group_clusters[matched_idx][1].add(s_idx)

    merged_groups: list[GroupSpec] = []
    for items, sample_ids in group_clusters:
        if len(sample_ids) >= maj or len(samples) < 3:
            best_g = max(items, key=lambda g: (g.size_min is not None, len(g.moods)))
            sizes = [(g.size_min, g.size_max) for g in items if g.size_min is not None]
            if len(set(sizes)) > 1:
                flags.append(ReviewFlag(
                    field=f"participants.groups:{best_g.group_id}.size",
                    severity="disagreement",
                    message="Samples disagreed on group size bounds",
                    sample_variants=[g.size_text for g in items],
                ))
            merged_groups.append(best_g)
            for it in items:
                group_id_remap[it.group_id] = best_g.group_id
    if not merged_groups and len(merged_named) >= 3 and group_clusters:
        top_items, top_sids = max(group_clusters, key=lambda c: len(c[1]))
        best_g = max(top_items, key=lambda g: (g.size_min is not None, len(g.moods)))
        flags.append(ReviewFlag(
            field=f"participants.groups:{best_g.group_id}",
            severity="disagreement",
            message=f"Retained single-sample group in {len(merged_named)}-person scene ({len(top_sids)}/{n})",
            sample_variants=[best_g.label],
        ))
        merged_groups.append(best_g)
        for it in top_items:
            group_id_remap[it.group_id] = best_g.group_id

    # Speaker slots (skipping slots unified onto promoted named characters)
    slot_buckets: dict[str, list[SpeakerSlot]] = {}
    for _, sl in all_valid_slots:
        if sl.slot_id in slot_to_entity_remap or _vote_key(sl.label) in merged_named_norms:
            continue
        if sl.member_of and sl.member_of in group_id_remap:
            sl = sl.model_copy(update={"member_of": group_id_remap[sl.member_of]})
        slot_buckets.setdefault(sl.slot_id, []).append(sl)
    merged_slots = [
        items[0]
        for items in slot_buckets.values()
        if len(items) >= maj
        or any(slot_to_entity_remap.get(u.speaker_ref, u.speaker_ref) == items[0].slot_id for u in base.utterances)
    ]

    # Utterance majority vote per line_id (after unifying cross-representation speaker IDs)
    by_line: dict[str, list[Utterance]] = {}
    for s in samples:
        for u in s.utterances:
            by_line.setdefault(u.line_id, []).append(u)
    merged_utts: list[Utterance] = []
    valid_group_ids = {g.group_id for g in merged_groups}
    valid_slot_ids = {sl.slot_id for sl in merged_slots}
    for lid in sorted(by_line.keys(), key=lambda x: tuple(int(p) if p.isdigit() else 0 for p in x.split("."))):
        cand_list = by_line[lid]
        eff_spks = [slot_to_entity_remap.get(u.speaker_ref, u.speaker_ref) for u in cand_list]
        spk_counts = Counter(eff_spks)
        top_spk, _cnt = spk_counts.most_common(1)[0]
        if len(spk_counts) > 1:
            flags.append(ReviewFlag(
                field=f"utterances:{lid}.speaker_ref",
                severity="disagreement",
                message=f"Speaker vote {dict(spk_counts)} across {n} samples",
                sample_variants=[f"{slot_to_entity_remap.get(u.speaker_ref, u.speaker_ref)}->{u.addressee_ref}" for u in cand_list],
            ))
        winner_u = next(
            (u for u, eff in zip(cand_list, eff_spks, strict=True) if eff == top_spk),
            cand_list[0],
        ).model_copy(deep=True)
        winner_u.speaker_ref = top_spk
        if winner_u.addressee_ref in slot_to_entity_remap:
            winner_u.addressee_ref = slot_to_entity_remap[winner_u.addressee_ref]
        # Ensure slot referenced by winner_u exists in merged_slots
        if (
            winner_u.speaker_ref not in {p.entity_id for p in merged_named}
            and winner_u.speaker_ref not in valid_slot_ids
            and not winner_u.speaker_ref.startswith("GROUP:")
            and winner_u.speaker_ref not in ("NARRATOR", "UNKNOWN")
        ):
            if winner_u.speaker_ref in slot_buckets:
                sl = slot_buckets[winner_u.speaker_ref][0]
            else:
                sl = SpeakerSlot(
                    slot_id=winner_u.speaker_ref,
                    label=winner_u.speaker_ref.replace("_", " "),
                    gender=winner_u.gender,
                    distinguishing_cue="attributed speaker",
                    evidence=winner_u.evidence,
                )
            if sl.member_of and sl.member_of not in valid_group_ids:
                sl = sl.model_copy(update={"member_of": None})
            merged_slots.append(sl)
            valid_slot_ids.add(sl.slot_id)
        merged_utts.append(winner_u)

    # Figurative spans & MustNotShow: filter strictly to target scene verbatim evidence & keep all verified figurative guards
    fig_clusters: list[tuple[list[FigurativeSpan], set[int]]] = []
    for s_idx, s in enumerate(samples):
        for f in s.figurative_spans:
            if not is_evidence_verbatim(f.evidence, pack.blocks_by_index):
                continue
            f_toks = set(_vote_key(f"{f.span_text} {f.non_literal_vehicle}").split())
            matched_idx = None
            for ci, (c_items, _c_sids) in enumerate(fig_clusters):
                rep = c_items[0]
                r_toks = set(_vote_key(f"{rep.span_text} {rep.non_literal_vehicle}").split())
                if abs(f.evidence.block_index - rep.evidence.block_index) <= 2 and len(f_toks & r_toks) >= 1:
                    matched_idx = ci
                    break
            if matched_idx is None:
                fig_clusters.append(([f], {s_idx}))
            else:
                fig_clusters[matched_idx][0].append(f)
                fig_clusters[matched_idx][1].add(s_idx)

    merged_figs: list[FigurativeSpan] = []
    for items, sample_ids in fig_clusters:
        best_f = max(items, key=lambda it: len(it.non_literal_vehicle))
        merged_figs.append(best_f)
        if len(sample_ids) < maj:
            flags.append(ReviewFlag(
                field="figurative_spans",
                severity="disagreement",
                message=f"Minority verbatim figurative span ({len(sample_ids)}/{n}): {best_f.span_text[:50]}",
            ))

    mns_clusters: list[tuple[list[MustNotShow], set[int]]] = []
    for s_idx, s in enumerate(samples):
        for m in s.must_not_show:
            if not is_evidence_verbatim(m.evidence, pack.blocks_by_index):
                continue
            m_toks = set(_vote_key(m.item).split())
            matched_idx = None
            for ci, (c_items, _c_sids) in enumerate(mns_clusters):
                rep = c_items[0]
                r_toks = set(_vote_key(rep.item).split())
                if len(m_toks & r_toks) >= 1 and abs(m.evidence.block_index - rep.evidence.block_index) <= 2:
                    matched_idx = ci
                    break
            if matched_idx is None:
                mns_clusters.append(([m], {s_idx}))
            else:
                mns_clusters[matched_idx][0].append(m)
                mns_clusters[matched_idx][1].add(s_idx)
    merged_mns = [items[0] for items, _ in mns_clusters]

    # Object states & Spatial & Beats: union with consensus & keep richest valid spatial/beats
    obj_buckets: dict[str, ObjectState] = {}
    obj_votes: Counter[str] = Counter()
    for s in samples:
        seen_o: set[str] = set()
        for o in s.object_states:
            if not is_evidence_verbatim(o.evidence, pack.blocks_by_index):
                continue
            ok = _vote_key(o.name)
            if ok not in seen_o:
                obj_votes[ok] += 1
                seen_o.add(ok)
            obj_buckets.setdefault(ok, o)
    merged_objs = [o for k, o in obj_buckets.items() if obj_votes[k] >= maj]

    sp_buckets: dict[str, SpatialPlacement] = {}
    sp_votes: Counter[str] = Counter()
    for s in samples:
        seen_sp: set[str] = set()
        for sp in s.spatial_layout:
            if not is_evidence_verbatim(sp.evidence, pack.blocks_by_index):
                continue
            sk = _vote_key(f"{sp.subject_ref} {sp.relative_to}")
            if sk not in seen_sp:
                sp_votes[sk] += 1
                seen_sp.add(sk)
            sp_buckets.setdefault(sk, sp)
    richest_spatial = max((s.spatial_layout for s in samples), key=len, default=[])
    merged_spatial = [sp for k, sp in sp_buckets.items() if sp_votes[k] >= maj] or richest_spatial
    richest_beats = max((s.beats for s in samples), key=len, default=[])

    merged = SceneBreakdown(
        novel_id=pack.novel_id,
        chapter=pack.chapter,
        scene_id=pack.scene_id,
        block_from=pack.block_from,
        block_to=pack.block_to,
        narrative_layer=base.narrative_layer,
        model_id=model_id,
        time=chosen_t,
        location=chosen_loc,
        participants=ParticipantBundle(named=merged_named, groups=merged_groups, speaker_slots=merged_slots),
        utterances=merged_utts,
        spatial_layout=merged_spatial,
        beats=richest_beats,
        object_states=merged_objs,
        figurative_spans=merged_figs,
        must_not_show=merged_mns,
        review_flags=flags,
    )
    _split_plural_crowd_slots(merged)
    validate_breakdown(merged, pack, sanitize_similes=True)
    return merged


_EXEMPLAR_SNIPPETS: tuple[str, ...] = tuple(
    s.lower()
    for ex in PUBLIC_DOMAIN_FEW_SHOTS
    for s in (
        ex["scene_input"][:80],
        *[str(f.get("span_text", "")) for f in ex["output_json"].get("figurative_spans", [])],
        *[str(f.get("non_literal_vehicle", "")) for f in ex["output_json"].get("figurative_spans", [])],
        *[str(m.get("item", "")) for m in ex["output_json"].get("must_not_show", [])],
    )
    if len(s) >= 6
)


def _edit_dist_le1(a: str, b: str) -> bool:
    """Return True if lowercase strings differ by at most 1 edit (typo snap)."""
    if a == b:
        return True
    if abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        return sum(c1 != c2 for c1, c2 in zip(a, b, strict=True)) <= 1
    shorter, longer = (a, b) if len(a) < len(b) else (b, a)
    i = j = diffs = 0
    while i < len(shorter) and j < len(longer):
        if shorter[i] == longer[j]:
            i += 1
            j += 1
        else:
            diffs += 1
            if diffs > 1:
                return False
            j += 1
    return True


_BEAST_SLOT_WORDS = frozenset({"wolf", "wolves", "beast", "beasts", "hound", "hounds", "monkey", "monkeys", "bear", "bears", "boar", "snake", "spider", "swarm"})


def _detect_attribution_anomalies(bd: SceneBreakdown) -> list[tuple[Utterance, str]]:
    """Detect deterministic attribution violations: self-speech, UNKNOWN, 3rd-person ref, opening vocative, or non-human beast speech."""
    named_by_id = {p.entity_id: p for p in bd.participants.named}
    slots_by_id = {sl.slot_id: sl for sl in bd.participants.speaker_slots}
    groups_by_id = {g.group_id: g for g in bd.participants.groups}
    is_fable = bd.narrative_layer == "past" or any("ren_zu" in pid for pid in named_by_id)
    out: list[tuple[Utterance, str]] = []
    skip_titles = {"elder", "master", "lady", "lord", "miss", "mrs", "sir", "doctor"}

    for u in bd.utterances:
        if u.kind == "speech" and u.speaker_ref == u.addressee_ref and u.speaker_ref != "SELF":
            out.append((u, "speaker_equals_addressee"))
            continue
        if u.speaker_ref == "UNKNOWN":
            out.append((u, "unknown_speaker"))
            continue
        if u.kind == "speech" and u.speaker_ref in named_by_id:
            lbl = named_by_id[u.speaker_ref].label
            sig_words = [w for w in re.findall(r"[A-Za-z]{4,}", lbl) if w.lower() not in skip_titles]
            if any(
                re.search(rf"\b{re.escape(w)}(?:'s|’s|\s+(?:is|was|did|has|had|can|could|probably|would|still))\b", u.text)
                or f"When {w} was" in u.text
                for w in sig_words
            ):
                out.append((u, "third_person_self_mention"))
                continue
            voc_m = re.match(r"^\s*([A-Z][A-Za-z.\s'-]{1,40}?)(?:[,!])", u.text)
            if voc_m:
                voc_words = {w.lower() for w in re.findall(r"[A-Za-z]{4,}", voc_m.group(1))}
                if any(w.lower() in voc_words for w in sig_words):
                    out.append((u, f"opening_vocative_calls_{u.speaker_ref}"))
                    continue
        if u.kind == "speech" and not is_fable and u.speaker_ref in slots_by_id:
            sl = slots_by_id[u.speaker_ref]
            grp = groups_by_id.get(sl.member_of or "")
            txt_words = set(re.findall(r"[a-z]+", f"{sl.slot_id} {sl.label} {grp.label if grp else ''}".lower()))
            if (grp is not None and grp.animacy == "beast_or_monster") or (txt_words & _BEAST_SLOT_WORDS):
                out.append((u, "non_human_beast_slot"))
    return out


def _post_parse_snap_and_strip(bd: SceneBreakdown, pack: SceneContextPack) -> None:
    """Snap mismatched block_index typos & single-edit proper-name typos, and strip leaked few-shot spans."""
    blocks = pack.blocks_by_index

    # Snap single-letter proper-name spelling typos (e.g. 'mathew_cuthbert' -> 'matthew_cuthbert')
    scene_txt = "\n".join(blocks.values())
    scene_lower_words = set(re.findall(r"[a-z]+", scene_txt.lower()))
    scene_cap_counts: Counter[str] = Counter(re.findall(r"\b[A-Z][a-z]{3,}\b", scene_txt))
    id_remap: dict[str, str] = {}
    for p in bd.participants.named:
        words = re.findall(r"[A-Za-z]{4,}", p.label)
        for w in words:
            wl = w.lower()
            if wl not in scene_lower_words:
                cands = [cw for cw, cnt in scene_cap_counts.items() if cnt >= 1 and _edit_dist_le1(wl, cw.lower())]
                if len({c.lower() for c in cands}) == 1:
                    canon = cands[0]
                    old_id = p.entity_id
                    p.label = re.sub(rf"\b{re.escape(w)}\b", canon, p.label)
                    new_id = re.sub(rf"(?<![a-z0-9]){re.escape(wl)}(?![a-z0-9])", canon.lower(), old_id)
                    if new_id != old_id:
                        p.entity_id = new_id
                        id_remap[old_id] = new_id
    if id_remap:
        for sp in bd.spatial_layout:
            if sp.subject_ref in id_remap:
                sp.subject_ref = id_remap[sp.subject_ref]

    def _snap_ev(ev: Any) -> None:
        if ev is None or is_evidence_verbatim(ev, blocks):
            return
        for cand_bidx in sorted(blocks.keys(), key=lambda b: abs(b - ev.block_index)):
            cand = ev.model_copy(update={"block_index": cand_bidx})
            if is_evidence_verbatim(cand, blocks):
                ev.block_index = cand_bidx
                return

    _snap_ev(bd.time.evidence)
    _snap_ev(bd.location.evidence)
    for p in bd.participants.named:
        _snap_ev(p.evidence)
    for g in bd.participants.groups:
        _snap_ev(g.evidence)
    for sl in bd.participants.speaker_slots:
        _snap_ev(sl.evidence)
    for u in bd.utterances:
        _snap_ev(u.evidence)
        _snap_ev(u.gender_evidence)
    for sp in bd.spatial_layout:
        _snap_ev(sp.evidence)
    for bt in bd.beats:
        _snap_ev(bt.evidence)

    def _is_bleed(ev: Any, label: str) -> bool:
        if is_evidence_verbatim(ev, blocks):
            return False
        low = f"{ev.quote} {label}".lower()
        return any(snip in low for snip in _EXEMPLAR_SNIPPETS)

    bd.figurative_spans = [f for f in bd.figurative_spans if not _is_bleed(f.evidence, f.span_text + " " + f.non_literal_vehicle)]
    bd.must_not_show = [m for m in bd.must_not_show if not _is_bleed(m.evidence, m.item)]
    bd.object_states = [o for o in bd.object_states if not _is_bleed(o.evidence, o.name)]
    if pack.extracted_quotes:
        allowed_lids = {q["line_id"] for q in pack.extracted_quotes}
        bd.utterances = [u for u in bd.utterances if u.line_id in allowed_lids]
    for f in bd.figurative_spans:
        _snap_ev(f.evidence)
    for m in bd.must_not_show:
        _snap_ev(m.evidence)
    for o in bd.object_states:
        _snap_ev(o.evidence)


def _extract_repair_blocks(pack: SceneContextPack, err_lines: list[str]) -> str:
    """Include only blocks referenced by validation errors (or small scene fallback) to keep repairs fast."""
    bidxs: set[int] = set()
    for err in err_lines:
        for m in re.finditer(r"block(?:_index|\s)(\d+)|(?:utterances|quote)\[(\d+)\]", err):
            val = m.group(1) or m.group(2)
            if val is not None:
                bidxs.add(int(val))
    for q in pack.extracted_quotes:
        if any(q["line_id"] in err for err in err_lines):
            bidxs.add(q["block_index"])
    if not bidxs:
        return pack.tagged_scene_text[:4500]
    chosen = sorted(b for b in bidxs if b in pack.blocks_by_index)
    return "\n".join(f"[{b:02d}] {pack.blocks_by_index[b]}" for b in chosen)


def _hydrate_attributions(
    bd: SceneBreakdown,
    attr_raw: str,
    pack: SceneContextPack,
    *,
    target_lids: set[str] | None = None,
) -> list[str]:
    """Attach exact-span utterances + new speaker slots from compact Step 2B output; returns missing substantive line_ids."""
    data = _parse_json_dict(attr_raw)
    blocks = pack.blocks_by_index
    named_by_id = {p.entity_id: p for p in bd.participants.named}
    existing_slots = {sl.slot_id: sl for sl in bd.participants.speaker_slots}
    valid_groups = {g.group_id for g in bd.participants.groups}
    slot_to_named: dict[str, str] = {}

    def _match_named_label(lbl: str) -> str | None:
        toks = {t for t in _vote_key(lbl).split() if not t.isdigit()} - {
            "speaker", "slot", "mr", "mrs", "miss", "sir", "alias", "for", "codename", "designation", "aka",
        }
        if not toks:
            return None
        lbl_low = lbl.lower()
        is_alias_hint = any(k in lbl_low for k in ("alias for", "aka ", "codename", "designation"))
        generic_sig = {"academy", "elder", "clan", "head", "master", "lord", "lady", "young", "crowd", "room"}
        for p in bd.participants.named:
            p_toks = set(_vote_key(p.label).split()) | set(_vote_key(p.entity_id).split())
            p_sig = {t for t in p_toks if len(t) >= 4 and t not in generic_sig}
            if toks <= p_toks or _vote_key(lbl) == _vote_key(p.label):
                return p.entity_id
            if is_alias_hint and (toks & p_sig):
                return p.entity_id
        return None

    # First check pre-existing speaker_slots for alias-annotated or slot_<bidx>_<named> duplicates
    kept_slots: list[SpeakerSlot] = []
    for sl in bd.participants.speaker_slots:
        dup_n = _match_named_label(sl.label) or _match_named_label(sl.slot_id)
        if dup_n is not None:
            slot_to_named[sl.slot_id] = dup_n
        else:
            kept_slots.append(sl)
    bd.participants.speaker_slots = kept_slots
    existing_slots = {sl.slot_id: sl for sl in bd.participants.speaker_slots}

    # Add newly discovered unnamed speaker slots (mapping duplicates cleanly to named entities)
    for raw_sl in data.get("new_speaker_slots", []):
        if not isinstance(raw_sl, dict):
            continue
        norm_sl = {
            **raw_sl,
            "gender": _coerce_slot_gender(raw_sl.get("gender")),
            "member_of": raw_sl.get("member_of") or None,
            "distinguishing_cue": _coerce_str(raw_sl.get("distinguishing_cue")),
            "label": _coerce_str(raw_sl.get("label")) or str(raw_sl.get("slot_id", "slot")),
        }
        try:
            sl = SpeakerSlot.model_validate(norm_sl)
        except Exception:
            continue
        dup_named = _match_named_label(sl.label)
        if dup_named is not None:
            slot_to_named[sl.slot_id] = dup_named
            continue
        if sl.slot_id in named_by_id or sl.slot_id in existing_slots:
            continue
        if not is_evidence_verbatim(sl.evidence, blocks):
            for delta in (-1, 1):
                if sl.evidence.block_index + delta < 0:
                    continue
                cand = sl.evidence.model_copy(update={"block_index": sl.evidence.block_index + delta})
                if is_evidence_verbatim(cand, blocks):
                    sl.evidence = cand
                    break
        if sl.member_of and sl.member_of not in valid_groups:
            sl.member_of = None
        if is_evidence_verbatim(sl.evidence, blocks):
            bd.participants.speaker_slots.append(sl)
            existing_slots[sl.slot_id] = sl

    q_by_lid = {q["line_id"]: q for q in pack.extracted_quotes}
    q_norm_map = {}
    for q in pack.extracted_quotes:
        b, _, qi = q["line_id"].partition(".")
        q_norm_map[f"{int(b)}.{int(qi or 0)}"] = q

    existing_utt_by_lid = {u.line_id: u for u in bd.utterances}
    for raw_u in data.get("utterances", []):
        if not isinstance(raw_u, dict):
            continue
        raw_lid = str(raw_u.get("line_id", "")).strip()
        q = q_by_lid.get(raw_lid)
        if q is None and "." in raw_lid:
            bp, _, qp = raw_lid.partition(".")
            if bp.isdigit() and qp.isdigit():
                q = q_norm_map.get(f"{int(bp)}.{int(qp)}")
        if q is None:
            continue

        bidx = int(q["block_index"])
        qidx = int(q["q_index"])
        quote_raw = str(q["quote"])
        text_clean = quote_raw.strip("“”\"' ").strip() or quote_raw
        ev = EvidenceSpan(block_index=bidx, quote=quote_raw)

        kind = str(raw_u.get("kind", "speech")).lower()
        if kind not in ("speech", "thought", "inscription", "telepathy"):
            kind = "speech"
        spk = str(raw_u.get("speaker_ref", "")).strip() or "UNKNOWN"
        addr = str(raw_u.get("addressee_ref", "")).strip() or "UNKNOWN"
        gender = _coerce_slot_gender(raw_u.get("gender"))

        g_quote = str(raw_u.get("gender_quote", "") or "").strip()
        if gender == "unknown":
            g_ev = None
        else:
            g_ev = EvidenceSpan(block_index=bidx, quote=g_quote) if g_quote else ev
            if not is_evidence_verbatim(g_ev, blocks):
                snapped = False
                for delta in (-1, 1):
                    if bidx + delta < 0:
                        continue
                    cand = EvidenceSpan(block_index=bidx + delta, quote=g_quote)
                    if g_quote and is_evidence_verbatim(cand, blocks):
                        g_ev = cand
                        snapped = True
                        break
                if not snapped:
                    g_ev = ev

        # Resolve collective group_id, chorus GROUP:<id>, duplicate slot, or undeclared speaker_ref cleanly
        is_chorus_text = bool(re.match(r"^(?:we\b|we're\b|we'll\b|we’ll\b|we’d\b|we wouldn['’]t|we won['’]t)", text_clean, re.I))
        if spk in valid_groups or (spk.startswith("GROUP:") and spk.removeprefix("GROUP:") in valid_groups):
            grp_id = spk.removeprefix("GROUP:") if spk.startswith("GROUP:") else spk
            if is_chorus_text:
                spk = f"GROUP:{grp_id}"
            else:
                spk = f"slot_{bidx}_{grp_id}"
                if spk not in existing_slots:
                    grp_sl = SpeakerSlot(
                        slot_id=spk,
                        label=f"Member of {grp_id.replace('_', ' ')}",
                        member_of=grp_id,
                        gender=gender,
                        distinguishing_cue=kind,
                        evidence=ev,
                    )
                    bd.participants.speaker_slots.append(grp_sl)
                    existing_slots[spk] = grp_sl
        elif spk in slot_to_named:
            spk = slot_to_named[spk]
        elif (
            spk not in named_by_id
            and spk not in existing_slots
            and not spk.startswith("GROUP:")
            and spk not in ("NARRATOR", "UNKNOWN", "SELF")
        ):
            matched_named = _match_named_label(spk)
            if matched_named:
                spk = matched_named
            else:
                new_sl = SpeakerSlot(
                    slot_id=spk,
                    label=spk.replace("_", " "),
                    member_of=None,
                    gender=gender,
                    distinguishing_cue=kind,
                    evidence=ev,
                )
                bd.participants.speaker_slots.append(new_sl)
                existing_slots[spk] = new_sl

        existing_utt_by_lid[q["line_id"]] = Utterance(
            line_id=q["line_id"],
            block_index=bidx,
            q_index=qidx,
            text=text_clean,
            kind=kind,  # type: ignore[arg-type]
            speaker_ref=spk,
            addressee_ref=addr,
            gender=gender,  # type: ignore[arg-type]
            gender_evidence=g_ev,
            tone=str(raw_u.get("tone", "neutral")).strip() or "neutral",
            evidence=ev,
        )

    bd.utterances = [existing_utt_by_lid[q["line_id"]] for q in pack.extracted_quotes if q["line_id"] in existing_utt_by_lid]
    missing: list[str] = []
    for q in pack.extracted_quotes:
        if target_lids is not None and q["line_id"] not in target_lids:
            continue
        inner = q["quote"].strip("“”\"' ").strip()
        words = inner.split()
        is_subst = len(words) >= 3 or (len(inner) >= 4 and inner[-1] in ".!?…,")
        if is_subst and q["line_id"] not in existing_utt_by_lid:
            missing.append(q["line_id"])
    return missing


def _run_attribution_batch(
    *,
    client: LocalBreakdownClient,
    pack: SceneContextPack,
    bd: SceneBreakdown,
    batch_qs: list[dict[str, Any]],
    attr_few: list[dict[str, str]],
    temp: float,
    dossiers_txt: str,
    notes: list[str],
    s_idx: int,
    allow_split: bool,
) -> tuple[int, int]:
    """Attribute a focused quote-local batch; splits into 6-quote subbatches on JSON parse failure."""
    ptok, ctok = 0, 0
    decl_named = ", ".join(f"{p.entity_id} ({p.label})" for p in bd.participants.named) or "none"
    decl_groups = ", ".join(f"{g.group_id} ({g.label})" for g in bd.participants.groups) or "none"
    decl_slots = ", ".join(f"{sl.slot_id} ({sl.label})" for sl in bd.participants.speaker_slots) or "none"
    batch_lids = {q["line_id"] for q in batch_qs}
    rel_b = sorted({
        b
        for q in batch_qs
        for b in range(max(pack.block_from, q["block_index"] - 4), min(pack.block_to, q["block_index"] + 1) + 1)
        if b in pack.blocks_by_index
    })
    batch_blocks_txt = "\n".join(f"[{b:02d}] {pack.blocks_by_index[b]}" for b in rel_b)
    q_list_txt = "\n".join(f"- [{q['line_id']}] (block {q['block_index']}): {q['quote']}" for q in batch_qs)
    batch_max_tok = min(2200, max(1000, 350 + 70 * len(batch_qs)))
    min_b, max_b = (rel_b[0], rel_b[-1]) if rel_b else (pack.block_from, pack.block_to)
    attr_prompt = (
        f"### TARGET QUOTE ATTRIBUTION ({len(batch_qs)} spans across blocks {min_b}..{max_b})\n"
        f"Scene {pack.scene_id} | Named Characters: {decl_named}\n"
        f"Collective Groups (use 'GROUP:<id>' ONLY for plural chorus like 'We...'; else individual slots): {decl_groups}\n"
        f"Existing Individual Unnamed Slots: {decl_slots}\n"
        + (f"Candidate Dossiers:\n{dossiers_txt}\n\n" if dossiers_txt else "\n")
        + f"Relevant Scene Blocks:\n{batch_blocks_txt}\n\n"
        + f"Quoted Spans To Attribute (emit 1 entry for each of these {len(batch_qs)} line_ids):\n{q_list_txt}"
    )
    raw_attr, apt, act = client.generate_text(
        system=_ATTRIBUTION_SYSTEM,
        messages=[*attr_few, {"role": "user", "content": attr_prompt}],
        think=False,
        temperature=temp,
        max_tokens=batch_max_tok,
        json_schema="json",
    )
    ptok += apt
    ctok += act
    try:
        missing_lids = _hydrate_attributions(bd, raw_attr, pack, target_lids=batch_lids)
        if missing_lids:
            if allow_split and len(missing_lids) >= 5 and len(batch_qs) > 6:
                miss_qs = [q for q in batch_qs if q["line_id"] in missing_lids]
                for sub_i in range(0, len(miss_qs), 6):
                    spt, sct = _run_attribution_batch(
                        client=client, pack=pack, bd=bd, batch_qs=miss_qs[sub_i : sub_i + 6],
                        attr_few=attr_few, temp=0.05, dossiers_txt=dossiers_txt, notes=notes, s_idx=s_idx, allow_split=False,
                    )
                    ptok += spt
                    ctok += sct
                return ptok, ctok
            miss_q = "\n".join(f"- [{q['line_id']}] (block {q['block_index']}): {q['quote']}" for q in batch_qs if q["line_id"] in missing_lids)
            fill_prompt = (
                f"Attribute ONLY these remaining {len(missing_lids)} line_id(s) for scene {pack.scene_id} "
                f"(Named: {decl_named}; Groups: {decl_groups}):\n{miss_q}"
            )
            fill_raw, fpt, fct = client.generate_text(
                system=_ATTRIBUTION_SYSTEM, messages=[{"role": "user", "content": fill_prompt}],
                think=False, temperature=0.05, max_tokens=1000, json_schema="json",
            )
            ptok += fpt
            ctok += fct
            _hydrate_attributions(bd, fill_raw, pack, target_lids=batch_lids)
    except Exception as exc:
        notes.append(f"sample {s_idx} chunk attr parse failed: {str(exc)[:120]}")
        if allow_split and len(batch_qs) > 6:
            for sub_i in range(0, len(batch_qs), 6):
                spt, sct = _run_attribution_batch(
                    client=client, pack=pack, bd=bd, batch_qs=batch_qs[sub_i : sub_i + 6],
                    attr_few=attr_few, temp=0.05, dossiers_txt=dossiers_txt, notes=notes, s_idx=s_idx, allow_split=False,
                )
                ptok += spt
                ctok += sct
    return ptok, ctok


def generate_scene_breakdown(
    pack: SceneContextPack,
    client: LocalBreakdownClient,
    *,
    num_samples: int = 3,
    adaptive: bool = True,
    include_few_shots: bool = True,
) -> tuple[SceneBreakdown, GenerationMetrics]:
    """Run Pass 1 -> Pass 2A + Pass 2B (sample 1; escalate to samples 2..N only if adaptive confidence triggers)."""
    t0 = time.perf_counter()
    tot_ptok = tot_ctok = 0
    notes: list[str] = []

    ctx_block = pack.render_prompt_context()
    checklist_prompt = f"Analyze this scene concisely using the 7-point checklist.\n\n{ctx_block}"
    checklist_text, pt, ct = client.generate_text(
        checklist_prompt,
        system=_CHECKLIST_SYSTEM,
        think=True,
        temperature=0.1,
        max_tokens=1000,
    )
    tot_ptok += pt
    tot_ctok += ct

    struct_few = build_structure_few_shot_messages() if include_few_shots else []
    attr_few = build_attribution_few_shot_messages() if include_few_shots else []

    checklist_sec = f"\n\n### Verified Analysis Checklist\n{checklist_text[:1800]}" if checklist_text else ""
    struct_user_msg = {
        "role": "user",
        "content": (
            f"### TARGET SCENE ONLY (DO NOT COPY NAMES OR QUOTES FROM DEMO EXAMPLES; OMIT `utterances`)\n"
            f"{ctx_block}{checklist_sec}\n\n"
            "Output ONLY the compact SceneBreakdown structure JSON (without `utterances`)."
        ),
    }
    struct_messages = [*struct_few, struct_user_msg]

    temps = [0.05, 0.2, 0.3] if num_samples >= 3 else [0.05] * num_samples
    parsed_samples: list[SceneBreakdown] = []
    samples_executed = 0
    escalated = False
    escalation_reasons: list[str] = []
    utterance_only_escalation = False
    _struct_trigger_prefixes = (
        "missing_group_in_multiperson_scene",
        "possible_missed_crowd_group",
        "uncaptured_simile_cue",
        "empty_participants_with_dossiers",
        "missing_spatial_or_beats",
        "low_verbatim_rate",
    )

    for s_idx, temp in enumerate(temps[:num_samples], 1):
        samples_executed += 1
        if utterance_only_escalation and parsed_samples:
            bd = parsed_samples[0].model_copy(deep=True)
            bd.utterances = []
        else:
            # Step 2A: Compact SceneStructure (zero utterances)
            raw_struct, spt, sct = client.generate_text(
                system=_STRUCTURED_SYSTEM,
                messages=struct_messages,
                think=False,
                temperature=temp,
                max_tokens=3200,
                json_schema="json",
            )
            tot_ptok += spt
            tot_ctok += sct
            try:
                bd = _parse_breakdown(raw_struct, pack, client.model)
                bd.utterances = []
                _post_parse_snap_and_strip(bd, pack)
            except Exception as exc:
                notes.append(f"sample {s_idx} struct parse failed: {str(exc)[:120]}")
                continue

            # Repair structure errors or uncaptured similes that actually touched object_states/visual_details
            vrep_s = validate_breakdown(bd, pack, sanitize_similes=True)
            struct_errs = [e for e in vrep_s.errors if not e.startswith("missing utterance for quote")]
            obj_loc_txt = " ".join([*(f"{o.name} {o.state_description}" for o in bd.object_states), *bd.location.visual_details]).lower()
            simile_warns = [
                w
                for w in vrep_s.warnings
                if "potential uncaptured simile phrase" in w
                and any(tok in obj_loc_txt for tok in re.findall(r"[a-z]{3,}", w.partition("phrase")[-1].lower()) if tok not in {"the", "and", "like", "were", "with", "that", "was", "for", "out"})
            ]
            if len(struct_errs) >= 2 or not bd.spatial_layout or not bd.beats or bool(simile_warns):
                issues = [*struct_errs, *(f"Verify if figurative and add to figurative_spans+must_not_show (remove vehicle from object_states/visual_details): {w}" for w in simile_warns[:4])]
                err_msg = "\n".join(f"- {e}" for e in issues[:10])
                rel_blocks = _extract_repair_blocks(pack, issues[:10])
                repair_prompt = (
                    f"Fix EVERY validation error in this scene structure JSON (keep utterances empty `[]`) using exact substrings:\n"
                    f"{err_msg}\n\nReferenced Blocks:\n{rel_blocks}\n\nJSON:\n{bd.model_dump_json()}"
                )
                repaired_raw, rpt, rct = client.generate_text(
                    system=_STRUCTURED_SYSTEM,
                    messages=[{"role": "user", "content": repair_prompt}],
                    think=False,
                    temperature=0.05,
                    max_tokens=2800,
                    json_schema="json",
                )
                tot_ptok += rpt
                tot_ctok += rct
                try:
                    bd_rep = _parse_breakdown(repaired_raw, pack, client.model)
                    bd_rep.utterances = []
                    _post_parse_snap_and_strip(bd_rep, pack)
                    vrep2 = validate_breakdown(bd_rep, pack, sanitize_similes=True)
                    struct_errs2 = [e for e in vrep2.errors if not e.startswith("missing utterance for quote")]
                    if len(struct_errs2) <= len(struct_errs):
                        bd = bd_rep
                except Exception as exc:
                    notes.append(f"sample {s_idx} struct repair failed: {str(exc)[:120]}")

        # Step 2B: Focused quote-local chunked Dialogue Attribution (<=16 quotes/call + 6-quote fallback)
        if pack.extracted_quotes:
            dossiers_txt = "\n".join(f"- {d}" for d in pack.candidate_dossiers)
            for ch_start in range(0, len(pack.extracted_quotes), 16):
                bpt, bct = _run_attribution_batch(
                    client=client,
                    pack=pack,
                    bd=bd,
                    batch_qs=pack.extracted_quotes[ch_start : ch_start + 16],
                    attr_few=attr_few,
                    temp=temp,
                    dossiers_txt=dossiers_txt,
                    notes=notes,
                    s_idx=s_idx,
                    allow_split=True,
                )
                tot_ptok += bpt
                tot_ctok += bct

        # Targeted Step 2B invariant repair: self-speech, 'UNKNOWN', 3rd-person self, opening vocative, or beast speech
        anomalies = _detect_attribution_anomalies(bd)
        bad_utts = [u for u, _reason in anomalies]
        if anomalies:
            bad_lids = {u.line_id for u in bad_utts}
            bad_blocks = sorted({
                b for u in bad_utts for b in range(max(pack.block_from, u.block_index - 3), u.block_index + 1)
            })
            ctx_snip = "\n".join(f"[{b:02d}] {pack.blocks_by_index[b]}" for b in bad_blocks if b in pack.blocks_by_index)
            err_lines = "\n".join(
                f"- [{u.line_id}] ERROR ({reason}) wrong speaker_ref={u.speaker_ref!r} (addressee={u.addressee_ref!r}): {u.text}"
                for u, reason in anomalies[:12]
            )
            decl_named = ", ".join(f"{p.entity_id} ({p.label})" for p in bd.participants.named) or "none"
            decl_groups = ", ".join(f"{g.group_id} ({g.label})" for g in bd.participants.groups) or "none"
            fix_prompt = (
                f"Fix EVERY invalid speech attribution below (`speaker == addressee`, `'UNKNOWN'`, 3rd-person mention, opening vocative trap where speaker calls another person's name at start of quote, OR non-human beast/wolf assigned human dialogue). "
                f"DO NOT repeat the wrong `speaker_ref` and NEVER output `'UNKNOWN'`! "
                f"If a quote opens by calling `X,` / `X!` (`'Hamidullah, am I late?'`), `X` is the ADDRESSEE — find the actual speaker addressing `X`! "
                f"Non-human animal packs NEVER speak human combat dialogue; assign to a human character (`{decl_named}`) or distinct unnamed human `slot_<bidx>_speaker` in `{decl_groups}`:\n"
                f"{err_lines}\n\nRelevant Blocks:\n{ctx_snip}"
            )
            try:
                fix_raw, xpt, xct = client.generate_text(
                    system=_ATTRIBUTION_SYSTEM,
                    messages=[{"role": "user", "content": fix_prompt}],
                    think=False,
                    temperature=0.05,
                    max_tokens=1400,
                    json_schema="json",
                )
                tot_ptok += xpt
                tot_ctok += xct
                _hydrate_attributions(bd, fix_raw, pack, target_lids=bad_lids)
            except Exception as exc:
                notes.append(f"sample {s_idx} self-talk repair failed: {str(exc)[:120]}")

        _split_plural_crowd_slots(bd)
        rep_final = validate_breakdown(bd, pack, sanitize_similes=True)
        parsed_samples.append(bd)

        if adaptive and s_idx == 1 and num_samples > 1:
            reasons = _evaluate_sample_confidence(bd, rep_final, pack)
            if not reasons:
                break
            escalated = True
            escalation_reasons = reasons
            struct_errs_now = [
                e for e in rep_final.errors
                if not e.startswith("missing utterance for quote") and not e.startswith("utterances[")
            ]
            if not struct_errs_now and not any(r.startswith(_struct_trigger_prefixes) for r in reasons):
                utterance_only_escalation = True
                notes.append(f"adaptive surgical utterance-only escalation ({num_samples} samples): {', '.join(reasons)}")
            else:
                notes.append(f"adaptive escalated to {num_samples} samples: {', '.join(reasons)}")

    if not parsed_samples:
        raise RuntimeError(f"All {num_samples} breakdown samples failed to parse for {pack.scene_id}: {notes}")

    merged = merge_breakdown_samples(parsed_samples, pack, client.model)
    metrics = GenerationMetrics(
        model=client.model,
        samples_requested=num_samples,
        samples_parsed=len(parsed_samples),
        seconds=round(time.perf_counter() - t0, 2),
        samples_executed=samples_executed,
        escalated=escalated,
        escalation_reasons=escalation_reasons,
        prompt_tokens=tot_ptok,
        completion_tokens=tot_ctok,
        notes=notes,
    )
    return merged, metrics
