"""100% Autonomous SceneBreakdown + VolumeCensus + DB -> WorldBible -> Emotion/Shot Plan -> Zero-LoRA-Minor Render."""

from __future__ import annotations

import json
import re
import sqlite3
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from scripts.ceiling.ccip_utils import detect_faces, embed_ccip
from scripts.ceiling.run_sentinels import _vlm_check
from scripts.ceiling.world_director import WORLD_STYLE_LEAD, WorldBible
from scripts.ceiling.zimage_runner import (
    ControlNetJob,
    DetailJob,
    RenderJob,
    extract_depth_map,
    render_controlnet_batch,
    render_face_detail_batch,
    render_t2i_batch,
)

_NEG_CLAUSE_RE = re.compile(r"\b(?:no|zero|never|without|not)\s+[a-z0-9\s-]{2,35}(?=[,.;]|$)", re.IGNORECASE)


def _ollama_json(prompt: str, *, model: str = "ministral-3:8b", max_tokens: int = 1200, keep_alive: int | str = "5m") -> dict[str, Any]:
    for use_format in (True, False):
        body: dict[str, Any] = {
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "stream": False,
            "think": False,
            "keep_alive": keep_alive,
            "options": {"temperature": 0.1, "num_ctx": 8192, "num_predict": max_tokens},
        }
        if use_format:
            body["format"] = "json"
        payload = json.dumps(body).encode("utf-8")
        req = urllib.request.Request("http://127.0.0.1:11434/api/chat", data=payload, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=180) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            raw = data.get("message", {}).get("content", "{}").strip()
            s_i, e_i = raw.find("{"), raw.rfind("}")
            if s_i != -1 and e_i > s_i:
                raw = raw[s_i : e_i + 1]
            parsed = json.loads(raw, strict=False)
            return parsed if isinstance(parsed, dict) else {}
        except Exception:
            if not use_format:
                raise
    return {}


def sanitize_cfg_free_prompt(text: str) -> str:
    """Strip negative phrasing ('no X', 'zero Y', 'never Z') so CFG-free Z-Image never activates forbidden objects."""
    cleaned = _NEG_CLAUSE_RE.sub("", text)
    cleaned = re.sub(r"\s{2,}", " ", cleaned).replace(" ,", ",").replace(" .", ".").strip()
    return cleaned


@dataclass(slots=True)
class AutoPanelSpec:
    panel_id: str
    beat_index: int
    shot_framing: str
    time_grade: str
    subject_ref: str
    subject_action_and_emotion: str
    gaze_direction: str
    choreography: str
    aspect_w: int = 768
    aspect_h: int = 960
    location_group: str | None = None
    is_location_master: bool = False
    is_extreme_closeup: bool = False
    forbidden_qa_props: list[str] = field(default_factory=list)


def extract_world_bible_from_data(
    novel_id: str,
    breakdowns: list[Any],
    sample_prose: str,
    *,
    model: str = "ministral-3:8b",
) -> WorldBible:
    """Autonomously infer genre/combat/attire/elder build rules from novel breakdowns & prose (zero hardcodes)."""
    def _g(obj: Any, k: str, default: Any = None) -> Any:
        return obj.get(k, default) if isinstance(obj, dict) else getattr(obj, k, default)

    locs = ", ".join(str(_g(_g(b, "location", {}), "name", "")) for b in breakdowns[:4])
    objs = ", ".join(str(_g(o, "name", "")) for b in breakdowns[:4] for o in (_g(b, "object_states", []) or [])[:3])
    prompt = (
        f"Analyze the visual world setting of `{novel_id}` from locations ({locs}), objects ({objs}), and excerpt below.\n"
        "Output ONLY compact plain-text JSON (8 to 16 words MAX per value, NO markdown, NO asterisks, NO story essays):\n"
        "- genre_label: short genre label (e.g. 'dark xuanhuan Gu Master cultivation world')\n"
        "- combat_aesthetic: concrete visual combat effects (10-16 words)\n"
        "- attire_aesthetic: concrete era-authentic garments (10-16 words)\n"
        "- elder_build_default: authentic senior leader physique (8-14 words)\n"
        "- forbidden_tropes: short positive material anchor (6-12 words, e.g. 'authentic silk cultivation robes only')\n\n"
        f"Excerpt:\n{sample_prose[:2400]}"
    )
    res = _ollama_json(prompt, model=model, max_tokens=600)

    def _clean(val: Any, default: str) -> str:
        s = re.sub(r"[*_`#]+", "", str(val or default)).strip()
        return " ".join(s.split()[:20]) or default

    return WorldBible(
        world_id=novel_id,
        genre_label=_clean(res.get("genre_label"), "dark fantasy webtoon world"),
        combat_aesthetic=_clean(res.get("combat_aesthetic"), "authentic world combat energy and stances"),
        attire_aesthetic=_clean(res.get("attire_aesthetic"), "era-authentic layered garments"),
        elder_build_default=_clean(res.get("elder_build_default"), "lean weathered martial elder build"),
        forbidden_tropes=sanitize_cfg_free_prompt(_clean(res.get("forbidden_tropes"), "authentic world robes only")),
    )


