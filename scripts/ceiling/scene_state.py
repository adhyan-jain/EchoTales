"""Generic per-novel closed-enum scene-state inference, slot rendering, and contradiction checking."""

from __future__ import annotations

import json
import logging
import os
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import httpx

logger = logging.getLogger(__name__)

DEFAULT_OLLAMA_URL = "http://127.0.0.1:11434/api/chat"
DEFAULT_LLM_MODEL = "ministral-3:8b"
DEFAULT_NUM_CTX = 4096

VALID_TIME_OF_DAY = ("morning", "midday", "afternoon", "sunset", "night")
VALID_POPULATIONS = ("solo", "solo_faceless_bg", "small_group", "crowd")
VALID_BG_RELATIONS = ("none", "hostile_far_side", "allied_behind", "ritual_same_direction")
VALID_FORMATIONS = ("none", "ring_facing_subject", "rows_facing_focus", "standoff_two_sides")
VALID_BODY_STATES = ("unharmed", "wounded_bloody_torn")

TIME_RANK: dict[str, int] = {
    "morning": 0,
    "midday": 1,
    "afternoon": 2,
    "sunset": 3,
    "night": 4,
}

ENUM_DEFINITIONS: dict[str, dict[str, str]] = {
    "time_of_day": {
        "morning": "Early daylight hours from dawn through morning.",
        "midday": "Bright high-sun noon or midday hours.",
        "afternoon": "Daylight hours after noon before dusk or sunset.",
        "sunset": "Evening dusk or setting-sun twilight hours.",
        "night": "Darkness after nightfall, midnight, or night hours.",
    },
    "population": {
        "solo": "Only one person is present in the frame with no one else around.",
        "solo_faceless_bg": "One main foreground subject with indistinct or secondary figures in the background.",
        "small_group": "A handful of distinct named or interacting people (roughly 2 to 6).",
        "crowd": "Many people (more than 6) gathered together in the scene.",
    },
    "bg_relation": {
        "none": "No other people are present in the background (required when population is solo).",
        "hostile_far_side": "Background or surrounding figures are adversaries opposing, surrounding, or attacking the subject.",
        "allied_behind": "Background or accompanying figures are allies, supporters, or peers standing or conversing with the subject.",
        "ritual_same_direction": "Participants are arranged in ordered ceremony or worship facing the same shared focus.",
    },
    "formation": {
        "none": "No special geometric formation (solo figure, casual standing, or conversing peers).",
        "ring_facing_subject": "Figures surround the central subject on all sides facing inward.",
        "rows_facing_focus": "Figures kneel or stand in ordered rows facing the same direction toward a shared focus.",
        "standoff_two_sides": "Two opposing sides face each other across an open gap.",
    },
    "body_state": {
        "unharmed": "Uninjured and wearing intact, clean garments.",
        "wounded_bloody_torn": "Visibly injured, bleeding, or wearing torn or bloodstained garments.",
    },
}

_SCENE_SEP_RE = re.compile(r"^\s*[.\u2026*\-_=~\s]{2,}\s*$")


@dataclass(frozen=True, slots=True)
class NovelVocab:
    """Runtime world vocabulary filled from a novel's profile or world spec."""

    figures: str = "the figures"
    focus: str = "the place of worship"
    garment: str = "garments"


TIME_OF_DAY_PHRASES: dict[str, str] = {
    "morning": "clear morning daylight with crisp cool shadows",
    "midday": "bright overhead midday light with short sharp shadows",
    "afternoon": "late-afternoon slanted warm raking light with long shadows",
    "sunset": "low bronze-orange sunset light with warm rim highlights and deepening shadows",
    "night": "dark night illumination with deep shadows and dim practical light",
}

POPULATION_PHRASES: dict[str, str] = {
    "solo": "single lone subject",
    "solo_faceless_bg": "one foreground subject with distant indistinct {figures}",
    "small_group": "a small group of distinct {figures}",
    "crowd": "a large crowd of {figures}",
}

BG_RELATION_PHRASES: dict[str, str] = {
    "none": "nobody else in the background, empty space behind the subject",
    "hostile_far_side": "{figures} stand on the far side of the frame, facing the subject in opposition, none beside or behind the subject",
    "allied_behind": "{figures} stand behind the subject in support, facing the same direction",
    "ritual_same_direction": "{figures} are arranged behind the leader, all facing the same direction toward {focus}",
}

