"""Generic per-novel scene-state inference with continuity enforcement and gold accuracy scoring."""

from __future__ import annotations

import json
import os
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import httpx

DEFAULT_OLLAMA_URL = "http://127.0.0.1:11434/api/chat"
DEFAULT_LLM_MODEL = "ministral-3:8b"

VALID_POPULATIONS = ("solo", "solo_with_faceless_bg", "group")
VALID_BG_RELATIONS = ("hostile", "allied", "none")

TIME_RANK: dict[str, int] = {
    "dawn": 0,
    "morning": 1,
    "noon": 2,
    "midday": 2,
    "afternoon": 3,
    "sunset": 4,
    "dusk": 4,
    "evening": 4,
    "twilight": 4,
    "night": 5,
    "midnight": 5,
}


@dataclass
class InferredSceneState:
    sentinel_id: str
    time_of_day: str
    population: str
    bg_relation: str
    formation: str
    body_state: str
    location_id: str
    location_text: str
    must_not: list[str] = field(default_factory=list)
    reasons: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _norm_time(val: str) -> str:
    low = val.strip().lower()
    if low in TIME_RANK:
        return "sunset" if low in ("dusk", "evening", "twilight") else ("noon" if low == "midday" else low)
    for k in sorted(TIME_RANK, key=len, reverse=True):
        if re.search(rf"\b{k}\b", low):
            return "sunset" if k in ("dusk", "evening", "twilight") else ("noon" if k == "midday" else k)
    return "night" if "dark" in low else "afternoon"


def _norm_population(val: str) -> str:
    low = val.strip().lower().replace("-", "_").replace(" ", "_")
    if low in VALID_POPULATIONS:
        return low
    if "faceless" in low or ("solo" in low and "bg" in low):
        return "solo_with_faceless_bg"
    if "group" in low or "crowd" in low:
        return "group"
    return "solo"


def _norm_bg_relation(val: str, population: str) -> str:
    if population == "solo":
        return "none"
    low = val.strip().lower()
    if low in VALID_BG_RELATIONS:
        return low
    if any(w in low for w in ("hostile", "enemy", "enemies", "oppos", "attack")):
        return "hostile"
    if any(w in low for w in ("allied", "ally", "friend", "follower", "clan", "behind")):
        return "allied"
    return "none"


def enforce_continuity(
    states: list[InferredSceneState],
    continuous_flags: list[bool] | None = None,
) -> list[InferredSceneState]:
    """Enforce monotonic time_of_day within continuous scenes and verbatim location_text reuse per location_id."""
    flags = continuous_flags if continuous_flags is not None else [False] * len(states)
    seen_locations: dict[str, str] = {}
    out: list[InferredSceneState] = []

    for idx, st in enumerate(states):
        cur = InferredSceneState(
            sentinel_id=st.sentinel_id,
            time_of_day=_norm_time(st.time_of_day),
            population=_norm_population(st.population),
            bg_relation=_norm_bg_relation(st.bg_relation, _norm_population(st.population)),
            formation=st.formation.strip(),
            body_state=st.body_state.strip(),
            location_id=re.sub(r"[^a-z0-9_]+", "_", st.location_id.strip().lower()).strip("_") or "scene_loc",
            location_text=st.location_text.strip(),
            must_not=[str(x).strip() for x in st.must_not if str(x).strip()],
            reasons=dict(st.reasons),
        )
        if idx > 0 and flags[idx]:
            prev = out[-1]
            if TIME_RANK.get(cur.time_of_day, 3) < TIME_RANK.get(prev.time_of_day, 3):
                cur.time_of_day = prev.time_of_day
                cur.reasons["time_of_day"] = (
                    f"{cur.reasons.get('time_of_day', '')} [clamped to {prev.time_of_day} for continuity]".strip()
                )
        if cur.location_id in seen_locations:
            cur.location_text = seen_locations[cur.location_id]
        else:
            seen_locations[cur.location_id] = cur.location_text
        out.append(cur)
    return out