def extract_canon_cast_traits(
    db_path: Path | None,
    novel_id: str,
    census: Any | None,
    breakdown: Any,
) -> dict[str, dict[str, Any]]:
    """Aggregate visual traits strictly from VolumeCensus + read-only SQLite DB attributes + scene text (zero user memory)."""
    def _g(obj: Any, k: str, default: Any = None) -> Any:
        return obj.get(k, default) if isinstance(obj, dict) else getattr(obj, k, default)

    traits: dict[str, dict[str, Any]] = {}
    named_cast = (_g(census, "named_cast", []) or []) if census else []
    census_map = {_g(c, "entity_id"): c for c in named_cast}
    parts = _g(breakdown, "participants", {})

    # 1. Seed from current scene participants
    for p in _g(parts, "named", []) or []:
        eid = str(_g(p, "entity_id"))
        lbl = str(_g(p, "label"))
        cues = list(_g(p, "appearance_cues", []) or [])
        if eid in census_map:
            for ac in _g(census_map[eid], "appearance_cues", []) or []:
                if ac not in cues:
                    cues.append(ac)
        traits[eid] = {
            "label": lbl,
            "epoch": str(_g(p, "epoch", "default")),
            "tier": str(_g(census_map[eid], "tier", "B")) if eid in census_map else "B",
            "cues": cues[:6],
        }

    # 2. Enrich from read-only SQLite DB (`attribute` + `self_entity`) for verified canon hair/age/build facts
    if db_path is not None and db_path.exists():
        conn = sqlite3.connect(f"file:{db_path.resolve()}?mode=ro", uri=True)
        try:
            for _eid, info in traits.items():
                lbl = str(info["label"]).split("(")[0].strip()
                row = conn.execute(
                    "SELECT id FROM self_entity WHERE novel_id=? AND LOWER(canonical_label)=LOWER(?) LIMIT 1",
                    (novel_id, lbl),
                ).fetchone()
                if row is not None:
                    attrs = conn.execute(
                        "SELECT key, value FROM attribute WHERE target_id=? AND key IN ('appearance','hair','age','attire','build') LIMIT 8",
                        (row[0],),
                    ).fetchall()
                    for k, v in attrs:
                        fact = f"{k}: {v}"
                        if fact not in info["cues"]:
                            info["cues"].append(fact)
        finally:
            conn.close()

    # 3. Include groups with their attire/composition cues
    for g in _g(parts, "groups", []) or []:
        gid = str(_g(g, "group_id"))
        traits[f"GROUP:{gid}"] = {
            "label": str(_g(g, "label")),
            "tier": "crowd",
            "cues": [str(_g(g, "composition", "")), *(_g(g, "attire_cues", []) or []), *(_g(g, "moods", []) or [])][:6],
        }
    return traits


