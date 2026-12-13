"""100% Autonomous SceneBreakdown + VolumeCensus + DB -> WorldBible -> Emotion/Shot Plan -> Zero-LoRA-Minor Render.

Flashback-safe story positions require a numeric position field from a future
breakdown producer; chapter and block offsets currently represent discourse order.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import urllib.request
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from scripts.ceiling import (
    action_pose,
    body_state,
    crowd_variety,
    fallback_ladder,
    short_scene_prompt,
    staging_spec,
    style_lock,
)
from scripts.ceiling.ccip_utils import detect_faces, embed_ccip
from scripts.ceiling.prop_ledger import strip_hidden
from scripts.ceiling.run_sentinels import _vlm_check
from scripts.ceiling.world_director import (
    WORLD_CHARACTER_SPECS,
    WorldBible,
    build_scene_lighting_curve,
)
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


def _unload_ollama() -> None:
    """Unload every active Ollama model via `/api/ps` so Z-Image gets full 8 GB VRAM."""
    import subprocess
    import time

    ollama_bin = Path.home() / ".local" / "bin" / "ollama"
    exe = str(ollama_bin) if ollama_bin.exists() else "ollama"
    try:
        with urllib.request.urlopen("http://127.0.0.1:11434/api/ps", timeout=5) as resp:
            running = [m["name"] for m in json.loads(resp.read().decode("utf-8")).get("models", []) if m.get("name")]
    except Exception:
        running = []
    for name in running:
        subprocess.run([exe, "stop", name], check=False, capture_output=True, timeout=15)
    if running:
        time.sleep(1.5)


def _ollama_json(prompt: str, *, model: str = "ministral-3:8b", max_tokens: int = 1200, keep_alive: int | str = "5m") -> dict[str, Any]:
    if os.environ.get("ECHOTALES_LLM_MODE") == "stub":
        return {}
    for use_format in (True, False):
        body: dict[str, Any] = {
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "stream": False,
            "think": False,
            "keep_alive": keep_alive,
            "options": {"temperature": 0.1, "seed": 0, "num_ctx": 8192, "num_predict": max_tokens},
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
    narrative_layer: str = "present"
    epoch_override: str | None = None
    setting_anchor: str = ""
    caption_summary: str = ""
    forbidden_qa_props: list[str] = field(default_factory=list)
    # Facts the chapter text has stated by this panel's beat (world_state.state_at); empty = no tracker run.
    canon_facts: str = ""
    # Head nouns of props the viewpoint has not perceived by this panel (prop_ledger); stripped from the prompt.
    hidden_props: list[str] = field(default_factory=list)
    # Outfit ledger (OutfitLedger): which outfit the subject wears and its one canonical costume string.
    outfit_id: str = ""
    costume: str = ""


_GARMENT_RE = re.compile(
    r"shirt|coat|robe|dress|gown|trouser|pants|boot|shoe|hat|cap|cloak|cape|uniform|jacket|vest|scarf|skirt|tunic|"
    r"cravat|tie|sash|belt|glove|apron|armor|armour|kimono|hanfu|suit|sweater|hoodie|jeans|collar|sleeve|mask|veil",
    re.I,
)


def ground_phrase(phrase: str, corpus: str, default: str, *, forbidden: Iterable[str] = ()) -> str:
    """Keep only comma-separated items whose content words occur in the chapter text.

    Why: m9 LotM drew an embroidered dragon robe in 7 of 8 panels because the world bible LLM guessed
    "embroidered dragon robe" from genre alone; nothing in chapter 1 supports it. An item survives only if some
    4+ letter word in it (matched by a 5-letter stem) appears in the prose, and it is not a figurative/forbidden span.
    """
    low = corpus.lower()
    forb_word_sets = [
        {w for w in re.findall(r"[a-z]{4,}", f.lower())}
        for f in forbidden
        if f and f.strip()
    ]
    forb_word_sets = [ws for ws in forb_word_sets if ws]
    kept = []
    for item in re.split(r"[,;]", phrase):
        all_words = set(re.findall(r"[a-z]{4,}", item.lower()))
        if any(fws <= all_words for fws in forb_word_sets):
            continue
        words = [w for w in re.findall(r"[a-z]{4,}", item.lower()) if w not in {"plain", "simple", "layered", "wide", "dark", "authentic"}]
        # The head noun (last word) must be in the prose: m12 kept "crimson velvet coat" because the moon is crimson
        # and a curtain is velvet, overriding the text's linen shirt.
        if words and words[-1][:5] in low:
            kept.append(item.strip())
    return ", ".join(kept) or default


def _spread_sample(prose: str, total: int = 2400, parts: int = 3) -> str:
    """Start, middle and end of the chapter; the first 2400 characters alone are the opening scene only (m12)."""
    if len(prose) <= total:
        return prose
    size = total // parts
    starts = [int((len(prose) - size) * i / (parts - 1)) for i in range(parts)]
    return "\n...\n".join(prose[a : a + size] for a in starts)


def _garments_only(phrase: str) -> str:
    """m13 carried "iron pot kitchenware" in the attire slot into every character prompt (a pot in 20 panels)."""
    return ", ".join(i.strip() for i in re.split(r"[,;]", phrase) if _GARMENT_RE.search(i))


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
        "- genre_label: short genre label naming the era, place and tone stated in the excerpt\n"
        "- combat_aesthetic: concrete visual combat effects (10-16 words)\n"
        "- attire_aesthetic: concrete era-authentic garments (10-16 words)\n"
        "- elder_build_default: authentic senior leader physique (8-14 words)\n"
        "- forbidden_tropes: short positive material anchor for this era's clothes and materials (6-12 words)\n"
        "- forbidden_props: JSON list of 3 to 8 single objects that do not exist in this excerpt's era and place; for any pre-modern era also list monitor, computer screen, smartphone, hologram\n"
        "- interiors: building style, materials and furniture of the rooms in this excerpt (8-14 words)\n"
        "- light_sources: the light sources the excerpt names, such as lamps, moon, fire, window (6-12 words)\n"
        "- positive_replacements: what this world shows instead of the forbidden props (8-14 words, plain positive phrasing)\n\n"
        f"Excerpt:\n{_spread_sample(sample_prose)}"
    )
    res = _ollama_json(prompt, model=model, max_tokens=600)

    def _clean(val: Any, default: str) -> str:
        s = re.sub(r"[*_`#]+", "", str(val or default)).strip()
        return " ".join(s.split()[:20]) or default

    raw_props = res.get("forbidden_props")
    if isinstance(raw_props, str):
        raw_props = re.split(r"[,;]", raw_props)
    world_props = tuple(dict.fromkeys(
        p for p in (re.sub(r"[*_`#]+", "", str(x)).strip().lower() for x in (raw_props if isinstance(raw_props, list) else []))
        if 3 <= len(p) <= 30
    ))[:8]
    figurative_forbidden = [
        str(val)
        for b in breakdowns
        for val in (
            *(_g(sp, "non_literal_vehicle", "") for sp in (_g(b, "figurative_spans", []) or [])),
            *(_g(m, "item", "") for m in (_g(b, "must_not_show", []) or [])),
        )
        if str(val).strip()
    ]
    return WorldBible(
        world_forbidden_props=world_props,
        # Grounded like attire: m14 kept an LLM-guessed "crimson veil" that the text never mentions, and every panel got red cloth on heads.
        world_prop_replacements=ground_phrase(sanitize_cfg_free_prompt(_clean(res.get("positive_replacements"), "")), sample_prose, "", forbidden=figurative_forbidden) if world_props else "",
        world_id=novel_id,
        interiors=ground_phrase(_clean(res.get("interiors"), ""), sample_prose, ""),
        light_sources=ground_phrase(_clean(res.get("light_sources"), ""), sample_prose, ""),
        genre_label=_clean(res.get("genre_label"), "dark fantasy webtoon world"),
        combat_aesthetic=_clean(res.get("combat_aesthetic"), "authentic world combat energy and stances"),
        attire_aesthetic=ground_phrase(
            _garments_only(_clean(res.get("attire_aesthetic"), "")), sample_prose, "everyday clothes of the era and place in the text", forbidden=figurative_forbidden
        ),
        elder_build_default=_clean(res.get("elder_build_default"), "lean weathered martial elder build"),
        forbidden_tropes=sanitize_cfg_free_prompt(_clean(res.get("forbidden_tropes"), "authentic world robes only")),
    )


def scene_window(breakdown: Any) -> tuple[int, int] | None:
    """Block range a scene's beats cover; None when the breakdown names no blocks."""
    def _g(obj: Any, k: str, default: Any = None) -> Any:
        return obj.get(k, default) if isinstance(obj, dict) else getattr(obj, k, default)

    spans = [(_g(b, "block_from"), _g(b, "block_to")) for b in (_g(breakdown, "beats", []) or [])]
    spans = [(a, z) for a, z in spans if isinstance(a, int) and isinstance(z, int)]
    if not spans:
        a, z = _g(breakdown, "block_from"), _g(breakdown, "block_to")
        return (a, z) if isinstance(a, int) and isinstance(z, int) else None
    return min(a for a, _ in spans), max(z for _, z in spans)


def _entity_names(eid: str, info: dict[str, Any]) -> set[str]:
    names = {str(info.get("label", "")).split("(")[0].strip().lower(), *[w for w in eid.split("_") if len(w) > 3]}
    return names | {w for lbl in list(names) for w in lbl.split() if len(w) > 3}


def _fact_is_about(fact: Any, names: set[str]) -> bool:
    subj = str(fact.subject).lower()
    return subj in names or any(w in names for w in subj.split() if len(w) > 3)


def fact_in_scope(block: int, window: tuple[int, int] | None, multi_epoch: bool) -> bool:
    """A fact reaches a character only if the text has stated it by the scene's end and it belongs to this body.

    Why: RI s3's reborn boy got the adult's "deep green robes torn to shreds" (block 5, scene 1) in 12 of 38 labelled
    defects (J_root_causes V1). A character with several bodies (census epochs > 1) only takes facts stated inside
    the scene window; a one-body character keeps facts from earlier blocks (Klein's hair stays black).
    """
    if window is None:
        return True
    lo, hi = window
    return block <= hi and (block >= lo or not multi_epoch)


def merge_fact_cues(
    traits: dict[str, dict[str, Any]], facts: list[Any], window: tuple[int, int] | None = None
) -> dict[str, dict[str, Any]]:
    """Put stated body appearance first in each character's cues, matched on any name the entity goes by.

    Why: m15's Klein came out red-haired, red-eyed and shirtless because "black hair, brown eyes, linen shirt" sat in
    world_facts under the other name of the same person (the mind that woke up in the body) while the cast cues came
    from a different epoch row. Appearance belongs to the body, thoughts to the self; the entity id of a body-swap
    row carries both names, so a fact under either name is a fact about that body. `window` (scene block range)
    scopes the facts per `fact_in_scope`; None keeps the old unscoped behaviour.
    """
    out = {k: dict(v) for k, v in traits.items()}
    for eid, info in out.items():
        names = _entity_names(eid, info)
        stated = []
        for f in facts:
            if f.kind in ("appearance", "clothing") and _fact_is_about(f, names) and f.value not in stated and fact_in_scope(f.block, window, bool(info.get("multi_epoch"))):
                stated.append(f.value)
        if stated:
            info["cues"] = [*stated, *[c for c in info.get("cues", []) if c not in stated]][:6]
    return out


