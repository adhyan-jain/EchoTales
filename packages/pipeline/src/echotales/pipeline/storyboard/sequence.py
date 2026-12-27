"""Deterministic, sequence-aware adaptation of an existing storyboard.

Observations are optional dictionaries scoped by panel_id, source_span_id or
source_block. Supported keys include labels (or classification), hypothesis,
acting, lighting, and repeat_shot. Unscoped observations describe context for
all panels. Observations are suggestions, never source facts.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from echotales.pipeline.storyboard.creative_context import (
    PRINCIPLES,
    direct_context,
    shot_preference,
)
from echotales.pipeline.storyboard.schema import LetterKind, Panel, Purpose, Shape, Shot, Storyboard
from echotales.pipeline.storyboard.validators import SHAPE_FOR_PURPOSE, SPEECH_KINDS
from echotales.pipeline.storyboard.visual_timeline import retrieve_visual_history

_WIDTH = {"preview": 4, "fast": 4, "standard": 12, "high": 32}
_TEXT = {Purpose.TIME_PLACE_CARD, Purpose.TITLE_CARD, Purpose.NAME_CARD}
_CLOSE = {Purpose.REACTION, Purpose.EXTREME_CLOSE, Purpose.INSERT}
_REACTION_SHOTS = (Shot.CLOSE, Shot.MEDIUM_CLOSE, Shot.EXTREME_CLOSE)
_HAND_CUE = re.compile(r"\b(?:hands?|fingers?|palms?|fists?|wrists?|grasps?|grips?|holds?|clench(?:es|ed)?)\b", re.I)
_GAZE_CUE = re.compile(
    r"\b(?:looks?|stares?|gazes?|watches?|peers?|glances?)\s+(?:at|toward|towards|into|down at|up at)\s+"
    r"(?:the\s+|a\s+|an\s+)?([A-Za-z][A-Za-z0-9' -]{0,36}?)(?=[,.;:!?]|$|\s+(?:and|while|with|as|in|on|from)\b)",
    re.I,
)
_BACK_CUE = re.compile(r"\b(?:turns?\s+away|back\s+to|walks?\s+away|steps?\s+away|from\s+behind)\b", re.I)
_QUIET_FALLBACKS = (
    (Shot.WIDE, "wide view"),
    (Shot.MEDIUM_CLOSE, "medium close view"),
    (Shot.OVERHEAD, "overhead view"),
    (Shot.MEDIUM, "back view"),
)


def _subject_from_panel_text(panel: Panel) -> list[tuple[Shot, str]]:
    """Derive quiet-run subject and framing options solely from this panel's own text."""
    text = " ".join((panel.visual, *(letter.text for letter in panel.letters))).strip()
    options: list[tuple[Shot, str]] = []
    if _HAND_CUE.search(text):
        options.append((Shot.INSERT, "hands"))
    if gaze := _GAZE_CUE.search(text):
        target = " ".join(gaze.group(1).split()).strip()
        if target:
            options.append((Shot.CLOSE, f"what the gaze holds: {target}"))
    if _BACK_CUE.search(text):
        options.append((Shot.MEDIUM, "back view"))
    options.extend(_QUIET_FALLBACKS)
    return list(dict.fromkeys(options))


def _quiet_run_key(panel: Panel, segment, shot: str) -> tuple[str, tuple[str, ...], str, str] | None:
    if panel.shape == Shape.TEXT_ONLY or panel.purpose in _TEXT:
        return None
    cast_key = tuple(sorted(m.entity_id for m in panel.cast))
    place_key = (segment.place if segment else "").strip().casefold()
    # A new segment can return to the same place with the same cast.
    return panel.segment_id, cast_key, place_key, shot


