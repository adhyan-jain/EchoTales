"""Shared AudioPerformancePlan projected from narrative interpretation and voice casting."""
from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from echotales.core.enums import SpanType, TruthStatus
from echotales.core.models import DiscoursePosition
from echotales.core.store import Store

_FIRST_PERSON_RE = re.compile(r"\b(?:I|me|my|mine|myself)\b")
_NARRATION_TYPES = (
    SpanType.NARRATION_ACTION,
    SpanType.NARRATION_DESCRIPTION,
    SpanType.NARRATION_EXPOSITION,
)


@dataclass(slots=True)
class AudioPerformanceEntry:
    """Single spoken, internal, or narrator beat in an `AudioPerformancePlan`."""

    chapter: float
    span_id: str
    block_index: int
    speaker: str
    embodiment: str
    approved_voice_identity: str
    source_passage: str
    delivery_mode: str  # "spoken" | "internal" | "narrator"
    emotional_transition: str
    pause_emphasis: str
    pronunciation_decisions: dict[str, str] = field(default_factory=dict)
    scene_atmosphere: str = ""
    narrator_perspective: str = "third_person"
    timing_overlap: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class AudioPerformancePlan:
    """Serializable audiobook performance plan aligned with comic/storyboard beats."""

    version: int
    novel_id: str
    narrator_voice: str
    entries: list[AudioPerformanceEntry] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "novel_id": self.novel_id,
            "narrator_voice": self.narrator_voice,
            "entries": [asdict(e) for e in self.entries],
        }

    def write_json(self, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.to_dict(), indent=2, ensure_ascii=False), encoding="utf-8")
        return path


def _delivery_mode(span_type: SpanType) -> str:
    if span_type is SpanType.INNER_MONOLOGUE:
        return "internal"
    if span_type in (SpanType.DIALOGUE, SpanType.CROWD_REACTION):
        return "spoken"
    return "narrator"


def _resolve_embodiment(store: Store, span: Any, chapter: float) -> str:
    if not span.speaker_self_id:
        return "narrator" if span.span_type in _NARRATION_TYPES else "unassigned"
    bindings = [
        b
        for b in store.get_self_persona_bindings(self_id=span.speaker_self_id)
        if b.truth_status is TruthStatus.TRUE
        and (b.learned_at_pos.chapter < chapter or (b.learned_at_pos.chapter == chapter and b.learned_at_pos.offset <= span.block_index))
        and b.interval.from_lb <= chapter <= b.interval.to_ub
    ]
    unique_personas = list(dict.fromkeys(b.persona_id for b in bindings))
    if len(unique_personas) != 1:
        return "unresolved"
    persona = store.get_persona(unique_personas[0])
    if persona is not None and persona.body_label:
        return f"{persona.id}:{persona.body_label}"
    return unique_personas[0]


def _chapter_perspective(spans: list[Any]) -> str:
    narration = [s.text for s in spans if s.span_type in _NARRATION_TYPES]
    if not narration:
        return "third_person"
    first_hits = sum(1 for t in narration if _FIRST_PERSON_RE.search(t))
    return "first_person" if first_hits >= max(1, (len(narration) + 1) // 2) else "third_person"


def build_audio_performance_plan(
    store: Store,
    novel_id: str,
    chapters: list[float],
    *,
    narrator_voice: str,
    voice_by_span: dict[str, tuple[str, str]] | None = None,
    emotion_by_span: dict[str, tuple[str, int]] | None = None,
    pause_after_s: dict[str, float] | None = None,
    realized_duration_s: dict[str, float] | None = None,
    pronunciation_map: dict[str, str] | None = None,
    included_span_ids: set[str] | None = None,
) -> AudioPerformancePlan:
    """Project an `AudioPerformancePlan` from stored spans, segments, bindings, and casting."""
    voice_by_span = voice_by_span or {}
    emotion_by_span = emotion_by_span or {}
    pause_after_s = pause_after_s or {}
    realized_duration_s = realized_duration_s or {}
    pronunciation_map = pronunciation_map or {}

    entries: list[AudioPerformanceEntry] = []
    for chapter in chapters:
        segments = store.get_segments(novel_id, chapter)
        chapter_spans = list(store.get_spans(novel_id, chapter))
        chapter_persp = _chapter_perspective(chapter_spans)
        prev_emotion = "neutral"
        for span in chapter_spans:
            if included_span_ids is not None and span.id not in included_span_ids:
                continue
            speaker_label, voice_id = voice_by_span.get(span.id, ("Narrator", narrator_voice))
            emotion, intensity = emotion_by_span.get(span.id, ("neutral", 1))
            transition = emotion if emotion == prev_emotion else f"{prev_emotion} -> {emotion}"
            prev_emotion = emotion
            pos = DiscoursePosition(chapter=chapter, offset=span.block_index)
            seg = next((s for s in segments if s.contains(pos)), None)
            atmosphere = f"{seg.narrative_layer.value}:{seg.segment_type.value}" if seg is not None else ""
            pause_s = pause_after_s.get(span.id)
            dur_s = realized_duration_s.get(span.id)
            emphasis = f"intensity={intensity}" if intensity > 1 else "standard"
            relevant_pron = {
                term: ipa
                for term, ipa in pronunciation_map.items()
                if term.lower() in span.text.lower()
            }
            timing: dict[str, Any] = {
                "pause_after_s": pause_s,
                "duration_s": dur_s,
                "overlap_s": 0.0 if dur_s is not None else None,
                "status": "realized" if dur_s is not None else ("planned" if pause_s is not None else "unresolved"),
            }
            entries.append(
                AudioPerformanceEntry(
                    chapter=chapter,
                    span_id=span.id,
                    block_index=span.block_index,
                    speaker=speaker_label,
                    embodiment=_resolve_embodiment(store, span, chapter),
                    approved_voice_identity=voice_id,
                    source_passage=span.text,
                    delivery_mode=_delivery_mode(span.span_type),
                    emotional_transition=transition,
                    pause_emphasis=(
                        f"{emphasis}; pause_after={pause_s:.2f}s"
                        if pause_s is not None
                        else f"{emphasis}; pause_after=unresolved"
                    ),
                    pronunciation_decisions=relevant_pron,
                    scene_atmosphere=atmosphere,
                    narrator_perspective="internal" if span.span_type is SpanType.INNER_MONOLOGUE else chapter_persp,
                    timing_overlap=timing,
                )
            )
    return AudioPerformancePlan(version=1, novel_id=novel_id, narrator_voice=narrator_voice, entries=entries)


__all__ = ["AudioPerformanceEntry", "AudioPerformancePlan", "build_audio_performance_plan"]