def _stub_infer_one(
    sid: str,
    window_text: str,
    prior_text: str,
    prev_state: InferredSceneState | None,
) -> InferredSceneState:
    low = window_text.lower()
    combined = f"{prior_text}\n{window_text}".lower()

    if any(w in low for w in ("night", "midnight", "rain", "lantern", "lamp")):
        tod = "night"
    elif any(w in low for w in ("setting sun", "sunset", "dusk", "evening")):
        tod = "sunset"
    elif any(w in low for w in ("morning", "dawn")):
        tod = "morning"
    elif prev_state is not None:
        tod = prev_state.time_of_day
    else:
        tod = "afternoon"

    if any(w in low for w in ("crowd", "elders", "warriors", "surrounded", "kneeling", "rows")):
        pop = "group"
    elif any(w in low for w in ("behind", "followers", "enemies")):
        pop = "solo_with_faceless_bg"
    else:
        pop = "solo"

    if pop == "solo":
        bg_rel = "none"
    elif any(w in combined for w in ("enemy", "enemies", "demon", "attack", "surrounded", "wary")):
        bg_rel = "hostile"
    else:
        bg_rel = "allied"

    if "room" in low or "bedroom" in low or "window" in low:
        loc_id = prev_state.location_id if (prev_state and "room" in prev_state.location_id) else "room_window"
        loc_text = "dark wooden bedroom with an open lattice window"
    elif "hall" in low or "temple" in low or "tablet" in low:
        loc_id = "ceremonial_hall"
        loc_text = "candlelit dark-timber ceremonial hall"
    else:
        loc_id = "outdoor_cliff"
        loc_text = "rocky mountain cliff edge"

    injuries = [w for w in ("blood", "torn", "wounded", "bruised", "pale") if w in low]
    body_state = ", ".join(injuries) if injuries else "unharmed"
    formation = "solo figure" if pop == "solo" else f"{pop} with {bg_rel} background"

    return InferredSceneState(
        sentinel_id=sid,
        time_of_day=tod,
        population=pop,
        bg_relation=bg_rel,
        formation=formation,
        body_state=body_state,
        location_id=loc_id,
        location_text=loc_text,
        must_not=[],
        reasons={
            "time_of_day": f"stub inferred {tod} from window/prior cues",
            "population": f"stub inferred {pop} from crowd/solo cues",
            "bg_relation": f"stub inferred {bg_rel} from context",
            "formation": "stub spatial summary from text",
            "body_state": "stub physical condition from text",
            "location_id": f"stub location {loc_id}",
        },
    )


def _llm_infer_one(
    sid: str,
    window_text: str,
    prior_text: str,
    prev_state: InferredSceneState | None,
    known_locations: dict[str, str],
    *,
    model: str,
    ollama_url: str,
) -> tuple[InferredSceneState, bool]:
    prev_json = json.dumps(prev_state.to_dict(), ensure_ascii=False) if prev_state else "null"
    locs_json = json.dumps(known_locations, ensure_ascii=False)
    prompt = (
        "You are a visual continuity director for a story-to-storyboard pipeline.\n"
        "Read the PRIOR CONTEXT, the TARGET SCENE WINDOW, and the PREVIOUS SCENE STATE.\n"
        "Infer the exact physical staging and state for the TARGET SCENE WINDOW using ONLY evidence from the text and common-sense temporal/spatial continuity.\n\n"
        "Rules:\n"
        "1. time_of_day: one of [dawn, morning, noon, afternoon, sunset, night]. "
        "If the text mentions a multi-hour duration ending at evening/sunset, the earlier opening is afternoon; once sunset/night is reached in a continuous sequence, never go backward.\n"
        "2. population: strictly one of [solo, solo_with_faceless_bg, group]. "
        "Use 'solo' for a lone character or thought-inset with nobody else present; 'solo_with_faceless_bg' for one main speaker/subject with a few unnamed/faceless people behind or distant enemies; 'group' for a multi-character crowd/formation.\n"
        "3. bg_relation: strictly one of [hostile, allied, none]. Use 'none' if population is 'solo'.\n"
        "4. formation: 1 concise sentence describing who is in front, who is behind, facing direction, and any ordered rows/hierarchy (or 'alone, nobody in background' if solo).\n"
        "5. body_state: 1 concise phrase describing injuries/blood/torn clothes (or unharmed), posture, and exact facial expression or hand action stated in the text.\n"
        "6. location_id: short snake_case id for the setting. Reuse an exact key from KNOWN LOCATIONS if the scene is in the same physical place (e.g. same room/hall/cliff); use 'thought_inset' for a referenced character inset.\n"
        "7. location_text: concise 8-18 word visual description of that setting (no character names).\n"
        "8. must_not: list of 1-4 concrete visual mistakes to forbid based on the text (e.g. 'balcony' if it says window, 'background people' if solo, 'ally behind subject' if surrounded by enemies).\n"
        "9. continuous_with_prev: boolean, true if this scene happens continuously in the same narrative sequence as the previous scene without a major scene/time cut.\n"
        "10. reasons: JSON object mapping each of [time_of_day, population, bg_relation, formation, body_state, location_id] to a one-line inference reason.\n\n"
        f"PREVIOUS SCENE STATE:\n{prev_json}\n\n"
        f"KNOWN LOCATIONS:\n{locs_json}\n\n"
        f"PRIOR CONTEXT:\n{prior_text}\n\n"
        f"TARGET SCENE WINDOW ({sid}):\n{window_text}\n\n"
        "Output ONLY valid JSON matching those keys."
    )
    resp = httpx.post(
        ollama_url,
        json={
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "stream": False,
            "format": "json",
            "keep_alive": "5m",
            "options": {"temperature": 0.1, "num_ctx": 8192, "num_predict": 700},
        },
        timeout=120.0,
    )
    resp.raise_for_status()
    raw_content = resp.json()["message"]["content"]
    data = json.loads(raw_content)
    state = InferredSceneState(
        sentinel_id=sid,
        time_of_day=str(data.get("time_of_day", "afternoon")),
        population=str(data.get("population", "solo")),
        bg_relation=str(data.get("bg_relation", "none")),
        formation=str(data.get("formation", "")),
        body_state=str(data.get("body_state", "")),
        location_id=str(data.get("location_id", "scene_loc")),
        location_text=str(data.get("location_text", "")),
        must_not=[str(x) for x in data.get("must_not", []) if str(x).strip()],
        reasons={str(k): str(v) for k, v in (data.get("reasons") or {}).items()},
    )
    cont = bool(data.get("continuous_with_prev", False))
    return state, cont