def _vary_quiet_runs(board: Storyboard, segments: dict, panels: list[dict], feedback: dict[int, dict]) -> None:
    """Break runs of four or more consecutive drawn panels sharing cast, place and shot."""
    def find_runs(key_fn):
        runs, start = [], 0
        while start < len(board.panels):
            key = key_fn(start)
            if key is None:
                start += 1
                continue
            end = start + 1
            while end < len(board.panels) and key_fn(end) == key:
                end += 1
            if end - start >= 4:
                runs.append((start, end))
            start = end
        return runs

    # Check both post-search shots (e.g. forced/held runs) and original storyboard shots
    # so a quiet run of 4+ identical beats still gets varied subject focus from each panel's text.
    runs = find_runs(lambda i: _quiet_run_key(board.panels[i], segments.get(board.panels[i].segment_id), panels[i]["shot"]))
    if not runs:
        runs = find_runs(lambda i: _quiet_run_key(board.panels[i], segments.get(board.panels[i].segment_id), board.panels[i].shot.value))

    for start, end in runs:
        prev_shot = panels[start]["shot"]
        used_subjects: set[str] = set()
        fallback_idx = 0
        for idx in range(start + 1, end):
            # A visual hold depends on the preceding shot as well as the held shot.
            if (feedback.get(idx, {}).get("planned_shot") or panels[idx]["repeat_intent"]
                    or (idx + 1 < len(panels) and panels[idx + 1]["repeat_intent"])):
                prev_shot = panels[idx]["shot"]
                continue
            options = _subject_from_panel_text(board.panels[idx])
            chosen = next(
                ((s, subj) for s, subj in options if s.value != prev_shot and subj not in used_subjects),
                None,
            ) or next(((s, subj) for s, subj in options if s.value != prev_shot), None)
            if chosen is None:
                chosen = _QUIET_FALLBACKS[fallback_idx % len(_QUIET_FALLBACKS)]
                fallback_idx += 1
            new_shot, subject = chosen
            panels[idx]["shot"] = new_shot.value
            panels[idx]["subject_focus"] = subject
            panels[idx]["decision_trace"].append(
                f"quiet-run variation: shot={new_shot.value}, subject={subject}"
            )
            prev_shot = new_shot.value
            used_subjects.add(subject)


def _is_high_intensity(p: Panel) -> bool:
    """True when a beat's framing or lettering warrants a reaction close-up next (Spec 12)."""
    return (
        p.is_hero_beat
        or p.purpose in {Purpose.HERO, Purpose.COLD_OPEN, Purpose.EXTREME_CLOSE}
        or p.shape == Shape.BLEED
        or any(letter.kind == LetterKind.SHOUT for letter in p.letters)
    )

_REASON_SHOT_PATTERNS: tuple[tuple[re.Pattern[str], Shot], ...] = (
    (re.compile(r"\b(?:extreme[\s-]+wide|panoramic)\b"), Shot.EXTREME_WIDE),
    (re.compile(r"\b(?:extreme[\s-]+close(?:-?up)?|ecu)\b"), Shot.EXTREME_CLOSE),
    (re.compile(r"\bmedium[\s-]+close(?:-?up)?\b"), Shot.MEDIUM_CLOSE),
    (re.compile(r"\b(?:overhead|top[\s-]+down|bird['’]?s[\s-]+eye|high[\s-]+angle)\b"), Shot.OVERHEAD),
    (re.compile(r"\blow[\s-]+angle\b"), Shot.LOW_ANGLE),
    (re.compile(r"\b(?:establishing|wide[\s-]+(?:shot|view|frame|angle)|landscape|full[\s-]+(?:room|scene|body))\b|\bwide\b(?!-eyed|\s+eyes|\s+open)"), Shot.WIDE),
    (re.compile(r"\bclose[\s-]+up\b|\bcloseup\b"), Shot.CLOSE),
    (re.compile(r"\binsert[\s-]+(?:shot|frame)\b"), Shot.INSERT),
    (re.compile(r"\bmedium[\s-]+(?:shot|frame)\b"), Shot.MEDIUM),
)


