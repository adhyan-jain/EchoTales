"""General cross-chapter Storyboard Critic (zero novel/chapter hardcodes).

Runs deterministic Phase 1 + Phase 2 grounding/audit passes and optional lightweight LLM patch refinement:
1. SFX prose grounding (drops ungrounded explosion/rain SFX; attaches BOOM only at attested surge/detonation blocks).
2. Narration classification (`drawable` -> visual, `actable` -> emotion/pose, preserving needed exposition).
3. Poem reciter staging + card punctuation cleanup + 3rd-person `THOUGHT` -> `NARRATION` + `<=25w` bubble split + light MTL polish.
4. General Phase 2 audits via `qa_audits`: OTS >= 2 distinct cast, `<=2` identical consecutive Shot sizes,
   `<=3` identical expression streaks, MinorCastSheet distinct crowd slots, SceneStateLedger attribute/canon prop enforcement,
   missing setup StoryFact restoration, and unanchored addition pruning.
"""

from __future__ import annotations

import re
from typing import Any

from echotales.core.store import Store
from echotales.pipeline.llm.tasks import Task
from echotales.pipeline.storyboard.inputs import ChapterInput
from echotales.pipeline.storyboard.schema import (
    CastMember,
    Letter,
    LetterKind,
    Purpose,
    Segment,
    Shape,
    Shot,
)
from echotales.pipeline.storyboard.validators import Report, WPanel, is_exact_source_block_narration
from pydantic import BaseModel, Field

_BOOM_BLOCK_RE = re.compile(r"\b(boom|bang|explod\w*|self[- ]detonat\w*|blinding surge|shatter\w*|blast)\b", re.I)
_RAIN_CUE_RE = re.compile(r"\b(rain|raindrops?|drizzl\w*|downpour|pitter[- ]patter)\b", re.I)
_FIRST_PERSON_RE = re.compile(r"\b(I|I'm|I've|I'll|I'd|my|me|mine|we|we're|our|ours)\b")
_THIRD_PERSON_VERB_RE = re.compile(
    r"\b(?:sighed|thought|laughed|smiled|frowned|glanced|looked|watched|whispered|murmured|closed|stood|walked)\b",
    re.I,
)
_STATIC_VISUAL_NARR_RE = re.compile(
    r"\b(?:robes?\s+(?:worn|torn|soaked|stained)|pool of blood|hair (?:was )?(?:disheveled|loose|tied)|covered in blood|blood flowed)\b",
    re.I,
)
_STAGE_ACTING_RE = re.compile(
    r"\b(?:lightly laughed|let out a (?:big |loud )?laugh|sighed|smiled (?:softly|faintly|coldly)|shook (?:his|her) head|"
    r"slowly dispersed|walked out|stepped back|clenched (?:his|her) fists?|quietly looked)\b"
    r"|(?:said|spoke|replied|asked|answered|whispered|murmured|shouted|added|coughed)\s*[,:;.]?\s*$",
    re.I,
)
MAX_BUBBLE_WORDS = 25


class CriticPatchOut(BaseModel):
    panel_index: int
    omit_narration_indices: list[int] = Field(default_factory=list)
    emotion: str = ""
    visual_suffix: str = ""
    remove_sfx: bool = False


class SceneCriticOut(BaseModel):
    patches: list[CriticPatchOut] = Field(default_factory=list)


def _polish_mtl_text(text: str) -> str:
    """Light grammar smoothing on translated prose while preserving character voice."""
    t = re.sub(r"\s+", " ", text or "").strip()
    t = re.sub(r"\bThis is the hopes\b", "These are the hopes", t, flags=re.I)
    t = re.sub(r"\bsighed in his heart emotionally\b", "sighed inward", t, flags=re.I)
    t = re.sub(r"\s+([,.!?;:])", r"\1", t)
    return t


def _split_text_to_word_cap(text: str, max_words: int = MAX_BUBBLE_WORDS) -> list[str]:
    """Split dialogue/thought text into chunks each strictly `<= max_words` words along natural boundaries."""
    words = text.split()
    if len(words) <= max_words:
        return [text]
    clauses = [c.strip() for c in re.split(r"(?<=[.!?])\s+|(?<=[,;—])\s+", text) if c.strip()]
    chunks: list[str] = []
    cur = ""
    for cl in clauses:
        if len(cl.split()) > max_words:
            if cur:
                chunks.append(cur)
                cur = ""
            cw = cl.split()
            for i in range(0, len(cw), max_words):
                chunks.append(" ".join(cw[i:i + max_words]))
            continue
        cand = f"{cur} {cl}".strip() if cur else cl
        if len(cand.split()) <= max_words:
            cur = cand
        else:
            chunks.append(cur)
            cur = cl
    if cur:
        chunks.append(cur)
    return chunks or [" ".join(words[:max_words])]


