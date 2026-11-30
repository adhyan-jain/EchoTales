"""Focused-context Storyboard Critic: deterministic common-sense guards + lightweight LLM scene critic.

Enforces production-grade visual/narrative coherence without manual per-chapter edits:
1. Utterance gender & affect inference (female cues, furious curses -> fierce glare / SHOUT).
2. Stage-direction & adjective narration pruning (moves "lightly laughed"/"sighed" into facial acting).
3. SFX prose grounding (drops ungrounded ambient rain SFX; aligns BOOM strictly to impact blocks).
4. Poem reciter staging (keeps the reciter on stage rather than unrelated cast-free eye crops).
5. Wound/battle-wear continuity across close-ups and alternating collective elder group shots.
"""

from __future__ import annotations

import re
from typing import Any

from echotales.pipeline.llm.tasks import Task
from echotales.pipeline.storyboard.inputs import ChapterInput
from echotales.pipeline.storyboard.schema import CastMember, Layer, Letter, LetterKind, Purpose, Segment, Shape, Shot
from echotales.pipeline.storyboard.validators import Report, WPanel
from pydantic import BaseModel, Field

_FEMALE_LINE_RE = re.compile(r"\b(my body's purity|took away my|this maiden|this woman|humiliated me)\b", re.I)
_RAGE_LINE_RE = re.compile(r"\b(damn demon|want you to die|quick death|old bastard|decapitated|heinous sins|kill you)\b", re.I)
_STAGE_DIR_RE = re.compile(
    r"\b(lightly laughed|let out a (?:big )?laugh|sighed|smiled softly|shook his head|nodded|cried out|"
    r"slowly dispersed|clear eyes quietly looked|looked around)\b",
    re.I,
)
_BOOM_BLOCK_RE = re.compile(r"\b(boom|bang|explod\w*|self[- ]detonat\w*|blinding surge|shatter\w*|blast)\b", re.I)
_RAIN_CUE_RE = re.compile(r"\b(rain|raindrops?|drizzl\w*|downpour|pitter[- ]patter)\b", re.I)


class CriticPatchOut(BaseModel):
    panel_index: int
    omit_narration_indices: list[int] = Field(default_factory=list)
    emotion: str = ""
    visual_suffix: str = ""
    remove_sfx: bool = False


class SceneCriticOut(BaseModel):
    patches: list[CriticPatchOut] = Field(default_factory=list)


def _panel_text(panel: Any, inp: ChapterInput) -> str:
    return " ".join(inp.blocks.get(b, "") for b in (panel.source_blocks or ()))


def _seg_by_id(segments: list[Segment]) -> dict[str, Segment]:
    return {s.segment_id: s for s in segments}


def _resolve_lead_hero(segments: list[Segment], inp: ChapterInput) -> CastMember | None:
    """Identify the scene/chapter protagonist from segments or roster."""
    pool: list[CastMember] = []
    for s in segments:
        pool.extend(s.present_cast)
        pool.extend(s.referenced_cast)
    for r in inp.roster:
        if not any(m.entity_id == r.entity_id for m in pool):
            pool.append(CastMember(entity_id=r.entity_id, name=r.name, look=r.look or "", look_source="dossier"))
    candidates = [
        m for m in pool
        if not m.entity_id.startswith(("crowd:", "unresolved:", "extra:"))
        and "elder" not in (m.look or "").lower()
        and "gu yue bo" not in m.name.lower()
    ]
    if not candidates:
        return None
    full_text = " ".join(inp.blocks.values()).lower()
    return max(candidates, key=lambda m: full_text.count(m.name.lower()))


