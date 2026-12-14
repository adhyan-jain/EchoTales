"""General post-plan & post-compile adaptation audits (Phase 2, zero novel/chapter hardcodes).

Enforces:
1. OTS >= 2 distinct cast rule (`enforce_ots_two_cast_rule`).
2. Expression variety (`<= 3` consecutive identical emotion streaks unless stated stoic) + reaction beats.
3. Scene State Ledger binding (clothing/age/posture/environment/side anchors, `visible=False` canon prop removal, minor-cast slots).
4. Setup-fact coverage restoration (`repair_missing_setup_facts` so `missing_setup_facts == 0`).
5. Addition audit (`audit_and_prune_additions`) catching unanchored extras & contradicted props.
6. Unified adaptation quality metrics (`compute_phase2_metrics`).
"""

from __future__ import annotations

import re
from typing import Any

from echotales.core.store import Store
from echotales.pipeline.storyboard.inputs import ChapterInput, Line
from echotales.pipeline.storyboard.minor_cast import allocate_minor_cast_slots
from echotales.pipeline.storyboard.schema import (
    Letter,
    LetterKind,
    Panel,
    Purpose,
    Segment,
    Shape,
    Shot,
    Storyboard,
)
from echotales.pipeline.storyboard.story_grounding import (
    LSceneStateLedger,
    LSpeakerTag,
    StoryFact,
    audit_story_coverage,
    compute_narration_caption_share,
)
from echotales.pipeline.storyboard.validators import Report, WPanel

_OTS_RE = re.compile(r"\b(?:over[- ]the[- ]shoulder|ots framing|over (?:his|her|their) shoulder)\b", re.I)
_EXPRESSION_ALTERNATIVES: dict[str, tuple[str, ...]] = {
    "calm": ("guarded", "watchful", "focused", "tense"),
    "tense": ("guarded", "furious", "wary", "focused"),
    "rage": ("furious", "sneering", "snarling", "cold"),
    "anger": ("snarling", "tense", "glowering", "furious"),
    "cold": ("calculating", "sharp", "focused", "watching"),
    "reverent": ("focused", "solemn", "grave", "bowed"),
}


def find_ots_violations(panels: list[Panel]) -> list[str]:
    """Return panel IDs using over-the-shoulder framing with fewer than 2 distinct cast members."""
    bad: list[str] = []
    for p in panels:
        distinct = {m.entity_id for m in p.cast if m.entity_id}
        if len(distinct) < 2 and _OTS_RE.search(p.visual or ""):
            bad.append(p.panel_id or "(unnamed)")
    return bad


def enforce_ots_two_cast_rule(wps: list[WPanel], report: Report | None = None) -> int:
    """Strip over-the-shoulder phrasing whenever `len(distinct cast) < 2` so a lone character never clones behind themselves."""
    fixed = 0
    for w in wps:
        p = w.panel
        distinct = {m.entity_id for m in p.cast if m.entity_id}
        if len(distinct) < 2 and _OTS_RE.search(p.visual or ""):
            p.visual = _OTS_RE.sub("three-quarter angle shot", p.visual).strip(" ,;")
            if not p.camera_axis or p.camera_axis == "back":
                p.camera_axis = "three_quarter"
            fixed += 1
            if report is not None:
                report.note("ots_two_cast", "rewrote single-cast OTS to three-quarter angle", p.panel_id or "")
    return fixed


def _is_stoic_character(char_name: str, ledgers: dict[str, LSceneStateLedger], seg_id: str) -> bool:
    led = ledgers.get(seg_id)
    if not led:
        return False
    low = char_name.lower()
    return any(
        c.is_expressionless_stated and (c.character.lower() in low or low in c.character.lower())
        for c in led.characters
    )