def enforce_bubble_word_limit(
    letters: list[Letter],
    *,
    max_words: int = MAX_BUBBLE_WORDS,
    cast_names: tuple[str, ...] = (),
) -> list[Letter]:
    """Strip trailing card punctuation, fix 3rd-person `THOUGHT` -> `NARRATION`, polish MTL text, and split bubbles > `max_words`."""
    speech_kinds = {LetterKind.SPEECH, LetterKind.SHOUT, LetterKind.WHISPER, LetterKind.DREAD, LetterKind.THOUGHT, LetterKind.MEMORY}
    out: list[Letter] = []
    for lt in letters:
        # Source-linked wording is protected. Splitting or polishing would make
        # its span ID refer to different text and can silently lose information.
        if lt.source_span_id:
            out.append(lt)
            continue
        txt = _polish_mtl_text(lt.text)
        if lt.kind in (LetterKind.TIME_PLACE, LetterKind.NAME_CARD):
            out.append(lt.model_copy(update={"text": txt.rstrip(" ,;:")}))
            continue
        kind = lt.kind
        if kind is LetterKind.THOUGHT and not _FIRST_PERSON_RE.search(txt):
            has_name = any(n and n.lower() in txt.lower() for n in cast_names)
            if has_name or _THIRD_PERSON_VERB_RE.search(txt):
                kind = LetterKind.NARRATION
        if kind in speech_kinds and len(txt.split()) > max_words:
            for idx_c, part in enumerate(_split_text_to_word_cap(txt, max_words=max_words)):
                out.append(lt.model_copy(update={
                    "kind": kind,
                    "text": part,
                    "source_span_id": lt.source_span_id if idx_c == 0 else None,
                }))
        else:
            out.append(lt.model_copy(update={"kind": kind, "text": txt}))
    return out


def enforce_shot_variety(
    wps: list[WPanel], *, max_consecutive: int = 2, report: Report | None = None, allow_repetition: bool = False,
) -> int:
    """Break streaks of more than `max_consecutive` identical `Shot` values while keeping dramatic coherence."""
    if allow_repetition:
        return 0
    cycle = (Shot.MEDIUM_CLOSE, Shot.CLOSE, Shot.WIDE, Shot.LOW_ANGLE, Shot.MEDIUM)
    changed = 0
    prev_shot: Shot | None = None
    run = 0
    for idx, w in enumerate(wps):
        p = w.panel
        if p.shape is Shape.TEXT_ONLY:
            prev_shot = None
            run = 0
            continue
        if p.shot == prev_shot:
            run += 1
        else:
            prev_shot = p.shot
            run = 1
        if run > max_consecutive:
            nxt = next((s for s in cycle[idx % len(cycle):] + cycle[:idx % len(cycle)] if s != prev_shot), Shot.CLOSE)
            p.shot = nxt
            prev_shot = nxt
            run = 1
            changed += 1
            if report is not None:
                report.note("shot_variety", f"broke >{max_consecutive} shot streak -> {nxt.value}", p.panel_id or str(idx))
    return changed


def _seg_by_id(segments: list[Segment]) -> dict[str, Segment]:
    return {s.segment_id: s for s in segments}


def _resolve_lead_actor(segments: list[Segment], inp: ChapterInput) -> CastMember | None:
    """Identify the dominant protagonist across segments/roster purely by block/line frequency."""
    pool: list[CastMember] = []
    for s in segments:
        pool.extend(s.present_cast)
        pool.extend(s.referenced_cast)
    for r in inp.roster:
        if not any(m.entity_id == r.entity_id for m in pool):
            pool.append(CastMember(entity_id=r.entity_id, name=r.name, look=r.look or "", look_source="dossier"))
    candidates = [m for m in pool if m.entity_id and not m.entity_id.startswith(("crowd:", "unresolved:", "extra:"))]
    if not candidates:
        return None
    full_text = " ".join(inp.blocks.values()).lower()
    return max(candidates, key=lambda m: full_text.count(m.name.lower()))