FORMATION_PHRASES: dict[str, str] = {
    "none": "",
    "ring_facing_subject": "surrounded on the far perimeter by {figures} facing inward toward the subject, open space around the subject",
    "rows_facing_focus": "everyone kneels in rows facing the same direction toward {focus}, the leader at the front, no one faces or bows to another person",
    "standoff_two_sides": "two opposing sides separated across an open gap, facing each other",
}

BODY_STATE_PHRASES: dict[str, str] = {
    "unharmed": "unharmed, clean intact {garment}",
    "wounded_bloody_torn": "wounded and blood-stained with torn {garment}",
}


@dataclass
class InferredSceneState:
    sentinel_id: str
    time_of_day: str | None
    population: str | None
    bg_relation: str | None
    formation: str | None
    body_state: str | None
    location_id: str | None
    reasons: dict[str, str] = field(default_factory=dict)
    fallbacks: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _validate_enum(
    val: Any,
    valid_set: tuple[str, ...],
    *,
    sentinel_id: str,
    field_name: str,
    fallbacks: dict[str, str],
) -> str | None:
    if val is None:
        fallbacks[field_name] = "<missing>"
        logger.warning(
            "Scene state %s.%s missing value; using fallback to unchanged slot",
            sentinel_id,
            field_name,
        )
        return None
    norm = str(val).strip().lower()
    if norm in valid_set:
        return norm
    fallbacks[field_name] = str(val)
    logger.warning(
        "Scene state %s.%s invalid value %r (expected one of %s); using fallback to unchanged slot",
        sentinel_id,
        field_name,
        val,
        valid_set,
    )
    return None


def _validate_location_id(
    val: Any,
    *,
    allowed_locations: set[str] | None,
    sentinel_id: str,
    fallbacks: dict[str, str],
) -> str | None:
    if val is None or not str(val).strip():
        fallbacks["location_id"] = "<missing>"
        logger.warning(
            "Scene state %s.location_id missing value; using fallback to unchanged slot",
            sentinel_id,
        )
        return None
    norm = re.sub(r"[^a-z0-9_]+", "_", str(val).strip().lower()).strip("_")
    if not norm:
        fallbacks["location_id"] = str(val)
        logger.warning(
            "Scene state %s.location_id invalid value %r; using fallback to unchanged slot",
            sentinel_id,
            val,
        )
        return None
    if allowed_locations and norm not in allowed_locations:
        fallbacks["location_id"] = str(val)
        logger.warning(
            "Scene state %s.location_id %r not in allowed locations %s; using fallback to unchanged slot",
            sentinel_id,
            val,
            sorted(allowed_locations),
        )
        return None
    return norm


def enforce_continuity(
    states: list[InferredSceneState],
    continuous_flags: list[bool] | None = None,
    allowed_locations: set[str] | None = None,
) -> list[InferredSceneState]:
    """Validate closed enums (logging fallbacks) and enforce monotonic time_of_day within continuous scenes."""
    flags = continuous_flags if continuous_flags is not None else [False] * len(states)
    out: list[InferredSceneState] = []

    for idx, st in enumerate(states):
        fallbacks = dict(st.fallbacks)
        tod = _validate_enum(
            st.time_of_day,
            VALID_TIME_OF_DAY,
            sentinel_id=st.sentinel_id,
            field_name="time_of_day",
            fallbacks=fallbacks,
        )
        pop = _validate_enum(
            st.population,
            VALID_POPULATIONS,
            sentinel_id=st.sentinel_id,
            field_name="population",
            fallbacks=fallbacks,
        )
        bg_rel = _validate_enum(
            st.bg_relation,
            VALID_BG_RELATIONS,
            sentinel_id=st.sentinel_id,
            field_name="bg_relation",
            fallbacks=fallbacks,
        )
        if pop == "solo" and bg_rel is not None and bg_rel != "none":
            bg_rel = "none"
        form = _validate_enum(
            st.formation,
            VALID_FORMATIONS,
            sentinel_id=st.sentinel_id,
            field_name="formation",
            fallbacks=fallbacks,
        )
        body = _validate_enum(
            st.body_state,
            VALID_BODY_STATES,
            sentinel_id=st.sentinel_id,
            field_name="body_state",
            fallbacks=fallbacks,
        )
        loc_id = _validate_location_id(
            st.location_id,
            allowed_locations=allowed_locations,
            sentinel_id=st.sentinel_id,
            fallbacks=fallbacks,
        )

        reasons = dict(st.reasons)
        if idx > 0 and flags[idx] and tod is not None:
            prev_tod = out[-1].time_of_day
            if prev_tod is not None and TIME_RANK[tod] < TIME_RANK[prev_tod]:
                reasons["time_of_day"] = (
                    f"{reasons.get('time_of_day', '')} [clamped from {tod} to {prev_tod} for continuity]".strip()
                )
                tod = prev_tod

        out.append(
            InferredSceneState(
                sentinel_id=st.sentinel_id,
                time_of_day=tod,
                population=pop,
                bg_relation=bg_rel,
                formation=form,
                body_state=body,
                location_id=loc_id,
                reasons=reasons,
                fallbacks=fallbacks,
            )
        )
    return out