def enforce_expression_variety(
    wps: list[WPanel],
    ledgers: dict[str, LSceneStateLedger],
    speaker_tags: dict[str, LSpeakerTag] | None = None,
    report: Report | None = None,
    *,
    inp: ChapterInput | None = None,
    break_streaks: bool = True,
) -> int:
    """Apply speaker-tag affects cleanly and break >3 consecutive identical expressions unless text states stoicism."""
    # First align panel emotion with speaker pre-pass affect when blank or falsely neutral
    if speaker_tags:
        span_to_line_id = {ln.span_id: ln.id for ln in inp.lines if ln.span_id} if inp is not None else {}
        for w in wps:
            p = w.panel
            tag = None
            for lt in p.letters:
                if lt.source_span_id:
                    tag = speaker_tags.get(lt.source_span_id) or speaker_tags.get(span_to_line_id.get(lt.source_span_id, ""))
                    if tag is not None:
                        break
            if tag is None and inp is not None:
                tag = _bind_line_to_speaker_tag(p, speaker_tags, inp)
            if (tag and tag.emotion and (not p.emotion or p.emotion in ("calm", "neutral"))
                    and tag.emotion not in ("calm", "neutral")):
                p.emotion = tag.emotion
                if "laugh" in tag.emotion and "laugh" not in (p.visual or "").lower():
                    p.visual = f"{p.visual.rstrip('. ')}; laughing defiantly, bared teeth, head tilted back".strip("; ")

    # Speaker-tag alignment above is evidence-based. Streak-breaking below is a legacy heuristic;
    # contextual production sequences may intentionally repeat an expression across quiet beats.
    if not break_streaks:
        return 0

    # Track per-character streaks
    last_emo: dict[str, tuple[str, int]] = {}
    broken = 0
    for w in wps:
        p = w.panel
        if not p.cast or not p.emotion or p.shape is Shape.TEXT_ONLY:
            continue
        lead = p.cast[0]
        key = lead.entity_id
        emo = p.emotion.strip().lower()
        prev_e, count = last_emo.get(key, ("", 0))
        if emo == prev_e:
            count += 1
        else:
            count = 1
        if count > 3 and not _is_stoic_character(lead.name, ledgers, p.segment_id):
            alts = _EXPRESSION_ALTERNATIVES.get(emo, ("tense", "focused", "wary", "guarded"))
            new_e = alts[count % len(alts)]
            p.emotion = new_e
            p.visual = f"{p.visual.rstrip('. ')}; shifting into a {new_e} expression".strip("; ")
            broken += 1
            count = 1
            emo = new_e
            if report is not None:
                report.note("expr_streak", f"varied >3 repeated '{prev_e}' -> '{new_e}'", p.panel_id or "")
        last_emo[key] = (emo, count)
    return broken


def max_expression_streak(panels: list[Panel], ledgers: dict[str, LSceneStateLedger] | None = None) -> int:
    """Longest run of identical non-empty emotion for any non-stoic lead character."""
    best = 0
    last_emo: dict[str, tuple[str, int]] = {}
    for p in panels:
        if not p.cast or not p.emotion or p.shape is Shape.TEXT_ONLY:
            continue
        lead = p.cast[0]
        if ledgers and _is_stoic_character(lead.name, ledgers, p.segment_id):
            continue
        emo = p.emotion.strip().lower()
        pe, cnt = last_emo.get(lead.entity_id, ("", 0))
        cnt = cnt + 1 if emo == pe else 1
        last_emo[lead.entity_id] = (emo, cnt)
        best = max(best, cnt)
    return best


def _strip_prop_clause(visual: str, prop_name: str) -> str:
    """Remove clauses depicting a `visible=False` prop physically while keeping rest of scene intact."""
    if not prop_name or prop_name.lower() not in (visual or "").lower():
        return visual
    clauses = [c.strip() for c in re.split(r";(?![^(]*\))", visual) if c.strip()]
    kept = [c for c in clauses if prop_name.lower() not in c.lower()]
    if kept:
        return "; ".join(kept)
    # Remove sentence fragments naming the forbidden prop
    sents = [s.strip() for s in re.split(r"(?<=[.!?])\s+", visual) if s.strip() and prop_name.lower() not in s.lower()]
    return " ".join(sents).strip() or "quiet moody framing"