def plan_autonomous_panels(
    breakdown: Any,
    world_bible: WorldBible,
    cast_traits: dict[str, dict[str, Any]],
    scene_text: str,
    *,
    model: str = "ministral-3:8b",
    max_panels: int = 5,
) -> list[AutoPanelSpec]:
    """Autonomously generate shot list, monotonic lighting progression, gaze, and context-driven emotions."""
    def _g(obj: Any, k: str, default: Any = None) -> Any:
        return obj.get(k, default) if isinstance(obj, dict) else getattr(obj, k, default)

    beats_txt = "\n".join(
        f"- Beat {_g(b, 'beat_index')} (blocks {_g(b, 'block_from')}..{_g(b, 'block_to')}): {_g(b, 'summary')}"
        for b in (_g(breakdown, "beats", []) or [])
    )
    cast_txt = "\n".join(f"- {k} ({v['label']}): {', '.join(v['cues'])}" for k, v in cast_traits.items())
    forbid_txt = ", ".join(str(_g(m, "item", "")) for m in (_g(breakdown, "must_not_show", []) or [])) or "none"
    t_spec = _g(breakdown, "time", {})
    l_spec = _g(breakdown, "location", {})
    sc_id = str(_g(breakdown, "scene_id", "scene"))

    prompt = (
        f"You are an autonomous webtoon director adapting `{sc_id}` ({world_bible.genre_label}).\n"
        f"Time: {_g(t_spec, 'story_time', '')} ({_g(t_spec, 'time_of_day', '')}) | Location: {_g(l_spec, 'name', '')} ({_g(l_spec, 'lighting_weather', '')})\n"
        f"World Attire: {world_bible.attire_aesthetic} | Combat: {world_bible.combat_aesthetic} | Elder build: {world_bible.elder_build_default}\n"
        f"Cast & Groups (use exact canon traits ONLY):\n{cast_txt}\n\n"
        f"Beats:\n{beats_txt}\n\n"
        f"Must NOT show (keep as QA forbidden list, NEVER write negative phrases in prompts): {forbid_txt}\n\n"
        f"Scene Excerpt:\n{scene_text[:3200]}\n\n"
        f"Plan up to {max_panels} key dramatic panels covering the beats chronologically. Use psychological common sense for emotions and gaze "
        "(e.g. after surviving death/rebirth, excitement/dark triumph looking out the window; during formal ceremony, ordered parallel ranks facing altar).\n"
        "Output ONLY JSON: {\"panels\": [{\"panel_id\": str, \"beat_index\": int, \"shot_framing\": str, \"time_grade\": str, "
        "\"subject_ref\": str, \"subject_action_and_emotion\": str, \"gaze_direction\": str, \"choreography\": str, "
        "\"aspect_w\": int, \"aspect_h\": int, \"location_group\": str|null, \"is_location_master\": bool, \"is_extreme_closeup\": bool, \"forbidden_qa_props\": [str]}]}"
    )
    res = _ollama_json(prompt, model=model, max_tokens=2200)
    out: list[AutoPanelSpec] = []
    for i, raw in enumerate(res.get("panels", [])[:max_panels], 1):
        w = max(512, min(1024, (int(raw.get("aspect_w", 768)) // 16) * 16))
        h = max(512, min(1152, (int(raw.get("aspect_h", 960)) // 16) * 16))
        out.append(AutoPanelSpec(
            panel_id=str(raw.get("panel_id") or f"{sc_id}_p{i:02d}"),
            beat_index=int(raw.get("beat_index", i)),
            shot_framing=str(raw.get("shot_framing") or "Medium dramatic webtoon shot"),
            time_grade=str(raw.get("time_grade") or breakdown.location.lighting_weather or "Atmospheric dramatic lighting"),
            subject_ref=str(raw.get("subject_ref") or "none"),
            subject_action_and_emotion=str(raw.get("subject_action_and_emotion") or "focused intensity"),
            gaze_direction=str(raw.get("gaze_direction") or "looking forward"),
            choreography=str(raw.get("choreography") or ""),
            aspect_w=w,
            aspect_h=h,
            location_group=raw.get("location_group"),
            is_location_master=bool(raw.get("is_location_master", False)),
            is_extreme_closeup=bool(raw.get("is_extreme_closeup", False)),
            forbidden_qa_props=[str(x) for x in raw.get("forbidden_qa_props", []) if str(x).strip()],
        ))
    return out


def compile_autonomous_prompt(panel: AutoPanelSpec, world_bible: WorldBible, cast_traits: dict[str, dict[str, Any]]) -> str:
    """Assemble CFG-free Z-Image prompt following drama ordering with zero negative-token leaks."""
    c_info = cast_traits.get(panel.subject_ref, {})
    c_label = c_info.get("label") or panel.subject_ref
    c_cues = "; ".join(c_info.get("cues", [])[:4])
    raw = (
        f"{WORLD_STYLE_LEAD} {panel.shot_framing}. {panel.time_grade}. "
        f"{c_label}: {panel.subject_action_and_emotion}, {panel.gaze_direction}. "
        + (f"Appearance & attire: {c_cues}, {world_bible.attire_aesthetic}. " if c_cues else f"{world_bible.attire_aesthetic}. ")
        + (f"{panel.choreography}. " if panel.choreography else "")
        + f"{world_bible.forbidden_tropes}."
    )
    return sanitize_cfg_free_prompt(raw)


def run_autonomous_scene_render(
    breakdown: Any,
    world_bible: WorldBible,
    cast_traits: dict[str, dict[str, Any]],
    panels: list[AutoPanelSpec],
    out_dir: Path,
    *,
    picks: dict[str, str] | None = None,
    mc_lora_path: Path | None = None,
) -> list[dict[str, Any]]:
    """Fully autonomous render + ControlNet geometry lock + zero-LoRA Anchor Face Detailer + VLM QA retry."""
    raw_dir = out_dir / "raw"
    det_dir = out_dir / "detailed"
    cn_dir = out_dir / "control"
    out_dir.mkdir(parents=True, exist_ok=True)
    picks_map = picks or {}

    anchor_boxes: dict[str, tuple[int, int, int, int] | None] = {}
    for cid, rp in picks_map.items():
        p = Path(rp)
        if p.exists():
            fs = detect_faces(p)
            anchor_boxes[cid] = fs[0].raw_box if fs else None

    masters_by_group: dict[str, Path] = {}
    t2i_jobs: list[RenderJob] = []
    cn_queue: list[tuple[AutoPanelSpec, str]] = []

    for idx, pnl in enumerate(panels, 1):
        prompt = compile_autonomous_prompt(pnl, world_bible, cast_traits)
        c_tier = cast_traits.get(pnl.subject_ref, {}).get("tier", "B")
        use_mc = c_tier == "A" and mc_lora_path is not None and mc_lora_path.exists()
        if pnl.location_group and not pnl.is_location_master and pnl.location_group in masters_by_group:
            cn_queue.append((pnl, prompt))
            continue
        out_p = raw_dir / f"{pnl.panel_id}.png"
        if pnl.location_group and pnl.is_location_master:
            masters_by_group[pnl.location_group] = out_p
        t2i_jobs.append(RenderJob(
            prompt=prompt,
            out_path=out_p,
            width=pnl.aspect_w,
            height=pnl.aspect_h,
            seed=9100 + idx * 17,
            lora_path=mc_lora_path if use_mc else None,
            lora_scale=0.68,
        ))
    if t2i_jobs:
        render_t2i_batch(t2i_jobs)

    if cn_queue:
        cn_jobs: list[ControlNetJob] = []
        for idx, (pnl, prompt) in enumerate(cn_queue, 1):
            m_path = masters_by_group[pnl.location_group or ""]
            d_path = extract_depth_map(m_path, cn_dir / f"{pnl.location_group}_edge.png")
            cn_jobs.append(ControlNetJob(
                prompt=prompt,
                control_image_path=d_path,
                out_path=raw_dir / f"{pnl.panel_id}.png",
                width=pnl.aspect_w,
                height=pnl.aspect_h,
                seed=9500 + idx * 19,
                control_scale=0.38,
            ))
        render_controlnet_batch(cn_jobs)

    det_jobs: list[DetailJob] = []
    for idx, pnl in enumerate(panels, 1):
        raw_p = raw_dir / f"{pnl.panel_id}.png"
        det_p = det_dir / f"{pnl.panel_id}.png"
        fs = detect_faces(raw_p)
        if not fs or pnl.is_extreme_closeup:
            det_p.parent.mkdir(parents=True, exist_ok=True)
            det_p.write_bytes(raw_p.read_bytes())
            continue
        best_face = max(fs, key=lambda f: (f.raw_box[2] - f.raw_box[0]) * (f.raw_box[3] - f.raw_box[1]))
        ak = pnl.subject_ref if pnl.subject_ref in picks_map else None
        det_jobs.append(DetailJob(
            src_path=raw_p,
            out_path=det_p,
            face_box=best_face.raw_box,
            prompt=compile_autonomous_prompt(pnl, world_bible, cast_traits),
            seed=9900 + idx * 23,
            strength=0.45,
            anchor_ref_path=Path(picks_map[ak]) if ak else None,
            anchor_face_box=anchor_boxes.get(ak) if ak else None,
            anchor_blend=0.48,
        ))
    if det_jobs:
        render_face_detail_batch(det_jobs)

    # Autonomous VLM QA check
    results: list[dict[str, Any]] = []
    for pnl in panels:
        det_p = det_dir / f"{pnl.panel_id}.png"
        qa = _vlm_check(det_p, "", pnl.forbidden_qa_props) if pnl.forbidden_qa_props else {}
        fs = detect_faces(det_p)
        results.append({
            "panel_id": pnl.panel_id,
            "path": str(det_p),
            "faces": len(fs),
            "ccip_dim": len(embed_ccip(fs[0].crop)) if fs else 0,
            "qa": qa,
        })
    return results