def render_slot_phrases(
    state: InferredSceneState,
    vocab: NovelVocab | None = None,
) -> dict[str, str]:
    """Render genre-neutral slot phrases filled with runtime novel vocabulary.

    Only slots with valid enum values are returned; invalid/fallback slots are omitted
    so callers keep the unchanged v3 slot text.
    """
    v = vocab or NovelVocab()
    fmt = {"figures": v.figures, "focus": v.focus, "garment": v.garment}
    slots: dict[str, str] = {}

    if state.time_of_day in TIME_OF_DAY_PHRASES:
        slots["lighting"] = TIME_OF_DAY_PHRASES[state.time_of_day]

    bg_parts: list[str] = []
    if state.population in POPULATION_PHRASES:
        bg_parts.append(POPULATION_PHRASES[state.population].format(**fmt))
    if state.bg_relation in BG_RELATION_PHRASES:
        bg_parts.append(BG_RELATION_PHRASES[state.bg_relation].format(**fmt))
    if state.formation in FORMATION_PHRASES:
        form_txt = FORMATION_PHRASES[state.formation].format(**fmt).strip()
        if form_txt:
            bg_parts.append(form_txt)
    if bg_parts:
        slots["background_people"] = ", ".join(bg_parts)

    if state.body_state in BODY_STATE_PHRASES:
        slots["subject_pose"] = BODY_STATE_PHRASES[state.body_state].format(**fmt)

    return slots


def _stub_infer_one(
    sid: str,
    window_text: str,
    prior_text: str,
    prev_state: InferredSceneState | None,
    allowed_locations: list[str],
) -> InferredSceneState:
    low = window_text.lower()
    combined = f"{prior_text}\n{window_text}".lower()

    if any(w in low for w in ("night", "midnight", "rain", "lamp")):
        tod = "night"
    elif any(w in low for w in ("setting sun", "sunset", "dusk", "evening")):
        tod = "sunset"
    elif any(w in low for w in ("morning", "dawn")):
        tod = "morning"
    elif prev_state is not None and prev_state.time_of_day:
        tod = prev_state.time_of_day
    else:
        tod = "afternoon"

    if any(w in low for w in ("crowd", "surrounded", "kneeling", "rows")):
        pop = "crowd"
    elif any(w in low for w in ("group", "several")):
        pop = "small_group"
    elif any(w in low for w in ("behind", "followers", "enemies", "standoff")):
        pop = "solo_faceless_bg"
    else:
        pop = "solo"

    if pop == "solo":
        bg_rel = "none"
    elif any(w in low for w in ("kneeling", "rows", "pray", "worship")):
        bg_rel = "ritual_same_direction"
    elif any(w in combined for w in ("enemy", "enemies", "attack", "surrounded", "wary", "standoff")):
        bg_rel = "hostile_far_side"
    else:
        bg_rel = "allied_behind"

    if bg_rel == "ritual_same_direction":
        form = "rows_facing_focus"
    elif "surrounded" in low:
        form = "ring_facing_subject"
    elif bg_rel == "hostile_far_side":
        form = "standoff_two_sides"
    else:
        form = "none"

    body_state = (
        "wounded_bloody_torn"
        if any(w in low for w in ("blood", "torn", "wounded", "wound", "bruised"))
        else "unharmed"
    )

    if allowed_locations:
        loc_id = allowed_locations[0]
        for cand in allowed_locations:
            if cand.replace("_", " ") in low or cand in low:
                loc_id = cand
                break
    elif "room" in low or "bedroom" in low or "window" in low:
        loc_id = "room_window"
    elif "hall" in low or "temple" in low:
        loc_id = "ceremonial_hall"
    else:
        loc_id = "outdoor_cliff"

    return InferredSceneState(
        sentinel_id=sid,
        time_of_day=tod,
        population=pop,
        bg_relation=bg_rel,
        formation=form,
        body_state=body_state,
        location_id=loc_id,
        reasons={
            "time_of_day": f"stub inferred {tod}",
            "population": f"stub inferred {pop}",
            "bg_relation": f"stub inferred {bg_rel}",
            "formation": f"stub inferred {form}",
            "body_state": f"stub inferred {body_state}",
            "location_id": f"stub inferred {loc_id}",
        },
    )


