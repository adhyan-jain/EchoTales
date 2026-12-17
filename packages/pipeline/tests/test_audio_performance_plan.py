from __future__ import annotations

import json
from pathlib import Path

from echotales.core.enums import BlockType, SpanType
from echotales.core.models import Block, Chapter, Span
from echotales.core.store import Store
from echotales.pipeline.voice.performance_plan import build_audio_performance_plan


def test_build_audio_performance_plan_projects_ten_fields_and_writes_json(tmp_path: Path) -> None:
    store = Store(tmp_path / "novel.db")
    store.add_novel("n", "Test", "", "")
    store.add_chapter(
        Chapter(
            novel_id="n",
            number=1.0,
            title="Ch 1",
            source_href="ch1.xhtml",
            blocks=[
                Block(index=0, block_type=BlockType.PROSE, text="Rain fell on the courtyard."),
                Block(index=1, block_type=BlockType.PROSE, text="“Hold the gate,” said Lin."),
                Block(index=2, block_type=BlockType.PROSE, text="He wondered if the seal would hold."),
            ],
        )
    )
    store.add_spans(
        [
            Span(id="sp0", novel_id="n", chapter=1.0, block_index=0, seq=0, start=0, end=27, span_type=SpanType.NARRATION_ACTION, text="Rain fell on the courtyard."),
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
        pause_after_s={"sp0": 0.4, "sp1": 0.3, "sp2": 0.5},
        pronunciation_map={"seal": "siːl"},
    )
    assert len(plan.entries) == 3
    assert [e.delivery_mode for e in plan.entries] == ["narrator", "spoken", "internal"]
    assert plan.entries[1].emotional_transition == "neutral -> urgent"
    assert plan.entries[2].emotional_transition == "urgent -> wary"
    assert plan.entries[2].pronunciation_decisions == {"seal": "siːl"}
    assert plan.entries[1].embodiment == "unresolved"

    out = tmp_path / "performance_plan.json"
    plan.write_json(out)
    loaded = json.loads(out.read_text(encoding="utf-8"))
    assert loaded["narrator_voice"] == "p360"
    assert len(loaded["entries"]) == 3

    filtered = build_audio_performance_plan(
        store, "n", [1.0], narrator_voice="p360", included_span_ids={"sp1"},
        emotion_by_span={"sp1": ("urgent", 3)},
    )
    assert [entry.span_id for entry in filtered.entries] == ["sp1"]
    assert "intensity=3" in filtered.entries[0].pause_emphasis
    assert filtered.entries[0].timing_overlap["pause_after_s"] is None
    assert filtered.entries[0].timing_overlap["status"] == "unresolved"