def _shot_from_reason(shot_reason: str) -> Shot | None:
    """Infer an explicit framing intent from `shot_reason` when stated unambiguously."""
    text = (shot_reason or "").strip().lower()
    if not text or re.search(r"\b(?:not|avoid|without|instead of|rather than)\b", text):
        return None
    matches = set()
    for pattern, shot in _REASON_SHOT_PATTERNS:
        if pattern.search(text):
            matches.add(shot)
            text = pattern.sub(" ", text)
    return next(iter(matches)) if len(matches) == 1 else None


def _matches(obs: dict, panel: Panel) -> bool:
    if "panel_id" in obs and obs["panel_id"] != panel.panel_id:
        return False
    if "source_block" in obs and obs["source_block"] not in panel.source_blocks:
        return False
    return not ("source_span_id" in obs and not any(x.source_span_id == obs["source_span_id"] for x in panel.letters))


def _labels(obs: list[dict]) -> set[str]:
    out: set[str] = set()
    for item in obs:
        values = item.get("labels", item.get("classification", ()))
        if isinstance(values, str):
            values = [values]
        if isinstance(values, (list, tuple, set)):
            out.update(v for v in values if isinstance(v, str))
    return out


def _modalities(panel: Panel, labels: set[str]) -> list[str]:
    modes: list[str] = []
    if panel.purpose not in _TEXT or "drawable" in labels:
        modes.append("visual")
    if any(x.kind in SPEECH_KINDS for x in panel.letters):
        modes.append("dialogue")
    if any(x.kind in {LetterKind.THOUGHT, LetterKind.MEMORY} for x in panel.letters):
        modes.append("thought")
    if any(x.kind in {LetterKind.NARRATION, LetterKind.TIME_PLACE, LetterKind.NAME_CARD, LetterKind.POEM} for x in panel.letters) or "needed_exposition" in labels:
        modes.append("caption")
    if any(x.kind == LetterKind.SCREEN for x in panel.letters):
        modes.append("screen")
    if any(x.kind == LetterKind.SFX for x in panel.letters):
        modes.append("sfx")
    if panel.layer.value in {"memory", "past"} or any(x.kind == LetterKind.MEMORY for x in panel.letters):
        modes.append("memory")
    if panel.layer.value in {"imagined", "dream"} or "hypothesis" in labels:
        modes.append("hypothesis")
    if panel.cut_signal or "crosscut" in labels:
        modes.append("crosscut")
    for treatment in ("abstract_mechanics", "reported", "hypothetical", "strategy", "history", "parallel_cut"):
        if treatment in labels:
            modes.append(treatment)
    if "diagram" in labels:
        modes.append("diagram")
    if panel.emotion or "actable" in labels:
        modes.append("acting")
    return modes


def _protected(panel: Panel, segment) -> dict[str, str]:
    facts = {"segment_id": panel.segment_id, "layer": panel.layer.value}
    if panel.source_blocks:
        facts["source_blocks"] = ", ".join(map(str, panel.source_blocks))
    if panel.visual:
        facts["visual"] = panel.visual
    if panel.cast:
        facts["cast"] = ", ".join(m.entity_id for m in panel.cast)
    if panel.withheld:
        facts["withheld"] = "true"
    if segment:
        if segment.place:
            facts["place"] = segment.place
        if segment.story_time:
            facts["story_time"] = segment.story_time
    for i, letter in enumerate(panel.letters):
        # Keep each original line independently, including repeated span IDs.
        facts[f"letter_{i}"] = letter.text
        facts[f"letter_{i}_kind"] = letter.kind.value
        if letter.source_span_id:
            facts[f"letter_{i}_source_span_id"] = letter.source_span_id
        if letter.speaker_id:
            facts[f"letter_{i}_speaker_id"] = letter.speaker_id
    return facts