def _format_enum_guide() -> str:
    lines: list[str] = []
    for field_name, defs in ENUM_DEFINITIONS.items():
        lines.append(f"- {field_name}:")
        for key, desc in defs.items():
            lines.append(f"    - {key}: {desc}")
    return "\n".join(lines)


def segment_scenes(
    blocks: list[str],
    sentinel_windows: list[dict[str, Any]],
    *,
    min_scene_blocks: int = 6,
) -> tuple[list[tuple[int, int]], dict[str, int]]:
    """Segment chapter blocks into scenes at separator lines and map each window to its scene index."""
    if not blocks:
        return [(0, 0)], {str(w["id"]): 0 for w in sentinel_windows}

    scenes: list[tuple[int, int]] = []
    cur_start = 0
    for idx, blk in enumerate(blocks):
        if _SCENE_SEP_RE.match(blk) and (idx - cur_start) >= min_scene_blocks and (idx + 1) < len(blocks):
            scenes.append((cur_start, idx - 1))
            cur_start = idx + 1
    scenes.append((cur_start, len(blocks) - 1))

    win_to_scene: dict[str, int] = {}
    for w in sentinel_windows:
        sid = str(w["id"])
        lo = int(w["block_range"][0])
        matched = len(scenes) - 1
        for s_idx, (s_lo, s_hi) in enumerate(scenes):
            if s_lo <= lo <= s_hi:
                matched = s_idx
                break
        win_to_scene[sid] = matched
    return scenes, win_to_scene


def _post_ollama_json(prompt: str, *, model: str, ollama_url: str) -> dict[str, Any]:
    resp = httpx.post(
        ollama_url,
        json={
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "stream": False,
            "format": "json",
            "keep_alive": "5m",
            "options": {"temperature": 0.1, "num_ctx": DEFAULT_NUM_CTX, "num_predict": 450},
        },
        timeout=120.0,
    )
    resp.raise_for_status()
    return json.loads(resp.json()["message"]["content"])


def _llm_infer_scene_opening(
    scene_idx: int,
    opening_text: str,
    allowed_locations: list[str],
    *,
    model: str,
    ollama_url: str,
) -> InferredSceneState:
    locs_json = json.dumps(allowed_locations, ensure_ascii=False)
    prompt = (
        "You are a visual continuity director for a story-to-storyboard pipeline.\n"
        "Read the SCENE OPENING text below and establish the baseline scene-level facts.\n"
        "Output ONLY a JSON object with CLOSED ENUM values using these definitions:\n"
        f"{_format_enum_guide()}\n"
        f"- location_id: one of {locs_json} (if non-empty, pick the closest exact key; otherwise short snake_case id)\n"
        "- reasons: JSON object mapping each of [time_of_day, population, bg_relation, formation, body_state, location_id] to a brief reason.\n\n"
        f"SCENE OPENING (scene_{scene_idx}):\n{opening_text}\n\n"
        "Output ONLY valid JSON."
    )
    data = _post_ollama_json(prompt, model=model, ollama_url=ollama_url)
    return InferredSceneState(
        sentinel_id=f"scene_{scene_idx}",
        time_of_day=data.get("time_of_day"),
        population=data.get("population"),
        bg_relation=data.get("bg_relation"),
        formation=data.get("formation"),
        body_state=data.get("body_state"),
        location_id=data.get("location_id"),
        reasons={str(k): str(v) for k, v in (data.get("reasons") or {}).items()},
    )