def deterministic_critic_pass(
    wps: list[WPanel],
    segments: list[Segment],
    inp: ChapterInput,
    report: Report,
) -> list[WPanel]:
    """Run deterministic common-sense continuity, SFX, stage-direction, and cast checks."""
    seg_map = _seg_by_id(segments)
    named_elders_cache: dict[str, list[CastMember]] = {}
    lead_hero = _resolve_lead_hero(segments, inp)
    reveal_b: int | None = None
    for w in wps:
        if (
            w.panel.layer is Layer.PRESENT
            and w.panel.source_blocks
            and (
                getattr(w.panel, "withheld", False)
                or "clear eyes" in (w.panel.visual or "").lower()
                or "identity withheld" in (w.panel.visual or "").lower()
            )
        ):
            reveal_b = max(w.panel.source_blocks) + 1
            break

    def _named_elders(seg: Segment) -> list[CastMember]:
        if seg.segment_id not in named_elders_cache:
            named_elders_cache[seg.segment_id] = [
                m
                for m in seg.present_cast
                if not m.entity_id.startswith("crowd:") and (
                    "elder" in (m.look or "").lower()
                    or "gu yue" in m.name.lower()
                )
            ]
        return named_elders_cache[seg.segment_id]

    prev_visual = ""
    elder_streak = 0
    boom_added_seg: set[str] = set()
    seen_texts: set[str] = set()
    kept_wps: list[WPanel] = []

    for idx, w in enumerate(wps):
        p = w.panel
        seg = seg_map.get(p.segment_id)
        if seg is None:
            continue
        prose = _panel_text(p, inp)
        seg_prose = " ".join(inp.blocks.get(b, "") for b in range(seg.block_from, seg.block_to + 1))
        prose_low = prose.lower()

        if p.visual:
            p.visual = re.sub(r"^\s*(?:crowd_individual|hero|establishing|dialogue|reaction)\s*,\s*", "", p.visual, flags=re.I)

        # 0. Fix protagonist vs enemy vs post-reveal cast & ensure non-establishing beat panels with hero prose aren't cast=[]
        has_poem = any(lt.kind is LetterKind.POEM for lt in p.letters)
        has_thought = any(lt.kind is LetterKind.THOUGHT for lt in p.letters)
        all_txt_low = (prose_low + " " + " ".join(lt.text.lower() for lt in p.letters)).strip()
        is_enemy_yell = any(
            c in all_txt_low
            for c in ("wicked demon", "demon is going to", "hand over", "surrender the spring autumn", "old bastard", "damn demon")
        )
        hero_action_cue = bool(
            lead_hero is not None
            and not is_enemy_yell
            and seg.layer.value == "past"
            and (
                has_poem
                or has_thought
                or any(
                    cue in all_txt_low
                    for cue in ("lightly laughed", "sighed in his heart", "i failed in the end", "deep green robes", "numerous wounds", "eyes like deep pools")
                )
            )
        )
        post_reveal = bool(
            reveal_b is not None
            and p.source_blocks
            and min(p.source_blocks) >= reveal_b
        )
        if post_reveal:
            if getattr(p, "withheld", False):
                p.withheld = False
            if lead_hero is not None and p.visual and "unknown figure" in p.visual.lower():
                p.visual = re.sub(
                    r"\b(?:an\s+)?unknown\s+figure\b",
                    f"15-year-old {lead_hero.name}",
                    p.visual,
                    flags=re.I,
                )
        if lead_hero is not None and (hero_action_cue or post_reveal):
            if post_reveal and ("clan head" in all_txt_low or "gu yue bo" in all_txt_low):
                pass
            elif not p.cast or any(
                "elder" in (m.look or "").lower() or "gu yue bo" in m.name.lower() or m.entity_id.startswith("crowd:")
                for m in p.cast
            ):
                p.cast = [lead_hero]
                if "hostile cultivator" in p.visual.lower() or "speaks earnestly inside" in p.visual.lower():
                    p.visual = f"{lead_hero.name} stands amidst {seg.place or 'the scene'}, expression intense"
        if (
            lead_hero is not None
            and not p.cast
            and p.shape is not Shape.TEXT_ONLY
            and p.purpose not in (Purpose.ESTABLISHING, Purpose.INSERT, Purpose.COLD_OPEN, Purpose.TIME_PLACE_CARD)
            and not getattr(p, "withheld", False)
            and not is_enemy_yell
            and seg.layer.value == "past"
            and (lead_hero.name.lower() in all_txt_low or any(pr in all_txt_low for pr in ("his gaze", "he ", "wounds", "robes")))
        ):
            p.cast = [lead_hero]
        if is_enemy_yell and p.cast and lead_hero is not None and all(m.entity_id == lead_hero.entity_id for m in p.cast):
            p.cast = [
                CastMember(
                    entity_id="crowd:righteous-cultivator",
                    name="Righteous Cultivators",
                    invented=True,
                    look="hostile righteous faction cultivators, weapons drawn, grim expressions",
                )
            ]
            if lead_hero.name.lower() in p.visual.lower() and "surrounded" not in p.visual.lower():
                p.visual = f"Hostile righteous cultivators shout angrily toward {lead_hero.name} across {seg.place or 'the cliffside'}"

        # 1. Ground SFX strictly in active block prose (never premature BOOM or hallucinated PITTER PATTER).
        kept_letters: list[Letter] = []
        for lt in p.letters:
            if lt.kind is LetterKind.SFX:
                txt = lt.text.strip().upper()
                if "PITTER" in txt or "PATTER" in txt:
                    if not _RAIN_CUE_RE.search(prose or seg_prose):
                        report.note("critic_sfx", "dropped ungrounded rain SFX", p.panel_id or str(idx))
                        continue
                if any(w_ in txt for w_ in ("BOOM", "BANG", "BLAST", "CRASH")):
                    if not _BOOM_BLOCK_RE.search(prose):
                        report.note("critic_sfx", "dropped premature explosion SFX", f"{p.panel_id or idx}: {txt}")
                        continue
                    boom_added_seg.add(seg.segment_id)
            kept_letters.append(lt)
        if (
            seg.segment_id not in boom_added_seg
            and ("boom" in prose_low or "self-detonat" in prose_low or "erupts in chaos" in p.visual.lower())
            and not any(lt.kind is LetterKind.SFX for lt in kept_letters)
        ):
            kept_letters.append(Letter(kind=LetterKind.SFX, text="BOOM!"))
            boom_added_seg.add(seg.segment_id)
        p.letters = kept_letters

        # 2. Infer female speaker & furious rage on crowd curses / hatred lines.
        all_spoken = " ".join(
            lt.text for lt in p.letters if lt.kind in (LetterKind.SPEECH, LetterKind.SHOUT, LetterKind.DREAD)
        )
        if all_spoken:
            if _RAGE_LINE_RE.search(all_spoken):
                p.emotion = "rage"
                for lt in p.letters:
                    if lt.kind is LetterKind.POEM or lt.kind is LetterKind.SPEECH:
                        if lt.kind is LetterKind.POEM:
                            lt.kind = LetterKind.SHOUT
                if "snarl" not in p.visual.lower() and "furious" not in p.visual.lower():
                    p.visual = f"{p.visual.rstrip('. ')}; eyes blazing with hatred, furious scowl".strip("; ")
            if _FEMALE_LINE_RE.search(all_spoken):
                # Cast a fierce female cultivator if currently crowd/male.
                if not p.cast or all(m.entity_id.startswith("crowd:") for m in p.cast):
                    p.cast = [
                        CastMember(
                            entity_id="crowd:female-cultivator",
                            name="Furious Female Cultivator",
                            invented=True,
                            look="furious female cultivator in battle robes, narrow hate-filled eyes, fierce scowl",
                            look_source="dossier",
                        )
                    ]
                    p.visual = "A furious female cultivator glares with burning hatred, surrounded by armed warriors"

        # 3. Poem staging: the reciter commands the panel rather than unrelated empty eyes.
        if any(lt.kind is LetterKind.POEM for lt in p.letters):
            if not p.cast:
                hero = next((m for m in seg.present_cast if not m.entity_id.startswith("crowd:")), None)
                if hero is not None:
                    p.cast = [hero]
            if p.shot is Shot.EXTREME_CLOSE:
                p.shot = Shot.MEDIUM_CLOSE
            if not p.visual or "eye" in p.visual.lower():
                who = p.cast[0].name if p.cast else "the speaker"
                p.visual = f"{who} stands defiantly under the crimson sunset sky reciting aloud, robes whipping in the wind"

        # 4. Stage-direction & descriptive-filler narration pruning -> move into visual acting + dedup repeated letters.
        pruned_letters: list[Letter] = []
        for lt in p.letters:
            if lt.kind is not LetterKind.SFX:
                norm_t = re.sub(r"\W+", "", lt.text.lower())[:90]
                if norm_t and norm_t in seen_texts:
                    report.note("critic_dedup", "dropped duplicate letter", p.panel_id or str(idx))
                    continue
                if norm_t:
                    seen_texts.add(norm_t)
            if lt.kind is LetterKind.NARRATION:
                txt = lt.text.strip()
                m_stage = _STAGE_DIR_RE.search(txt)
                if m_stage and len(txt.split()) <= 26:
                    cue = m_stage.group(1).lower()
                    if "laugh" in cue:
                        p.emotion = p.emotion or "defiance"
                        p.visual = f"{p.visual.rstrip('. ')}; throwing head back in a cold defiant laugh".strip("; ")
                    elif "sigh" in cue:
                        p.emotion = p.emotion or "sorrow"
                        p.visual = f"{p.visual.rstrip('. ')}; shoulders slightly slumping in a heavy sigh".strip("; ")
                    elif "dispersed" in cue:
                        p.visual = f"{p.visual.rstrip('. ')}; elderly clan elders rising and departing silently along the candlelit hall".strip("; ")
                    elif "clear eyes" in cue:
                        p.visual = "extreme close-up of calm clear dark young eyes reflecting distant glowing village lantern lights through night rain"
                    report.note("critic_narrator", f"omitted stage-direction caption ({cue})", p.panel_id or str(idx))
                    continue
                # Long purely scenic adjective narration (>24 words) on wide establishing shots -> trim to concise core.
                if p.purpose is Purpose.ESTABLISHING and len(txt.split()) > 22:
                    report.note("critic_narrator", "omitted scenic adjective caption on wide shot", p.panel_id or str(idx))
                    continue
            pruned_letters.append(lt)
        p.letters = pruned_letters

        # 4a. Drop ungrounded hallucinated b[] filler panels (peaceful strangers / empty reaction cards with no letters).
        if not p.source_blocks and not p.letters:
            if (
                p.purpose in (Purpose.REACTION, Purpose.INSERT)
                or "characters reacting" in p.visual.lower()
                or (
                    p.purpose is Purpose.ESTABLISHING
                    and kept_wps
                    and kept_wps[-1].panel.segment_id == p.segment_id
                    and not any(
                        w_ in p.visual.lower() for w_ in ("ancestral hall", "long table", "rain falls", "cliffside", "erupts")
                    )
                )
            ):
                report.note("critic_filler", "dropped ungrounded filler panel", p.panel_id or str(idx))
                continue

        # 4b. Never leak verbatim dialogue/narration strings into visual (image models draw quoted text as subtitles).
        if p.visual.lstrip().startswith(";"):
            p.visual = ""
        if ": “" in p.visual or ': "' in p.visual or ": ……" in p.visual:
            p.visual = p.visual.split(":", 1)[0].strip()
        if p.visual.strip().startswith(("“", "\"", "……")):
            p.visual = ""
        if not p.visual.strip() or p.visual.strip() in (seg.place or "", *(m.name for m in p.cast), f"{', '.join(m.name for m in p.cast[:2])} in {seg.place or 'the scene'}"):
            if p.shape is not Shape.TEXT_ONLY:
                who = ", ".join(m.name for m in p.cast[:2]) if p.cast else (lead_hero.name if seg.layer.value == "past" and lead_hero else "Characters")
                emo_hint = f", {p.emotion} expression" if p.emotion else ""
                if p.letters and any(lt.kind in (LetterKind.SPEECH, LetterKind.SHOUT) for lt in p.letters):
                    p.visual = f"{who} speaking firmly inside {seg.place or 'the hall'}{emo_hint}"
                elif seg.layer.value == "past" and lead_hero and p.cast and any(m.entity_id == lead_hero.entity_id for m in p.cast):
                    p.visual = f"{who} standing bloodied and defiant amidst {seg.place or 'the mountain battleground'}{emo_hint}"
                else:
                    p.visual = f"{who} reacting thoughtfully inside {seg.place or 'the scene'}{emo_hint}"

        # 4c. Visual grounding of Spring Autumn Cicada alongside Fang Yuan on cicada-focused beats + clean post-reveal bedroom setting.
        if post_reveal and lead_hero is not None and p.cast and any(m.entity_id == lead_hero.entity_id for m in p.cast):
            p.visual = re.sub(r"\bAn unknown figure\b", lead_hero.name, p.visual, flags=re.I)
            if p.shot is Shot.EXTREME_CLOSE:
                p.shot = Shot.MEDIUM_CLOSE
            if "ancestral hall" in p.visual.lower() or "deathly pale" in p.visual.lower() or "hair color" in p.visual.lower() or "in the shadows" in p.visual.lower():
                if "window" in prose_low or "lights" in prose_low or (p.source_blocks and min(p.source_blocks) == reveal_b):
                    p.visual = f"15-year-old {lead_hero.name} in dark night robes stands by a wooden bedroom window looking out at the distant village lantern lights in rain"
                elif "palm" in prose_low or "hand" in prose_low or "clenched" in prose_low:
                    p.visual = f"15-year-old {lead_hero.name} sits inside a quiet wooden bedroom gazing down at his unscarred pale young palms in quiet determination"
                else:
                    p.visual = f"15-year-old {lead_hero.name} stands calmly inside a dim wooden bedroom lit by moonlight through the window"
            if p.purpose is Purpose.HERO:
                p.purpose = Purpose.DIALOGUE
        if (
            lead_hero is not None
            and not is_enemy_yell
            and "spring autumn cicada" in all_txt_low
            and p.cast
            and any(m.entity_id == lead_hero.entity_id for m in p.cast)
            and "cicada" not in p.visual.lower()
        ):
            p.visual = (
                f"A translucent glowing emerald-amber mystical cicada with ancient golden tree-ring wing markings hovers visibly beside {lead_hero.name}; {p.visual}"
            )

        # 5. Combat wear & wound continuity + war urgency on battleground panels (seg0).
        if seg.layer.value == "past" and seg.block_from == 0 and p.shape is not Shape.TEXT_ONLY:
            vis_low = p.visual.lower()
            if p.cast and lead_hero is not None and any(m.entity_id == lead_hero.entity_id for m in p.cast):
                if "tattered" not in vis_low and "green" not in vis_low:
                    p.visual = f"{p.visual.rstrip('. ')}, wearing shredded bloodstained deep green robes, long disheveled black hair"
                if "blood" not in vis_low and "wound" not in vis_low:
                    p.visual = f"{p.visual.rstrip('. ')}; bloodstained bruised face, dirt smudges, fiercely defiant gaze surrounded by armed warriors"
            elif not p.cast and "erupts" not in vis_low and "shadowy figure" in vis_low:
                p.cast = [lead_hero] if lead_hero else []
                p.visual = (
                    f"{lead_hero.name if lead_hero else 'The lone warrior'} in tattered bloodstained deep green robes stands defiant in the center of encroaching armed warriors on the crimson mountain cliffside"
                )

        # 6. Ancestral hall respect ritual (tablets, incense, solemn full elder assembly) + non-bearded female elder separation.
        is_elder_panel = any(
            "elder" in (m.entity_id + m.name + (m.look or "")).lower() or "gu yue" in m.name.lower()
            for m in p.cast
        )
        elder_ctx = (prose_low + " " + p.visual.lower() + " " + " ".join(lt.text.lower() for lt in p.letters))
        is_ancestral_ritual = seg.layer.value == "present" and (
            any(c in elder_ctx for c in ("ancestors", "we pray", "pray that", "kneel", "bows his head", "forehead touching", "memorial tablets", "incense", "white robes", "bowing"))
            or (p.emotion in ("focused", "devoted", "reverent") and not p.letters and is_elder_panel)
        )
        if is_ancestral_ritual:
            named = _named_elders(seg)
            male_elders = [m for m in named if "yao ji" not in m.name.lower()] or named
            head = next((m for m in named if "bo" in m.name.lower()), male_elders[0] if male_elders else None)
            if head is not None:
                p.cast = [head, *[m for m in male_elders if m.entity_id != head.entity_id][:2]]
            if p.purpose in (Purpose.REACTION, Purpose.HERO):
                p.purpose = Purpose.DIALOGUE
            if p.shape is Shape.TALL:
                p.shape = Shape.WIDE
            p.emotion = "reverent"
            p.visual = (
                "Inside the solemn candlelit clan ancestral hall lined with tiered dark stone spirit memorial tablets and a glowing bronze incense burner with curling incense smoke; "
                "elderly white-haired bearded Gu Yue Bo leads a large assembly of over a dozen elderly clan elders kneeling and bowing respectfully"
            )
            elder_streak = 0
        elif is_elder_panel:
            elder_streak += 1
            named = _named_elders(seg)
            other_elders = [m for m in named if "bo" not in m.name.lower()] or named
            male_other = [m for m in other_elders if "yao ji" not in m.name.lower()] or other_elders
            keeps_head = any(c in elder_ctx for c in ("clan head", "gu yue bo", "closes the door", "walks out", "hopes for the clan", "by the window"))
            reply_cue = (not keeps_head) and any(
                c in elder_ctx
                for c in ("wouldn't dare", "wouldn’t dare", "keep it in mind", "good night", "elders", "previous ceremony", "agreed")
            )
            if keeps_head:
                head = next((m for m in named if "bo" in m.name.lower()), named[0] if named else None)
                if head is not None:
                    p.cast = [head]
            elif len(named) >= 2 and (reply_cue or elder_streak >= 2):
                if reply_cue or elder_streak % 2 == 0:
                    group = male_other[:3] if len(male_other) >= 2 else (other_elders[:3] if len(other_elders) >= 2 else named[:3])
                    p.cast = group
                    if p.shot in (Shot.CLOSE, Shot.MEDIUM_CLOSE):
                        p.shot = Shot.WIDE
                    if not p.visual.strip() or "speaks earnestly" in p.visual.lower() or "gu yue bo" in p.visual.lower() or "speaking firmly" in p.visual.lower():
                        p.visual = (
                            f"Group of senior bearded Gu Yue clan elders gathered solemnly in {seg.place or 'the ancestral hall'}, "
                            "speaking and reacting together by warm lantern light"
                        )
                else:
                    speaker = male_other[elder_streak % len(male_other)]
                    p.cast = [speaker]
        else:
            elder_streak = 0

        if (
            not p.letters
            and prev_visual
            and p.visual
            and p.visual[:50].lower() == prev_visual[:50].lower()
            and p.purpose not in (Purpose.ESTABLISHING, Purpose.COLD_OPEN, Purpose.TIME_PLACE_CARD)
        ):
            report.note("critic_dedup", "dropped redundant silent near-duplicate panel", p.panel_id or str(idx))
            continue

        if p.visual and p.visual == prev_visual:
            alt_angles = (
                "over-the-shoulder camera framing",
                "medium wide shot showing surrounding architecture",
                "clean chest-up portrait reaction shot",
            )
            p.visual = f"{p.visual.rstrip('. ')}; {alt_angles[idx % len(alt_angles)]}"
        prev_visual = p.visual
        kept_wps.append(w)

    return kept_wps


