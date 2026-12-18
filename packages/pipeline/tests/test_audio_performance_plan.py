from __future__ import annotations

import json
from pathlib import Path

from echotales.core.enums import OBSERVER_READER, BlockType, SpanType
from echotales.core.interval import FuzzyInterval
from echotales.core.models import (
    Block,
    Chapter,
    DiscoursePosition,
    Persona,
    Self,
    SelfPersonaBinding,
    Span,
)
from echotales.core.store import Store
from echotales.pipeline.voice.performance_plan import build_audio_performance_plan


def test_build_audio_performance_plan_resolves_embodiment_perspective_and_timing(tmp_path: Path) -> None:
    store = Store(tmp_path / "novel.db")
    store.add_novel("n", "Test", "", "")
    store.add_chapter(
        Chapter(
            novel_id="n",
            number=1.0,
            title="Ch 1",
            source_href="ch1.xhtml",
            blocks=[
                Block(index=0, block_type=BlockType.PROSE, text="I stepped into the courtyard."),
                Block(index=1, block_type=BlockType.PROSE, text="“Hold the gate,” said Lin."),
                Block(index=2, block_type=BlockType.PROSE, text="He wondered if the seal would hold."),
            ],
        )
    )
    pos = DiscoursePosition(chapter=1.0, offset=0)
    store.add_self(Self(id="lin", novel_id="n", canonical_label="Lin", first_attested_pos=pos))
    store.add_persona(Persona(id="lin_teen", novel_id="n", body_label="young apprentice", first_attested_pos=pos))
    store.add_self_persona_binding(
        SelfPersonaBinding(
            self_id="lin",
            persona_id="lin_teen",
            interval=FuzzyInterval(from_lb=1.0, from_ub=1.0, to_lb=5.0, to_ub=5.0),
            learned_at_pos=pos,
            observer_id=OBSERVER_READER,
        )
    )
    store.add_spans(
        [
            Span(id="sp0", novel_id="n", chapter=1.0, block_index=0, seq=0, start=0, end=28, span_type=SpanType.NARRATION_ACTION, text="I stepped into the courtyard."),
            Span(id="sp1", novel_id="n", chapter=1.0, block_index=1, seq=1, start=1, end=15, span_type=SpanType.DIALOGUE, text="Hold the gate,", speaker_self_id="lin"),
            Span(id="sp2", novel_id="n", chapter=1.0, block_index=2, seq=2, start=0, end=35, span_type=SpanType.INNER_MONOLOGUE, text="He wondered if the seal would hold.", speaker_self_id="lin"),
        ]
    )
    store.conn.commit()

    plan = build_audio_performance_plan(
        store,
        "n",
        [1.0],
        narrator_voice="p360",
        voice_by_span={"sp1": ("Lin", "v_male_1"), "sp2": ("Lin", "v_male_1")},
        emotion_by_span={"sp1": ("urgent", 2), "sp2": ("wary", 1)},
        pause_after_s={"sp0": 0.4},
        realized_duration_s={"sp0": 1.25},
        pronunciation_map={"seal": "siːl"},
    )
    assert len(plan.entries) == 3
    assert [e.delivery_mode for e in plan.entries] == ["narrator", "spoken", "internal"]
    assert plan.entries[0].narrator_perspective == "first_person"
    assert plan.entries[0].embodiment == "narrator"
    assert plan.entries[0].timing_overlap["status"] == "realized"
    assert plan.entries[0].timing_overlap["duration_s"] == 1.25
    assert plan.entries[1].embodiment == "lin_teen"
    assert plan.entries[1].emotional_transition == "neutral -> urgent"
    assert plan.entries[2].emotional_transition == "urgent -> wary"
    assert plan.entries[2].narrator_perspective == "internal"
    assert plan.entries[2].pronunciation_decisions == {"seal": "siːl"}
    assert plan.entries[2].timing_overlap["status"] == "unresolved"

    out = tmp_path / "performance_plan.json"
    plan.write_json(out)
    loaded = json.loads(out.read_text(encoding="utf-8"))
    assert loaded["narrator_voice"] == "p360"
    assert len(loaded["entries"]) == 3


def test_embodiment_respects_observer_time_uncertainty_and_flashbacks(tmp_path):
    from types import SimpleNamespace

    from echotales.core.models import NarrativeSegment
    from echotales.pipeline.voice.performance_plan import _resolve_embodiment

    store = Store(tmp_path / 'scope.db')
    store.add_novel('n', 'Test', '', '')
    pos = DiscoursePosition(chapter=0, offset=0)
    store.add_self(Self(id='self', novel_id='n', canonical_label='A', first_attested_pos=pos))
    store.add_persona(Persona(id='body', novel_id='n', body_label='Private label', first_attested_pos=pos))
    span = SimpleNamespace(novel_id='n', speaker_self_id='self', block_index=0)
    for observer, interval in [
        ('private-observer', FuzzyInterval.point_known(0, 3)),
        (OBSERVER_READER, FuzzyInterval.point_known(0, 1)),
        (OBSERVER_READER, FuzzyInterval(from_lb=0, from_ub=2, to_lb=3, to_ub=3)),
    ]:
        store.clear_self_persona_bindings('self')
        store.add_self_persona_binding(SelfPersonaBinding(
            self_id='self', persona_id='body', observer_id=observer,
            learned_at_pos=pos, interval=interval))
        assert _resolve_embodiment(store, span, 1) == 'unresolved'
    store.clear_self_persona_bindings('self')
    store.add_self_persona_binding(SelfPersonaBinding(
        self_id='self', persona_id='body', observer_id=OBSERVER_READER,
        learned_at_pos=pos, interval=FuzzyInterval.point_known(0, 1)))
    store.add_segments([NarrativeSegment(
        id='past', novel_id='n', chapter_from=2, offset_from=0,
        chapter_to=2, offset_to=0, story_seq_from=0.5, story_seq_to=0.5)])
    assert _resolve_embodiment(store, span, 2) == 'body'