def _llm_infer_one(
    sid: str,
    window_text: str,
    prior_text: str,
    prev_state: InferredSceneState | None,
    allowed_locations: list[str],
    *,
    model: str,
    ollama_url: str,
    last_delta_out: dict[str, bool] | None = None,
) -> tuple[InferredSceneState, bool]:
    ledger_json = json.dumps(prev_state.to_dict(), ensure_ascii=False) if prev_state else "null"
    locs_json = json.dumps(allowed_locations, ensure_ascii=False)
    prompt = (
        "You are a visual continuity director for a story-to-storyboard pipeline.\n"
        "You are given a carried-forward SCENE LEDGER, short PRIOR CONTEXT, and TARGET SCENE WINDOW.\n"
        "Carry forward LEDGER facts unless TARGET SCENE WINDOW explicitly states a change.\n"
        "Output ONLY a JSON object with CLOSED ENUM values using these definitions:\n"
        f"{_format_enum_guide()}\n"
        f"- location_id: one of {locs_json} (if non-empty, pick the closest exact key; otherwise short snake_case id)\n"
        "- time_changed: boolean (true ONLY if TARGET SCENE WINDOW explicitly states a new, later time of day)\n"
        "- presence_change_stated: boolean (true ONLY if TARGET SCENE WINDOW explicitly states arrivals, departures, dispersal, or a solo/inset framing)\n"
        "- location_changed: boolean (true ONLY if TARGET SCENE WINDOW explicitly moves to a different place or room)\n"
        "- continuous_with_prev: boolean (true if continuous with previous shot without a major time/place cut)\n"
        "- reasons: JSON object mapping each of [time_of_day, population, bg_relation, formation, body_state, location_id] to a brief reason.\n\n"
        f"SCENE LEDGER (carried forward):\n{ledger_json}\n\n"
        f"PRIOR CONTEXT:\n{prior_text}\n\n"
        f"TARGET SCENE WINDOW ({sid}):\n{window_text}\n\n"
        "Output ONLY valid JSON."
    )
    data = _post_ollama_json(prompt, model=model, ollama_url=ollama_url)
    if last_delta_out is not None:
        last_delta_out["time_changed"] = bool(data.get("time_changed", False))
        last_delta_out["presence_change_stated"] = bool(data.get("presence_change_stated", False))
        last_delta_out["location_changed"] = bool(data.get("location_changed", False))
    state = InferredSceneState(
        sentinel_id=sid,
        time_of_day=data.get("time_of_day"),
        population=data.get("population"),
        bg_relation=data.get("bg_relation"),
        formation=data.get("formation"),
        body_state=data.get("body_state"),
        location_id=data.get("location_id"),
        reasons={str(k): str(v) for k, v in (data.get("reasons") or {}).items()},
    )
    cont = bool(data.get("continuous_with_prev", False))
    return state, cont