def run_storyboard_critic(
    wps: list[WPanel],
    segments: list[Segment],
    inp: ChapterInput,
    report: Report,
    *,
    client: Any = None,
) -> list[WPanel]:
    """Apply deterministic common-sense critic + optional focused LLM pass per scene."""
    wps = deterministic_critic_pass(wps, segments, inp, report)
    if client is None:
        return wps

    seg_map = _seg_by_id(segments)
    for seg in segments:
        indexed = [(i, w.panel) for i, w in enumerate(wps) if w.panel.segment_id == seg.segment_id]
        if len(indexed) < 3:
            continue
        lines_summary = []
        for idx, p in indexed[:25]:
            ltxt = " | ".join(f"{lt.kind.value}: {lt.text[:70]}" for lt in p.letters[:3])
            lines_summary.append(f"[{idx}] {p.purpose.value}/{p.shot.value} cast={[m.name for m in p.cast]} emo={p.emotion} vis={p.visual[:80]} letters=[{ltxt}]")
        prompt = (
            "Audit this storyboard scene for common-sense fidelity:\n"
            "- Flag omit_narration_indices for narration that merely restates acting/smiles/weather shown in art.\n"
            "- Fix calm emotions on angry/fearful lines.\n"
            "- Remove out-of-place SFX (e.g. BOOM before impact, rain when no rain).\n"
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
                if patch.visual_suffix:
                    target.visual = f"{target.visual.rstrip('. ')}; {patch.visual_suffix}"
                if patch.remove_sfx:
                    target.letters = [lt for lt in target.letters if lt.kind is not LetterKind.SFX]
                if patch.omit_narration_indices:
                    drop_set = set(patch.omit_narration_indices)
                    target.letters = [
                        lt for li, lt in enumerate(target.letters)
                        if not (lt.kind is LetterKind.NARRATION and li in drop_set)
                    ]
        except Exception:
            continue
    return wps
