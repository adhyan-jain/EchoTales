"""General cross-chapter grounding extractors for Phase 2 (zero novel or chapter hardcodes).

Provides pre-planning LLM passes (with deterministic structural fallbacks for offline/unit tests):
1. Narration Classifier (`drawable` | `actable` | `needed_exposition` | `redundant`).
2. Semantic Story-Fact Extractor (`extract_story_facts`) & Setup Coverage Audit (`audit_story_coverage`).
3. Speaker, Gender, Affect & Reaction Trigger Pre-Pass (`tag_scene_speakers`).
4. Per-Scene Prop & Condition State Ledger (`extract_scene_ledger`) from local source evidence.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Literal

from echotales.core.store import Store
from echotales.pipeline.llm.tasks import Task
from echotales.pipeline.storyboard.inputs import ChapterInput, Line, Scene
from echotales.pipeline.storyboard.scene_objects import (
    absent_pattern,
    block_evidence,
    scene_object_phrases,
)
from echotales.pipeline.storyboard.schema import LetterKind, Panel, Segment
from pydantic import BaseModel, Field

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# 1. Narration Classifier
# ---------------------------------------------------------------------------

NarrationClass = Literal["drawable", "actable", "needed_exposition", "redundant"]
NARRATION_TAG_BATCH_SIZE = 20

# Ticket 18's standing group lost an explicit kowtow before camera direction.
_DRAWABLE_RE = re.compile(
    r"\b(?:stood|standing|knelt|kneeling|kowtow(?:s|ed|ing)?|bowed|sat|sitting|turned|stepped back|recoiled|charged|rushed|clenched|"
    r"robes?|blood|wound|tears?|sweat|rain|sunset|moonlight|lantern|table|tablets|incense|window|cliff|hall|sky|eyes?)\b",
    re.I,
)
_ACTABLE_RE = re.compile(
    r"\b(?:calm|indifferent|wary|worried|furious|laughed|smirked|sighed|glared|trembled|feared|sneered|cold gaze|determined)\b",
    re.I,
)
_ATTRIBUTION_TAG_RE = re.compile(
    r"(?:said|spoke|replied|asked|answered|whispered|murmured|shouted|added|coughed)\s*[,:;.]?\s*$",
    re.I,
)
_EXPOSITION_RE = re.compile(
    r"\b(?:years?\s+(?:ago|later|earlier)|earth|reborn|five hundred|grade|talent|level|ranked|ceremony|every year|"
    r"meanwhile|ancestors|secret|history|legend|continent|faction)\b",
    re.I,
)


class LNarrationTag(BaseModel):
    ref: str
    classification: NarrationClass
    visual_or_acting_hint: str = ""


class LNarrationTagList(BaseModel):
    items: list[LNarrationTag] = Field(default_factory=list)


_NARR_SYSTEM = """Classify each NARRATION line for a webtoon adapter:
- "drawable": physical action, clothing, weather, object, or setting we can show in the art -> visual direction, NO caption.
- "actable": emotion, inner demeanor, posture, laugh, sigh, glare -> facial acting/pose, NO caption.
- "needed_exposition": world-building, backstory, rank/grade, setup needed for plot clarity -> short caption or visual inset.
- "redundant": duplicates nearby dialogue or purely decorative filler -> drop.
Choose captions when they convey information the audience needs; do not apply a fixed quota."""


def _deterministic_classify_narration(lines: list[Line]) -> dict[str, LNarrationTag]:
    out: dict[str, LNarrationTag] = {}
    for ln in lines:
        if ln.kind != "narration":
            continue
        txt = ln.text.strip()
        if _ATTRIBUTION_TAG_RE.search(txt) and len(txt.split()) <= 16:
            cls: NarrationClass = "actable"
        elif _EXPOSITION_RE.search(txt):
            cls = "needed_exposition"
        elif _ACTABLE_RE.search(txt) and not _DRAWABLE_RE.search(txt):
            cls = "actable"
        elif _DRAWABLE_RE.search(txt):
            cls = "drawable"
        elif len(txt.split()) <= 10:
            cls = "redundant"
        else:
            cls = "needed_exposition"
        out[ln.id] = LNarrationTag(ref=ln.id, classification=cls, visual_or_acting_hint=txt[:120])
    return out


def classify_narration(
    inp: ChapterInput, *, client: Any | None = None
) -> dict[str, LNarrationTag]:
    """Classify narration in bounded batches before storyboard window planning."""
    narr = [ln for ln in inp.lines if ln.kind == "narration"]
    if not narr:
        return {}
    fallback = _deterministic_classify_narration(narr)
    if client is None:
        return fallback
    tagged = dict(fallback)
    # The chapter-wide list can exceed the model's output-token cap even when
    # its prompt fits. Small bounded batches keep completions parseable and
    # preserve deterministic labels for any failed or omitted items.
    for start in range(0, len(narr), NARRATION_TAG_BATCH_SIZE):
        batch = narr[start : start + NARRATION_TAG_BATCH_SIZE]
        rows = [f"[b{ln.block}] {ln.id}: {ln.text.strip()[:220]}" for ln in batch]
        prompt = "Classify every narration line in this batch; return exactly one item per ID:\n" + "\n".join(rows) + "\nOUTPUT JSON:"
        try:
            res = client.complete(
                Task.STORYBOARD, prompt, LNarrationTagList, system=_NARR_SYSTEM,
                novel_id=inp.novel_id, chapter=inp.chapter,
            )
        except Exception as exc:
            log.warning("narration classifier batch %d fell back to structural rules: %s", start // NARRATION_TAG_BATCH_SIZE, exc)
            continue
        for item in getattr(getattr(res, "value", None), "items", []) or []:
            if item.ref in tagged:
                tagged[item.ref] = item
    return tagged


def compute_narration_caption_share(panels: list[Panel], inp: ChapterInput) -> float:
    """Fraction of total chapter narration words rendered inside `LetterKind.NARRATION` caption boxes."""
    total_words = sum(len((ln.text or "").split()) for ln in inp.lines if ln.kind == "narration")
    if total_words <= 0:
        return 0.0
    cap_words = sum(
        len((lt.text or "").split())
        for p in panels
        for lt in p.letters
        if lt.kind is LetterKind.NARRATION
    )
    return round(cap_words / total_words, 4)


# ---------------------------------------------------------------------------
# 2. Semantic Story-Fact Extraction & Coverage Audit
# ---------------------------------------------------------------------------


class StoryFact(BaseModel):
    fact_id: str
    source_blocks: list[int] = Field(default_factory=list)
    summary: str
    is_setup: bool = False
    conveyance_hint: Literal["dialogue", "caption", "visual"] = "dialogue"


class LStoryFactList(BaseModel):
    facts: list[StoryFact] = Field(default_factory=list)


_FACT_SYSTEM = """Extract 15 to 30 concise narrative STORY FACTS from this chapter so no critical plot point or foreshadowing
is dropped during panel adaptation. Mark `is_setup: true` for character introductions, power/rank facts, mysteries, or
setups needed for later chapters. Always cite exact `source_blocks` numbers; identify hypotheticals and memories as such, never as factual present events."""


def _deterministic_extract_facts(inp: ChapterInput) -> list[StoryFact]:
    facts: list[StoryFact] = []
    for idx, ln in enumerate(inp.lines):
        if len((ln.text or "").split()) < 6:
            continue
        is_setup = bool(_EXPOSITION_RE.search(ln.text)) or (ln.kind != "narration" and len(ln.text.split()) >= 8)
        if not is_setup and idx % 3 != 0:
            continue
        facts.append(StoryFact(
            fact_id=f"f{len(facts) + 1:02d}",
            source_blocks=[ln.block],
            summary=ln.text.strip(),
            is_setup=is_setup,
            conveyance_hint="caption" if ln.kind == "narration" and _EXPOSITION_RE.search(ln.text) else "dialogue",
        ))
        if len(facts) >= 28:
            break
    return facts


def extract_story_facts(inp: ChapterInput, *, client: Any | None = None) -> list[StoryFact]:
    """Extract 15-30 salient story facts (including setup facts) from the chapter."""
    if client is None:
        return _deterministic_extract_facts(inp)
    rows = [f"[b{b}] {inp.blocks[b].strip()}" for b in inp.block_ids if inp.blocks[b].strip()]
    prompt = "CHAPTER BLOCKS:\n" + "\n".join(rows) + "\nExtract 15-30 key story facts as JSON:"
    try:
        res = client.complete(Task.STORYBOARD, prompt, LStoryFactList, system=_FACT_SYSTEM, novel_id=inp.novel_id, chapter=inp.chapter)
        facts = [f for f in (getattr(res.value, "facts", None) or []) if f.summary.strip() and f.source_blocks]
        return facts[:30] if len(facts) >= 5 else _deterministic_extract_facts(inp)
    except Exception as exc:
        log.warning("story fact extraction fell back deterministically: %s", exc)
        return _deterministic_extract_facts(inp)


_STOP_TOKENS = frozenset({
    "the", "and", "for", "that", "this", "with", "from", "have", "were", "was", "been", "into", "their", "they", "his",
    "her", "she", "him", "you", "your", "are", "but", "not", "all", "can", "will", "just", "over", "then", "also",
})


def _content_tokens(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]{3,}", (text or "").lower()) if w not in _STOP_TOKENS}


def audit_story_coverage(panels: list[Panel], facts: list[StoryFact]) -> dict[str, Any]:
    """Verify which story facts & `is_setup` facts are conveyed in panel dialogue, captions, or visual directions."""
    if not facts:
        return {"total_facts": 0, "conveyed_facts": 0, "coverage_pct": 100.0, "missing_setup_facts": []}
    panel_blobs: list[tuple[set[int], set[str]]] = []
    for p in panels:
        blks = set(p.source_blocks or ())
        toks = _content_tokens(p.visual + " " + " ".join(lt.text for lt in p.letters))
        panel_blobs.append((blks, toks))

    conveyed = 0
    missing_setup: list[StoryFact] = []
    for f in facts:
        f_toks = _content_tokens(f.summary)
        f_blks = set(f.source_blocks or ())
        matched = False
        for p_blks, p_toks in panel_blobs:
            blk_hit = bool(f_blks & p_blks) if f_blks else False
            overlap = len(f_toks & p_toks)
            need = max(1, min(3, len(f_toks) // 2)) if f_toks else 0
            if (blk_hit and overlap >= max(1, need - 1)) or (f_toks and overlap >= max(2, need)):
                matched = True
                break
        if matched:
            conveyed += 1
        elif f.is_setup:
            missing_setup.append(f)

    pct = round(100.0 * conveyed / len(facts), 1)
    return {
        "total_facts": len(facts),
        "conveyed_facts": conveyed,
        "coverage_pct": pct,
        "missing_setup_facts": missing_setup,
    }


# ---------------------------------------------------------------------------
# 3. Speaker, Gender, Affect & Reaction Pre-Pass
# ---------------------------------------------------------------------------


class LSpeakerTag(BaseModel):
    ref: str
    speaker_label: str = ""
    gender: Literal["male", "female", "unknown"] = "unknown"
    age_band: str = "adult"
    emotion: str = "tense"
    is_crowd: bool = False
    crowd_descriptor: str = ""
    reaction_trigger: bool = False


class LSpeakerTagList(BaseModel):
    items: list[LSpeakerTag] = Field(default_factory=list)


_SPEAKER_SYSTEM = """Tag every dialogue/thought line in this scene BEFORE drawing panels:
- speaker_label: character name, title, or unique crowd role (e.g. "Accuser 1", "Elder 2"). NEVER use the name of a character merely being shouted AT or talked about inside quotes!
- gender: "male", "female", or "unknown" strictly from pronouns and text cues.
- emotion: specific visible emotion ("laughing_defiant", "sneering", "enraged", "terrified", "reverent", "cold", etc.).
- is_crowd / crowd_descriptor: if unnamed/crowd speaker, summarize distinct visual/affect cues from the scene prose.
- reaction_trigger: true if this line shocks, mocks, or draws visible reaction from bystanders."""


def tag_scene_speakers(
    inp: ChapterInput, seg: Segment | Scene, lines: list[Line], *, client: Any | None = None
) -> dict[str, LSpeakerTag]:
    """Produce speaker gender, age, emotion, and reaction tags per line id in a scene."""
    out: dict[str, LSpeakerTag] = {}
    crowd_counter = 0
    for ln in lines:
        if ln.kind == "narration":
            continue
        low = ln.text.lower()
        sp = (ln.speaker_name or "").strip()
        is_crowd = not sp or not ln.speaker_id or str(ln.speaker_id).startswith(("crowd:", "unknown:", "unresolved:"))
        if not sp or is_crowd:
            crowd_counter += 1
            sp = sp or f"Speaker_{crowd_counter}"
        gender: Literal["male", "female", "unknown"] = "unknown"
        if re.search(r"\b(she|her|hers|woman|lady|maiden|girl|mother|sister)\b", low):
            gender = "female"
        elif re.search(r"\b(he|his|him|man|boy|father|brother|old bastard)\b", low):
            gender = "male"
        emo = "tense"
        if "!" in ln.text and any(w in low for w in ("die", "bastard", "damn", "kill", "hate", "insult", "sins")):
            emo = "rage"
        elif any(w in low for w in ("haha", "laugh", "smile", "dream")):
            emo = "laughing_defiant"
        elif "?" in ln.text and any(w in low for w in ("careful", "what are you", "laughing")):
            emo = "wary"
        out[ln.id] = LSpeakerTag(
            ref=ln.id, speaker_label=sp, gender=gender, emotion=emo,
            is_crowd=is_crowd, reaction_trigger=(emo in ("rage", "laughing_defiant") or "!" in ln.text),
        )
    if client is None or not out:
        return out
    rows = [f"[b{ln.block}] {ln.id} ({ln.speaker_name or 'crowd'}): {ln.text[:220]}" for ln in lines if ln.kind != "narration"]
    if not rows:
        return out
    prompt = f"SCENE ({seg.place or 'unknown'}):\n" + "\n".join(rows) + "\nOUTPUT JSON:"
    try:
        res = client.complete(Task.STORYBOARD, prompt, LSpeakerTagList, system=_SPEAKER_SYSTEM, novel_id=inp.novel_id, chapter=inp.chapter)
        for item in getattr(res.value, "items", []) or []:
            if item.ref in out:
                if item.is_crowd:
                    roster_names = {r.name.lower() for r in inp.roster if r.name}
                    if item.speaker_label.strip().lower() in roster_names:
                        item.speaker_label = item.crowd_descriptor[:28].strip() or f"Speaker ({item.ref})"
                out[item.ref] = item
    except Exception as exc:
        log.warning("speaker pre-pass fell back deterministically: %s", exc)
    return out


# ---------------------------------------------------------------------------
# 4. Per-Scene Prop & Condition State Ledger
# ---------------------------------------------------------------------------


class LedgerCharacterCondition(BaseModel):
    character: str
    entity_id: str = ""
    age_band: str = ""
    clothing: str = ""
    posture: str = ""
    wounds_side_anchor: str = ""
    is_expressionless_stated: bool = False


class LedgerProp(BaseModel):
    name: str
    owner: str = ""
    visible: bool = True
    symbolic_only: bool = False
    canon_uncertain: bool = False
    evidence_blocks: list[int] = Field(default_factory=list)


class LSceneStateLedger(BaseModel):
    segment_id: str = ""
    characters: list[LedgerCharacterCondition] = Field(default_factory=list)
    props: list[LedgerProp] = Field(default_factory=list)
    required_environment: list[str] = Field(default_factory=list)
    crowd_descriptors: list[str] = Field(default_factory=list)
    match_cut_anchor: str = ""


_LEDGER_SYSTEM = """Extract a factual SCENE STATE LEDGER from these exact scene blocks (no external guesses):
- characters: explicit age_band ("middle-aged", "teen", "elder", etc.), explicit clothing colour/style, posture ("kneeling with eyes closed", "standing at window"), and fixed wounds side anchor. Set is_expressionless_stated=true ONLY if text says expressionless/stoic.
- props: record only objects explicitly described as symbolic or not physically present in these blocks. Cite evidence_blocks and set visible=false.
- crowd_descriptors: distinct individual character types mentioned in crowd prose.
- match_cut_anchor: shared visual anchor if scene opens or closes on a visual echo."""


def extract_scene_ledger(
    store: Store | None,
    inp: ChapterInput,
    seg: Segment | Scene,
    lines: list[Line],
    *,
    client: Any | None = None,
) -> LSceneStateLedger:
    """Build the scene ledger from its own source blocks."""
    seg_id = getattr(seg, "segment_id", f"seg_{seg.block_from}_{seg.block_to}")
    ledger = LSceneStateLedger(segment_id=seg_id)
    scene_prose = " ".join(inp.blocks.get(b, "") for b in range(seg.block_from, seg.block_to + 1))
    scene_text = "\n".join(f"[b{ln.block}] {ln.text.strip()}" for ln in lines) or scene_prose
    if client is not None and scene_text.strip():
        prompt = f"SCENE (layer={seg.layer.value}, blocks {seg.block_from}-{seg.block_to}):\n{scene_text[:5500]}\nOUTPUT JSON:"
        try:
            res = client.complete(Task.STORYBOARD, prompt, LSceneStateLedger, system=_LEDGER_SYSTEM, novel_id=inp.novel_id, chapter=inp.chapter)
            if isinstance(getattr(res, "value", None), LSceneStateLedger):
                ledger = res.value
                ledger.segment_id = seg_id
        except Exception as exc:
            log.warning("scene ledger extraction fell back cleanly: %s", exc)
    # Model labels can introduce materials or promote addressees into objects.
    # Only the deterministic source phrases supply drawable environment.
    evidence = [block_evidence(inp.blocks.get(b, "")) for b in range(seg.block_from, seg.block_to + 1)]
    blocked = absent_pattern(
        {term for block in evidence for term in block.absent},
        {term for block in evidence for term in block.present},
    )
    ledger.required_environment = scene_object_phrases([item for block in evidence for item in block.objects], blocked)
    ledger.props = [prop for prop in ledger.props if not prop.visible or prop.symbolic_only or prop.canon_uncertain]
    for prop in ledger.props:
        prop.visible = False
        prop.symbolic_only = True
    return ledger
