"""Draw a `Storyboard`'s pictures with the drama compiler (`render/drama.py`, arm B2) instead of leaving them to the caller.

Why: `render_storyboard_webtoon` only lays out pictures somebody else made, and the only compiler that beat the production prompts
in the art-drama bake-off (docs/results/ART_DRAMA.md: relevant like arm A, dramatic like the NoobAI panels) was never wired to the
storyboard. This turns each panel's own schema fields (purpose, shot, shape, layer, cast and the look the director copied from the
bible) into the `PanelBrief` that `compile_drama` reads, so a real render gets the cinematic prompt without a hand-built brief.

Nothing here knows a novel: the only novel facts are the `looks` the caller supplies (cast looks come from the bible, never from
the storyboard) and the panel's own `visual` text."""

from __future__ import annotations

import base64
import io
import json
import zlib
from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path

from echotales.pipeline.persona.prompt import count_tokens
from echotales.pipeline.render.compiler import (
    CharacterBrief,
    CompiledPrompt,
    OutputMode,
    PanelBrief,
)
from echotales.pipeline.render.drama import compile_drama
from echotales.pipeline.render.lightgrade import light_grade
from echotales.pipeline.storyboard.schema import Panel, Segment, Shape, Shot, Storyboard

#: look_id or entity_id -> the person as the bible says they look at that story time.
Looks = Mapping[str, CharacterBrief]

_SHOT_WORD = {Shot.EXTREME_WIDE: "wide", Shot.WIDE: "wide", Shot.OVERHEAD: "wide", Shot.LOW_ANGLE: "wide", Shot.MEDIUM: "medium",
              Shot.MEDIUM_CLOSE: "medium", Shot.CLOSE: "close", Shot.EXTREME_CLOSE: "close", Shot.INSERT: "close"}
#: Z-Image's text window (`workers_zimage.MAX_TOKENS`). The CLIP 77-token rule does not bind this model (the style lead alone is 85
#: CLIP tokens); CLIP counts over-count Qwen's, so staying under it is conservative. Sections are dropped lowest priority first.
Z_IMAGE_TOKEN_BUDGET = 500
#: Never dropped: the lead, the camera, the drama and the identity sentences are what the bake-off showed carrying the picture.
_KEEP = ("style", "framing", "grade", "drama")
#: Pixel budget of the verified bake-off render (8 GB card), matched to webtoon display aspect per panel shape.
_SIZE = {Shape.TALL: (832, 1216), Shape.BLEED: (832, 1216), Shape.WIDE: (1280, 640), Shape.INSET: (832, 832)}
_DEFAULT_SIZE = (1216, 832)


_KNOWN_APP_KEYS = (
    "distinguishing features",
    "typical attire",
    "current condition",
    "apparent age",
    "height build",
    "hair color",
    "hair style",
    "eye color",
    "skin tone",
    "features",
    "face",
)


def _parse_appearance(look: str) -> dict[str, str]:
    out: dict[str, str] = {}
    if not look:
        return out
    for part in look.split(";"):
        part = part.strip()
        if not part:
            continue
        low = part.lower()
        matched = False
        for known in _KNOWN_APP_KEYS:
            prefix = known + " "
            if low.startswith(prefix):
                val = part[len(prefix):].strip()
                if val:
                    out[known.replace(" ", "_")] = val
                matched = True
                break
        if not matched:
            out["features"] = f"{out['features']}, {part}".strip(", ") if "features" in out else part
    return out


_POSE_CUES: tuple[tuple[tuple[str, ...], str], ...] = (
    (("kneel", "kneeling"), "kneeling solemnly on the floor, hands clasped"),
    (("bow", "bowing", "forehead"), "bowing deeply with head lowered"),
    (("step back", "steps back", "stagger", "recoil"), "recoiling backward in a tense defensive stance"),
    (("surge", "lunge", "charge", "rush", "attack"), "lunging forward dynamically in combat stance"),
    (("raise", "weapon", "sword", "blade"), "braced in combat stance with weapon raised"),
    (("turn", "turns"), "turning mid-motion, robes swirling"),
    (("sit", "sitting", "seated"), "seated, leaning slightly forward"),
    (("clasp", "prayer", "pray"), "standing with hands clasped in solemn prayer"),
    (("surrounded", "defiant", "blood"), "standing defiantly amid battle, body tense and blood-stained"),
)

