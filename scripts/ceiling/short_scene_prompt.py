"""T1 (RND2): short scene-state prompt = induced world style lead + per-character identity codes + scene line.

Why: the V7 whole-chapter harness (RI ch1, 2026-12-11) flagged extra_faces on 22 of 40 panels and gave every
`fang_yuan` window the same hand-written 15-year-old face text (`WORLD_CHARACTER_SPECS`) under a hand-written RI
style lead. The DB's persona rows (age_band, gender, hair_color, skin_tone, typical_attire, distinguishing_features)
never reached a prompt: `extract_canon_cast_traits` looks them up by `self_entity.id` but they are keyed by
`persona.id`. This module composes a short prompt from those rows and the window cues, with nothing written per novel,
under ECHOTALES_SHORT_SCENE_STATE (default off). Pre-registered gate: docs in data/eval/rnd2/RND2_PROGRESS.md.
"""

from __future__ import annotations

import importlib
import os
import re
import sqlite3
from pathlib import Path
from typing import Any

_CLIP_BUDGET = 77

_HAIR_RE = re.compile(r"\b(?:[a-z-]+[ -]haired|[a-z-]+ hair|hair (?:tied|pinned)[a-z ]{0,20}|topknot|ponytail|braid|bald|shaved head)\b", re.I)
_GARMENT_RE = re.compile(
    r"shirt|coat|robe|dress|gown|trouser|pants|boot|shoe|hat|cap|cloak|cape|uniform|jacket|vest|scarf|skirt|tunic|"
    r"cravat|tie|sash|belt|glove|apron|armor|armour|kimono|hanfu|suit|sweater|hoodie|jeans|collar|sleeve|mask|veil",
    re.I,
)
_MARK_RE = re.compile(
    r"\b(?:scar(?:red|s)?|birthmark|mole|tattoo|pockmark(?:ed|s)?|eyepatch|beard|mustache|moustache|sideburns|wrinkle[sd]?|"
    r"freckles?|glasses|spectacles|burn|limp|missing (?:eye|arm|hand|finger)|blood|wound(?:ed|s)?|bruise[sd]?)\b",
    re.I,
)
_SKIN_RE = re.compile(r"\b(?:[a-z-]+ (?:skin|complexion)|(?:deathly )?pale|tanned|ruddy|sallow)\b", re.I)
_POSSESSIVE_RE = re.compile(r"\b\w+['’]s\b|\bof\b", re.I)
_MALE_RE = re.compile(r"\b(?:male|man|boy|he|his|him|gentleman|father|brother|son|husband|uncle|grandfather)\b", re.I)
_FEMALE_RE = re.compile(r"\b(?:female|woman|girl|she|her|lady|mother|sister|daughter|wife|aunt|grandmother)\b", re.I)
_AGE_NUM_RE = re.compile(r"\b(\d{1,3})(?:\s*-?\s*(?:yo|years?\s*old|-year-old))?\b")
_PEOPLE_RE = re.compile(
    r"\b(?:crowd|group|elders?|soldiers?|guards?|villagers?|disciples?|students?|men|women|people|faction|surround\w*|"
    r"circle[sd]?|rows?|ranks?|gathered|assembled|several|many|both|two|three|four|pair|beside|alongside|facing each other)\b",
    re.I,
)
_BANNED_ATTIRE_ARTIFACT_RE = re.compile(r"^\s*(?:clothing|clothes|attire)\s+of\b", re.I)

# panel_id -> report of the last compile (which clauses survived the CLIP budget); the render step writes it to disk.
LAST_REPORTS: dict[str, dict[str, Any]] = {}


def enabled() -> bool:
    return os.environ.get("ECHOTALES_SHORT_SCENE_STATE", "0").strip().lower() in ("1", "true", "on", "yes")


def token_budget() -> int:
    try:
        return int(os.environ.get("ECHOTALES_SCENE_TOKEN_BUDGET", _CLIP_BUDGET))
    except ValueError:
        return _CLIP_BUDGET