def _shots(panel: Panel) -> list[Shot]:
    # Text cards have no camera choice; preserve the canonical field.
    if panel.purpose in _TEXT:
        return [panel.shot]
    preferred = ([Shot.WIDE, Shot.EXTREME_WIDE] if panel.purpose == Purpose.ESTABLISHING else
                 [Shot.INSERT, Shot.CLOSE] if panel.purpose == Purpose.INSERT else
                 [Shot.EXTREME_CLOSE, Shot.CLOSE] if panel.purpose == Purpose.EXTREME_CLOSE else
                 [Shot.CLOSE, Shot.MEDIUM_CLOSE] if panel.purpose == Purpose.REACTION else
                 [Shot.MEDIUM_CLOSE, Shot.MEDIUM] if panel.purpose == Purpose.DIALOGUE else
                 [Shot.LOW_ANGLE, Shot.WIDE] if panel.purpose == Purpose.HERO else
                 [Shot.MEDIUM, Shot.WIDE])
    reason_shot = _shot_from_reason(panel.shot_reason)
    ordered = [reason_shot, panel.shot, *preferred] if reason_shot is not None else [panel.shot, *preferred]
    return list(dict.fromkeys(ordered))


@dataclass(frozen=True)
class _State:
    score: float
    shots: tuple[Shot, ...]
    pages: tuple[tuple[int, ...], ...]