def _source_attested_environment(env_item: str, source: str) -> str | None:
    """Return the longest source-exact noun phrase supported by an environment label.

    Ledger descriptions can be normalized or singularized, while source blocks
    retain their original wording. Emit only words copied from the source; a
    partial match must never promote the ledger's unsupported modifiers.
    """
    source_words = list(re.finditer(r"[A-Za-z]+(?:['’-][A-Za-z]+)?", source or ""))
    env_words = re.findall(r"[A-Za-z]+(?:['’-][A-Za-z]+)?", env_item or "")
    if not source_words or not env_words:
        return None

    def norm(word: str) -> str:
        word = word.casefold()
        if len(word) > 4 and word.endswith("ies"):
            return word[:-3] + "y"
        if len(word) > 3 and word.endswith("es") and word[-3] in "sxzho":
            return word[:-2]
        if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
            return word[:-1]
        return word

    if env_item.casefold() in (source or "").casefold():
        return env_item
    env_norm = [norm(word) for word in env_words]
    src_norm = [norm(match.group()) for match in source_words]
    # Prefer the longest contiguous source phrase that appears in the ledger
    # label, breaking ties toward the label's head noun.
    best: tuple[int, int, int] | None = None  # source start, source length, env start
    for env_start in range(len(env_norm)):
        for length in range(1, len(env_norm) - env_start + 1):
            wanted = env_norm[env_start : env_start + length]
            for src_start in range(len(src_norm) - length + 1):
                if src_norm[src_start : src_start + length] == wanted:
                    candidate = (src_start, length, env_start)
                    if best is None or (length, env_start) > (best[1], best[2]):
                        best = candidate
    if best is None:
        return None
    start, length, _ = best
    return source_words[start].group() if length == 1 else source[source_words[start].start() : source_words[start + length - 1].end()]


def _bind_line_to_speaker_tag(panel: Panel, speaker_tags: dict[str, LSpeakerTag], inp: ChapterInput) -> LSpeakerTag | None:
    line_by_txt = {re.sub(r"\W+", "", ln.text.lower())[:50]: ln for ln in inp.lines}
    for lt in panel.letters:
        norm = re.sub(r"\W+", "", (lt.text or "").lower())[:50]
        ln = line_by_txt.get(norm)
        if ln and ln.id in speaker_tags:
            return speaker_tags[ln.id]
    return None


