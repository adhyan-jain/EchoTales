"""Draw a `Storyboard`'s pictures with the drama compiler (`render/drama.py`, arm B2) instead of leaving them to the caller.

Why: `render_storyboard_webtoon` only lays out pictures somebody else made, and the only compiler that beat the production prompts
in the art-drama bake-off (docs/results/ART_DRAMA.md: relevant like arm A, dramatic like the NoobAI panels) was never wired to the
storyboard. This turns each panel's own schema fields (purpose, shot, shape, layer, cast and the look the director copied from the
bible) into the `PanelBrief` that `compile_drama` reads, so a real render gets the cinematic prompt without a hand-built brief.

Nothing here knows a novel: the only novel facts are the `looks` the caller supplies (cast looks come from the bible, never from
the storyboard) and the panel's own `visual` text."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import re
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
from echotales.pipeline.storyboard.schema import (
    Layer,
    Panel,
    Purpose,
    Segment,
    Shape,
    Shot,
    Storyboard,
)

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
    "reverent": "eyes closed in solemn reverence",
    "tension": "sharp guarded gaze, tight jaw",
    "laughing_defiant": "throwing head back in fearless defiant laughter, bared teeth, gleaming eyes",
    "wary": "sideways watchful glance, narrowed guarded eyes",
    "guarded": "tense composed brow, cautious watchful eyes",
    "furious": "contorted furious scowl, glaring veins tense",
    "sneering": "cold mocking sneer, half-lidded contemptuous eyes",
    "snarling": "snarling bared teeth, fierce aggressive glare",
    "calculating": "sharp half-narrowed calculating eyes, subtle tight-lipped smirk",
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

    scene_grounded = getattr(member, "look_source", "") in ("ledger", "minor_cast_sheet")
    if member.look:
        low_look = member.look.lower()
        app_facts = _parse_appearance(member.look)
        attire_fact = app_facts.pop("typical_attire", "")
        attire_hit = attire_fact or (
            member.look
            if any(k in low_look for k in ("robe", "garment", "coat", "suit", "cloak", "armor", "tunic", "uniform", "shirt", "waistcoat", "dress"))
            else ""
        )
        if attire_hit and (scene_grounded or not attire):
            attire = attire_hit
        for k, v in app_facts.items():
            if scene_grounded:
                appearance[k] = v
            else:
                appearance.setdefault(k, v)
        if scene_grounded:
            explicit_age = (
                "middle-aged"
                if ("middle-aged" in low_look or "middle aged" in low_look)
                else ("teen" if any(k in low_look for k in ("teen", "adolescent", "youth")) else ("elder" if "elder" in low_look else ""))
            )
            if explicit_age and explicit_age != age_band:
                age_band = explicit_age
                age_years = 0
            if inferred_gender != "unknown":
                gender = inferred_gender

    if base is None:
        return CharacterBrief(
            name=name, gender=gender, age_band=age_band, age_years=age_years,
            appearance=appearance, attire=attire, condition=condition, lead=is_lead,
            pose=pose, stated_expression=expr,
        )
    merged_cond = condition or base.condition
    return replace(
        base, name=name, gender=gender, age_band=age_band, age_years=age_years,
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
    rerendered: int = 0
    reused: int = 0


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
            loras = [a for a, p, _w in (getattr(r, "lora_adapters", ()) or ()) if Path(p).exists()]
            srcs = [f"lora:{a}" for a in loras]
            if getattr(r, "location_plate_b64", None):
                srcs.append("location_plate")
            if getattr(r, "control_image_b64", None):
                srcs.append("controlnet")
            out.append(ImageWorkerResponse(
                image_b64=base64.b64encode(buf.getvalue()).decode(), seed=r.seed,
                conditioned=bool(srcs), conditioning_source="+".join(srcs),
            ))
        return out


_SCENIC_ONLY_RE = re.compile(
    r"\b(?:landscape|skyline|scenery|panorama|empty hall|empty room|no people|rain falls|mountains?|cliffs?|courtyard|"
    r"moonlit rooftops?|buildings down)\b",
    re.I,
)
_HUMAN_VISUAL_RE = re.compile(
    r"\b(?:eyes?|gaze|hands?|palms?|face|silhouette|figure|standing|kneeling|laughing|smirking|glaring|cultivator|elders?|man|woman|boy|youth|detonat|explod)\b",
    re.I,
)


def validate_panel_cast(
    panel: Panel, segment: Segment | None, *, present_ids: set[str] | None = None
) -> list[str]:
    """Bidirectional cast check:
    1) Forward: fail when dialogue/character-centric panel has empty cast;
    2) Reverse: fail when non-inset panel includes a non-crowd entity absent from `present_ids` (`segment.present_cast`).
    """
    defects: list[str] = []
    if panel.shape is not Shape.TEXT_ONLY:
        has_speaker = any(getattr(lt, "speaker_id", None) for lt in panel.letters)
        is_char_purpose = panel.purpose in (
            Purpose.DIALOGUE, Purpose.REACTION, Purpose.HERO, Purpose.EXTREME_CLOSE, Purpose.CROWD_INDIVIDUAL, Purpose.REFERENCED_INSET
        )
        has_char_visual = bool(_HUMAN_VISUAL_RE.search(panel.visual or "") and not _SCENIC_ONLY_RE.search(panel.visual or ""))
        if (has_speaker or is_char_purpose or has_char_visual) and not panel.cast:
            defects.append(f"{panel.panel_id}: character/dialogue panel has empty cast")

    if panel.purpose is not Purpose.REFERENCED_INSET:
        allowed = present_ids if present_ids is not None else ({m.entity_id for m in segment.present_cast} if segment else set())
        if allowed:
            for m in panel.cast:
                eid = m.entity_id
                if eid.startswith(("crowd:", "extra:", "ref:", "unresolved:", "unknown:")) or getattr(m, "invented", False):
                    continue
                if eid not in allowed:
                    defects.append(f"{panel.panel_id}: over-filled cast {eid} ({m.name}) absent from scene present_cast")
    return defects


def resolve_panel_cast_assets(
    panel: Panel,
    segment: Segment | None,
    ref_paths: Mapping[str, Path] | None = None,
    lora_paths: Mapping[str, Path] | None = None,
    *,
    use_loras: bool | None = None,
) -> tuple[list[Path], list[tuple[str, Path, float]]]:
    """Resolve epoch-matched reference portrait paths and LoRA adapter specs for `panel.cast`."""
    from echotales.pipeline.config import get_settings

    allow_loras = get_settings().render_use_untrusted_loras if use_loras is None else bool(use_loras)
    is_past = (panel.layer is Layer.PAST) or (segment is not None and segment.layer is Layer.PAST and (segment.block_from == 0 or panel.layer is Layer.PAST))
    epoch_tag = "past" if is_past else "present"
    refs: list[Path] = []
    loras: list[tuple[str, Path, float]] = []
    seen_refs: set[Path] = set()
    seen_loras: set[Path] = set()

    if allow_loras and lora_paths and (style_lora := lora_paths.get("__style__")):
        sp = Path(style_lora)
        if sp.exists():
            loras.append(("series_style", sp, 0.5))
            seen_loras.add(sp)

    for m in panel.cast:
        eid = m.entity_id
        if not eid or eid.startswith(("crowd:", "extra:", "ref:", "unresolved:", "unknown:")):
            continue
        pid = getattr(m, "persona_id", None) or ""
        if ref_paths:
            for key in (f"{eid}@{pid}", pid, f"{eid}:{epoch_tag}", eid):
                if key and key in ref_paths:
                    rp = Path(ref_paths[key])
                    if rp.exists() and rp not in seen_refs:
                        refs.append(rp)
                        seen_refs.add(rp)
                    break
        if allow_loras and lora_paths:
            for key in (f"{eid}@{pid}", pid, f"{eid}:{epoch_tag}", eid):
                if key and key in lora_paths:
                    lp = Path(lora_paths[key])
                    if lp.exists() and lp not in seen_loras:
                        alias = re.sub(r"[^a-zA-Z0-9_]", "_", key)[-24:]
                        loras.append((alias, lp, 0.75))
                        seen_loras.add(lp)
                    break
    return refs, loras


def audit_compiled_prompts(
    storyboard: Storyboard,
    looks: Looks | None = None,
    mode: OutputMode = OutputMode.COLOUR,
    *,
    present_by_seg: Mapping[str, set[str]] | None = None,
) -> list[str]:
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
        seg = seg_by_id.get(p.segment_id)
        pres_override = present_by_seg.get(p.segment_id) if present_by_seg else None
        defects.extend(validate_panel_cast(p, seg, present_ids=pres_override))
        comp = compile_panel(p, storyboard, looks or {}, mode)
        if comp is None:
            continue
        low = comp.positive.lower()
        if is_manhua and any(w in low for w in ("frock coat", "waistcoat")):
            defects.append(f"{p.panel_id}: Victorian outfit leaked into manhua prompt")
        for bad in ("the person being discussed", "auburn hair", "chestnut brown"):
            if bad in low:
                defects.append(f"{p.panel_id}: stale/fallback phrase {bad!r} in prompt")
        if seg and not (seg.place or "").strip() and p.shape is not Shape.TEXT_ONLY:
            defects.append(f"{p.panel_id}: segment {seg.segment_id} has empty place")
    return defects


def panel_cache_key(
    *,
    prompt: str,
    model_key: str,
    lora_adapters: list[tuple[str, Path, float]],
    width: int,
    height: int,
    seed: int,
) -> str:
    """Content-addressed digest covering prompt + model + LoRA set/weights/files + dimensions + seed."""
    lora_sig: list[list[object]] = []
    for alias, lp, wt in sorted(lora_adapters, key=lambda item: (str(item[0]), str(item[1]))):
        p = Path(lp)
        st = p.stat() if p.exists() else None
        lora_sig.append([
            str(alias),
            p.name,
            round(float(wt), 4),
            st.st_size if st else 0,
            st.st_mtime_ns if st else 0,
        ])
    payload = {
        "prompt": prompt,
        "model_key": model_key,
        "loras": lora_sig,
        "width": int(width),
        "height": int(height),
        "seed": int(seed),
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()[:24]


def draw_storyboard(
    storyboard: Storyboard,
    out_dir: Path,
    looks: Looks | None = None,
    *,
    model_key: str = "z-image-turbo",
    mode: OutputMode = OutputMode.COLOUR,
    ref_paths: Mapping[str, Path] | None = None,
    lora_paths: Mapping[str, Path] | None = None,
    location_plates: Mapping[str, Path] | None = None,
    control_images: Mapping[str, Path] | None = None,
    use_cache: bool = True,
    use_loras: bool | None = None,
    panel_ids: set[str] | None = None,
) -> DrawnStoryboard:
    """Compile every picture panel with B2 and render them in one batch (one model load), `<panel_id>.png` under `out_dir`.

    Uses content-addressed caching (`panel_cache_key` in `render_manifest.json`) so stale images are never silently served
    after a prompt, model, LoRA, size, or seed change, and records exact `rerendered` vs `reused` counts.
    When `panel_ids` is set, renders/reuses only that subset (sentinel-only mode) while keeping existing manifest entries.
    """
    from echotales.pipeline.assets.lora_train import lora_output_path
    from echotales.pipeline.config import get_settings
    from echotales.pipeline.render.compiled_route import generate_compiled_batch
    from echotales.pipeline.render.panels import PanelImageRequest

    allow_loras = get_settings().render_use_untrusted_loras if use_loras is None else bool(use_loras)
    merged_loras = dict(lora_paths or {}) if allow_loras else {}
    if allow_loras and "__style__" not in merged_loras and storyboard.novel_id:
        style_cand = lora_output_path(storyboard.novel_id, is_series_style=True)
        if style_cand.exists():
            merged_loras["__style__"] = style_cand

    out_dir = Path(out_dir)
    manifest_path = out_dir / "render_manifest.json"
    prior_manifest: dict[str, dict] = {}
    if use_cache and manifest_path.exists():
        try:
            loaded = json.loads(manifest_path.read_text())
            if isinstance(loaded, dict):
                prior_manifest = loaded
        except Exception:
            prior_manifest = {}

    seg_by_id = {s.segment_id: s for s in storyboard.segments}
    reqs: list[PanelImageRequest] = []
    req_meta: list[tuple[str, str]] = []
    secs: list[list[tuple[str, str]]] = []
    prompts: dict[str, list[tuple[str, str]]] = {}
    manifest: dict[str, object] = (
        {k: v for k, v in prior_manifest.items() if k != "_summary" and (panel_ids is None or k not in panel_ids)}
        if panel_ids is not None
        else {}
    )
    reused_paths: dict[str, Path] = {}

    for p in storyboard.panels:
        if panel_ids is not None and p.panel_id not in panel_ids:
            continue
        comp = compile_panel(p, storyboard, looks or {}, mode)
        if comp is None:
            continue
        w, h = _SIZE.get(p.shape, _DEFAULT_SIZE)
        refs, loras = resolve_panel_cast_assets(
            p, seg_by_id.get(p.segment_id), ref_paths=ref_paths, lora_paths=merged_loras, use_loras=allow_loras
        )
        loc_plate = location_plates.get(p.segment_id) or location_plates.get(p.panel_id) if location_plates else None
        ctrl_img = control_images.get(p.panel_id) if control_images else None
        cast_sig = "|".join(m.entity_id for m in p.cast)
        seed_input = f"{p.panel_id}:{cast_sig}" if cast_sig else p.panel_id
        seed = zlib.crc32(seed_input.encode()) % 2**31
        extra_tag = f"|loc:{Path(loc_plate).name if loc_plate else ''}|ctrl:{Path(ctrl_img).name if ctrl_img else ''}"
        ckey = panel_cache_key(
            prompt=(comp.positive + extra_tag) if (loc_plate or ctrl_img) else comp.positive,
            model_key=model_key, lora_adapters=loras, width=w, height=h, seed=seed,
        )
        out_img = out_dir / f"{p.panel_id}.png"
        secs.append([(s.label, s.text) for s in comp.sections])
        prompts[p.panel_id] = secs[-1]
        prev_entry = prior_manifest.get(p.panel_id) if isinstance(prior_manifest.get(p.panel_id), dict) else {}
        if use_cache and out_img.exists() and prev_entry.get("cache_key") == ckey:
            reused_paths[p.panel_id] = out_img
            manifest[p.panel_id] = {
                "cache_key": ckey,
                "cache_hit": True,
                "rerendered": False,
                "seed": seed,
                "reference_images": [str(rp) for rp in refs],
                "lora_adapters": [[a, str(lp), wt] for a, lp, wt in loras],
                "conditioned": bool(prev_entry.get("conditioned", False)),
                "conditioning_source": str(prev_entry.get("conditioning_source", "")),
            }
            continue
        req = PanelImageRequest(
            prompt=comp.positive, out_path=out_img, width=w, height=h,
            seed=seed, reference_images=refs, lora_adapters=loras,
            location_plate=loc_plate, control_image=ctrl_img,
        )
        reqs.append(req)
        req_meta.append((p.panel_id, ckey))

    req_secs = [prompts[pid] for pid, _ck in req_meta]
    failed = generate_compiled_batch(reqs, req_secs, model_key, greyscale=mode is OutputMode.MANGA) if reqs else []
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "prompts.json").write_text(json.dumps(prompts, indent=1))
    bad = {r.out_path for r in failed}
    rerendered_paths: dict[str, Path] = {}
    for (pid, ckey), q in zip(req_meta, reqs, strict=True):
        if q.out_path not in bad:
            rerendered_paths[pid] = q.out_path
        manifest[pid] = {
            "cache_key": ckey,
            "cache_hit": False,
            "rerendered": q.out_path not in bad,
            "seed": q.seed,
            "reference_images": [str(rp) for rp in q.reference_images],
            "lora_adapters": [[a, str(lp), wt] for a, lp, wt in q.lora_adapters],
            "conditioned": bool(q.last_conditioned),
            "conditioning_source": q.last_conditioning_source,
        }
    manifest["_summary"] = {
        "model_key": model_key,
        "panels_total": len(prompts),
        "panels_rerendered": len(rerendered_paths),
        "panels_reused_from_cache": len(reused_paths),
    }
    manifest_path.write_text(json.dumps(manifest, indent=2))
    images_out = {**reused_paths, **rerendered_paths}
    return DrawnStoryboard(images_out, prompts, rerendered=len(rerendered_paths), reused=len(reused_paths))