def _apply_ledger_update(
    ledger: InferredSceneState,
    shot: InferredSceneState,
    deltas: dict[str, bool],
    *,
    allowed_locations: set[str] | None,
) -> InferredSceneState:
    """Merge per-shot changes into the code-owned scene ledger."""
    fb = dict(shot.fallbacks)
    reasons = dict(shot.reasons)

    cand_tod = _validate_enum(
        shot.time_of_day, VALID_TIME_OF_DAY, sentinel_id=shot.sentinel_id, field_name="time_of_day", fallbacks=fb
    )
    if deltas.get("time_changed") and cand_tod is not None:
        if ledger.time_of_day is None or TIME_RANK[cand_tod] >= TIME_RANK[ledger.time_of_day]:
            tod = cand_tod
        else:
            tod = ledger.time_of_day
            reasons["time_of_day"] = f"{reasons.get('time_of_day', '')} [ledger kept {tod}]".strip()
    else:
        tod = ledger.time_of_day if ledger.time_of_day is not None else cand_tod

    cand_pop = _validate_enum(
        shot.population, VALID_POPULATIONS, sentinel_id=shot.sentinel_id, field_name="population", fallbacks=fb
    )
    cand_bg = _validate_enum(
        shot.bg_relation, VALID_BG_RELATIONS, sentinel_id=shot.sentinel_id, field_name="bg_relation", fallbacks=fb
    )
    cand_form = _validate_enum(
        shot.formation, VALID_FORMATIONS, sentinel_id=shot.sentinel_id, field_name="formation", fallbacks=fb
    )
    if deltas.get("presence_change_stated") or ledger.population is None:
        pop = cand_pop if cand_pop is not None else ledger.population
        bg_rel = cand_bg if cand_bg is not None else ledger.bg_relation
        form = cand_form if cand_form is not None else ledger.formation
    else:
        pop = ledger.population
        bg_rel = cand_bg if (cand_bg is not None and cand_bg != "none" and pop != "solo") else ledger.bg_relation
        form = cand_form if (cand_form is not None and cand_form != "none" and pop != "solo") else ledger.formation

    if pop == "solo":
        bg_rel = "none"
        form = "none"

    cand_body = _validate_enum(
        shot.body_state, VALID_BODY_STATES, sentinel_id=shot.sentinel_id, field_name="body_state", fallbacks=fb
    )
    if cand_body is not None:
        if (
            cand_body == "unharmed"
            and ledger.body_state == "wounded_bloody_torn"
            and not deltas.get("presence_change_stated")
            and not deltas.get("location_changed")
        ):
            body = ledger.body_state
        else:
            body = cand_body
    else:
        body = ledger.body_state

    cand_loc = _validate_location_id(
        shot.location_id, allowed_locations=allowed_locations, sentinel_id=shot.sentinel_id, fallbacks=fb
    )
    if deltas.get("location_changed") and cand_loc is not None:
        loc_id = cand_loc
    else:
        loc_id = ledger.location_id if ledger.location_id is not None else cand_loc

    return InferredSceneState(
        sentinel_id=shot.sentinel_id,
        time_of_day=tod,
        population=pop,
        bg_relation=bg_rel,
        formation=form,
        body_state=body,
        location_id=loc_id,
        reasons=reasons,
        fallbacks=fb,
    )


def infer_scene_states(
    blocks: list[str],
    sentinel_windows: list[dict[str, Any]],
    *,
    allowed_locations: list[str] | None = None,
    model: str = DEFAULT_LLM_MODEL,
    ollama_url: str = DEFAULT_OLLAMA_URL,
    prior_block_pad: int = 6,
    opening_block_pad: int = 16,
) -> dict[str, InferredSceneState]:
    """Infer scene-level facts once per scene opening and carry them forward in a code-owned ledger."""
    use_stub = os.environ.get("ECHOTALES_LLM_MODE", "").strip().lower() == "stub"
    loc_list = list(allowed_locations or [])
    loc_set = set(loc_list) if loc_list else None
    scenes, win_to_scene = segment_scenes(blocks, sentinel_windows)

    scene_ledgers: dict[int, InferredSceneState] = {}
    for s_idx, (s_lo, s_hi) in enumerate(scenes):
        op_hi = min(s_hi, s_lo + opening_block_pad - 1)
        opening_text = "\n".join(f"[{i}] {blocks[i]}" for i in range(s_lo, op_hi + 1))
        if use_stub:
            raw_open = _stub_infer_one(f"scene_{s_idx}", opening_text, "", None, loc_list)
        else:
            raw_open = _llm_infer_scene_opening(
                s_idx, opening_text, loc_list, model=model, ollama_url=ollama_url
            )
        scene_ledgers[s_idx] = enforce_continuity([raw_open], [False], allowed_locations=loc_set)[0]

    raw_states: list[InferredSceneState] = []
    continuous_flags: list[bool] = []
    prev_scene_idx: int | None = None

    for idx, win in enumerate(sentinel_windows):
        sid = str(win["id"])
        s_idx = win_to_scene[sid]
        ledger = scene_ledgers[s_idx]
        lo, hi = int(win["block_range"][0]), int(win["block_range"][1])
        scene_lo = scenes[s_idx][0]
        prior_lo = max(scene_lo, lo - prior_block_pad)
        prior_text = "\n".join(f"[{i}] {blocks[i]}" for i in range(prior_lo, lo))
        window_text = "\n".join(f"[{i}] {blocks[i]}" for i in range(max(0, lo), min(len(blocks), hi + 1)))

        if use_stub:
            st = _stub_infer_one(sid, window_text, prior_text, ledger, loc_list)
            cont = bool(win.get("continuous_with_prev", prev_scene_idx == s_idx))
            merged = st
        else:
            deltas: dict[str, bool] = {}
            st, llm_cont = _llm_infer_one(
                sid,
                window_text,
                prior_text,
                ledger,
                loc_list,
                model=model,
                ollama_url=ollama_url,
                last_delta_out=deltas,
            )
            cont = bool(win["continuous_with_prev"]) if "continuous_with_prev" in win else (prev_scene_idx == s_idx and llm_cont)
            merged = _apply_ledger_update(ledger, st, deltas, allowed_locations=loc_set)
            scene_ledgers[s_idx] = merged

        raw_states.append(merged)
        continuous_flags.append(cont)
        prev_scene_idx = s_idx

    final_list = enforce_continuity(raw_states, continuous_flags, allowed_locations=loc_set)
    return {st.sentinel_id: st for st in final_list}