_EMOTION_EXPR: dict[str, str] = {
    "rage": "fierce furious glare, furrowed brows, clenched jaw",
    "anger": "fierce scowl, narrowed angry eyes",
    "fear": "eyes wide with alarm, tense brow",
    "dread": "grim tense expression, shadowed eyes",
    "shock": "eyes widened in shock, parted lips",
    "despair": "haunted hollow stare, clenched teeth",
    "determination": "cold resolute gaze, sharp narrowed eyes, calm steely composure",
    "defiance": "cold fearless smirk, sharp piercing eyes",
    "sorrow": "heavy downcast eyes, solemn expression",
    "joy": "faint cold smirk, gleaming eyes",
    "relief": "subtle exhale, softened brow",
    "reverence": "eyes closed in solemn reverence",
    "tension": "sharp guarded gaze, tight jaw",
}


def _infer_pose_and_expr(visual: str, emotion: str) -> tuple[str, str]:
    low = (visual or "").lower()
    pose = "standing"
    for keys, desc in _POSE_CUES:
        if any(k in low for k in keys):
            pose = desc
            break
    expr = _EMOTION_EXPR.get((emotion or "").strip().lower(), "")
    if not expr:
        for k, v in _EMOTION_EXPR.items():
            if k in low:
                expr = v
                break
    return pose, expr


def _character(
    member, looks: Looks, *, is_lead: bool = False, pose: str = "standing", expr: str = "", condition: str = "",
    panel_id: str = "", segment_id: str = "",
) -> CharacterBrief:
    base_key = member.look_id or member.entity_id
    base = (
        (looks.get(f"{base_key}@{panel_id}") if panel_id else None)
        or (looks.get(f"{member.entity_id}@{panel_id}") if panel_id else None)
        or (looks.get(f"{base_key}@{segment_id}") if segment_id else None)
        or (looks.get(f"{member.entity_id}@{segment_id}") if segment_id else None)
        or looks.get(base_key)
        or looks.get(member.entity_id)
    )
    name = getattr(base, "name", "") or member.name
    hint_blob = f"{name} {member.look or ''}".lower()
    inferred_gender = (
        "female"
        if any(w in hint_blob for w in ("female", "woman", "lady", "maiden", "girl", "sister"))
        else ("male" if any(w in hint_blob for w in ("male", "man", "elder", "beard", "warlord", "lord")) else "unknown")
    )
    inferred_age = (
        "elder"
        if any(w in hint_blob for w in ("elder", "old ", "grey hair", "white hair", "wrinkled", "beard"))
        else ("adult" if "cultivator" in hint_blob or "warlord" in hint_blob else "young_adult")
    )
    gender = getattr(base, "gender", inferred_gender)
    age_band = getattr(base, "age_band", inferred_age)
    age_years = getattr(base, "age_years", 0)
    attire = getattr(base, "attire", "")
    appearance = dict(getattr(base, "appearance", {}) or {})
    if base is None and inferred_age == "elder":
        appearance.setdefault("hair_color", "grey and white")
        appearance.setdefault("distinguishing_features", "deeply lined weathered face, aged hands")

    if member.look:
        app_facts = _parse_appearance(member.look)
        attire_fact = app_facts.pop("typical_attire", "")
        if attire_fact and not attire:
            attire = attire_fact
        for k, v in app_facts.items():
            appearance.setdefault(k, v)
        if not attire and ("robes" in member.look.lower() or "garments" in member.look.lower() or "coat" in member.look.lower()):
            attire = member.look

    if base is None:
        return CharacterBrief(
            name=name, gender=gender, age_band=age_band, age_years=age_years,
            appearance=appearance, attire=attire, condition=condition, lead=is_lead,
            pose=pose, stated_expression=expr,
        )
    merged_cond = condition or base.condition
    return replace(
        base, name=name, age_band=age_band, age_years=age_years,
        appearance=appearance, attire=attire, condition=merged_cond, lead=is_lead or base.lead,
        pose=pose if pose != "standing" else base.pose,
        stated_expression=expr or base.stated_expression,
    )