def _search(
    board: Storyboard, contexts: list[list[dict]], width: int, feedback: dict[int, dict], creative: list[dict],
    subject_shots: dict[str, tuple[Shot, ...]],
) -> _State:
    beam = [_State(0.0, (), ())]
    for i, panel in enumerate(board.panels):
        candidates = []
        shape = panel.shape if panel.shape != Shape.STANDARD else SHAPE_FOR_PURPOSE.get(panel.purpose, panel.shape)
        weight = 2 if shape in {Shape.BLEED, Shape.TALL, Shape.DIAGONAL} else 1
        for state in beam:
            frozen = feedback.get(i, {}).get("planned_shot")
            after_intensity = (
                i > 0
                and _is_high_intensity(board.panels[i - 1])
                and panel.purpose not in _TEXT
                and panel.purpose != Purpose.ESTABLISHING
            )
            try:
                choices = [Shot(frozen)] if frozen else _shots(panel)
                if not frozen and panel.purpose not in _TEXT:
                    extra = [shot for label, (shot, _) in PRINCIPLES.items() if label in creative[i]["labels"]]
                    # Ensure reaction close-ups are reachable after high-intensity beats even on neutral BEAT panels.
                    if after_intensity:
                        extra.extend(_REACTION_SHOTS)
                    choices = list(dict.fromkeys([*choices, *extra]))
            except ValueError:
                choices = _shots(panel)
            # The v6 close framing hid the group's prostration, while the
            # anonymous crowd turn needs room for exactly one speaker.
            if panel.panel_id in subject_shots:
                choices = subject_shots[panel.panel_id]
            reason_shot = None if panel.purpose in _TEXT else _shot_from_reason(panel.shot_reason)
            for shot in choices:
                # Hard block 3 identical non-text shots unless visual_hold or no alternative exists (Spec 12).
                if (
                    len(state.shots) >= 2
                    and shot == state.shots[-1] == state.shots[-2]
                    and panel.purpose not in _TEXT
                    and not creative[i]["visual_hold"]
                    and any(choice != shot for choice in choices)
                ):
                    continue
                preference, _ = shot_preference(creative[i], shot)
                score = state.score + (1.2 if shot == panel.shot else 0.0) + preference
                if reason_shot is not None and shot == reason_shot:
                    score += 1.8 if reason_shot != panel.shot else 0.5
                if panel.purpose == Purpose.ESTABLISHING and shot in {Shot.WIDE, Shot.EXTREME_WIDE}:
                    score += 1.4
                if panel.purpose in _CLOSE and shot in {Shot.CLOSE, Shot.EXTREME_CLOSE, Shot.INSERT}:
                    score += 1.0
                if panel.is_hero_beat or panel.purpose == Purpose.HERO:
                    score += 1.5 if shot in {Shot.LOW_ANGLE, Shot.WIDE} else -1.0
                if panel.emotion and shot in {Shot.CLOSE, Shot.MEDIUM_CLOSE}:
                    score += 0.8
                if panel.camera_pitch and "low" in panel.camera_pitch.lower() and shot == Shot.LOW_ANGLE:
                    score += 1.0
                if sum(len(letter.text) for letter in panel.letters) > 120 and shot in {Shot.WIDE, Shot.EXTREME_WIDE}:
                    score += 0.6
                if after_intensity and shot in _REACTION_SHOTS:
                    score += 1.6 + (0.6 if panel.purpose == Purpose.REACTION else 0.0)
                if state.shots and panel.purpose not in _TEXT:
                    repeat = shot == state.shots[-1]
                    intentional = creative[i]["visual_hold"]
                    score += (1.5 if repeat else -0.5) if intentional else (-0.8 if repeat else 0.5)
                    previous = feedback.get(i - 1, {})
                    if previous.get("duplicates") and not intentional:
                        score += -2.0 if repeat else 1.0
                    similarity = previous.get("visual_similarity", {}).get("similarity")
                    if isinstance(similarity, (int, float)) and similarity >= 0.9 and not intentional:
                        score += -0.3 if repeat else 0.15
                # Pages are searched jointly with shots. Each page holds at most six
                # panels and four weighted slots; a large panel can stand alone.
                for start in (False, True):
                    if not state.pages and not start:
                        continue
                    if start:
                        pages = (*state.pages, (i,))
                        page_score = 0.0 if not state.pages else -0.4
                        previous_panel = board.panels[i - 1] if i else None
                        if previous_panel and previous_panel.segment_id != panel.segment_id:
                            page_score += 1.0
                        # A declared hero/reveal beat earns a fresh page opening
                        # when the preceding page can hold it. This is a prior,
                        # not a mandatory chapter- or panel-count rule.
                        if previous_panel and (panel.is_hero_beat or panel.purpose == Purpose.HERO):
                            page_score += 1.6
                            if previous_panel.beat in {"foreshadow", "curiosity"}:
                                page_score += 0.8
                        elif previous_panel and panel.beat in {"foreshadow", "curiosity"}:
                            page_score += 0.45
                    else:
                        last = state.pages[-1]
                        used = sum(2 if (board.panels[j].shape if board.panels[j].shape != Shape.STANDARD else SHAPE_FOR_PURPOSE.get(board.panels[j].purpose, Shape.STANDARD)) in {Shape.BLEED, Shape.TALL, Shape.DIAGONAL} else 1 for j in last)
                        if len(last) >= 6 or used + weight > 4:
                            continue
                        pages = (*state.pages[:-1], (*last, i))
                        page_score = 0.35
                        prev = board.panels[i-1]
                        if prev.segment_id != panel.segment_id:
                            page_score -= 1.2
                        if set(prev.source_blocks) & set(panel.source_blocks) or ({x.source_span_id for x in prev.letters if x.source_span_id} & {x.source_span_id for x in panel.letters if x.source_span_id}):
                            page_score += 0.5
                    candidates.append(_State(score + page_score, (*state.shots, shot), pages))
        beam = sorted(candidates, key=lambda s: -s.score)[:width]
    return beam[0]