_TIME_BUCKETS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("morning", re.compile(r"\b(?:morning|dawn|sunrise)\b", re.IGNORECASE)),
    ("midday", re.compile(r"\b(?:midday|noon)\b", re.IGNORECASE)),
    ("afternoon", re.compile(r"\b(?:afternoon)\b", re.IGNORECASE)),
    ("sunset", re.compile(r"\b(?:sunset|dusk|twilight)\b", re.IGNORECASE)),
    ("night", re.compile(r"\b(?:night|midnight|nighttime)\b", re.IGNORECASE)),
)

_BEHIND_SUBJECT_RE = re.compile(
    r"\bbehind\s+(?:him|her|his\s+shoulders|her\s+shoulders|the\s+subject)\b",
    re.IGNORECASE,
)
_NEGATED_BEHIND_RE = re.compile(
    r"\b(?:none\s+beside\s+or\s+behind|nobody\s+behind|zero\s+bystanders\s+behind|empty\s+air\s+behind|nothing\s+behind)\b",
    re.IGNORECASE,
)
_BOW_TOWARD_PERSON_RE = re.compile(
    r"\b(?:bow|bowing|kowtow|kowtowing)\s+(?:deeply\s+)?(?:to|toward|towards|before)\s+"
    r"(?:a\s+person|another\s+person|him|her|someone|each\s+other|the\s+leader)\b",
    re.IGNORECASE,
)
_NEGATED_BOW_RE = re.compile(r"\bno\s+one\s+faces\s+or\s+bows\s+to\s+another\s+person\b", re.IGNORECASE)
_FACE_CLAUSE_RE = re.compile(
    r"(?:chiseled[^,.]*jawline|square[^,.]*jaw|phoenix\s+eyes|obsidian\s+eyes|stern\s+brows|ice-blue\s+eyes)",
    re.IGNORECASE,
)


def check_prompt_contradictions(
    prompt: str,
    *,
    bg_relation: str | None = None,
) -> list[dict[str, str]]:
    """Check a rendered prompt for temporal, spatial, ritual-pose, or duplicated-face contradictions."""
    issues: list[dict[str, str]] = []

    matched_times = [name for name, pat in _TIME_BUCKETS if pat.search(prompt)]
    if len(matched_times) >= 2:
        issues.append({
            "type": "two_times_of_day",
            "detail": f"multiple time_of_day buckets in one prompt: {matched_times}",
        })

    if bg_relation == "hostile_far_side":
        cleaned = _NEGATED_BEHIND_RE.sub("", prompt)
        m_behind = _BEHIND_SUBJECT_RE.search(cleaned)
        if m_behind:
            issues.append({
                "type": "behind_when_hostile",
                "detail": f"found {m_behind.group(0)!r} while bg_relation is hostile_far_side",
            })

    cleaned_bow = _NEGATED_BOW_RE.sub("", prompt)
    m_bow = _BOW_TOWARD_PERSON_RE.search(cleaned_bow)
    if m_bow:
        issues.append({
            "type": "bow_toward_person",
            "detail": f"found {m_bow.group(0)!r}",
        })

    face_hits = [m.group(0).lower() for m in _FACE_CLAUSE_RE.finditer(prompt)]
    seen_faces: set[str] = set()
    for hit in face_hits:
        if hit in seen_faces:
            issues.append({
                "type": "multiple_face_clauses",
                "detail": f"repeated face clause {hit!r}",
            })
            break
        seen_faces.add(hit)

    return issues