def apply_minor_cast_and_ledger(
    wps: list[WPanel],
    segments: list[Segment],
    store: Store | None,
    inp: ChapterInput,
    ledgers: dict[str, LSceneStateLedger],
    speaker_tags: dict[str, LSpeakerTag],
    report: Report | None = None,
    *,
    inject_attire: bool | None = None,
) -> dict[str, Any]:
    """Bind distinct persisted MinorCastSheet slots per speaking crowd member & enforce ledger consistency."""
    from echotales.pipeline.config import get_settings

    allow_attire = get_settings().storyboard_ledger_attire_injection if inject_attire is None else bool(inject_attire)
    seg_by_id = {s.segment_id: s for s in segments}
    speaking_crowd_panels: dict[str, list[tuple[WPanel, LSpeakerTag | None]]] = {}

    # 1. Group crowd/unnamed speaking panels per scene to allocate N distinct MinorCastSheets
    for w in wps:
        p = w.panel
        has_unresolved = any(m.entity_id.startswith("unresolved:") for m in p.cast)
        has_crowd = any(
            m.entity_id.startswith("crowd:") or (m.invented and not m.entity_id.startswith("unresolved:"))
            for m in p.cast
        )
        sp_tag = _bind_line_to_speaker_tag(p, speaker_tags, inp)
        is_unnamed_speaker = bool(sp_tag and sp_tag.is_crowd)
        if p.shape is not Shape.TEXT_ONLY and not has_unresolved and (has_crowd or is_unnamed_speaker):
            speaking_crowd_panels.setdefault(p.segment_id, []).append((w, sp_tag))

    known_named_chars = {r.name.lower() for r in inp.roster if r.name}
    for s in segments:
        for m in s.present_cast + s.referenced_cast:
            if m.entity_id and not m.entity_id.startswith("crowd:") and m.name:
                known_named_chars.add(m.name.lower())

    distinct_slots_assigned: set[str] = set()
    for seg_id, items in speaking_crowd_panels.items():
        seg = seg_by_id.get(seg_id)
        led = ledgers.get(seg_id)
        group_key = f"{seg_id}_crowd"
        if seg and any("elder" in (m.name + (seg.place or "")).lower() for m in seg.present_cast):
            group_key = "elders"
        default_attire = ""
        if allow_attire and led and led.characters:
            default_attire = next((c.clothing for c in led.characters if c.clothing), "")
        slot_specs = []
        for i, (w, tag) in enumerate(items):
            cand_name = (tag.speaker_label if tag and tag.speaker_label else (w.panel.cast[0].name if w.panel.cast else f"Speaker {i+1}"))
            if cand_name.strip().lower() in known_named_chars or cand_name.strip().lower() in ("is_crowd", "crowd"):
                desc_role = (tag.crowd_descriptor[:26].strip() if tag and tag.crowd_descriptor else "")
                bad_role = not desc_role or desc_role.lower() in known_named_chars or desc_role.lower() in ("is_crowd", "crowd")
                cand_name = f"Speaker {i+1}" if bad_role else desc_role
            slot_specs.append({
                "display_name": cand_name,
                "gender": tag.gender if tag else ("female" if any("female" in (m.name + " " + m.look).lower() for m in w.panel.cast) else "unknown"),
                "age_band": tag.age_band if tag else "",
                "affect_cue": (tag.crowd_descriptor or tag.emotion) if tag else w.panel.emotion,
            })
        sheets = allocate_minor_cast_slots(
            store,
            inp.novel_id,
            group_key,
            slot_specs,
            prose_descriptors=led.crowd_descriptors if led else None,
            default_attire=default_attire,
        )
        for (w, tag), sheet in zip(items, sheets, strict=True):
            cm = sheet.to_cast_member()
            named_non_crowd = [m for m in w.panel.cast if not m.entity_id.startswith(("crowd:", "unknown:")) and not m.invented]
            if is_named_keep := (named_non_crowd and not (tag and tag.is_crowd)):
                _ = is_named_keep
                # Named actor stays primary; do not overwrite with minor sheet
                distinct_slots_assigned.add(named_non_crowd[0].entity_id)
                continue
            w.panel.cast = [cm]
            distinct_slots_assigned.add(cm.entity_id)
            if not w.panel.visual or "speaks" in w.panel.visual.lower() or "yells" in w.panel.visual.lower():
                w.panel.visual = f"{sheet.display_name} ({sheet.to_look()}) reacting sharply in {seg.place if seg else 'the scene'}"
            elif sheet.gender == "female" and re.search(r"\b(?:man|boy)\b", w.panel.visual, re.I):
                w.panel.visual = re.sub(r"\b(?:a\s+)?(?:man|boy)\b", "a fierce woman", w.panel.visual, flags=re.I)

    # 2. Enforce Ledger character clothing/age/posture + canon-hidden props + required environment (capped per scene)
    contradictions_fixed = 0
    env_injected_by_seg: dict[str, int] = {}
    for w in wps:
        p = w.panel
        if p.shape is Shape.TEXT_ONLY:
            continue
        led = ledgers.get(p.segment_id)
        if not led:
            continue
        # Remove props with visible=False (canon_uncertain) from visual!
        for prop in led.props:
            if not prop.visible and prop.name.lower() in (p.visual or "").lower():
                p.visual = _strip_prop_clause(p.visual, prop.name)
                contradictions_fixed += 1
                if report is not None:
                    report.note("canon_prop_guard", f"removed canon-uncertain prop '{prop.name}'", p.panel_id or "")
        # Ensure explicit clothing/age/posture/wound side anchors propagate consistently (when ledger attire injection is enabled)
        if allow_attire:
            for cc in led.characters:
                for idx_m, m in enumerate(p.cast):
                    if cc.character.lower() in m.name.lower() or m.name.lower() in cc.character.lower() or (cc.entity_id and cc.entity_id == m.entity_id):
                        parts = [m.look] if m.look else []
                        for detail in (cc.age_band, cc.clothing, cc.wounds_side_anchor):
                            if detail and detail.lower() not in (m.look or "").lower():
                                parts.append(detail)
                        if parts:
                            p.cast[idx_m] = m.model_copy(update={"look": "; ".join(p_ for p_ in parts if p_), "look_source": m.look_source or "ledger"})
                        if cc.posture and p.purpose in (Purpose.ESTABLISHING, Purpose.DIALOGUE, Purpose.BEAT) and cc.posture.lower() not in (p.visual or "").lower():
                            p.visual = f"{p.visual.rstrip('. ')}; {cc.posture}".strip("; ")
        # Inject visible attested ledger props & required environmental features cleanly
        for prop in led.props:
            evidence_blocks = set(prop.evidence_blocks) & set(p.source_blocks)
            source = " ".join(inp.blocks.get(b, "") for b in evidence_blocks)
            if (prop.visible and not prop.symbolic_only and evidence_blocks
                    and prop.name.lower() in source.lower()
                    and not re.search(r"\b(?:if|would|could|might|imagine|imagined|hypothetical)\b", source, re.I)
                    and prop.name.lower() not in (p.visual or "").lower()):
                p.visual = f"{p.visual.rstrip('. ')}; featuring {prop.name}".strip("; ")
        if (p.purpose in (Purpose.ESTABLISHING, Purpose.REACTION, Purpose.DIALOGUE)
                and led.required_environment and env_injected_by_seg.get(p.segment_id, 0) < 3):
            sources = [inp.blocks.get(b, "") for b in p.source_blocks if inp.blocks.get(b, "").strip()]
            additions = []
            visual_tokens = {word.casefold().rstrip("s") for word in re.findall(r"[A-Za-z]+", p.visual or "")}
            for item in led.required_environment:
                phrase = next((match for source in sources if (match := _source_attested_environment(item, source))), None)
                phrase_tokens = [word.casefold().rstrip("s") for word in re.findall(r"[A-Za-z]+", phrase or "")]
                if phrase and not (phrase_tokens and all(word in visual_tokens for word in phrase_tokens)):
                    additions.append(phrase)
            if additions and (p.purpose is Purpose.ESTABLISHING or any(k in (p.visual or "").lower() for k in ("kneel", "hall", "altar", "pray"))):
                p.visual = f"{p.visual.rstrip('. ')}; showing {', '.join(additions)}".strip("; ")
                env_injected_by_seg[p.segment_id] = env_injected_by_seg.get(p.segment_id, 0) + len(additions)

    return {
        "distinct_crowd_looks": len(distinct_slots_assigned),
        "speaking_crowd_slots": sum(len(v) for v in speaking_crowd_panels.values()),
        "contradictions_fixed": contradictions_fixed,
    }