def deterministic_critic_pass(
    wps: list[WPanel],
    segments: list[Segment],
    inp: ChapterInput,
    report: Report,
    *,
    store: Store | None = None,
    story_facts: list[Any] | None = None,
    narration_tags: dict[str, Any] | None = None,
    speaker_tags: dict[str, Any] | None = None,
    ledgers: dict[str, Any] | None = None,
    contextual_direction: bool = False,
) -> list[WPanel]:
    """Novel-agnostic Phase 1 + Phase 2 critic pass (SFX grounding, narration pruning, cast/ledger/coverage/OTS audits)."""
    from echotales.pipeline.storyboard.qa_audits import (
        apply_minor_cast_and_ledger,
        audit_and_prune_additions,
        enforce_expression_variety,
        enforce_ots_two_cast_rule,
        repair_missing_setup_facts,
    )
    from echotales.pipeline.storyboard.story_grounding import (
        classify_narration,
        extract_scene_ledger,
        extract_story_facts,
        tag_scene_speakers,
    )

    seg_map = _seg_by_id(segments)
    lead_actor = _resolve_lead_actor(segments, inp)
    line_by_span = {ln.span_id: ln for ln in inp.lines if ln.span_id}

    if narration_tags is None:
        narration_tags = classify_narration(inp, client=None)
    if story_facts is None:
        story_facts = extract_story_facts(inp, client=None)
    if speaker_tags is None:
        speaker_tags = {}
        for s in segments:
            s_lines = [ln for ln in inp.lines if s.block_from <= ln.block <= s.block_to]
            speaker_tags.update(tag_scene_speakers(inp, s, s_lines, client=None))
    if ledgers is None:
        ledgers = {}
        for s in segments:
            s_lines = [ln for ln in inp.lines if s.block_from <= ln.block <= s.block_to]
            ledgers[s.segment_id] = extract_scene_ledger(store, inp, s, s_lines, client=None)

    seen_texts: set[str] = set()
    boom_added_seg: set[str] = set()
    kept_wps: list[WPanel] = []
    prev_visual = ""

    for idx, w in enumerate(wps):
        p = w.panel
        seg = seg_map.get(p.segment_id, segments[0])
        prose = " ".join(inp.blocks.get(b, "") for b in (p.source_blocks or ()))
        seg_prose = " ".join(inp.blocks.get(b, "") for b in range(seg.block_from, seg.block_to + 1))
        prose_low = prose.lower()

        # 1. Ground SFX in attested prose blocks
        kept_sfx_clean: list[Letter] = []
        for lt in p.letters:
            if lt.kind is LetterKind.SFX:
                txt = lt.text.strip().upper()
                if ("PITTER" in txt or "PATTER" in txt) and not _RAIN_CUE_RE.search(prose or seg_prose):
                    report.note("critic_sfx", "dropped ungrounded rain SFX", p.panel_id or str(idx))
                    continue
                if any(k in txt for k in ("BOOM", "BANG", "BLAST", "CRASH")):
                    if not _BOOM_BLOCK_RE.search(prose):
                        report.note("critic_sfx", "dropped premature explosion SFX", f"{p.panel_id or idx}: {txt}")
                        continue
                    boom_added_seg.add(seg.segment_id)
            kept_sfx_clean.append(lt)
        if (
            seg.segment_id not in boom_added_seg
            and _BOOM_BLOCK_RE.search(prose_low + " " + (p.visual or "").lower())
            and not any(lt.kind is LetterKind.SFX for lt in kept_sfx_clean)
        ):
            kept_sfx_clean.append(Letter(kind=LetterKind.SFX, text="BOOM!"))
            boom_added_seg.add(seg.segment_id)
        p.letters = kept_sfx_clean

        # 2. Bind any spoken speaker_id / poem reciter / character-beat cast safely
        if not p.cast and p.shape is not Shape.TEXT_ONLY:
            for lt in p.letters:
                if lt.speaker_id:
                    found = next((m for m in seg.present_cast if m.entity_id == lt.speaker_id), None)
                    if found:
                        p.cast = [found]
                        break
            if not p.cast and any(lt.kind is LetterKind.POEM for lt in p.letters):
                actor = next((m for m in seg.present_cast if not m.entity_id.startswith("crowd:")), None) or lead_actor
                if actor:
                    p.cast = [actor]
            from echotales.pipeline.config import get_settings

            if not p.cast and (
                p.purpose in (Purpose.DIALOGUE, Purpose.REACTION, Purpose.HERO, Purpose.EXTREME_CLOSE, Purpose.CROWD_INDIVIDUAL)
                or (re.search(r"\b(?:eyes?|hands?|palms?|erupts|figure|elders?|kneel|sit)\b", (p.visual or ""), re.I) and "no people" not in (p.visual or "").lower())
            ):
                if get_settings().storyboard_forward_cast_completion:
                    if seg.present_cast:
                        p.cast = [seg.present_cast[0]]
                    elif lead_actor is not None:
                        p.cast = [lead_actor]
                elif p.purpose in (Purpose.DIALOGUE, Purpose.CROWD_INDIVIDUAL):
                    p.cast = [CastMember(entity_id="unresolved:pending", name="Unresolved Speaker", invented=True)]
                    report.note("unresolved_cast", "dialogue/crowd panel cast unresolved (forward completion disabled)", p.panel_id or "")

        # 3. Poem framing: never leave poem panel on anonymous disembodied eyes
        if any(lt.kind is LetterKind.POEM for lt in p.letters):
            if p.shot is Shot.EXTREME_CLOSE:
                p.shot = Shot.MEDIUM_CLOSE
            if not p.visual or "eye" in p.visual.lower():
                who = p.cast[0].name if p.cast else "The speaker"
                p.visual = f"{who} stands in dramatic silhouette against {seg.place or 'the open backdrop'}"

        # 4. General narration pruning via `narration_tags` + acting/static checks + bubble <=25w cap
        pruned_letters: list[Letter] = []
        for lt in p.letters:
            if lt.kind is not LetterKind.SFX:
                norm_t = re.sub(r"\W+", "", lt.text.lower())[:90]
                if norm_t and norm_t in seen_texts and not lt.source_span_id:
                    report.note("critic_dedup", "dropped duplicate letter", p.panel_id or str(idx))
                    continue
                if norm_t:
                    seen_texts.add(norm_t)
            if lt.kind is LetterKind.NARRATION:
                txt = lt.text.strip()
                ln_obj = line_by_span.get(lt.source_span_id) if lt.source_span_id else None
                ntag = narration_tags.get(ln_obj.id) if (ln_obj and narration_tags) else None
                ncls = getattr(ntag, "classification", "")
                if ncls in ("drawable", "actable", "redundant"):
                    cue = getattr(ntag, "visual_or_acting_hint", "") or txt[:90]
                    if ncls == "actable":
                        p.emotion = p.emotion or "tense"
                        if cue.lower() not in (p.visual or "").lower():
                            p.visual = f"{p.visual.rstrip('. ')}; {cue}".strip("; ")
                    elif ncls == "drawable" and cue.lower() not in (p.visual or "").lower():
                        p.visual = f"{p.visual.rstrip('. ')}; {cue}".strip("; ")
                    report.note("critic_narrator", f"converted {ncls} narration to art/acting", p.panel_id or str(idx))
                    continue
                if ncls == "needed_exposition":
                    pruned_letters.append(lt)
                    continue
                if _STATIC_VISUAL_NARR_RE.search(txt) and p.cast:
                    if txt[:80].lower() not in (p.visual or "").lower():
                        p.visual = f"{p.visual.rstrip('. ')}; {txt[:80]}".strip("; ")
                    report.note("critic_narrator", "folded static description narration into visual", p.panel_id or str(idx))
                    continue
                if _STAGE_ACTING_RE.search(txt) and len(txt.split()) <= 26:
                    if "laugh" in txt.lower() and not p.emotion:
                        p.emotion = "laughing_defiant"
                    if txt[:80].lower() not in (p.visual or "").lower():
                        p.visual = f"{p.visual.rstrip('. ')}; {txt[:80]}".strip("; ")
                    report.note("critic_narrator", "folded stage direction narration into acting", p.panel_id or str(idx))
                    continue
            pruned_letters.append(lt)

        cast_names = tuple(m.name for m in p.cast if m.name)
        if lead_actor and lead_actor.name and lead_actor.name not in cast_names:
            cast_names = (*cast_names, lead_actor.name)
        p.letters = enforce_bubble_word_limit(pruned_letters, max_words=MAX_BUBBLE_WORDS, cast_names=cast_names)

        # 5. Scrub leaked quoted prose from `visual` so image model does not draw text captions
        if p.visual.lstrip().startswith(";"):
            p.visual = p.visual.lstrip("; ")
        if ": “" in p.visual or ': "' in p.visual or ": ……" in p.visual:
            p.visual = p.visual.split(":", 1)[0].strip()
        if p.visual.strip().startswith(("“", "\"", "……")):
            p.visual = ""
        if not p.visual.strip() and p.shape is not Shape.TEXT_ONLY:
            who = ", ".join(m.name for m in p.cast[:2]) if p.cast else "The scene"
            emo_hint = f", {p.emotion} expression" if p.emotion else ""
            p.visual = f"{who} inside {seg.place or 'the setting'}{emo_hint}"

        # 6. Drop ungrounded silent filler or silent exact-duplicate panel
        if not p.source_blocks and not p.letters and p.purpose in (Purpose.REACTION, Purpose.INSERT):
            report.note("critic_filler", "dropped ungrounded silent filler panel", p.panel_id or str(idx))
            continue
        if (
            not p.letters and prev_visual and p.visual
            and p.visual[:50].lower() == prev_visual[:50].lower()
            and p.purpose not in (Purpose.ESTABLISHING, Purpose.COLD_OPEN, Purpose.TIME_PLACE_CARD)
        ):
            report.note("critic_dedup", "dropped redundant silent near-duplicate panel", p.panel_id or str(idx))
            continue

        prev_visual = p.visual
        kept_wps.append(w)

    # 7. General Phase 2 multi-panel audits (minor-cast slots, ledger props/clothes/posture, OTS >=2, shot & emotion variety, coverage, additions)
    apply_minor_cast_and_ledger(kept_wps, segments, store, inp, ledgers, speaker_tags, report)
    enforce_ots_two_cast_rule(kept_wps, report)
    enforce_expression_variety(
        kept_wps, ledgers, speaker_tags, report, inp=inp, break_streaks=not contextual_direction,
    )
    enforce_shot_variety(kept_wps, max_consecutive=2, report=report, allow_repetition=contextual_direction)
    repair_missing_setup_facts(kept_wps, segments, inp, story_facts, report)
    audit_and_prune_additions(kept_wps, ledgers, inp, report)
    return kept_wps