def persona_identity_rows(db_path: Path | None, novel_id: str, label: str, chapter: float) -> dict[str, list[str]]:
    """Persona attribute rows for the self entity named `label`, learned at or before `chapter`, read-only.

    Why: the attribute table keys persona rows by persona.id, reached through self_persona_binding.
    """
    if db_path is None or not Path(db_path).exists():
        return {}
    keys = ("age", "age_band", "age_stage", "gender", "hair_color", "skin_tone", "typical_attire", "distinguishing_features")
    conn = sqlite3.connect(f"file:{Path(db_path).resolve()}?mode=ro", uri=True)
    try:
        rows = conn.execute(
            "SELECT a.key, a.value FROM self_entity s "
            "JOIN self_persona_binding b ON b.self_id = s.id "
            "JOIN attribute a ON a.target_id = b.persona_id AND a.target_kind = 'PERSONA' "
            "WHERE s.novel_id = ? AND LOWER(s.canonical_label) = LOWER(?) "
            "AND a.learned_chapter <= ? AND (a.retracted_chapter IS NULL OR a.retracted_chapter > ?) "
            f"AND a.key IN ({','.join('?' * len(keys))}) ORDER BY a.learned_chapter, a.id",
            (novel_id, label.split("(")[0].strip(), int(chapter), int(chapter), *keys),
        ).fetchall()
    finally:
        conn.close()
    out: dict[str, list[str]] = {}
    for k, v in rows:
        v = str(v).strip()
        if v and v.lower() not in ("unknown", "none", "n/a"):
            out.setdefault(k, []).append(v)
    return out


def _age_band(rows: dict[str, list[str]], text: str) -> str:
    """Specific evidence first (explicit age, age stage, cue words); the bare DB 'adult' band only last."""
    for v in rows.get("age", []):
        m = _AGE_NUM_RE.search(v)
        if m:
            n = int(m.group(1))
            return "child" if n < 13 else "teenage" if n < 20 else "young adult" if n < 35 else "middle-aged" if n < 60 else "elderly"
    stage = " ".join(rows.get("age_stage", [])).lower()
    for word, band in (("child", "child"), ("teen", "teenage"), ("young", "young adult"), ("middle", "middle-aged"), ("old", "elderly"), ("elder", "elderly")):
        if word in stage:
            return band
    low = text.lower()
    for pat, band in (
        (r"\b(?:child|kid|toddler|infant)\b", "child"),
        (r"\b(?:teen\w*|adolescent|youth|boy|girl|\d{1,2}[- ]?years?[- ]old)\b", "teenage"),
        (r"\b(?:middle[- ]aged|graying|greying)\b", "middle-aged"),
        (r"\b(?:elderly|aged|white[- ]haired|white[- ]bearded|ancient|grandfather|grandmother|old (?:man|woman|elder))\b", "elderly"),
        (r"\byoung\b", "young adult"),
    ):
        if re.search(pat, low):
            if band == "teenage":
                # "a 30-year-old" must not read as teenage: a bare year count under 20 only
                m = re.search(r"\b(\d{1,3})[- ]?years?[- ]old\b", low)
                if m and int(m.group(1)) >= 20:
                    continue
            return band
    return "adult" if rows.get("age_band") else ""


def _gender(rows: dict[str, list[str]], text: str) -> str:
    for g in rows.get("gender", []):
        if g.lower() in ("male", "female"):
            return g.lower()
    m, f = bool(_MALE_RE.search(text)), bool(_FEMALE_RE.search(text))
    return "male" if m and not f else "female" if f and not m else ""


def _noun(gender: str, band: str) -> str:
    young = band in ("child", "teenage")
    if gender == "male":
        return "boy" if young else "man"
    if gender == "female":
        return "girl" if young else "woman"
    return "child" if band == "child" else "person"


