"""Shared AudioPerformancePlan projected from narrative interpretation and voice casting."""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from echotales.core.enums import SpanType
from echotales.core.models import DiscoursePosition
from echotales.core.store import Store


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


def build_audio_performance_plan(
    store: Store,
    novel_id: str,
    chapters: list[float],
    *,
    narrator_voice: str,
    voice_by_span: dict[str, tuple[str, str]] | None = None,
    emotion_by_span: dict[str, tuple[str, int]] | None = None,
    pause_after_s: dict[str, float] | None = None,
    pronunciation_map: dict[str, str] | None = None,
    included_span_ids: set[str] | None = None,
) -> AudioPerformancePlan:
    """Project an `AudioPerformancePlan` from stored spans, segments, and casting."""
    voice_by_span = voice_by_span or {}
    emotion_by_span = emotion_by_span or {}
    pause_after_s = pause_after_s or {}
    pronunciation_map = pronunciation_map or {}

    entries: list[AudioPerformanceEntry] = []
    for chapter in chapters:
        segments = store.get_segments(novel_id, chapter)
        prev_emotion = "neutral"
        for span in store.get_spans(novel_id, chapter):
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
            emphasis = f"intensity={intensity}" if intensity > 1 else "standard"
            relevant_pron = {
                term: ipa
                for term, ipa in pronunciation_map.items()
                if term.lower() in span.text.lower()
            }
            entries.append(
                AudioPerformanceEntry(
                    chapter=chapter,
                    span_id=span.id,
                    block_index=span.block_index,
                    speaker=speaker_label,
                    embodiment="unresolved" if span.speaker_self_id else "unassigned",
                    approved_voice_identity=voice_id,
                    source_passage=span.text,
                    delivery_mode=_delivery_mode(span.span_type),
                    emotional_transition=transition,
                    pause_emphasis=(f"{emphasis}; pause_after={pause_s:.2f}s"
                                    if pause_s is not None else f"{emphasis}; pause_after=unresolved"),
                    pronunciation_decisions=relevant_pron,
                    scene_atmosphere=atmosphere,
                    narrator_perspective="internal" if span.span_type is SpanType.INNER_MONOLOGUE else "third_person",
                    timing_overlap={"pause_after_s": pause_s, "overlap_s": None,
                                    "status": "planned" if pause_s is not None else "unresolved"},
                )
            )
    return AudioPerformancePlan(version=1, novel_id=novel_id, narrator_voice=narrator_voice, entries=entries)


__all__ = ["AudioPerformanceEntry", "AudioPerformancePlan", "build_audio_performance_plan"]