def run_storyboard_critic(
    wps: list[WPanel],
    segments: list[Segment],
    inp: ChapterInput,
    report: Report,
    *,
    client: Any = None,
    store: Store | None = None,
    story_facts: list[Any] | None = None,
    narration_tags: dict[str, Any] | None = None,
    speaker_tags: dict[str, Any] | None = None,
    ledgers: dict[str, Any] | None = None,
    contextual_direction: bool = False,
) -> list[WPanel]:
    """Run general Phase 1+2 deterministic grounding critic + optional LLM scene refinement."""
    wps = deterministic_critic_pass(
        wps, segments, inp, report,
        store=store, story_facts=story_facts, narration_tags=narration_tags,
        speaker_tags=speaker_tags, ledgers=ledgers, contextual_direction=contextual_direction,
    )
    if client is None:
        return wps

    for seg in segments:
        indexed = [(i, w.panel) for i, w in enumerate(wps) if w.panel.segment_id == seg.segment_id]
        if len(indexed) < 3:
            continue
        lines_summary = []
        for idx, p in indexed[:25]:
            ltxt = " | ".join(f"{lt.kind.value}: {lt.text[:70]}" for lt in p.letters[:3])
            lines_summary.append(f"[{idx}] {p.purpose.value}/{p.shot.value} cast={[m.name for m in p.cast]} emo={p.emotion} vis={p.visual[:80]} letters=[{ltxt}]")
        prompt = (
            "Audit this storyboard scene for general visual fidelity:\n"
            "- Flag omit_narration_indices for any remaining narration caption already conveyed visually.\n"
            "- Fix mismatched calm/neutral emotion labels.\n"
            "- Remove ungrounded SFX.\n"
            f"Scene ({seg.place}; layer={seg.layer.value}):\n"
            + "\n".join(lines_summary)
        )
        try:
            res = client.complete(Task.STORYBOARD, prompt, SceneCriticOut, novel_id=inp.novel_id, chapter=inp.chapter)
            for patch in res.value.patches:
                if not (0 <= patch.panel_index < len(wps)):
                    continue
                target = wps[patch.panel_index].panel
                if patch.emotion:
                    target.emotion = patch.emotion
                if patch.visual_suffix and patch.visual_suffix.lower() in " ".join(inp.blocks.get(b, "") for b in target.source_blocks).lower():
                    target.visual = f"{target.visual.rstrip('. ')}; {patch.visual_suffix}"
                if patch.remove_sfx:
                    target.letters = [lt for lt in target.letters if lt.kind is not LetterKind.SFX]
                if patch.omit_narration_indices:
                    drop_set = set(patch.omit_narration_indices)
                    target.letters = [
                        lt for li, lt in enumerate(target.letters)
                        if not (
                            lt.kind is LetterKind.NARRATION
                            and li in drop_set
                            and not lt.source_span_id
                            and not is_exact_source_block_narration(target, lt, inp)
                        )
                    ]
        except Exception:
            continue
    return wps