def infer_scene_states(
    blocks: list[str],
    sentinel_windows: list[dict[str, Any]],
    *,
    model: str = DEFAULT_LLM_MODEL,
    ollama_url: str = DEFAULT_OLLAMA_URL,
    prior_block_pad: int = 12,
) -> dict[str, InferredSceneState]:
    """Infer scene state sequentially over chapter blocks for each sentinel window."""
    use_stub = os.environ.get("ECHOTALES_LLM_MODE", "").strip().lower() == "stub"
    raw_states: list[InferredSceneState] = []
    continuous_flags: list[bool] = []
    known_locations: dict[str, str] = {}
    prev_state: InferredSceneState | None = None

    for idx, win in enumerate(sentinel_windows):
        sid = str(win["id"])
        lo, hi = int(win["block_range"][0]), int(win["block_range"][1])
        prior_lo = max(0, lo - prior_block_pad)
        prior_text = "\n".join(f"[{i}] {blocks[i]}" for i in range(prior_lo, lo))
        window_text = "\n".join(f"[{i}] {blocks[i]}" for i in range(max(0, lo), min(len(blocks), hi + 1)))

        if use_stub:
            st = _stub_infer_one(sid, window_text, prior_text, prev_state)
            cont = bool(win.get("continuous_with_prev", idx > 0))
        else:
            st, llm_cont = _llm_infer_one(
                sid,
                window_text,
                prior_text,
                prev_state,
                known_locations,
                model=model,
                ollama_url=ollama_url,
            )
            cont = bool(win["continuous_with_prev"]) if "continuous_with_prev" in win else llm_cont

        raw_states.append(st)
        continuous_flags.append(cont)
        enforced_so_far = enforce_continuity(raw_states, continuous_flags)
        prev_state = enforced_so_far[-1]
        known_locations[prev_state.location_id] = prev_state.location_text

    final_list = enforce_continuity(raw_states, continuous_flags)
    return {st.sentinel_id: st for st in final_list}


def format_scene_state_clause(state: InferredSceneState) -> str:
    """Format a positive, CFG-free scene-state clause for prompt injection."""
    time_light = {
        "dawn": "early dawn cool dim light",
        "morning": "clear morning daylight",
        "noon": "bright midday light",
        "afternoon": "late afternoon oblique sunlight",
        "sunset": "blood-orange sunset twilight",
        "night": "dark night illumination",
    }.get(state.time_of_day, f"{state.time_of_day} lighting")

    if state.population == "solo":
        pop_rel = "single lone subject in empty space"
    elif state.bg_relation == "hostile":
        pop_rel = f"{state.population.replace('_', ' ')} with hostile figures on the far side facing the subject"
    elif state.bg_relation == "allied":
        pop_rel = f"{state.population.replace('_', ' ')} with allied figures behind"
    else:
        pop_rel = state.population.replace("_", " ")

    parts = [
        f"Scene state: {time_light}",
        pop_rel,
        state.formation,
        state.body_state,
        state.location_text,
    ]
    return ", ".join(p.strip().rstrip(".") for p in parts if p and p.strip()) + "."