def audit_prompts_contradictions(
    prompts: dict[str, str],
    states: dict[str, InferredSceneState] | None = None,
) -> dict[str, Any]:
    """Run check_prompt_contradictions over a map of sentinel_id -> prompt."""
    per_sentinel: dict[str, list[dict[str, str]]] = {}
    total = 0
    for sid, pr in prompts.items():
        bg_rel = states[sid].bg_relation if (states and sid in states) else None
        issues = check_prompt_contradictions(pr, bg_relation=bg_rel)
        per_sentinel[sid] = issues
        total += len(issues)
    return {"total_contradictions": total, "per_sentinel": per_sentinel}


def _map_pop_to_gold(pop: str | None) -> str:
    if pop == "solo_faceless_bg":
        return "solo_with_faceless_bg"
    if pop in ("small_group", "crowd"):
        return "group"
    return pop or ""


def _map_bg_to_gold(bg: str | None) -> str:
    if bg == "hostile_far_side":
        return "hostile"
    if bg in ("allied_behind", "ritual_same_direction"):
        return "allied"
    return bg or ""


def _formation_matches_gold(pred_form: str | None, gold_form: str) -> bool:
    if not pred_form:
        return False
    low = gold_form.lower()
    if pred_form == "none":
        return any(w in low for w in ("solo", "alone", "nobody", "pointing", "conversing", "inset"))
    if pred_form == "rows_facing_focus":
        return "rows" in low or "kneeling" in low
    if pred_form == "ring_facing_subject":
        return "surrounded" in low
    if pred_form == "standoff_two_sides":
        return any(w in low for w in ("far side", "face-off", "in front", "attacking"))
    return False


def _body_matches_gold(pred_body: str | None, gold_body: str) -> bool:
    if not pred_body:
        return False
    low = gold_body.lower()
    is_injured = any(w in low for w in ("injured", "blood", "torn"))
    return pred_body == ("wounded_bloody_torn" if is_injured else "unharmed")


def evaluate_scene_state_accuracy(
    predicted: dict[str, InferredSceneState],
    gold: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Score predicted closed-enum scene states against gold fields with correct/total denominators."""
    fields = ("time_of_day", "population", "bg_relation", "formation", "body_state", "location_id")
    counts: dict[str, dict[str, int]] = {f: {"correct": 0, "total": 0} for f in fields}
    per_sentinel: dict[str, dict[str, Any]] = {}

    for sid, g in gold.items():
        p = predicted.get(sid)
        row: dict[str, Any] = {}
        for f in fields:
            counts[f]["total"] += 1
            if p is None:
                row[f] = False
                continue
            if f == "time_of_day":
                ok = p.time_of_day is not None and p.time_of_day == str(g[f]).strip().lower()
            elif f == "population":
                ok = _map_pop_to_gold(p.population) == str(g[f]).strip().lower()
            elif f == "bg_relation":
                ok = _map_bg_to_gold(p.bg_relation) == str(g[f]).strip().lower()
            elif f == "location_id":
                ok = p.location_id is not None and p.location_id == str(g[f]).strip().lower()
            elif f == "formation":
                ok = _formation_matches_gold(p.formation, str(g[f]))
            else:
                ok = _body_matches_gold(p.body_state, str(g[f]))
            if ok:
                counts[f]["correct"] += 1
            row[f] = ok
        per_sentinel[sid] = row

    summary = {
        f: {
            "correct": c["correct"],
            "total": c["total"],
            "accuracy": round(c["correct"] / c["total"], 4) if c["total"] else 0.0,
        }
        for f, c in counts.items()
    }
    return {"fields": summary, "per_sentinel": per_sentinel}


def load_chapter_blocks(db_path: Path, chapter: int = 1) -> list[str]:
    import sqlite3

    conn = sqlite3.connect(db_path)
    try:
        cur = conn.cursor()
        cur.execute("SELECT blocks_json FROM chapter WHERE number = ?", (chapter,))
        row = cur.fetchone()
        if row is None:
            raise ValueError(f"Chapter {chapter} not found in {db_path}")
        raw = json.loads(row[0])
    finally:
        conn.close()
    return [b.get("text", "") if isinstance(b, dict) else str(b) for b in raw]


def load_ri_ch1_blocks(db_path: Path = Path("data/db/reverend-insanity.db")) -> list[str]:
    return load_chapter_blocks(db_path, chapter=1)