def mark_multi_epoch(traits: dict[str, dict[str, Any]], breakdowns: list[Any]) -> dict[str, dict[str, Any]]:
    """Flag entities whose breakdowns name more than one epoch (reborn boy vs adult); census is often absent.

    Why: RI ch1 runs with census=None, so `extract_canon_cast_traits` cannot see that Fang Yuan has two bodies; the
    chapter's own breakdowns do (body1_adult in s1, body2_15yo in s2 and s3).
    """
    def _g(obj: Any, k: str, default: Any = None) -> Any:
        return obj.get(k, default) if isinstance(obj, dict) else getattr(obj, k, default)

    epochs: dict[str, set[str]] = {}
    for bd in breakdowns:
        for p in _g(_g(bd, "participants", {}), "named", []) or []:
            epochs.setdefault(str(_g(p, "entity_id")), set()).add(str(_g(p, "epoch", "default")))
    return {k: {**v, "multi_epoch": bool(v.get("multi_epoch")) or len(epochs.get(k, ())) > 1} for k, v in traits.items()}


def scope_facts(facts: list[Any], traits: dict[str, dict[str, Any]], window: tuple[int, int] | None) -> list[Any]:
    """Facts the planner may see for one scene: cast facts per `fact_in_scope`, world era up to the scene, the rest in-window.

    Why: the planner's "Canon facts" block took `state_at(facts, last_block)` for every subject, so scene 3 was told
    the reborn boy wears "deep green robes torn to shreds" and that a blood-stained rock is in view (J V1).
    """
    if window is None:
        return list(facts)
    lo, hi = window
    cast = [(_entity_names(eid, info), bool(info.get("multi_epoch"))) for eid, info in traits.items()]
    out = []
    for f in facts:
        if f.kind == "era_tech":
            keep = f.block <= hi
        else:
            owners = [multi for names, multi in cast if _fact_is_about(f, names)]
            keep = fact_in_scope(f.block, window, any(owners)) if owners else lo <= f.block <= hi
        if keep:
            out.append(f)
    return out


def scoped_prop_note(ledger: dict[str, Any], window: tuple[int, int] | None) -> str:
    """Prop lines for one scene: props first noticed after the scene ends are not mentioned to its planner."""
    return "\n".join(
        f"- {e.name}: first noticed at block {e.first_block}; the text only has anyone {e.max_interaction.replace('_', ' ')} it"
        for e in ledger.values()
        if window is None or e.first_block <= window[1]
    )


def _apply_epoch_traits(conn: sqlite3.Connection, novel_id: str, persona_rows: list[Any],
                        position: float, chapter: int, block: float | None, info: dict[str, Any]) -> None:
    """Read temporal persona facts when the database has the complete temporal schema."""
    from echotales.core.enums import TargetKind
    from echotales.core.epoch_traits import epoch_traits
    from echotales.core.models import DiscoursePosition
    from echotales.core.store import Store

    required = {"timeline_id", "story_from_lb", "story_from_ub", "story_to_lb", "story_to_ub",
                "learned_offset", "observer_id", "asserted_by", "truth_status", "retracted_offset",
                "evidence", "confidence"}
    columns = {row[1] for row in conn.execute("PRAGMA table_info(attribute)")}
    if not required <= columns:
        return
    # Reuse the store's canonical row-to-Attribute conversion without opening or migrating the database.
    store = Store.__new__(Store)
    store.conn = conn
    old_factory = conn.row_factory
    conn.row_factory = sqlite3.Row
    try:
        for (persona_id,) in persona_rows:
            allowed_ids = {r[0] for r in conn.execute("SELECT id FROM attribute WHERE novel_id=? AND target_id=?", (novel_id, persona_id))}
            facts = [f for f in store.get_attributes(TargetKind.PERSONA, persona_id)
                     if f.source_row_id in allowed_ids and f.key in ("age_band", "attire", "typical_attire", "outfit")]
            result = epoch_traits(facts, persona_id, position,
                                  knowledge_pos=DiscoursePosition(chapter=chapter, offset=int(block or 0)))
            for key in ("age_band", "outfit"):
                value = result[key]
                if value and value.strip().lower() not in ("unknown", "none", "n/a"):
                    info[key] = value
                    if value not in info["cues"]:
                        info["cues"].insert(0, value)
    finally:
        conn.row_factory = old_factory