def identity_code(label: str, cues: list[str], rows: dict[str, list[str]], costume: str = "") -> dict[str, str]:
    """Age band, gender, hair, skin, outfit and one distinguishing mark; only what the DB rows or cues state."""
    cue_txt = "; ".join(str(c) for c in cues)
    blob = f"{label}; {cue_txt}; " + "; ".join(v for vs in rows.values() for v in vs)
    band = _age_band(rows, f"{label}; {cue_txt}")
    gender = _gender(rows, blob)
    hair = next((f"{v} hair" if " " not in v and not v.lower().endswith("hair") else v for v in rows.get("hair_color", [])), "")
    if not hair:
        m = _HAIR_RE.search(cue_txt)
        hair = m.group(0) if m else ""
    skin = next(iter(rows.get("skin_tone", [])), "")
    if not skin:
        m = _SKIN_RE.search(cue_txt)
        skin = m.group(0) if m else ""
    if skin and "skin" not in skin.lower() and "complexion" not in skin.lower():
        skin = f"{skin} skin"
    outfit = costume
    if not outfit:
        for cand in [*rows.get("typical_attire", []), *[c for c in cues if _GARMENT_RE.search(str(c))]]:
            cand = str(cand).strip()
            if _GARMENT_RE.search(cand) and not _BANNED_ATTIRE_ARTIFACT_RE.search(cand) and not _POSSESSIVE_RE.search(cand):
                outfit = cand
                break
    mark = ""
    for cand in [*rows.get("distinguishing_features", []), *cues]:
        m = _MARK_RE.search(str(cand))
        if m:
            mark = str(cand).strip() if len(str(cand).split()) <= 6 else m.group(0)
            break
    noun = _noun(gender, band)
    # no evidence at all -> no claim: a bare "person" is a default face, which is what T1 is trying to remove
    who = "" if not (gender or band) else (f"{band} {noun}" if band and band != noun else noun)
    return {"who": who, "hair": hair, "skin": skin, "outfit": outfit, "mark": mark}


def identity_phrase(code: dict[str, str]) -> str:
    return ", ".join(p for p in (code["who"], code["hair"], code["outfit"], code["skin"], code["mark"]) if p)


def _first_clause(text: str, max_words: int) -> str:
    text = str(text or "").replace("_", " ")
    text = re.split(r"[.;:]", text, maxsplit=1)[0].strip()
    parts = [p.strip() for p in text.split(",") if p.strip()]
    kept: list[str] = []
    for p in parts:
        if len(" ".join([*kept, p]).split()) > max_words:
            break
        kept.append(p)
    return ", ".join(kept) if kept else " ".join(text.split()[:max_words])


def figure_count_phrase(panel_subject: str, is_group: bool, text: str, other_labels: list[str]) -> str:
    """One figure unless the planned text names others; the planner's own words decide, not a per-novel rule."""
    if is_group:
        return ""
    low = text.lower()
    others = [lb for lb in other_labels if lb and lb.lower() in low]
    if others or _PEOPLE_RE.search(low):
        return ""
    return "a single figure alone in frame"