def _token_overlap_match(pred_text: str, gold_text: str, *, threshold: float = 0.25) -> bool:
    stop = {"a", "an", "the", "in", "on", "at", "of", "to", "with", "and", "or", "is", "are", "from", "by", "as"}
    pt = {w for w in re.findall(r"[a-z0-9]+", pred_text.lower()) if w not in stop}
    gt = {w for w in re.findall(r"[a-z0-9]+", gold_text.lower()) if w not in stop}
    if not gt:
        return True
    if not pt:
        return False
    return (len(pt & gt) / len(gt)) >= threshold


def evaluate_scene_state_accuracy(
    predicted: dict[str, InferredSceneState],
    gold: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Score predicted scene states against gold fields, reporting correct/total denominators per field."""
    fields = ("time_of_day", "population", "bg_relation", "formation", "body_state", "location_id", "must_not")
    counts: dict[str, dict[str, int]] = {f: {"correct": 0, "total": 0} for f in fields}
    per_sentinel: dict[str, dict[str, Any]] = {}

    # Map gold location_ids to predicted location_ids by majority co-occurrence so novel-agnostic IDs are scored fairly.
    gold_to_pred_loc: dict[str, dict[str, int]] = {}
    for sid, g in gold.items():
        if sid not in predicted:
            continue
        gl = str(g.get("location_id", "")).lower()
        pl = predicted[sid].location_id.lower()
        gold_to_pred_loc.setdefault(gl, {})[pl] = gold_to_pred_loc.get(gl, {}).get(pl, 0) + 1
    canonical_loc_map = {
        gl: max(pcounts.items(), key=lambda kv: kv[1])[0]
        for gl, pcounts in gold_to_pred_loc.items()
    }

    for sid, g in gold.items():
        p = predicted.get(sid)
        row: dict[str, Any] = {}
        for f in fields:
            counts[f]["total"] += 1
            if p is None:
                row[f] = False
                continue
            if f == "time_of_day":
                ok = _norm_time(p.time_of_day) == _norm_time(str(g[f]))
            elif f in ("population", "bg_relation"):
                ok = getattr(p, f).strip().lower() == str(g[f]).strip().lower()
            elif f == "location_id":
                gl = str(g[f]).strip().lower()
                pl = p.location_id.strip().lower()
                ok = (pl == gl) or (pl == canonical_loc_map.get(gl))
            elif f in ("formation", "body_state"):
                ok = _token_overlap_match(getattr(p, f), str(g[f]))
            else:  # must_not
                gold_items = [str(x).lower() for x in g.get("must_not", [])]
                pred_joined = " ".join(p.must_not).lower()
                ok = True if not gold_items else any(
                    _token_overlap_match(pred_joined, gi, threshold=0.5) for gi in gold_items
                )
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


def load_ri_ch1_blocks(db_path: Path = Path("data/db/reverend-insanity.db")) -> list[str]:
    import sqlite3

    conn = sqlite3.connect(db_path)
    try:
        cur = conn.cursor()
        cur.execute("SELECT blocks_json FROM chapter WHERE number = 1")
        raw = json.loads(cur.fetchone()[0])
    finally:
        conn.close()
    return [b.get("text", "") if isinstance(b, dict) else str(b) for b in raw]


def run_gold_eval(
    *,
    spec_path: Path = Path("data/gold/sentinels/ri_ch1.yaml"),
    gold_path: Path = Path("data/diagnostic/SceneState_gold.json"),
    out_acc_path: Path = Path("data/diagnostic/SceneState_accuracy.json"),
    out_states_path: Path = Path("data/scratch/ceiling/sentinels_v3_state/scene_states.json"),
    model: str = DEFAULT_LLM_MODEL,
) -> dict[str, Any]:
    import yaml

    spec = yaml.safe_load(spec_path.read_text(encoding="utf-8"))
    gold = json.loads(gold_path.read_text(encoding="utf-8"))["sentinels"]
    blocks = load_ri_ch1_blocks()
    windows = [{"id": s["id"], "block_range": s["block_range"]} for s in spec["sentinels"]]
    states = infer_scene_states(blocks, windows, model=model)
    acc = evaluate_scene_state_accuracy(states, gold)
    acc["model"] = model
    out_acc_path.parent.mkdir(parents=True, exist_ok=True)
    out_acc_path.write_text(json.dumps(acc, indent=2), encoding="utf-8")
    out_states_path.parent.mkdir(parents=True, exist_ok=True)
    out_states_path.write_text(
        json.dumps({sid: st.to_dict() for sid, st in states.items()}, indent=2),
        encoding="utf-8",
    )
    return acc


if __name__ == "__main__":
    report = run_gold_eval()
    print(json.dumps(report["fields"], indent=2))