def extract_canon_cast_traits(
    db_path: Path | None,
    novel_id: str,
    census: Any | None,
    breakdown: Any,
    *,
    epoch_traits: bool = False,
) -> dict[str, dict[str, Any]]:
    """Aggregate visual traits scoped to current chapter & epoch (plus isolated past-life cues for flashbacks)."""
    def _g(obj: Any, k: str, default: Any = None) -> Any:
        return obj.get(k, default) if isinstance(obj, dict) else getattr(obj, k, default)

    def _is_past_tag(tag: str) -> bool:
        low = tag.lower()
        return any(tok in low for tok in ("past", "flashback", "memory", "500", "reborn", "body1"))

    traits: dict[str, dict[str, Any]] = {}
    cur_chapter = float(_g(breakdown, "chapter", 999999) or 999999)
    named_cast = (_g(census, "named_cast", []) or []) if census else []
    census_map = {_g(c, "entity_id"): c for c in named_cast}
    parts = _g(breakdown, "participants", {})

    # 1. Seed from current scene participants, keeping epoch-scoped and past-life cues separated
    for p in _g(parts, "named", []) or []:
        eid = str(_g(p, "entity_id"))
        lbl = str(_g(p, "label"))
        cur_epoch = str(_g(p, "epoch", "default"))
        role_in_scene = str(_g(p, "role_in_scene", "") or "")
        cues = [str(c) for c in (_g(p, "appearance_cues", []) or []) if str(c).strip()]
        if role_in_scene and role_in_scene != "participant" and role_in_scene not in cues:
            cues.append(role_in_scene)
        past_cues: list[str] = []
        if eid in census_map:
            centry = census_map[eid]
            for ep in _g(centry, "epochs", []) or []:
                ep_name = str(_g(ep, "epoch", ""))
                ep_chs = [float(x) for x in (_g(ep, "chapters", []) or [])]
                # Later-chapter descriptions are used, after the present ones: RI ch1's elders are only described
                # in later chapters, and the owner wants a whole-volume reading (2026-12-04 m16c review).
                later = bool(ep_chs and min(ep_chs) > cur_chapter)
                ep_cues = [str(x) for x in (_g(ep, "appearance_cues", []) or []) if str(x).strip()]
                if _is_past_tag(ep_name):
                    for ac in ep_cues:
                        if ac not in past_cues:
                            past_cues.append(ac)
                elif ep_name == cur_epoch or not _is_past_tag(cur_epoch):
                    for ac in ep_cues:
                        if ac not in cues and (not later or len(cues) < 4):
                            cues.append(ac)
            if not cues:
                for ac in _g(centry, "appearance_cues", []) or []:
                    if ac not in cues:
                        cues.append(ac)
        traits[eid] = {
            "label": lbl,
            "epoch": cur_epoch,
            "tier": str(_g(census_map[eid], "tier", "B")) if eid in census_map else "B",
            "cues": cues[:6],
            "past_cues": past_cues[:6],
            "multi_epoch": len(_g(census_map.get(eid), "epochs", []) or []) > 1,
        }

    # 2. Enrich from read-only SQLite DB (`attribute` + `self_entity` + `self_persona_binding`) scoped strictly to <= cur_chapter
    if db_path is not None and db_path.exists():
        conn = sqlite3.connect(f"file:{db_path.resolve()}?mode=ro", uri=True)
        try:
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            has_spb = "self_persona_binding" in tables
            has_alias = "alias_binding" in tables
            se_cols = {r[1] for r in conn.execute("PRAGMA table_info(self_entity)").fetchall()}
            attr_cols = {r[1] for r in conn.execute("PRAGMA table_info(attribute)").fetchall()}
            spb_cols = {r[1] for r in conn.execute("PRAGMA table_info(self_persona_binding)").fetchall()} if has_spb else set()
            n_blocks = 0
            if "chapter" in tables and cur_chapter < 999999:
                ch_row = conn.execute(
                    "SELECT blocks_json FROM chapter WHERE novel_id=? AND number=?",
                    (novel_id, int(cur_chapter)),
                ).fetchone()
                if ch_row and ch_row[0]:
                    try:
                        n_blocks = len(json.loads(ch_row[0]))
                    except Exception:
                        n_blocks = 0

            entry_blocks: dict[str, int] = {}
            for p in _g(parts, "named", []) or []:
                eb = _g(p, "entry_block", None)
                if isinstance(eb, int):
                    entry_blocks[str(_g(p, "entity_id"))] = eb
            win = scene_window(breakdown)
            mid_block = (win[0] + win[1]) / 2.0 if win is not None else None

            _legacy_keys = ("appearance", "hair", "age", "attire", "build", "role", "rank")
            _reader_keys = (
                "age_stage", "age_estimate", "status", "gender", "hair_color", "hair_style",
                "eye_color", "skin_tone", "height_build", "typical_attire", "distinguishing_features",
                "current_condition", "age_band",
            )
            _all_keys = (*_legacy_keys, *_reader_keys)
            _key_ph = ",".join("?" * len(_all_keys))
            _stage_map = {
                "middle_aged": "middle-aged",
                "young_adult": "young adult",
                "elder": "elderly",
                "teen": "teenager",
            }
            _bad_attire = re.compile(r"^\s*(?:clothing|clothes|attire)\s+of\b", re.I)
            _possessive = re.compile(r"\b\w+['’]s\b|\bof\b", re.I)
            cert_sel = "attribute_certainty" if "attribute_certainty" in attr_cols else "''"
            prov_sel = "provenance_tag" if "provenance_tag" in attr_cols else "''"
            kind_clause = " AND kind='SELF'" if "kind" in se_cols else ""
            multi_body_eids: set[str] = set()

            for _eid, info in traits.items():
                if len(_g(census_map.get(_eid), "epochs", []) or []) > 1 and not epoch_traits:
                    continue
                raw_lbl = str(info["label"])
                cand_labels = [
                    p.split("(")[0].strip()
                    for p in (raw_lbl, *re.split(r"[/|]", raw_lbl))
                    if p.split("(")[0].strip()
                ]
                self_row = None
                for cand in dict.fromkeys(cand_labels):
                    self_row = conn.execute(
                        f"SELECT id FROM self_entity WHERE novel_id=? AND LOWER(canonical_label)=LOWER(?){kind_clause} LIMIT 1",
                        (novel_id, cand),
                    ).fetchone()
                    if self_row is not None:
                        break
                if self_row is None and has_alias:
                    for cand in dict.fromkeys(cand_labels):
                        self_row = conn.execute(
                            f"SELECT s.id FROM alias_binding a JOIN self_entity s ON s.id = a.target_id "
                            f"WHERE a.novel_id=? AND a.alias_norm=LOWER(?) AND a.target_kind='SELF' AND s.novel_id=?{kind_clause.replace('kind', 's.kind')} LIMIT 1",
                            (novel_id, cand, novel_id),
                        ).fetchone()
                        if self_row is not None:
                            break
                if self_row is None:
                    continue

                self_id = self_row[0]
                target_ids: list[str] = [self_id]
                if has_spb:
                    total_bindings = conn.execute(
                        "SELECT COUNT(*) FROM self_persona_binding WHERE self_id=?",
                        (self_id,),
                    ).fetchone()[0]
                    if total_bindings > 1:
                        multi_body_eids.add(_eid)
                    eb = entry_blocks.get(_eid)
                    blk = eb if eb is not None else mid_block
                    story_pos = (int(cur_chapter) + blk / n_blocks) if (blk is not None and n_blocks > 0) else None
                    if story_pos is not None and {"story_from_lb", "story_to_ub"} <= spb_cols:
                        p_rows = conn.execute(
                            "SELECT persona_id FROM self_persona_binding "
                            "WHERE self_id=? AND story_from_lb <= ? AND (story_to_ub IS NULL OR story_to_ub >= ?)",
                            (self_id, story_pos, story_pos),
                        ).fetchall()
                    else:
                        p_rows = []
                    matched_p_rows = p_rows
                    if not p_rows:
                        p_rows = conn.execute(
                            "SELECT persona_id FROM self_persona_binding WHERE self_id=?",
                            (self_id,),
                        ).fetchall()
                    for (pid,) in p_rows:
                        if pid not in target_ids:
                            target_ids.append(pid)
                    if epoch_traits and story_pos is not None:
                        _apply_epoch_traits(conn, novel_id, matched_p_rows, story_pos, int(cur_chapter), blk, info)

                id_ph = ",".join("?" * len(target_ids))
                attrs = conn.execute(
                    f"SELECT key, value, {cert_sel}, {prov_sel} FROM attribute "
                    f"WHERE novel_id=? AND target_id IN ({id_ph}) "
                    "AND learned_chapter <= ? AND (retracted_chapter IS NULL OR retracted_chapter > ?) "
                    f"AND key IN ({_key_ph}) ORDER BY learned_chapter DESC, rowid DESC LIMIT 16",
                    (novel_id, *target_ids, int(cur_chapter), int(cur_chapter), *_all_keys),
                ).fetchall()

                # Dedup by key (latest learned row wins per key) while keeping distinct multi-value visual facts.
                seen_kv: set[tuple[str, str]] = set()
                for k, v, cert, prov in attrs:
                    if epoch_traits and (info.get("age_band") or info.get("outfit")) and k in ("age_band", "typical_attire", "attire"):
                        continue
                    val = str(v).strip()
                    low = val.lower()
                    cert_low = str(cert or "").lower()
                    prov_low = str(prov or "").lower()
                    if not val or low in ("unknown", "none", "n/a") or cert_low == "unknown":
                        continue
                    # Never invent ages: omit designed/default age_band ('adult' / 'unknown') when age is unknown.
                    if k == "age_band" and (low in ("adult", "unknown") or cert_low == "designed" or prov_low == "designed"):
                        continue
                    if (k, low) in seen_kv:
                        continue
                    seen_kv.add((k, low))

                    if k == "age":
                        info.setdefault("age", val)
                        fact = f"{val} years old" if val.isdigit() else f"age {val}"
                    elif k in ("age_stage", "age_band"):
                        norm_stage = _stage_map.get(low, low)
                        info.setdefault("age", low)
                        fact = norm_stage
                    elif k == "age_estimate":
                        info.setdefault("age", val)
                        fact = f"age {val}"
                    elif k == "status":
                        fact = f"{val} status"
                    elif k == "gender":
                        fact = low
                    elif k == "hair_color":
                        fact = val if "hair" in low else f"{val} hair"
                    elif k == "skin_tone":
                        fact = val if ("skin" in low or "complexion" in low) else f"{val} skin"
                    elif k == "eye_color":
                        fact = val if "eye" in low else f"{val} eyes"
                    elif k == "typical_attire":
                        if _bad_attire.search(val) or _possessive.search(val):
                            continue
                        fact = val
                    elif k in ("hair_style", "height_build", "current_condition", "distinguishing_features"):
                        fact = val
                    else:
                        fact = f"{k}: {val}"

                    if fact and not any(fact.lower() == str(c).lower() for c in info["cues"]):
                        info["cues"].append(fact)

            # 2b. Read-only `span` prose fallback for invariant physical traits (hair/face/build) missing from `attribute`
            has_span = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='span'").fetchone() is not None
            if has_span:
                _phys_re = re.compile(r"\b(?:hair|beard|face|pockmark|horse-faced|wrinkle|hunched|short|tall|white|red|grey|scar|old man|old woman|boy|man|woman)\b", re.I)
                for _eid, info in traits.items():
                    if len(info["cues"]) >= 3 or _eid in multi_body_eids or len(_g(census_map.get(_eid), "epochs", []) or []) > 1:
                        continue
                    lbl = str(info["label"]).split("(")[0].strip()
                    if len(lbl) < 3:
                        continue
                    span_rows = conn.execute(
                        "SELECT text FROM span WHERE novel_id=? AND text LIKE ? "
                        "AND (text LIKE '%hair%' OR text LIKE '%beard%' OR text LIKE '%face%' OR text LIKE '%hunched%' OR text LIKE '%pockmark%' OR text LIKE '%wrinkle%') "
                        "ORDER BY CASE WHEN chapter <= ? THEN 0 ELSE 1 END, chapter LIMIT 4",
                        (novel_id, f"%{lbl}%", int(cur_chapter)),
                    ).fetchall()
                    for (stxt,) in span_rows:
                        for sent in re.split(r"(?<=[.!?])\s+", str(stxt)):
                            if lbl.lower() in sent.lower() and _phys_re.search(sent):
                                snippet = " ".join(sent.strip().split()[:18])
                                if snippet and snippet not in info["cues"]:
                                    info["cues"].append(snippet)
                                if len(info["cues"]) >= 4:
                                    break
                        if len(info["cues"]) >= 4:
                            break
        finally:
            conn.close()

    # 3. Include groups with their attire/composition cues
    for g in _g(parts, "groups", []) or []:
        gid = str(_g(g, "group_id"))
        entry: dict[str, Any] = {
            "label": str(_g(g, "label")),
            "tier": "crowd",
            "cues": [str(_g(g, "composition", "")), *(_g(g, "attire_cues", []) or []), *(_g(g, "moods", []) or [])][:6],
        }
        if crowd_variety.crowd_variety_enabled():
            cnt = _g(g, "count", None)
            if cnt is not None:
                entry["count"] = int(cnt)
            entry["attire_cues"] = [str(x).strip() for x in (_g(g, "attire_cues", []) or []) if str(x).strip()]
            entry["moods"] = [str(x).strip() for x in (_g(g, "moods", []) or []) if str(x).strip()]
            comp = str(_g(g, "composition", "") or "").strip()
            if comp:
                entry["composition"] = comp
        traits[f"GROUP:{gid}"] = entry
    return traits


def _planner_result(sc_id: str, prompt: str, model: str) -> dict[str, Any]:
    """Planner call with an experiment seam: ECHOTALES_PLAN_DUMP writes the exact prompt, ECHOTALES_PLAN_FROM reads
    a ready plan (<sc_id>.json) so another model's directions can be rendered through the same pipeline."""
    import json as _json
    import os

    dump, src = os.environ.get("ECHOTALES_PLAN_DUMP"), os.environ.get("ECHOTALES_PLAN_FROM")
    if dump:
        Path(dump).mkdir(parents=True, exist_ok=True)
        (Path(dump) / f"{sc_id}.prompt.txt").write_text(prompt, encoding="utf-8")
        if os.environ.get("ECHOTALES_PLAN_DUMP_ONLY"):
            return {"panels": []}
    if src and (Path(src) / f"{sc_id}.json").exists():
        return _json.loads((Path(src) / f"{sc_id}.json").read_text(encoding="utf-8"))
    return _ollama_json(prompt, model=model, max_tokens=3600, keep_alive=0)