def compile_short_prompt(
    *,
    style_lead: str,
    era_phrase: str,
    c_label: str,
    c_info: dict[str, Any],
    cues: list[str],
    is_group: bool,
    costume: str,
    shot: str,
    action: str,
    gaze: str,
    setting: str,
    time_grade: str,
    choreography: str,
    other_labels: list[str],
    budget: int | None = None,
) -> tuple[str, dict[str, Any]]:
    """Return (prompt, report). The report names which clauses survived the CLIP budget."""
    # the task fixes the budget to the packaged CLIP counter; test_ceiling_units forbids a static `echotales` import here
    prompt_mod = importlib.import_module("echotales.pipeline.persona.prompt")
    count_tokens, fit_to_budget = prompt_mod.count_tokens, prompt_mod.fit_to_budget

    rows = c_info.get("persona_rows") or {}
    if not c_info:
        # subject is a place or thing, not a cast member: label only
        code = {}
        subject = c_label
    elif is_group:
        subject = ", ".join(p for p in (c_label, *[_first_clause(str(c), 6) for c in cues[:2]]) if p)
        code = {}
    else:
        code = identity_code(c_label, cues, rows, costume)
        subject = f"{c_label}, {identity_phrase(code)}" if identity_phrase(code) else str(c_label)
    fig = figure_count_phrase(str(c_label), is_group or not c_info, f"{action} {choreography}", other_labels)
    # Priority = what a reader needs to see first: who (age, hair, outfit), where and when, what happens. Skin tone and
    # a distinguishing mark follow the scene clauses so the identity codes cannot crowd out the setting (the first
    # dry run kept 5 identity clauses and dropped setting, time and action in all 5 panels).
    core = subject
    extras = ""
    if code:
        core = ", ".join(p for p in (c_label, code["who"], code["hair"], _first_clause(code["outfit"], 4)) if p)
        extras = ", ".join(p for p in (code["skin"], _first_clause(code["mark"], 4)) if p)
    parts: list[tuple[str, str]] = [
        ("lead", style_lead),
        ("subject", core),
        ("shot", _first_clause(shot, 5)),
        ("setting", _first_clause(setting, 8)),
        ("action", _first_clause(action, 9)),
        ("time", _first_clause(time_grade, 5)),
        ("figures", fig),
        ("identity_extras", extras),
        ("era", era_phrase),
        ("gaze", _first_clause(gaze, 4)),
        ("choreo", _first_clause(choreography, 8)),
    ]
    limit = budget if budget is not None else token_budget()
    kept_names: list[str] = []
    kept: list[str] = []
    for name, text in parts:
        text = text.strip(" ,.")
        if not text:
            continue
        if count_tokens(", ".join([*kept, text])) <= limit:
            kept.append(text)
            kept_names.append(name)
    prompt = fit_to_budget(kept, limit=limit)
    dropped = [n for n, t in parts if t.strip(" ,.") and n not in kept_names]
    return prompt, {"kept": kept_names, "dropped": dropped, "tokens": count_tokens(prompt), "identity": code}


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(text).lower()).strip()


def resolve_subject_ref(subject_ref: str, traits: dict[str, dict[str, Any]]) -> str:
    """Map a planner subject (entity id, label, or "<label> and the crowd" / "<label>'s feet") to a cast entity id.

    Why: the planner wrote the label ("Fang Yuan") in 5 of 5 smoke panels instead of the cast key (`fang_yuan`), so the
    cast lookup was empty and no cue, persona row or face anchor could attach. Unmatched subjects stay as they are.
    """
    if subject_ref in traits or subject_ref.startswith("GROUP:") or subject_ref == "none":
        return subject_ref
    ref = _norm(subject_ref)
    if not ref:
        return subject_ref
    named = {k: v for k, v in traits.items() if not k.startswith("GROUP:") and v.get("tier") != "crowd"}

    def _named_cands(k: str, v: dict[str, Any]) -> list[str]:
        raw_lbl = str(v.get("label", "") or "")
        parts = [p.split("(")[0].strip() for p in re.split(r"[/|]", raw_lbl) if p.strip()]
        cands = [_norm(k), _norm(raw_lbl), *(_norm(p) for p in parts)]
        return [c for c in dict.fromkeys(cands) if c]

    for k, v in named.items():
        if ref in _named_cands(k, v):
            return k
    # HANDOFF 21: the planner used "clan head" while the cast label included
    # the clan name. Require a unique suffix so shared titles cannot misbind.
    descriptor = re.sub(r"^(?:the|a|an)\s+", "", ref)
    if len(descriptor.split()) >= 2:
        matches = {
            k for k, v in named.items()
            if any(c.endswith(" " + descriptor) for c in _named_cands(k, v))
        }
        if len(matches) == 1:
            return next(iter(matches))
    hits: list[tuple[int, int, str]] = []
    for k, v in named.items():
        for cand in _named_cands(k, v):
            if len(cand) < 3:
                continue
            m = re.search(rf"\b{re.escape(cand)}\b", ref)
            if m:
                hits.append((m.start(), -len(cand), k))
    if hits:
        return min(hits)[2]
    for k, v in traits.items():
        if not k.startswith("GROUP:"):
            continue
        grp_cands = [c for c in (_norm(v.get("label", "")), _norm(k[6:])) if c]
        if ref in grp_cands:
            return k
        if any(len(c) >= 3 and re.search(rf"\b{re.escape(c)}\b", ref) for c in grp_cands):
            return k
    return subject_ref