def find_ledger_contradictions(
    panels: list[Panel], ledgers: dict[str, LSceneStateLedger]
) -> list[str]:
    """Check rendered panels against `LSceneStateLedger` for visible hidden-props or conflicting clothing/age."""
    issues: list[str] = []
    for p in panels:
        if p.shape is Shape.TEXT_ONLY:
            continue
        led = ledgers.get(p.segment_id)
        if not led:
            continue
        vlow = (p.visual or "").lower()
        for prop in led.props:
            if not prop.visible and prop.name.lower() in vlow:
                issues.append(f"{p.panel_id}: draws hidden/uncertain prop {prop.name!r}")
    return issues


def audit_and_prune_additions(
    wps: list[WPanel],
    ledgers: dict[str, LSceneStateLedger],
    inp: ChapterInput,
    report: Report | None = None,
) -> list[str]:
    """Catch & prune unanchored bystander/prop additions contradicting the text block or ledger."""
    unanchored: list[str] = []
    block_text_all = {b: (txt or "").lower() for b, txt in inp.blocks.items()}
    for w in wps:
        p = w.panel
        if p.shape is Shape.TEXT_ONLY:
            continue
        led = ledgers.get(p.segment_id)
        if led:
            for prop in led.props:
                if not prop.visible and prop.name.lower() in (p.visual or "").lower():
                    p.visual = _strip_prop_clause(p.visual, prop.name)
                    unanchored.append(f"{p.panel_id}: unanchored/hidden prop {prop.name}")
        # If lone character panel mentions unanchored background stranger/figure not in blocks, strip phrase
        if len(p.cast) == 1:
            local_txt = " ".join(block_text_all.get(b, "") for b in (p.source_blocks or ()))
            if re.search(r"\b(?:stranger|unknown bystander|second figure)\b", p.visual or "", re.I) and "stranger" not in local_txt:
                p.visual = re.sub(r"[^.;]*(?:stranger|unknown bystander|second figure)[^.;]*[.;]?", "", p.visual, flags=re.I).strip()
                if report is not None:
                    report.note("addition_audit", "pruned unanchored stranger from lone-character panel", p.panel_id or "")
    return unanchored