def panel_brief(panel: Panel, segment: Segment | None, looks: Looks, novel_id: str, mode: OutputMode = OutputMode.COLOUR) -> PanelBrief:
    """The brief `compile_drama` reads. The drama table keys on the panel's enums; this only supplies the facts they sit on."""
    from echotales.pipeline.render.compiler import genre_direction

    pose, expr = _infer_pose_and_expr(panel.visual, getattr(panel, "emotion", "") or "")
    vis_low = (panel.visual or "").lower()
    seg_place = (segment.place if segment else "").lower()
    combat_cond = (
        "bloodied bruised face, dirt smudges, sweat, torn battle-worn robes"
        if any(w in vis_low or w in seg_place for w in ("blood", "wound", "corpse", "battleground", "disheveled"))
        else ""
    )
    chars = [
        _character(
            m, looks, is_lead=(i == 0), pose=pose, expr=expr, condition=combat_cond if i == 0 else "",
            panel_id=panel.panel_id, segment_id=panel.segment_id,
        )
        for i, m in enumerate(panel.cast)
    ]
    if chars:
        chars[0] = replace(chars[0], lead=True)
    free = not chars
    mood = segment.palette if segment else ""
    has_poem = any(getattr(lt.kind, "value", lt.kind) == "poem" for lt in panel.letters)
    focus = "eyes" if (free and panel.shot is Shot.EXTREME_CLOSE and not has_poem) else "prop" if free and panel.shot is Shot.INSERT else ""
    is_manhua = bool(genre_direction(novel_id)[2]) if novel_id else False
    return PanelBrief(
        novel_id=novel_id, characters=chars, location="" if focus == "eyes" else segment.place if segment else "", shot=_SHOT_WORD[panel.shot], mood=mood,
        mode=mode, composition=panel.visual, frame_focus=focus, grade=light_grade(panel.visual, mood=mood),
        empty_hands=False, manhua=is_manhua,
    )


def fit_sections(comp: CompiledPrompt, limit: int = Z_IMAGE_TOKEN_BUDGET) -> CompiledPrompt:
    """Drop the lowest-priority sections (from the end: setting, composition, staging) until the prompt fits the text window.
    Identity sentences go only after every scene section is gone."""
    sections = list(comp.sections)

    def total() -> int:
        return count_tokens(" ".join(s.text for s in sections))

    for droppable in (lambda s: s.label not in _KEEP and not s.label.startswith("character:"),
                      lambda s: s.label.startswith("character:")):
        while total() > limit:
            idx = [i for i, s in enumerate(sections) if droppable(s)]
            if not idx:
                break
            sections.pop(idx[-1])
    comp.sections = sections
    comp.positive = " ".join(s.text for s in sections)
    return comp


def compile_panel(panel: Panel, storyboard: Storyboard, looks: Looks, mode: OutputMode = OutputMode.COLOUR) -> CompiledPrompt | None:
    """The B2 prompt for one panel, or None for a card (`Shape.TEXT_ONLY` carries only letters, no picture)."""
    if panel.shape is Shape.TEXT_ONLY:
        return None
    seg = next((s for s in storyboard.segments if s.segment_id == panel.segment_id), None)
    brief = panel_brief(panel, seg, looks, storyboard.novel_id, mode)
    return fit_sections(compile_drama(brief, panel))


@dataclass
class DrawnStoryboard:
    images: dict[str, Path]
    prompts: dict[str, list[tuple[str, str]]]


class StubZImageWorker:
    """Deterministic offline worker with the `generate_many` shape of `LocalZImageWorker`: a solid PNG per prompt, no model."""

    def generate_many(self, requests, sections_list, *, greyscale: bool = False):
        from echotales.pipeline.workers_contract import ImageWorkerResponse
        from PIL import Image

        out = []
        for r in requests:
            c = zlib.crc32(r.prompt.encode())
            buf = io.BytesIO()
            Image.new("RGB", (r.width, r.height), (c % 200 + 30, (c >> 8) % 200 + 30, (c >> 16) % 200 + 30)).save(buf, "PNG")
            out.append(ImageWorkerResponse(image_b64=base64.b64encode(buf.getvalue()).decode(), seed=r.seed))
        return out