def plan_sequence(
    board: Storyboard, *, quality: str = "standard", observations: tuple[dict, ...] = (),
    arc_memory: dict | None = None, grounded_lighting: dict[str, str] | None = None,
    subject_shots: dict[str, tuple[Shot, ...]] | None = None,
) -> dict:
    """Return a JSON-compatible plan without changing *board*.

    The planner preserves panel order and source-linked lettering. Quality selects
    the bounded search width: fast, standard, or high. Hypotheses remain
    explicitly labelled and never become protected facts.
    """
    if quality not in _WIDTH:
        raise ValueError(f"Unknown quality {quality!r}; expected fast, standard, or high")
    contexts = [[o for o in observations if isinstance(o, dict) and _matches(o, p)] for p in board.panels]
    panel_indexes = {p.panel_id: i for i, p in enumerate(board.panels)}
    feedback = {panel_indexes[o["panel_id"]]: o for o in observations
                if isinstance(o, dict) and o.get("panel_id") in panel_indexes
                and isinstance(o.get("observed"), dict) and o["observed"].get("readable") is True}
    creative = [direct_context(board, i, context) for i, context in enumerate(contexts)]
    state = _search(board, contexts, _WIDTH[quality], feedback, creative, subject_shots or {})
    segments = {s.segment_id: s for s in board.segments}
    panels = []
    for i, panel in enumerate(board.panels):
        history = retrieve_visual_history(
            arc_memory or {}, chapter=board.chapter,
            block=min(panel.source_blocks) if panel.source_blocks else None,
        )
        context = contexts[i]
        labels = _labels(context) | set(creative[i]["labels"])
        segment = segments.get(panel.segment_id)
        hypotheses = [o["hypothesis"] for o in context if isinstance(o.get("hypothesis"), str) and o["hypothesis"]]
        acting = next((o["acting"] for o in context if isinstance(o.get("acting"), str) and o["acting"]), panel.emotion)
        # A segment palette cannot establish the physical light source. Z-Image's paired ablation found
        # unrelated props when light-source nouns from elsewhere were injected into scene prompts.
        if grounded_lighting is not None:
            lighting = grounded_lighting.get(panel.panel_id, "")
        else:
            lighting = next((o["lighting"] for o in context if isinstance(o.get("lighting"), str) and o["lighting"]),
                            segment.palette if segment else "")
        spans = [x.source_span_id for x in panel.letters if x.source_span_id]
        repeat_intent = creative[i]["visual_hold"]
        previous = feedback.get(i - 1, {})
        shape = panel.shape if panel.shape != Shape.STANDARD else SHAPE_FOR_PURPOSE.get(panel.purpose, panel.shape)
        aspect = "16:9" if shape == Shape.WIDE else "9:16" if shape in {Shape.TALL, Shape.BLEED} else "2:3"
        trace = [f"purpose={panel.purpose.value}", f"shot={state.shots[i].value}", f"shape={shape.value}"]
        if panel.shot_reason:
            trace.append(f"storyboard shot rationale: {panel.shot_reason}")
            reason_shot = None if panel.purpose in _TEXT else _shot_from_reason(panel.shot_reason)
            if reason_shot is not None and state.shots[i] == reason_shot and reason_shot != panel.shot:
                trace.append(
                    f"shot={state.shots[i].value} reconciled from shot_reason (was {panel.shot.value})"
                )
        _, reasons = shot_preference(creative[i], state.shots[i])
        trace.extend(reasons)
        if repeat_intent:
            trace.append("Visual hold explicitly requested; repetition can carry the beat.")
        elif i >= 2 and panel.purpose not in _TEXT and state.shots[i] == state.shots[i - 1] == state.shots[i - 2]:
            trace.append("forced triple-shot repeat (no alternative)")
        elif i and state.shots[i] == state.shots[i - 1]:
            trace.append("Repeated framing has no explicit hold intent; review for redundancy.")
        if (
            i > 0
            and _is_high_intensity(board.panels[i - 1])
            and panel.purpose not in _TEXT
            and panel.purpose != Purpose.ESTABLISHING
            and state.shots[i] in _REACTION_SHOTS
        ):
            trace.append("reaction close-up favored after high-intensity beat")
        if previous.get("duplicates"):
            trace.append("previous rendered panel matched an earlier image; " +
                         ("repeat requested" if repeat_intent else "favor shot variation"))
        similarity = previous.get("visual_similarity", {}).get("similarity")
        if isinstance(similarity, (int, float)) and similarity >= 0.9:
            trace.append("unverified visual similarity suggests reviewing framing variation")
        if i in feedback and feedback[i].get("planned_shot"):
            trace.append("accepted shot frozen from render feedback")
        # Pixel readability alone cannot establish what the picture depicts. A
        # verifier may explicitly supply accepted, evidence-backed receipts.
        confirmed = []
        lettered = []
        for observation in context:
            if observation.get("accepted") is not True:
                continue
            for item in observation.get("confirmed_visuals", []):
                if isinstance(item, dict) and item.get("description") and item.get("evidence"):
                    confirmed.append({"description": item["description"], "evidence": item["evidence"]})
            for span in observation.get("lettered_span_ids", []):
                if isinstance(span, str) and span in spans:
                    lettered.append(span)
        scene_start = i == 0 or board.panels[i - 1].segment_id != panel.segment_id
        scene_end = i + 1 == len(board.panels) or board.panels[i + 1].segment_id != panel.segment_id
        scene_role = "opens scene" if scene_start else "closes scene" if scene_end else "continues scene"
        scene_context = {"segment_id": panel.segment_id, "role": scene_role,
                         "place": segment.place if segment else "",
                         "story_time": segment.story_time if segment else "",
                         "layer": panel.layer.value}
        panels.append({"panel_id": panel.panel_id, "purpose": panel.purpose.value,
                       "modalities": _modalities(panel, labels), "protected": _protected(panel, segment),
                       "shot": state.shots[i].value, "acting": acting, "lighting": lighting,
                       "shot_reason": panel.shot_reason,
                       "hypotheses": hypotheses, "repeat_intent": repeat_intent,
                       "aspect_ratio": aspect, "decision_trace": trace,
                       "creative_context": {**creative[i], "prior_visual_history": history},
                       "evidence": {"source_blocks": list(panel.source_blocks), "source_span_ids": spans},
                       "audience": {"previous_panel_id": board.panels[i - 1].panel_id if i else None,
                                    "intended_source_span_ids": spans,
                                    "intended_visual": bool(panel.visual),
                                    "confirmed_visuals": confirmed,
                                    "lettered_span_ids": lettered,
                                    "hypotheses": hypotheses, "withheld": panel.withheld},
                       "story_purpose": {"scene": scene_context,
                                         "beat": panel.beat or panel.purpose.value,
                                         "shot_reason": panel.shot_reason,
                                         "relation_to_previous": "scene change" if scene_start and i else "same scene" if i else "chapter opening",
                                         "source_blocks": list(panel.source_blocks), "source_span_ids": spans}})
    _vary_quiet_runs(board, segments, panels, feedback)
    page_plan = []
    for number, indexes in enumerate(state.pages, 1):
        page_panels = [board.panels[i] for i in indexes]
        opening = page_panels[0]
        closing = page_panels[-1]
        hero = next((p for p in page_panels if p.is_hero_beat or p.purpose == Purpose.HERO), None)
        focus = hero or closing
        start_reason = "chapter opening" if indexes[0] == 0 else "continuation"
        if indexes[0] > 0:
            prior = board.panels[indexes[0] - 1]
            if prior.segment_id != opening.segment_id:
                start_reason = "new scene"
            elif opening.is_hero_beat or opening.purpose == Purpose.HERO:
                start_reason = "reveal or hero beat receives a fresh page opening"
            elif opening.beat in {"foreshadow", "curiosity"}:
                start_reason = f"{opening.beat} beat receives a fresh page opening"
        page_plan.append({
            "page": number,
            "panel_ids": [p.panel_id for p in page_panels],
            "reading_order": [p.panel_id for p in page_panels],
            "focus_panel_id": focus.panel_id,
            "focus_reason": "declared hero beat" if hero else "closing unresolved clue" if closing.beat in {"foreshadow", "curiosity"} else "page closing beat",
            "opening_reason": start_reason,
            "opens_hero_beat": bool(hero and hero is opening),
            "closing_hook": closing.beat if closing.beat in {"foreshadow", "curiosity"} else None,
            "silent_panel_ids": [p.panel_id for p in page_panels if not p.letters],
            "scene_ids": list(dict.fromkeys(p.segment_id for p in page_panels)),
        })
    return {"panels": panels, "pages": [list(p) for p in state.pages], "page_plan": page_plan}