def repair_missing_setup_facts(
    wps: list[WPanel],
    segments: list[Segment],
    inp: ChapterInput,
    facts: list[StoryFact],
    report: Report | None = None,
) -> int:
    """Restore any dropped `is_setup=True` story fact as a grounded dialogue or concise exposition beat cleanly."""
    cov = audit_story_coverage([w.panel for w in wps], facts)
    missing: list[StoryFact] = cov["missing_setup_facts"]
    if not missing:
        return 0
    restored = 0
    seg_by_blk = [(s.block_from, s.block_to, s) for s in segments]

    def _seg_for_b(b: int) -> Segment | None:
        for lo, hi, s in seg_by_blk:
            if lo <= b <= hi:
                return s
        return None

    line_by_blk: dict[int, list[Line]] = {}
    for ln in inp.lines:
        line_by_blk.setdefault(ln.block, []).append(ln)
    used_span_ids = {
        letter.source_span_id
        for w in wps for letter in w.panel.letters
        if letter.source_span_id
    }
    restored_block_ids: set[int] = set()
    segment_order = {segment.segment_id: i for i, segment in enumerate(segments)}

    def _insert_index(block: int, segment: Segment) -> int:
        later_in_segment = [
            i for i, w in enumerate(wps)
            if w.panel.segment_id == segment.segment_id
            and w.panel.source_blocks
            and min(w.panel.source_blocks) > block
        ]
        if later_in_segment:
            return later_in_segment[0]
        segment_panels = [i for i, w in enumerate(wps) if w.panel.segment_id == segment.segment_id]
        if segment_panels:
            return segment_panels[-1] + 1
        later_segments = [
            i for i, w in enumerate(wps)
            if segment_order.get(w.panel.segment_id, -1) > segment_order.get(segment.segment_id, -1)
        ]
        return later_segments[0] if later_segments else len(wps)

    for f in missing:
        if not audit_story_coverage([w.panel for w in wps], [f])["missing_setup_facts"]:
            continue
        # Prefer an exact parsed source line. If extraction left the block
        # unsegmented, the block itself is still admissible evidence: restore
        # its exact wording as narration, never the model-written summary.
        choice: tuple[int, Segment, Line | None] | None = None
        for blk in dict.fromkeys(f.source_blocks):
            seg = _seg_for_b(blk)
            if seg is None or not inp.blocks.get(blk, "").strip():
                continue
            block_lines = line_by_blk.get(blk, [])
            available_lines = [
                line for line in block_lines
                if line.span_id and line.span_id not in used_span_ids
            ]
            if available_lines:
                source_line = next((ln for ln in available_lines if ln.kind in ("speech", "thought")), available_lines[0])
                choice = (blk, seg, source_line)
                break
            if not block_lines and blk not in restored_block_ids:
                choice = (blk, seg, None)
                break
        if choice is None:
            if report is not None:
                report.note("coverage_repair", "no unique unrendered source evidence in a known scene", f.fact_id)
            continue
        blk, seg, source_line = choice
        if source_line is None:
            txt = inp.blocks[blk].strip()
            new_panel = Panel(
                panel_id="", segment_id=seg.segment_id, layer=seg.layer, purpose=Purpose.BEAT,
                shape=Shape.TEXT_ONLY, shot=Shot.WIDE, cast=[], visual="",
                letters=[Letter(kind=LetterKind.NARRATION, text=txt)], source_blocks=[blk], invented=False,
            )
            wps.insert(_insert_index(blk, seg), WPanel(new_panel, peak=False, window=0))
            restored_block_ids.add(blk)
            restored += 1
            if report is not None:
                report.note("coverage_repair", f"restored exact source block for setup {f.fact_id}", f"b{blk}")
            continue
        spoken = source_line if source_line.kind != "narration" else None
        kind = LetterKind.THOUGHT if source_line.kind == "thought" else LetterKind.SPEECH if spoken else LetterKind.NARRATION
        txt = source_line.text
        cast_m = []
        if spoken and spoken.speaker_id:
            cm = next((m for m in seg.present_cast if m.entity_id == spoken.speaker_id), None)
            if cm is not None:
                cast_m = [cm]
        new_panel = Panel(
            panel_id="",
            segment_id=seg.segment_id,
            layer=seg.layer,
            purpose=Purpose.DIALOGUE if spoken else Purpose.BEAT,
            shape=Shape.STANDARD,
            shot=Shot.MEDIUM_CLOSE if cast_m else Shot.WIDE,
            cast=cast_m,
            visual="Scene focus",
            letters=[Letter(kind=kind, text=txt, speaker_id=spoken.speaker_id if spoken else None, source_span_id=source_line.span_id)],
            source_blocks=[blk],
            invented=False,
        )
        wps.insert(_insert_index(blk, seg), WPanel(new_panel, peak=False, window=0))
        used_span_ids.add(source_line.span_id)
        restored += 1
        if report is not None:
            report.note("coverage_repair", f"restored missing setup fact {f.fact_id}", f"b{blk}")
    return restored