def audit_compiled_prompts(storyboard: Storyboard, looks: Looks | None = None, mode: OutputMode = OutputMode.COLOUR) -> list[str]:
    """Pre-flight prompt & storyboard check before GPU drawing: returns human-readable defects, empty when clean."""
    from echotales.pipeline.render.compiler import genre_direction

    is_manhua = bool(genre_direction(storyboard.novel_id)[2]) if storyboard.novel_id else False
    seg_by_id = {s.segment_id: s for s in storyboard.segments}
    seen_cards: set[str] = set()
    defects: list[str] = []
    for p in storyboard.panels:
        has_tp = any(getattr(lt.kind, "value", lt.kind) == "time_place" for lt in p.letters)
        has_sp = any(getattr(lt.kind, "value", lt.kind) in ("speech", "shout", "whisper", "dread", "thought") for lt in p.letters)
        if has_tp and has_sp:
            defects.append(f"{p.panel_id}: time_place combined with speech")
        if has_tp:
            if p.segment_id in seen_cards:
                defects.append(f"{p.panel_id}: duplicate mid-scene time_place card in {p.segment_id}")
            seen_cards.add(p.segment_id)
        if getattr(p.purpose, "value", p.purpose) in ("dialogue", "crowd_individual") and not p.cast:
            defects.append(f"{p.panel_id}: dialogue panel has empty cast")
        comp = compile_panel(p, storyboard, looks or {}, mode)
        if comp is None:
            continue
        low = comp.positive.lower()
        if is_manhua and any(w in low for w in ("frock coat", "waistcoat")):
            defects.append(f"{p.panel_id}: Victorian outfit leaked into manhua prompt")
        for bad in ("the person being discussed", "auburn hair", "chestnut brown"):
            if bad in low:
                defects.append(f"{p.panel_id}: stale/fallback phrase {bad!r} in prompt")
        seg = seg_by_id.get(p.segment_id)
        if seg and not (seg.place or "").strip() and p.shape is not Shape.TEXT_ONLY:
            defects.append(f"{p.panel_id}: segment {seg.segment_id} has empty place")
    return defects


def draw_storyboard(
    storyboard: Storyboard, out_dir: Path, looks: Looks | None = None, *, model_key: str = "z-image-turbo", mode: OutputMode = OutputMode.COLOUR,
) -> DrawnStoryboard:
    """Compile every picture panel with B2 and render them in one batch (one model load), `<panel_id>.png` under `out_dir`.

    The worker is whatever `render/compiled_route.worker_for(model_key)` holds, so a test or the CLI's stub engine installs one with
    `set_worker`; nothing is routed to NoobAI here (licence, D58)."""
    from echotales.pipeline.render.compiled_route import generate_compiled_batch
    from echotales.pipeline.render.panels import PanelImageRequest

    out_dir = Path(out_dir)
    reqs: list[PanelImageRequest] = []
    secs: list[list[tuple[str, str]]] = []
    prompts: dict[str, list[tuple[str, str]]] = {}
    for p in storyboard.panels:
        comp = compile_panel(p, storyboard, looks or {}, mode)
        if comp is None:
            continue
        w, h = _SIZE.get(p.shape, _DEFAULT_SIZE)
        reqs.append(PanelImageRequest(prompt=comp.positive, out_path=out_dir / f"{p.panel_id}.png", width=w, height=h,
                                      seed=zlib.crc32(p.panel_id.encode()) % 2**31))
        secs.append([(s.label, s.text) for s in comp.sections])
        prompts[p.panel_id] = secs[-1]
    failed = generate_compiled_batch(reqs, secs, model_key, greyscale=mode is OutputMode.MANGA)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "prompts.json").write_text(json.dumps(prompts, indent=1))
    bad = {r.out_path for r in failed}
    return DrawnStoryboard({q.out_path.stem: q.out_path for q in reqs if q.out_path not in bad}, prompts)