def plan_autonomous_panels(
    breakdown: Any,
    world_bible: WorldBible,
    cast_traits: dict[str, dict[str, Any]],
    scene_text: str,
    *,
    model: str = "ministral-3:8b",
    max_panels: int = 5,
    facts: list[Any] | None = None,
    already_shown: str = "",
    prop_note: str = "",
) -> list[AutoPanelSpec]:
    """Autonomously generate shot list, monotonic lighting progression, gaze, and context-driven emotions."""
    def _g(obj: Any, k: str, default: Any = None) -> Any:
        return obj.get(k, default) if isinstance(obj, dict) else getattr(obj, k, default)

    # 5 beats in 3 panels forced the planners to merge beats (RI s1, all three models); never plan fewer panels than beats.
    max_panels = max(max_panels, len(_g(breakdown, "beats", []) or []))
    beats_txt = "\n".join(
        f"- Beat {_g(b, 'beat_index')} [layer={_g(b, 'narrative_layer', 'present')}] "
        f"(blocks {_g(b, 'block_from')}..{_g(b, 'block_to')}): {_g(b, 'summary')}"
        + (f" (epoch_overrides={_g(b, 'epoch_overrides')})" if _g(b, "epoch_overrides") else "")
        for b in (_g(breakdown, "beats", []) or [])
    )
    cast_txt = "\n".join(f"- {k} ({v['label']}): {', '.join(v['cues'])}" for k, v in cast_traits.items())
    forbid_txt = ", ".join(str(_g(m, "item", "")) for m in (_g(breakdown, "must_not_show", []) or [])) or "none"
    implied = [i for i in (_g(breakdown, "implied_facts", []) or []) if _g(i, "keep_implied", "")]
    implied_txt = "; ".join(
        f"clues {', '.join(_g(i, 'clues', []) or [])} point to {_g(i, 'conclusion', '')}: draw {_g(i, 'show_instead', '') or 'the clues'}, "
        f"leave {_g(i, 'keep_implied', '')} undrawn"
        for i in implied
    )
    t_spec = _g(breakdown, "time", {})
    l_spec = _g(breakdown, "location", {})
    loc_name = str(_g(l_spec, "name", "") or "")
    loc_details = ", ".join(str(x) for x in (_g(l_spec, "visual_details", []) or [])[:5])
    sc_id = str(_g(breakdown, "scene_id", "scene"))
    facts = scope_facts(facts, cast_traits, scene_window(breakdown)) if facts else facts

    prompt = (
        f"You are an expert webtoon director adapting `{sc_id}` ({world_bible.genre_label}).\n"
        f"Time: {_g(t_spec, 'story_time', '')} ({_g(t_spec, 'time_of_day', '')}) | Primary Setting: {loc_name} ({loc_details}; {_g(l_spec, 'lighting_weather', '')})\n"
        + (f"World interiors: {world_bible.interiors} | Light sources: {world_bible.light_sources}\n" if world_bible.interiors or world_bible.light_sources else "")
        + f"World Attire (era garments only, no character's own clothes): {re.sub(rf'\b{_COLOUR}\b\s*', '', world_bible.attire_aesthetic, flags=re.I).strip(' ,')} | {' | Combat: ' + world_bible.combat_aesthetic if re.search(r'fight|strike|sword|battle|attack|blade|punch|shoot|fired|stab', scene_text, re.I) else ''}"
        f"{' | Elder build: ' + world_bible.elder_build_default if re.search(r'elder|old man|old woman|senior', cast_txt, re.I) else ''}\n"
        f"Cast & Groups (use exact canon traits ONLY; write plain English prose, NEVER Python lists, NEVER colons like 'character:', NEVER arrows):\n{cast_txt}\n\n"
        + (f"Already drawn in earlier scenes (do NOT redraw these moments; move the story forward):\n{already_shown}\n\n" if already_shown else "")
        + (f"Implied by the text (draw only the visible clues; the event itself stays implied): {implied_txt}\n\n" if implied_txt else "")
        + (f"Props and how far the text lets anyone interact with them (never draw a stronger interaction):\n{prop_note}\n\n" if prop_note else "")
        + f"Beats:\n{beats_txt}\n\n"
        f"Must NOT show (keep as QA forbidden list, NEVER write negative phrases in prompts): {forbid_txt}\n\n"
        f"Scene Excerpt:\n{scene_text[:4500]}\n\n"
        f"Plan {max(3, max_panels - 1)} to {max_panels} sequential dramatic panels covering EVERY beat chronologically with smooth visual continuity so a reader can follow the story without gaps.\n"
        "Strict rules:\n"
        "- Write PURE single-frame visual descriptions ONLY (NEVER split-panel/two-panel/montage layouts, NEVER speech bubbles, NEVER text boxes, NEVER quoted dialogue).\n"
        "- Relationships must read from the staging: when one side opposes another, the opposing group stands apart, faces the subject and shows hostility (weapons ready, encircling, sneering); the subject is isolated at the centre or edge, never lined up beside them as their leader. Give each group its own clothing from its own cues.\n"
        "- Ground `setting_anchor` explicitly in every panel: present panels MUST stay in the Primary Setting (e.g. subway train car vs dormitory vs ancestral hall), while brief memory/flashback panels use their own past setting and `narrative_layer: 'memory'|'past'`.\n"
        "- Name the enclosing space explicitly in every setting_anchor and choreography (e.g. inside a moving subway car, under a covered hall roof, sheltered indoors with dry wooden floors) phrased positively in outputs.\n"
        "- For transmigration/body-swap vs regression, depict the exact current body/clothes/wounds from the prose.\n"
        "- Assign repeated-setting panels the SAME `location_group` (`is_location_master: true` on the first panel, `false` on follow-ups).\n"
        "- Any small creature named in the excerpt keeps a real-world size phrase (thumb-sized, palm-sized, toddler-sized); invisible inner spaces are not drawn.\n"
        "- Use ONLY characters, clothes and objects named in the Scene Excerpt or cast list; invent no extra people, and dress the body exactly as the prose states (for example a plain linen shirt stays a linen shirt).\n"
        "- Paper, notebooks and books show only blank or softly blurred pages, so no readable writing is drawn.\n"
        "- Everything in frame must belong to the world's era; show no screens, monitors, electric devices or modern interfaces unless the excerpt names them.\n"
        + (
            "- CINEMATIC MODE: use wide frames (aspect_w 1024, aspect_h 576 to 640) for rooms and establishing shots; at least half the panels are extreme close-ups of a hand, one eye, a wound, an object or a mirror reflection, or a face half in shadow, framed like a film still.\n"
            if world_bible.cinematic else ""
        )
        + "- Include a concise 1-sentence `caption_summary` (story narration for the PDF gutter OUTSIDE the art, never inside the art prompt).\n"
        "Output ONLY JSON: {\"panels\": [{\"panel_id\": str, \"beat_index\": int, \"narrative_layer\": \"present\"|\"memory\"|\"past\", \"epoch_override\": str|null, "
        "\"setting_anchor\": str, \"caption_summary\": str, \"shot_framing\": str, \"time_grade\": str, \"subject_ref\": str, \"subject_action_and_emotion\": str, \"gaze_direction\": str, \"choreography\": str, "
        "\"aspect_w\": int, \"aspect_h\": int, \"location_group\": str|null, \"is_location_master\": bool, \"is_extreme_closeup\": bool, \"forbidden_qa_props\": [str]}]}"
    )
    beat_block_to = {int(_g(b, "beat_index", 0) or 0): int(_g(b, "block_to", 0) or 0) for b in (_g(breakdown, "beats", []) or [])}
    if facts:
        from scripts.ceiling.world_state import render_state_for_prompt, state_at

        last_block = max(beat_block_to.values(), default=0)
        known = render_state_for_prompt(state_at(facts, last_block), list(state_at(facts, last_block))[:14])
        prompt += (
            "\n\nCanon facts stated in the text (the ONLY source for looks, clothes, objects and era; add nothing else). "
            "Show every named key object when it is in view, keep each character's clothes and hair identical in every "
            "panel, and draw a remembered or imagined event as an insert of the remembered object, never as new people:\n"
            f"{known}\n"
        )
    res = _planner_result(sc_id, prompt, model)
    from scripts.ceiling.short_scene_prompt import resolve_subject_ref

    out: list[AutoPanelSpec] = []
    for i, raw in enumerate(res.get("panels", [])[:max_panels], 1):
        w = max(640, min(1024, (int(raw.get("aspect_w", 768)) // 16) * 16))
        h = max(576, min(1152, (int(raw.get("aspect_h", 960)) // 16) * 16))
        raw_ref = str(raw.get("subject_ref") or "none")
        out.append(AutoPanelSpec(
            panel_id=str(raw.get("panel_id") or f"{sc_id}_p{i:02d}"),
            beat_index=int(raw.get("beat_index", i)),
            shot_framing=str(raw.get("shot_framing") or "Medium dramatic webtoon shot"),
            time_grade=str(raw.get("time_grade") or _g(l_spec, "lighting_weather", "") or "Balanced atmospheric lighting"),
            subject_ref=resolve_subject_ref(raw_ref, cast_traits),
            subject_action_and_emotion=str(raw.get("subject_action_and_emotion") or "focused intensity"),
            gaze_direction=str(raw.get("gaze_direction") or "looking forward"),
            choreography=str(raw.get("choreography") or ""),
            aspect_w=w,
            aspect_h=h,
            location_group=raw.get("location_group"),
            is_location_master=bool(raw.get("is_location_master", False)),
            is_extreme_closeup=bool(raw.get("is_extreme_closeup", False)),
            narrative_layer=str(raw.get("narrative_layer") or "present"),
            epoch_override=str(raw["epoch_override"]) if raw.get("epoch_override") else None,
            setting_anchor=str(raw.get("setting_anchor") or loc_name),
            caption_summary=str(raw.get("caption_summary") or ""),
            forbidden_qa_props=[str(x) for x in raw.get("forbidden_qa_props", []) if str(x).strip()],
            canon_facts=_panel_canon_facts(facts, beat_block_to.get(int(raw.get("beat_index", i)), 0)),
        ))
    return apply_scene_lighting_curve(out, breakdown)


def _panel_canon_facts(facts: list[Any] | None, block: int) -> str:
    """Facts established up to `block`, as one line each; the per-panel allow-list for invented-trait scrubbing."""
    if not facts:
        return ""
    from scripts.ceiling.world_state import render_state_for_prompt, state_at

    st = state_at(facts, block)
    return render_state_for_prompt(st, list(st))


def apply_scene_lighting_curve(panels: list[AutoPanelSpec], breakdown: Any) -> list[AutoPanelSpec]:
    """Replace free-form per-panel time_grade with one monotonic scene lighting curve; keep flashback grades."""
    if not panels:
        return panels

    def _g(obj: Any, k: str, default: Any = None) -> Any:
        return obj.get(k, default) if isinstance(obj, dict) else getattr(obj, k, default)

    t_spec = _g(breakdown, "time", {})
    l_spec = _g(breakdown, "location", {})
    bd_layer = str(_g(breakdown, "narrative_layer", "present") or "present").lower()

    def _is_flashback(pnl: AutoPanelSpec) -> bool:
        return (
            pnl.narrative_layer in ("memory", "dream")
            or (pnl.narrative_layer == "past" and bd_layer != "past")
            or bool(pnl.epoch_override)
        )

    active = [pnl for pnl in panels if not _is_flashback(pnl)]
    curve = build_scene_lighting_curve(
        str(_g(t_spec, "time_of_day", "") or ""),
        str(_g(l_spec, "lighting_weather", "") or ""),
        len(active),
    )
    c_idx = 0
    for pnl in panels:
        if _is_flashback(pnl):
            if "memory" not in pnl.time_grade.lower():
                base = pnl.time_grade.strip()
                pnl.time_grade = (
                    f"Muted desaturated flashback memory lighting, {base}"
                    if base
                    else "Muted desaturated flashback memory lighting"
                )
        else:
            pnl.time_grade = curve[c_idx]
            c_idx += 1
    return panels


_QUOTED_TEXT_RE = re.compile(r'["“”][^"“”]{1,80}["“”]')
_META_TAG_RE = re.compile(r"\b(?:[a-z][a-z0-9_]{2,24}|character|direction|gaze|action|emotion|speaker|subject)\s*:\s*", re.I)
_SPLIT_PANEL_RE = re.compile(r"\b(?:split[- ]?panel|two[- ]?panel|multi[- ]?panel|comic[- ]?strip|montage|panel\s*\d+)\b", re.I)


def _clean_prompt_fragment(text: str, forbidden_items: tuple[str, ...] = ()) -> str:
    """Strip quotes, list brackets, arrow notation, split-panel cues, and forbidden items."""
    s = _QUOTED_TEXT_RE.sub("", text)
    s = _META_TAG_RE.sub("", s)
    s = _SPLIT_PANEL_RE.sub("", s)
    s = re.sub(r"[\[\]{}]+", "", s)
    s = s.replace("->", " toward ").replace("→", " toward ")
    if forbidden_items:
        clauses = [c.strip() for c in re.split(r"(?<=[,;])\s*", s)]
        kept = [
            c for c in clauses
            if c and not any(len(fb) >= 4 and fb.lower() in c.lower() for fb in forbidden_items)
        ]
        s = " ".join(kept)
    return re.sub(r"\s{2,}", " ", s).strip()


def _resolve_world_spec_key(
    panel: AutoPanelSpec,
    c_info: dict[str, Any],
    spec_key_map: dict[str, str] | None,
) -> str | None:
    """Resolve panel subject_ref (with epoch override) to a WORLD_CHARACTER_SPECS key if mapped."""
    ep_key = panel.epoch_override or str(c_info.get("epoch") or "")
    epoch_ref = f"{panel.subject_ref}__{ep_key}" if ep_key else ""
    if spec_key_map:
        for cand in (epoch_ref, panel.subject_ref):
            mapped = spec_key_map.get(cand)
            if mapped and mapped in WORLD_CHARACTER_SPECS:
                return mapped
    if panel.subject_ref in WORLD_CHARACTER_SPECS:
        return panel.subject_ref
    return None


# Appearance claims the planner LLM invents beyond the canon cues: LotM m6 gave Klein a glowing red eye (prose only
# says his vision is tinted crimson), a beard and grey hair (2026-12-04). A claim survives only if a canon cue says it.
_INVENTED_TRAIT_RE = re.compile(
    r"[^,.;]*\b(?:glowing|glowing[- ]red|luminous|beard(?:ed)?|goatee|mustache|moustache|stubble|"
    r"(?:gr[ae]y(?:ing)?|white|silver|blond[e]?|golden|red|blue|long)[- ]?(?:hair(?:ed)?)|silver[- ]haired|bald|eye ?patch|scarred eye|red eyes?)\b[^,.;]*[,.;]?",
    re.I,
)


def _scrub_invented_traits(text: str, canon_cues: str) -> str:
    """Drop clauses asserting a look the canon cues never state (hair, facial hair, eye glow)."""
    canon = canon_cues.lower()

    def _keep(m: re.Match[str]) -> str:
        clause = m.group(0)
        hits = re.findall(r"beard|goatee|mustache|moustache|stubble|gr[ae]y|white|silver|blond|golden|long|bald|glow|luminous|red eye|eye ?patch", clause, re.I)
        return clause if any(h.lower() in canon for h in hits) else ""

    return re.sub(r"\s{2,}", " ", _INVENTED_TRAIT_RE.sub(_keep, text)).strip()


def _novel_clauses(text: str, already: str) -> str:
    """Drop comma clauses the style lead already says; "crimson moonlight" in both put a moon in 26 of 30 panels."""
    low = already.lower()
    keep = [c.strip() for c in re.split(r"[,;]", text) if c.strip() and not all(w[:5] in low for w in re.findall(r"[a-z]{4,}", c.lower()))]
    return ", ".join(keep)


_DARK_SETTING = "total darkness seen from behind closed eyes"
_DARK_SCENE = "near-total blackness with faint blurred shapes and one dim smudge of light"


def apply_prop_ledger(
    panels: list[AutoPanelSpec],
    breakdown: Any,
    ledger: dict[str, Any],
    perception_block: int | None = None,
) -> list[AutoPanelSpec]:
    """Stage panels in the order the viewpoint discovers things, and cap what anyone does with a prop.

    m15: the moon (revealed at block 26) was in every panel and Klein aimed a revolver he only looks at. A beat
    that ends before the first perception is felt, not seen, so it becomes one darkness panel (not five).
    """
    from scripts.ceiling.prop_ledger import cap_pose, hidden_at

    def _g(obj: Any, k: str, default: Any = None) -> Any:
        return obj.get(k, default) if isinstance(obj, dict) else getattr(obj, k, default)

    beat_to = {int(_g(b, "beat_index", 0) or 0): int(_g(b, "block_to", 0) or 0) for b in (_g(breakdown, "beats", []) or [])}
    out: list[AutoPanelSpec] = []
    dark_beats: set[int] = set()
    for p in panels:
        block = beat_to.get(p.beat_index, 0)
        if perception_block is not None and block < perception_block:
            if p.beat_index in dark_beats:
                continue
            dark_beats.add(p.beat_index)
            p = replace(
                p, shot_framing="Extreme close-up", setting_anchor=_DARK_SETTING, choreography=_DARK_SCENE,
                subject_ref="none", subject_action_and_emotion="", is_extreme_closeup=True,
                hidden_props=[e.head for e in hidden_at(ledger, block)],
            )
        else:
            p = replace(
                p,
                hidden_props=[e.head for e in hidden_at(ledger, block)],
                choreography=cap_pose(p.choreography, ledger),
                subject_action_and_emotion=cap_pose(p.subject_action_and_emotion, ledger),
                shot_framing=cap_pose(p.shot_framing, ledger),
            )
        out.append(p)
    return out


def composition_key(panel: AutoPanelSpec, prop_heads: list[str]) -> tuple[str, tuple[str, ...], str]:
    """(subject, props in frame, framing class): m15 had ~15 near-identical "man at a desk with a revolver" panels."""
    blob = f"{panel.choreography} {panel.subject_action_and_emotion} {panel.setting_anchor}"
    props = tuple(sorted(h for h in prop_heads if re.search(rf"\b{re.escape(h)}s?\b", blob, re.I)))
    shot = panel.shot_framing.lower()
    framing = "close" if panel.is_extreme_closeup or "close" in shot else "wide" if re.search(r"wide|establish|long", shot) else "medium"
    return panel.subject_ref, props, framing


def over_limit(panels: list[AutoPanelSpec], seen: Counter[Any], prop_heads: list[str], limit: int = 2) -> list[AutoPanelSpec]:
    """Panels whose composition has already been used `limit` times (earlier windows count via `seen`)."""
    running: Counter[Any] = Counter(seen)
    bad: list[AutoPanelSpec] = []
    for p in panels:
        k = composition_key(p, prop_heads)
        # RI m16: with no prop in frame every Fang Yuan medium shot shared one key, so whole beats (the cliff death,
        # the mirror pool) were dropped. Repeats only matter around a prop (the m15 desk-and-revolver shot).
        if k[1] and running[k] >= limit:
            bad.append(p)
        else:
            running[k] += 1
    return bad


_COLOUR = r"(?:black|brown|dark|blond|blonde|golden|red|auburn|grey|gray|white|silver|green|blue|hazel|amber|violet|purple|pink|chestnut|jet-black)"
_IDENTITY_RE = re.compile(rf"\b(?:{_COLOUR}[- ]haired|{_COLOUR} hair|{_COLOUR}[- ]eyed|{_COLOUR} eyes)\b", re.I)


def identity_anchor(cues: str) -> str:
    """Stated hair and eye colour as one clause, so scene light colour has nothing to attach to.

    m15 Klein came out red-haired and red-eyed in several panels because "crimson" sat in the same sentence as his
    description; his text colouring (black hair, brown eyes) is restated on its own after the lighting.
    """
    found = list(dict.fromkeys(m.group(0).strip().lower() for m in _IDENTITY_RE.finditer(cues)))
    return ", ".join(found[:3])


def extra_faces(panel: AutoPanelSpec, n_faces: int) -> bool:
    """A single-character panel with 2+ faces is a duplicated or invented person (m15 drew a red-haired girl beside Klein)."""
    return not panel.subject_ref.startswith("GROUP:") and n_faces >= 2


_CONTINUOUS_RELATIONS = ("simultaneous", "continu", "same", "immediate", "direct", "unbroken")


def outfit_may_change(breakdown: Any) -> bool:
    """True when the breakdown records a time or scene change from the previous scene (not a continuation).

    Why: without this the costume was re-derived per panel from whatever clothing words the planner or facts
    offered, so one character wore the green robe, a tunic and a gown inside a single scene (J_root_causes V1).
    """
    t = breakdown.get("time", {}) if isinstance(breakdown, dict) else getattr(breakdown, "time", {}) or {}
    rel = str((t.get("relation_to_previous") if isinstance(t, dict) else getattr(t, "relation_to_previous", "")) or "").lower()
    return bool(rel) and not any(w in rel for w in _CONTINUOUS_RELATIONS)


@dataclass
class OutfitLedger:
    """One canonical costume string per (character, epoch), reused verbatim until the text records a change."""

    outfits: dict[tuple[str, str], list[dict[str, str]]] = field(default_factory=dict)

    def assign(self, eid: str, epoch: str, scene_id: str, may_change: bool, clothing: list[str]) -> tuple[str, str]:
        history = self.outfits.setdefault((eid, epoch), [])
        costume = "; ".join(clothing[-2:])
        if not history:
            history.append({"id": f"{eid}/{epoch}/o1", "costume": costume, "scene": scene_id})
        else:
            cur = history[-1]
            if cur["scene"] != scene_id and may_change and costume and costume != cur["costume"] and cur["costume"]:
                history.append({"id": f"{eid}/{epoch}/o{len(history) + 1}", "costume": costume, "scene": scene_id})
            else:
                cur["scene"] = scene_id
                cur["costume"] = cur["costume"] or costume
        return history[-1]["id"], history[-1]["costume"]


def outfit_ledger_enabled() -> bool:
    """ECHOTALES_OUTFIT_LEDGER=0 switches the ledger off so Step 2a can A/B it alone; default on (HANDOFF 5)."""
    return os.environ.get("ECHOTALES_OUTFIT_LEDGER", "1").strip().lower() not in ("0", "false", "off", "no")


def apply_outfits(
    panels: list[AutoPanelSpec],
    traits: dict[str, dict[str, Any]],
    ledger: OutfitLedger,
    breakdown: Any,
    facts: list[Any],
) -> list[AutoPanelSpec]:
    """Stamp every panel with its subject's outfit id and canonical costume (scoped clothing facts, else a garment cue)."""
    if not outfit_ledger_enabled():
        return panels
    window = scene_window(breakdown)
    scene_id = str(breakdown.get("scene_id", "") if isinstance(breakdown, dict) else getattr(breakdown, "scene_id", ""))
    may_change = outfit_may_change(breakdown)
    out = []
    for p in panels:
        info = traits.get(p.subject_ref)
        if not info:
            out.append(p)
            continue
        names = _entity_names(p.subject_ref, info)
        stated = [f for f in facts if f.kind == "clothing" and _fact_is_about(f, names)
                  and fact_in_scope(f.block, window, bool(info.get("multi_epoch")))]
        clothing = list(dict.fromkeys(f.value for f in sorted(stated, key=lambda f: f.block)))
        if not clothing:
            clothing = [c for c in info.get("cues", []) if _GARMENT_RE.search(str(c))][:1]
        oid, costume = ledger.assign(p.subject_ref, str(info.get("epoch", "default")), scene_id, may_change, [str(c) for c in clothing])
        out.append(replace(p, outfit_id=oid, costume=costume))
    return out


def _crowd_group_count(info: dict[str, Any]) -> int:
    raw = info.get("count")
    if isinstance(raw, int) and raw > 0:
        return raw
    blob = " ".join(str(x) for x in [info.get("label", ""), *(info.get("cues") or [])])
    m = re.search(r"\b(\d+)\b", blob)
    return int(m.group(1)) if m else 3


_CLOSE_SHOT_RE = re.compile(r"\b(?:ecu|mcu|cu|close(?:[\s-]*up)?|closeup|inset|eyes?)\b", re.I)
_SINGLE_MEMBER_RE = re.compile(r"\b(?:a\s+single|one)\b", re.I)


def _is_close_shot(panel: AutoPanelSpec) -> bool:
    """Return True for CU/ECU/MCU/inset/eyes shots using existing shot-scale fields."""
    return bool(panel.is_extreme_closeup or _CLOSE_SHOT_RE.search(panel.shot_framing or ""))


def _is_single_crowd_member(panel: AutoPanelSpec) -> bool:
    """Return True when a crowd/group subject is framed as a close shot or explicitly singular."""
    if _is_close_shot(panel):
        return True
    beat_text = f"{panel.shot_framing or ''} {panel.subject_action_and_emotion or ''}"
    return bool(_SINGLE_MEMBER_RE.search(beat_text))


def _group_attire_and_moods(g_info: dict[str, Any], named_cues: list[str]) -> tuple[list[str], list[str]]:
    """Extract group attire and mood cues, excluding composition sentences and named-cast cues."""
    if "attire_cues" in g_info or "moods" in g_info:
        attire = [str(x).strip() for x in (g_info.get("attire_cues") or []) if str(x).strip()]
        moods = [str(x).strip() for x in (g_info.get("moods") or []) if str(x).strip()]
    else:
        comp = str(g_info.get("composition") or "").strip().lower()
        raw = [str(x).strip() for x in (g_info.get("cues") or []) if str(x).strip() and str(x).strip().lower() != comp]
        attire = [x for x in raw if _GARMENT_RE.search(x)]
        moods = [x for x in raw if x not in attire]
    return (
        crowd_variety.filter_named_cues(attire, named_cues),
        crowd_variety.filter_named_cues(moods, named_cues),
    )


def _build_crowd_clause(
    panel: AutoPanelSpec,
    cast_traits: dict[str, dict[str, Any]],
    c_info: dict[str, Any],
    context_text: str,
) -> str:
    """Render crowd roster for crowd subjects, or at most one short background clause for wide named-subject shots."""
    del context_text  # Composition/setting text already places background figures and must not leak lead attire.
    is_crowd_subject = panel.subject_ref.startswith("GROUP:") or c_info.get("tier") == "crowd"

    named_cues: list[str] = []
    locked_looks: dict[str, dict[str, str]] = {}
    for k, v in cast_traits.items():
        if k.startswith("GROUP:") or v.get("tier") == "crowd":
            continue
        cues = [str(c).strip() for c in (*(v.get("cues") or ()), *(v.get("past_cues") or ())) if str(c).strip()]
        if cues:
            named_cues.extend(cues)
            locked_looks[k] = {"hair": ", ".join(cues)}
    if panel.costume and panel.costume.strip():
        named_cues.append(panel.costume.strip())

    if not is_crowd_subject:
        if _is_close_shot(panel):
            return ""
        targets = [(k, v) for k, v in cast_traits.items() if k.startswith("GROUP:") or v.get("tier") == "crowd"]
        if not targets:
            return ""
        _gid, g_info = targets[0]
        noun = str(g_info.get("group_noun") or g_info.get("label") or "crowd").strip()
        attire, _moods = _group_attire_and_moods(g_info, named_cues)
        return crowd_variety.render_background_clause(noun, attire_cues=attire)

    noun = str(c_info.get("group_noun") or c_info.get("label") or "crowd").strip()
    count = 1 if _is_single_crowd_member(panel) else _crowd_group_count(c_info)
    members = crowd_variety.describe_crowd_members(
        noun,
        count,
        seed=panel.beat_index,
        locked_looks=locked_looks or None,
    )
    attire, moods = _group_attire_and_moods(c_info, named_cues)
    return crowd_variety.render_crowd_clause(members, group_cues=[*attire, *moods])


def _clean_replan_part(text: str, *, scrub_realism: bool) -> str:
    cleaned = sanitize_cfg_free_prompt(
        re.sub(r"\bliquor worm\b", "tiny thumb-sized round pearl-white Liquor worm grub", text, flags=re.I)
    )
    return style_lock.scrub_realism_terms(cleaned) if scrub_realism else cleaned


def compile_autonomous_prompt(
    panel: AutoPanelSpec,
    world_bible: WorldBible,
    cast_traits: dict[str, dict[str, Any]],
    *,
    forbidden_items: tuple[str, ...] = (),
    spec_key_map: dict[str, str] | None = None,
    body_state_ledger: body_state.BodyStateLedger | None = None,
    negative_out: list[str] | None = None,
) -> str:
    """Assemble CFG-free Z-Image prompt following drama ordering with zero negative-token or metadata leaks."""
    c_info = cast_traits.get(panel.subject_ref, {})
    c_label = c_info.get("label") or panel.subject_ref
    is_past = panel.narrative_layer in ("past", "memory", "dream") or bool(panel.epoch_override)
    raw_cues = (c_info.get("past_cues") or c_info.get("cues", [])) if is_past else c_info.get("cues", [])
    all_fb = tuple(dict.fromkeys([*forbidden_items, *panel.forbidden_qa_props, *world_bible.world_forbidden_props]))
    if panel.costume and not is_past:
        # the ledger's canonical costume goes in verbatim and replaces any other garment cue, so the outfit cannot drift
        raw_cues = [panel.costume, *[c for c in raw_cues if c != panel.costume and not _GARMENT_RE.search(str(c))]]
    c_cues = _clean_prompt_fragment("; ".join(str(x) for x in raw_cues[:6]), all_fb)
    spec_key = _resolve_world_spec_key(panel, c_info, spec_key_map)
    spec_dna = ""
    if spec_key is not None:
        cspec = WORLD_CHARACTER_SPECS[spec_key]
        spec_dna = _clean_prompt_fragment(
            # attire is deliberately excluded: specs encode ch1 clothes (night tunic, bloodied robes) and
            # would be wrong in later chapters; clothing comes from the chapter's own appearance cues.
            # colons are swapped first: _META_TAG_RE otherwise eats "Yuan:" out of "version of Fang Yuan: pale ..."
            f"{cspec.face_shape}, {cspec.hair}, {cspec.facial_hair}, {cspec.build}".replace(": ", ", "),
            all_fb,
        )
    time_grade = _clean_prompt_fragment(panel.time_grade, all_fb)
    if is_past and "memory" not in time_grade.lower():
        time_grade = f"Muted desaturated flashback memory lighting, {time_grade}"
    canon_blob = f"{c_cues} {spec_dna} {panel.canon_facts}"
    setting_txt = _scrub_invented_traits(_clean_prompt_fragment(panel.setting_anchor, all_fb), canon_blob)
    choreography = _clean_prompt_fragment(panel.choreography, all_fb)
    action_txt = _scrub_invented_traits(_clean_prompt_fragment(panel.subject_action_and_emotion, all_fb), canon_blob)
    choreography = _scrub_invented_traits(choreography, canon_blob)
    shot_txt = _scrub_invented_traits(_clean_prompt_fragment(panel.shot_framing, all_fb), canon_blob)
    setting_txt, choreography, action_txt = (strip_hidden(x, panel.hidden_props) for x in (setting_txt, choreography, action_txt))
    # RI m16c: the bible's "Deep green frayed robes" (Fang Yuan's ch1 robe) was appended to every panel, so elders,
    # clan heads and extras all came out in green. The bible only supplies material/era feel, never a colour, and
    # only to a subject whose own cues name no garment.
    own_garment = bool(re.search(r"\b(?:robe|tunic|armou?r|gown|dress|jacket|coat|shirt|cloak|uniform|garb|attire|clothes|clad|wearing|wears)\b", c_cues, re.I))
    era_attire = "" if own_garment else re.sub(rf"\b{_COLOUR}\b\s*", "", world_bible.attire_aesthetic, flags=re.I).strip(" ,")
    subject_prefix = f"{spec_dna}, " if spec_dna else ""
    # No fallback constant: WORLD_STYLE_LEAD (Korean dark-fantasy ink) was in 30/30 K3 compiler prompts of novels that
    # are not that genre. An empty lead means "no style claim"; induced_style_lead() supplies a profile-backed one.
    style_lead = strip_hidden(world_bible.style_lead, panel.hidden_props)
    replacements = strip_hidden(world_bible.world_prop_replacements, panel.hidden_props)
    gaze_txt = _clean_prompt_fragment(panel.gaze_direction, all_fb)

    if short_scene_prompt.enabled():
        # T1: induced lead + DB identity codes + one scene-state line, instead of the hand-written lead/specs and long prompt.
        is_group = panel.subject_ref.startswith("GROUP:") or c_info.get("tier") == "crowd"
        anchor = style_lock.STYLE_LOCK_ANCHOR
        lead_txt = style_lead.strip()
        era_txt = lead_txt[len(anchor):].strip() if lead_txt.startswith(anchor) else ""
        short_prompt, short_report = short_scene_prompt.compile_short_prompt(
            style_lead=anchor if lead_txt.startswith(anchor) else lead_txt,
            era_phrase=era_txt,
            c_label=str(c_label),
            c_info=c_info,
            cues=[str(x) for x in raw_cues],
            is_group=is_group,
            costume="" if is_past else panel.costume,
            shot=shot_txt,
            action=action_txt,
            gaze=gaze_txt,
            setting=setting_txt,
            time_grade=time_grade,
            choreography=choreography,
            other_labels=[str(v.get("label", "")) for k, v in cast_traits.items() if k != panel.subject_ref and v.get("tier") != "crowd"],
        )
        if negative_out is not None:
            negative_out[:] = list(style_lock.STYLE_LOCK_NEGATIVE_TERMS)
        short_scene_prompt.LAST_REPORTS[panel.panel_id] = short_report
        return sanitize_cfg_free_prompt(short_prompt)

    use_style = style_lock.style_lock_enabled()
    use_staging = staging_spec.staging_spec_enabled()
    use_body = body_state.body_state_enabled()
    use_crowd = crowd_variety.crowd_variety_enabled()
    use_action = action_pose.action_pose_enabled()
    any_replan = use_style or use_staging or use_body or use_crowd or use_action

    if not any_replan:
        raw = (
            f"{style_lead} {shot_txt}. "
            + (f"Setting: {setting_txt}. " if setting_txt else "")
            + f"{time_grade}. "
            f"{c_label}: {subject_prefix}{c_cues + ', ' if c_cues and not is_past else ''}{action_txt}, {gaze_txt}. "
            + (f"Appearance & attire: {c_cues}{', ' + era_attire if era_attire else ''}. " if c_cues else (f"{era_attire}. " if era_attire else ""))
            + (f"Natural colouring unchanged by the coloured light: {identity_anchor(c_cues)}. " if identity_anchor(c_cues) and not is_past else "")
            + (f"{choreography}. " if choreography else "")
            # world_bible.forbidden_tropes is NOT appended: m12 put "modern medical tech, digital surveillance" there and
            # the CFG-free model drew a CRT monitor in 22 of 30 panels (a negative idea phrased positively is still drawn).
            + (f"{_novel_clauses(replacements, style_lead)}." if _novel_clauses(replacements, style_lead) else "")
        )
        raw = re.sub(r"\bliquor worm\b", "tiny thumb-sized round pearl-white Liquor worm grub", raw, flags=re.I)
        return style_lock.apply_style_lock(sanitize_cfg_free_prompt(raw))

    staging_clause = ""
    if use_staging:
        st_spec = staging_spec.extract_staging_spec({
            "subject_ref": panel.subject_ref,
            "participants": [],
            "action": f"{action_txt} {choreography} {panel.gaze_direction}",
            "setting": setting_txt,
        })
        staging_clause = staging_spec.render_staging_clause(st_spec)

    action_pose_clause = ""
    ap_negatives: list[str] = []
    if use_action:
        ap_pose = action_pose.extract_action_pose({
            "action": action_txt,
            "choreography": choreography,
            "gaze_direction": panel.gaze_direction,
        })
        action_pose_clause = str(ap_pose.get("positive_clause") or "")
        ap_negatives = [str(n) for n in (ap_pose.get("negative") or []) if n]

    body_state_clause = ""
    bs_negatives: list[str] = []
    if use_body:
        bs_text = " ".join(p for p in (action_txt, choreography, panel.canon_facts, c_cues) if p)
        if body_state_ledger is not None:
            epoch = panel.epoch_override or str(c_info.get("epoch") or "default")
            scene = panel.location_group or str(panel.beat_index)
            body_state_ledger.update_from_text(
                panel.subject_ref, epoch, scene, bs_text, age=c_info.get("age"), attire_text=c_cues
            )
            bs_terms = body_state_ledger.render_prompt_terms(panel.subject_ref, epoch, scene)
        else:
            bs_state = body_state.extract_body_state(bs_text, age=c_info.get("age"), attire_text=c_cues)
            bs_terms = body_state.render_body_state_terms(bs_state)
        body_state_clause = str(bs_terms.get("positive_clause") or "")
        bs_negatives = [str(n) for n in (bs_terms.get("negative") or []) if n]

    crowd_clause = ""
    if use_crowd:
        crowd_clause = _build_crowd_clause(panel, cast_traits, c_info, f"{action_txt} {choreography} {setting_txt}")

    neg_terms = list(
        dict.fromkeys([
            *(style_lock.STYLE_LOCK_NEGATIVE_TERMS if use_style else ()),
            *bs_negatives,
            *ap_negatives,
        ])
    )
    if negative_out is not None:
        negative_out[:] = neg_terms

    is_crowd_subject = use_crowd and (panel.subject_ref.startswith("GROUP:") or c_info.get("tier") == "crowd")
    id_cues = "" if is_crowd_subject else (c_cues if (c_cues and not is_past) else "")
    id_body = f"{subject_prefix}{id_cues}".strip(", ")
    subject_clause = f"{c_label}: {id_body}" if id_body else str(c_label)
    style_anchor = style_lock.resolve_style_anchor(world_bible.world_id, style_lead) if use_style else ""
    replan_style_lead = "" if use_style else style_lock.sanitise_style_lead(style_lead)
    novel_tail = _novel_clauses(replacements, style_anchor or replan_style_lead)
    id_anchor = identity_anchor(c_cues)

    crowd_parts = [p.strip() for p in crowd_clause.split(";") if p.strip()] if crowd_clause else []

    # Priority order for Z-Image-Turbo (512-token Qwen3 encoder; no 77-token CLIP truncation):
    # style anchor -> subject identity -> action pose -> staging -> body state -> crowd -> tail
    ordered_parts = [
        _clean_replan_part(style_anchor, scrub_realism=True) if use_style else "",
        _clean_replan_part(replan_style_lead, scrub_realism=use_style),
        _clean_replan_part(subject_clause, scrub_realism=use_style),
        _clean_replan_part(action_pose_clause, scrub_realism=use_style),
        _clean_replan_part(action_txt, scrub_realism=use_style),
        _clean_replan_part(gaze_txt, scrub_realism=use_style),
        _clean_replan_part(staging_clause, scrub_realism=use_style),
        _clean_replan_part(shot_txt, scrub_realism=use_style),
        _clean_replan_part(body_state_clause, scrub_realism=use_style),
        *[_clean_replan_part(cp, scrub_realism=use_style) for cp in crowd_parts],
        _clean_replan_part(f"Setting: {setting_txt}" if setting_txt else "", scrub_realism=use_style),
        _clean_replan_part(time_grade, scrub_realism=use_style),
        _clean_replan_part(choreography, scrub_realism=use_style),
        _clean_replan_part(era_attire, scrub_realism=use_style),
        _clean_replan_part(f"Natural colouring unchanged by the coloured light: {id_anchor}" if (id_anchor and not is_past) else "", scrub_realism=use_style),
        _clean_replan_part(novel_tail, scrub_realism=use_style),
    ]
    return ", ".join(p for p in ordered_parts if p)


def _has_hard_border_or_white_fill(path: Path) -> bool:
    """Flag panels with a uniform near-white/near-black border band (>4% of width) or mostly white background."""
    if not path.exists():
        return False
    import numpy as np
    from PIL import Image

    with Image.open(path) as im:
        arr = np.asarray(im.convert("RGB"), dtype=np.uint8)
    if arr.ndim != 3 or arr.shape[0] < 16 or arr.shape[1] < 16:
        return False
    band = max(1, int(arr.shape[1] * 0.04) + 1)
    edges = (arr[:, :band], arr[:, -band:], arr[:band, :], arr[-band:, :])
    for edge in edges:
        if float(edge.std()) <= 6.0 and (float(edge.mean()) >= 242.0 or float(edge.mean()) <= 8.0):
            return True
    white_frac = float(np.mean(np.all(arr >= 240, axis=-1)))
    return white_frac >= 0.55


_OCR_ENGINE: Any = None


def _has_baked_text(path: Path) -> bool:
    """OCR gate: minicpm-v missed 'cerebral herehrthage' stamped across a LotM panel and gibberish on paper
    (2026-12-04), so baked lettering is detected with RapidOCR (CPU, no VRAM) instead of a VLM question."""
    global _OCR_ENGINE
    if not path.exists():
        return False
    try:
        if _OCR_ENGINE is None:
            from rapidocr_onnxruntime import RapidOCR

            _OCR_ENGINE = RapidOCR()
        result, _ = _OCR_ENGINE(str(path))
    except Exception:
        return False
    return any(float(conf) >= 0.6 and len(re.sub(r"\W", "", str(txt))) >= 4 for _, txt, conf in (result or []))


_MALE_CUE_RE = re.compile(r"\b(?:man|boy|male|gentleman|uncle|grandfather|father|brother|husband|son|he|his|him)\b", re.I)
_FEMALE_CUE_RE = re.compile(r"\b(?:woman|girl|female|lady|aunt|grandmother|mother|sister|wife|daughter|she|her)\b", re.I)
_EXPLICIT_AGE_RE = re.compile(r"\b(\d{1,3})\s*(?:yo|years?\s*old|-year-old)\b", re.I)
_CREATURE_HINT_RE = re.compile(r"\b(?:liquor\s+worm|gu\s+worm|worm|gu|creature|beast)s?\b", re.I)


def induced_style_lead(profile_path: str | Path) -> str:
    """Style lead from an evidence-validated GenreProfile JSON; "" when the file is missing or fails validation.

    Why: the lead must come from the novel's own induced profile (K1), not a constant written for one genre.
    """
    path = Path(profile_path)
    if not path.is_file():
        return ""
    from scripts.diagnostic.genre_profile import GenreProfile, validate_profile
    from scripts.diagnostic.k3_lib import style_lead_from_profile

    try:
        prof = GenreProfile.model_validate_json(path.read_text(encoding="utf-8"))
    except ValueError:
        return ""
    return "" if validate_profile(prof, check_style_lead=False) else style_lead_from_profile(prof)


def build_anchor_portrait_prompt(info: dict[str, Any], style_lead: str = "") -> str:
    """Build a CFG-free 1-shot portrait prompt stating derived gender, age, and canon cues."""
    label = str(info.get("label") or "Character").strip()
    raw_cues = [str(c).strip() for c in (info.get("cues") or []) if str(c).strip()]
    blob = " ".join([label, *raw_cues])

    has_male = bool(_MALE_CUE_RE.search(blob))
    has_female = bool(_FEMALE_CUE_RE.search(blob))
    gender = "male" if (has_male and not has_female) else ("female" if (has_female and not has_male) else "")

    age = ""
    if m_age := _EXPLICIT_AGE_RE.search(blob):
        age = f"{m_age.group(1)}-year-old"
    elif re.search(r"\b(?:elderly|aged|old\s+(?:man|woman|elder)|ancient|white-bearded|gray-bearded|wrinkled)\b", blob, re.I):
        age = "elderly"
    elif re.search(r"\b(?:middle-aged|middle\s+aged)\b", blob, re.I):
        age = "middle-aged"
    elif re.search(r"\b(?:young\s+(?:man|woman|adult)|youth|teen|teenager|boy|girl|adolescent)\b", blob, re.I):
        age = "young"
    elif re.search(r"\b(?:child|kid|toddler)\b", blob, re.I):
        age = "child"
    elif re.search(r"\badult\b", blob, re.I):
        age = "adult"

    demographics = " ".join(part for part in (age, gender) if part)
    cues_txt = _clean_prompt_fragment("; ".join(raw_cues[:6]))
    parts = [
        style_lead,
        "Single-character upper-body portrait, clean neutral background, centered facing forward.",
        f"{label}, {demographics}." if demographics else f"{label}.",
    ]
    if cues_txt:
        parts.append(f"Appearance & attire: {cues_txt}.")
    return style_lock.apply_style_lock(sanitize_cfg_free_prompt(" ".join(p for p in parts if p)), anchor=style_lead)


def _derive_creature_hint(pnl: AutoPanelSpec) -> str:
    """Extract a short creature hint when panel action/choreography mentions a worm/gu/creature/beast."""
    txt = f"{pnl.subject_action_and_emotion} {pnl.choreography}"
    m = _CREATURE_HINT_RE.search(txt)
    if not m:
        return ""
    token = re.sub(r"\s+", " ", m.group(0).strip().lower())
    if "liquor" in token or "worm" in token:
        return f"thumb-sized {token}"
    return f"small {token}"


def run_autonomous_scene_render(
    breakdown: Any,
    world_bible: WorldBible,
    cast_traits: dict[str, dict[str, Any]],
    panels: list[AutoPanelSpec],
    out_dir: Path,
    *,
    picks: dict[str, str] | None = None,
    spec_key_map: dict[str, str] | None = None,
    mc_lora_path: Path | None = None,
    past_mc_lora_path: Path | None = None,
) -> list[dict[str, Any]]:
    """Fully autonomous render + ControlNet geometry lock + zero-LoRA Anchor Face Detailer + VLM QA retry."""
    from collections import Counter

    raw_dir = out_dir / "raw"
    det_dir = out_dir / "detailed"
    cn_dir = out_dir / "control"
    anchors_dir = out_dir / "anchors"
    out_dir.mkdir(parents=True, exist_ok=True)
    picks_map = dict(picks or {})

    anchor_boxes: dict[str, tuple[int, int, int, int] | None] = {}
    for cid, rp in picks_map.items():
        p = Path(rp)
        if p.exists():
            fs = detect_faces(p)
            anchor_boxes[cid] = fs[0].raw_box if fs else None

    # M3: 1-shot supporting-cast anchors for tier A/B cast appearing in >=2 panels without a pick
    subj_counts = Counter(p.subject_ref for p in panels if p.subject_ref and p.subject_ref != "none")
    anchor_candidates: list[tuple[str, Path]] = []
    anchor_jobs: list[RenderJob] = []
    for a_idx, (eid, count) in enumerate(subj_counts.items(), 1):
        if count < 2 or eid.startswith("GROUP:") or eid in picks_map or eid not in cast_traits:
            continue
        c_info = cast_traits[eid]
        if str(c_info.get("tier", "B")).upper() not in ("A", "B"):
            continue
        anc_p = anchors_dir / f"{eid}.png"
        anchor_candidates.append((eid, anc_p))
        if not anc_p.exists():
            anchor_jobs.append(RenderJob(
                prompt=build_anchor_portrait_prompt(c_info, world_bible.style_lead),
                out_path=anc_p,
                width=768,
                height=960,
                seed=8100 + a_idx * 13,
            ))
    if anchor_jobs:
        anchors_dir.mkdir(parents=True, exist_ok=True)
        _unload_ollama()
        render_t2i_batch(anchor_jobs)
    for eid, anc_p in anchor_candidates:
        if anc_p.exists():
            picks_map[eid] = str(anc_p)
            fs = detect_faces(anc_p)
            anchor_boxes[eid] = fs[0].raw_box if fs else None

    masters_by_group: dict[str, Path] = {}
    t2i_jobs: list[RenderJob] = []
    cn_queue: list[tuple[AutoPanelSpec, str]] = []

    def _g(obj: Any, k: str, default: Any = None) -> Any:
        return obj.get(k, default) if isinstance(obj, dict) else getattr(obj, k, default)

    bd_forbidden = tuple(
        str(_g(m, "item", "")).strip()
        for m in (_g(breakdown, "must_not_show", []) or [])
        if str(_g(m, "item", "")).strip()
    )
    def _qa_props(pnl: AutoPanelSpec) -> list[str]:
        # hidden_props (prop ledger) join the QA list: a prop the viewpoint has not seen yet showing up is a fail.
        return list(dict.fromkeys([*pnl.forbidden_qa_props, *pnl.hidden_props, *world_bible.world_forbidden_props, "speech bubble", "text box", "split panel"]))

    bs_ledger = body_state.BodyStateLedger() if body_state.body_state_enabled() else None

    for idx, pnl in enumerate(panels, 1):
        neg_terms: list[str] = []
        prompt = compile_autonomous_prompt(
            pnl,
            world_bible,
            cast_traits,
            forbidden_items=bd_forbidden,
            spec_key_map=spec_key_map,
            body_state_ledger=bs_ledger,
            negative_out=neg_terms,
        )
        # The drawn prompt was never saved before T1 (the baseline report has no prompt), so a flag effect could not be traced.
        with (out_dir / "prompts.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({
                "panel_id": pnl.panel_id, "prompt": prompt, "negative": neg_terms,
                "short_scene_report": short_scene_prompt.LAST_REPORTS.get(pnl.panel_id) if short_scene_prompt.enabled() else None,
                "subject_ref": pnl.subject_ref, "caption": pnl.caption_summary,
            }) + "\n")
        c_tier = cast_traits.get(pnl.subject_ref, {}).get("tier", "B")
        active_lora = past_mc_lora_path if pnl.narrative_layer in ("past", "memory") else mc_lora_path
        use_mc = c_tier == "A" and active_lora is not None and active_lora.exists()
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
            lora_path=active_lora if use_mc else None,
            lora_scale=0.68,
            negative_prompt=", ".join(neg_terms) if neg_terms else "",
        ))
    if t2i_jobs:
        _unload_ollama()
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
        ep_key = pnl.epoch_override or cast_traits.get(pnl.subject_ref, {}).get("epoch", "")
        epoch_pick = f"{pnl.subject_ref}__{ep_key}" if ep_key else ""
        ak = epoch_pick if epoch_pick in picks_map else (pnl.subject_ref if pnl.subject_ref in picks_map else None)
        det_jobs.append(DetailJob(
            src_path=raw_p,
            out_path=det_p,
            face_box=best_face.raw_box,
            prompt=compile_autonomous_prompt(
                pnl, world_bible, cast_traits, forbidden_items=bd_forbidden, spec_key_map=spec_key_map
            ),
            seed=9900 + idx * 23,
            strength=0.45,
            anchor_ref_path=Path(picks_map[ak]) if ak else None,
            anchor_face_box=anchor_boxes.get(ak) if ak else None,
            anchor_blend=0.48,
        ))
    if det_jobs:
        render_face_detail_batch(det_jobs)

    # Autonomous VLM QA check + up to 2 targeted retries on prop/setting/collage/scale/border failures
    def _run_panel_qa(pnl: AutoPanelSpec, img_p: Path) -> dict[str, Any]:
        fb_props = _qa_props(pnl)
        qa = _vlm_check(
            img_p,
            "",
            fb_props,
            expected_setting=pnl.setting_anchor,
            check_collage=True,
            creature_hint=_derive_creature_hint(pnl),
        )
        qa["border_or_white_fill"] = _has_hard_border_or_white_fill(img_p)
        qa["baked_text"] = _has_baked_text(img_p)
        qa["extra_faces"] = extra_faces(pnl, len(detect_faces(img_p)))
        return qa

    def _needs_retry(qa: dict[str, Any]) -> bool:
        return (
            qa.get("prop_error") == "FAIL"
            or qa.get("setting_error") == "FAIL"
            or qa.get("collage_error") == "FAIL"
            or qa.get("scale_error") == "FAIL"
            or bool(qa.get("border_or_white_fill"))
            or bool(qa.get("baked_text"))
            or bool(qa.get("extra_faces"))
        )

    qa_by_id: dict[str, dict[str, Any]] = {}
    for pnl in panels:
        qa_by_id[pnl.panel_id] = _run_panel_qa(pnl, det_dir / f"{pnl.panel_id}.png")

    for attempt in range(1, 3):
        retry_panels = [pnl for pnl in panels if _needs_retry(qa_by_id[pnl.panel_id])]
        if not retry_panels:
            break
        retry_jobs: list[RenderJob] = []
        for idx, pnl in enumerate(retry_panels, 1):
            c_tier = cast_traits.get(pnl.subject_ref, {}).get("tier", "B")
            active_lora = past_mc_lora_path if pnl.narrative_layer in ("past", "memory") else mc_lora_path
            use_mc = c_tier == "A" and active_lora is not None and active_lora.exists()
            raw_p = raw_dir / f"{pnl.panel_id}.png"
            raw_p.unlink(missing_ok=True)
            retry_neg: list[str] = []
            base_prompt = compile_autonomous_prompt(
                pnl, world_bible, cast_traits, forbidden_items=bd_forbidden, spec_key_map=spec_key_map,
                body_state_ledger=bs_ledger, negative_out=retry_neg,
            )
            all_fb = tuple(dict.fromkeys([*bd_forbidden, *pnl.forbidden_qa_props, *world_bible.world_forbidden_props]))
            setting_restatement = _clean_prompt_fragment(pnl.setting_anchor, all_fb)
            retry_prompt = (
                sanitize_cfg_free_prompt(f"{base_prompt} Scene takes place in {setting_restatement}. Paper, walls and screens are plain blank smooth surfaces.")
                if setting_restatement
                else base_prompt
            )
            retry_jobs.append(RenderJob(
                prompt=retry_prompt,
                out_path=raw_p,
                width=pnl.aspect_w,
                height=pnl.aspect_h,
                seed=19100 + attempt * 1000 + idx * 31,
                lora_path=active_lora if use_mc else None,
                lora_scale=0.68,
                negative_prompt=", ".join(retry_neg) if retry_neg else "",
            ))
        _unload_ollama()
        render_t2i_batch(retry_jobs)
        for pnl in retry_panels:
            raw_p = raw_dir / f"{pnl.panel_id}.png"
            det_p = det_dir / f"{pnl.panel_id}.png"
            det_p.write_bytes(raw_p.read_bytes())
            qa_by_id[pnl.panel_id] = _run_panel_qa(pnl, det_p)

    # Step 5: a panel still failing at the retry cap steps to a more reliable shot type (D3 table), once per rung.
    # Off by default (ECHOTALES_FALLBACK_LADDER) until the ladder is measured on a real chapter.
    if fallback_ladder.ladder_enabled():
        shot_table = fallback_ladder.load_shot_table()
        log_path = out_dir / "fallback_log.jsonl"
        tried: dict[str, list[str]] = {}
        live = list(panels)
        exhausted: set[str] = set()
        for _rung in range(len(fallback_ladder.SHOT_ORDER)):
            stepped: list[tuple[int, AutoPanelSpec]] = []
            for i, pnl in enumerate(live):
                qa = qa_by_id[pnl.panel_id]
                if pnl.panel_id in exhausted or not _needs_retry(qa):
                    continue
                hist = tried.setdefault(pnl.panel_id, [])
                hist.append(fallback_ladder.classify_shot(pnl.shot_framing, pnl.subject_ref, pnl.is_extreme_closeup))
                new_pnl, _ev = fallback_ladder.fallback_panel(pnl, qa, shot_table, tried=hist, log_path=log_path)
                if new_pnl is None:
                    exhausted.add(pnl.panel_id)
                else:
                    stepped.append((i, new_pnl))
            if not stepped:
                break
            fb_jobs: list[RenderJob] = []
            for j, (i, pnl) in enumerate(stepped, 1):
                live[i] = pnl
                c_tier = cast_traits.get(pnl.subject_ref, {}).get("tier", "B")
                active_lora = past_mc_lora_path if pnl.narrative_layer in ("past", "memory") else mc_lora_path
                use_mc = c_tier == "A" and active_lora is not None and active_lora.exists()
                raw_p = raw_dir / f"{pnl.panel_id}.png"
                raw_p.unlink(missing_ok=True)
                fb_neg: list[str] = []
                fb_jobs.append(RenderJob(
                    prompt=compile_autonomous_prompt(
                        pnl, world_bible, cast_traits, forbidden_items=bd_forbidden, spec_key_map=spec_key_map,
                        body_state_ledger=bs_ledger, negative_out=fb_neg,
                    ),
                    out_path=raw_p,
                    width=pnl.aspect_w,
                    height=pnl.aspect_h,
                    seed=29100 + _rung * 1000 + j * 31,
                    lora_path=active_lora if use_mc else None,
                    lora_scale=0.68,
                    negative_prompt=", ".join(fb_neg) if fb_neg else "",
                ))
            _unload_ollama()
            render_t2i_batch(fb_jobs)
            for _i, pnl in stepped:
                det_p = det_dir / f"{pnl.panel_id}.png"
                det_p.write_bytes((raw_dir / f"{pnl.panel_id}.png").read_bytes())
                qa_by_id[pnl.panel_id] = _run_panel_qa(pnl, det_p)

    results: list[dict[str, Any]] = []
    for pnl in panels:
        det_p = det_dir / f"{pnl.panel_id}.png"
        fs = detect_faces(det_p)
        results.append({
            "panel_id": pnl.panel_id,
            "path": str(det_p),
            "caption_summary": pnl.caption_summary,
            "faces": len(fs),
            "ccip_dim": len(embed_ccip(fs[0].crop)) if fs else 0,
            "qa": qa_by_id.get(pnl.panel_id, {}),
        })
    return results