def compute_phase2_metrics(
    storyboard: Storyboard,
    inp: ChapterInput,
    story_facts: list[StoryFact],
    ledgers: dict[str, LSceneStateLedger],
    *,
    render_manifest: dict[str, Any] | None = None,
    crowd_stats: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute the Section 3 adaptation-faithfulness metrics."""
    cov = audit_story_coverage(storyboard.panels, story_facts)
    ots_bad = find_ots_violations(storyboard.panels)
    contradictions = find_ledger_contradictions(storyboard.panels, ledgers)
    narr_share = compute_narration_caption_share(storyboard.panels, inp)
    expr_streak = max_expression_streak(storyboard.panels, ledgers)
    unanchored = sum(
        1
        for p in storyboard.panels
        for pr in (ledgers.get(p.segment_id).props if ledgers.get(p.segment_id) else ())
        if not pr.visible and pr.name.lower() in (p.visual or "").lower()
    )
    summary = (render_manifest or {}).get("_summary", {}) if isinstance(render_manifest, dict) else {}
    c_stats = crowd_stats or {}
    return {
        "story_fact_coverage_pct": cov["coverage_pct"],
        "story_facts_total": cov["total_facts"],
        "story_facts_conveyed": cov["conveyed_facts"],
        "missing_setup_facts": len(cov["missing_setup_facts"]),
        "unanchored_additions": unanchored,
        "narration_caption_share": narr_share,
        "ots_with_lt2_cast": len(ots_bad),
        "ledger_contradictions": len(contradictions),
        "distinct_crowd_looks": int(c_stats.get("distinct_crowd_looks", 0)),
        "speaking_crowd_slots": int(c_stats.get("speaking_crowd_slots", 0)),
        "expression_max_streak": expr_streak,
        "panels_rerendered": int(summary.get("panels_rerendered", 0)),
        "panels_reused_from_cache": int(summary.get("panels_reused_from_cache", 0)),
    }
