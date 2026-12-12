"""Regression tests and instruments for confirmed inter-stage pipeline losses."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import httpx
import pytest
from _panel_fixture import TEXTS, FakeDirector, build_store
from echotales.core.enums import (
    OBSERVER_READER,
    AliasType,
    AssertedBy,
    BlockType,
    ReferenceMode,
    SpanType,
    TargetKind,
    TruthStatus,
)
from echotales.core.loss_audit import (
    MustKeepFieldDroppedError,
    loss_collector,
    strict_loss_checks,
)
from echotales.core.models import (
    Attribute,
    Block,
    Chapter,
    CharacterBibleEntry,
    DiscoursePosition,
    FuzzyInterval,
    LocationBibleEntry,
    Mention,
    NarrativeSegment,
    Span,
    StoryBibleSnapshot,
)
from echotales.core.store import Store
from echotales.pipeline import config
from echotales.pipeline.keyframes.engine import build_shot_prompt
from echotales.pipeline.knowledge.breakdown.generator import (
    LocalBreakdownClient,
    _parse_json_dict,
)
from echotales.pipeline.llm.base import LLMRequest, parse_into
from echotales.pipeline.llm.ollama import OllamaProvider
from echotales.pipeline.persona.prompt import condense_clause, fit_tiers_to_budget
from echotales.pipeline.persona.runner import get_panel_cast
from echotales.pipeline.reader.facts_pass import read_chapter_facts
from echotales.pipeline.render.compiler import (
    AppearanceInText,
    CharacterBrief,
    OutputMode,
    PanelBrief,
    _compile_composed,
    model_profile,
)
from echotales.pipeline.render.direction import PanelDirection, direct_beat
from echotales.pipeline.render.panels import render_panels
from echotales.pipeline.render.plan import load_panel_plan
from echotales.pipeline.render.staging import place_conflicts
from echotales.pipeline.resolve.runner import _context_for
from echotales.pipeline.screenplay.compiler import compile_screenplay
from echotales.pipeline.screenplay.schema import CharacterAppearanceRef, ScreenplayShot
from echotales.pipeline.world.context import StoryContext
from pydantic import BaseModel


class _ItemsOut(BaseModel):
    items: list[str] = []


def _mock_json_response(payload: dict) -> httpx.Response:
    return httpx.Response(200, json=payload, request=httpx.Request("POST", "http://localhost:11434/api/generate"))


def test_ollama_logs_length_and_ctx_truncation_and_heal_json(monkeypatch: pytest.MonkeyPatch) -> None:
    provider = OllamaProvider(model="qwen2.5:7b-instruct", num_ctx=4096)
    truncated_json = '{"items": ["alpha", "beta"'  # missing closing ]} -> repaired by heal_json
    resp = _mock_json_response(
        {
            "response": truncated_json,
            "done_reason": "length",
            "prompt_eval_count": 4096,
            "eval_count": 500,
        }
    )
    monkeypatch.setattr(provider._client, "post", lambda *a, **kw: resp)

    with loss_collector() as events:
        res = provider.complete(LLMRequest(stage="test", prompt="list items", max_tokens=500), _ItemsOut)

    assert res.truncated is True
    assert res.context_truncated is True
    assert res.done_reason == "length"
    assert res.value.items == ["alpha", "beta"]
    stages = [e.stage for e in events]
    assert "llm.ollama" in stages
    assert "llm.extract_json" in stages

    with strict_loss_checks(must_keep=("completion",)), pytest.raises(MustKeepFieldDroppedError):
        provider.complete(LLMRequest(stage="test", prompt="list items", max_tokens=500), _ItemsOut)

    with strict_loss_checks(must_keep=("json_tail",)), pytest.raises(MustKeepFieldDroppedError):
        parse_into(_ItemsOut, truncated_json)


def test_breakdown_client_and_parse_json_dict_report_truncation_and_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    client = LocalBreakdownClient(num_ctx=8192)
    resp = _mock_json_response(
        {
            "response": '{"scene_summary": "cliff"',
            "done_reason": "length",
            "prompt_eval_count": 8192,
            "eval_count": 3072,
        }
    )
    monkeypatch.setattr(client._client, "post", lambda *a, **kw: resp)

    with loss_collector() as events:
        raw, pt, ct = client.generate_text("hello", system="sys")
        healed = _parse_json_dict(raw)
        fallback = _parse_json_dict("not json at all")

    assert pt == 8192 and ct == 3072
    assert healed == {"scene_summary": "cliff"}
    assert fallback == {}
    stages = [(e.stage, e.kind) for e in events]
    assert ("breakdown.llm", "truncation") in stages
    assert ("breakdown.parse_json", "truncation") in stages
    assert ("breakdown.parse_json", "fallback") in stages


def test_reader_facts_pass_counts_and_logs_failed_windows() -> None:
    store = Store(":memory:")
    store.add_novel("n", "N", "n.epub", "generic")
    ch = Chapter(
        novel_id="n",
        number=1.0,
        title="Ch1",
        source_href="ch1.html",
        blocks=[
            Block(
                index=0,
                block_type=BlockType.PROSE,
                text="Fang Yuan wore black hair and cold eyes on the mountain peak.",
            )
        ],
    )
    store.add_chapter(ch)

    boom_client = MagicMock()
    boom_client.complete.side_effect = RuntimeError("simulated timeout")

    with loss_collector() as events:
        report = read_chapter_facts(store, boom_client, ch)

    assert report.windows >= 1
    assert report.failed_windows == report.windows
    assert any(e.stage == "reader.facts_pass" and "window_appearance" in e.dropped_fields for e in events)

    with strict_loss_checks(must_keep=("window_appearance",)), pytest.raises(MustKeepFieldDroppedError):
        read_chapter_facts(store, boom_client, ch)


def test_persona_runner_reads_typical_attire_from_store() -> None:
    store = Store(":memory:")
    store.add_novel("n", "N", "n.epub", "generic")
    ch = Chapter(
        novel_id="n",
        number=1.0,
        title="Ch1",
        source_href="ch1.html",
        blocks=[Block(index=0, block_type=BlockType.PROSE, text="Fang Yuan stood on the cliff.")],
    )
    store.add_chapter(ch)
    from echotales.core.models import Self

    store.add_self(
        Self(
            id="self_fy",
            novel_id="n",
            canonical_label="Fang Yuan",
            first_attested_pos=DiscoursePosition(chapter=1, offset=0),
        )
    )
    store.add_attribute(
        "n",
        Attribute(
            target_kind=TargetKind.PERSONA,
            target_id="persona_fy",
            key="typical_attire",
            value="black Daoist robe",
            interval=FuzzyInterval.open_ended(1, last_evidence=1),
            learned_at_pos=DiscoursePosition(chapter=1, offset=0),
            observer_id=OBSERVER_READER,
            asserted_by=AssertedBy.NARRATOR,
            truth_status=TruthStatus.TRUE,
        ),
    )
    mentions = [
        Mention(
            id="m1",
            novel_id="n",
            segment_id="seg1",
            chapter=1.0,
            block_index=0,
            offset=0,
            end_offset=9,
            text="Fang Yuan",
            alias_type=AliasType.RIGID_NAME,
            span_type=SpanType.NARRATION_ACTION,
            reference_mode=ReferenceMode.PRESENT,
            target_kind=TargetKind.SELF,
            target_id="self_fy",
        )
    ]
    segments = [
        NarrativeSegment(
            id="seg1",
            novel_id="n",
            chapter=1.0,
            block_from=0,
            block_to=0,
            chapter_from=1,
            offset_from=0,
            chapter_to=1,
            offset_to=29,
            story_seq_from=0,
            story_seq_to=0,
        )
    ]
    spans = [
        Span(
            id="sp1",
            novel_id="n",
            chapter=1.0,
            block_index=0,
            start=0,
            end=29,
            span_type=SpanType.NARRATION_ACTION,
            text="Fang Yuan stood on the cliff.",
        )
    ]

    cast = get_panel_cast(
        "n",
        ch,
        0,
        mentions=mentions,
        segments=segments,
        spans=spans,
        store=store,
        persona_id_by_self={"Fang Yuan": "persona_fy"},
    )
    assert len(cast.foreground_characters) == 1
    assert cast.foreground_characters[0].attire == "black Daoist robe"


def test_resolve_context_for_uses_block_index_not_first_occurrence() -> None:
    blocks = [
        Block(index=0, block_type=BlockType.PROSE, text="ALPHA_CONTEXT: The elder spoke at dawn." + (" x" * 600)),
        Block(index=1, block_type=BlockType.PROSE, text="OMEGA_CONTEXT: The elder raised his hand at dusk."),
    ]
    ch = Chapter(novel_id="n", number=1.0, title="Ch1", source_href="c1.html", blocks=blocks)
    mention_blk1 = Mention(
        id="m2",
        novel_id="n",
        segment_id="seg1",
        chapter=1.0,
        block_index=1,
        offset=15,
        end_offset=24,
        text="The elder",
        alias_type=AliasType.GENERIC_DESCRIPTOR,
        span_type=SpanType.NARRATION_ACTION,
        reference_mode=ReferenceMode.PRESENT,
    )

    # Without chapter_blocks, legacy `.find()` jumped to block 0 ("ALPHA_CONTEXT").
    ctx_anchored = _context_for(mention_blk1, ch.story_text, chapter_blocks=blocks)
    assert "OMEGA_CONTEXT" in ctx_anchored
    assert "ALPHA_CONTEXT" not in ctx_anchored

    missing = Mention(
        id="m3",
        novel_id="n",
        segment_id="seg1",
        chapter=1.0,
        block_index=99,
        offset=0,
        end_offset=5,
        text="ghost",
        alias_type=AliasType.RIGID_NAME,
        span_type=SpanType.NARRATION_ACTION,
        reference_mode=ReferenceMode.PRESENT,
    )
    with loss_collector() as events:
        _ = _context_for(missing, ch.story_text, chapter_blocks=blocks)
    assert any(e.stage == "resolve.context" and e.kind == "fallback" for e in events)


def test_keyframes_build_shot_prompt_fixes_canonical_label_uses_bible_and_logs_clip_drop() -> None:
    snapshot = StoryBibleSnapshot(
        novel_id="n",
        chapter=1.0,
        characters={
            "self_fy": CharacterBibleEntry(
                self_id="self_fy",
                canonical_label="Fang Yuan",
                active_persona_id="p_fy",
                active_outfit="black Daoist robe",
                attributes={"hair_color": "midnight black hair", "eye_color": "cold dark eyes"},
            )
        },
        locations={
            "loc_cliff": LocationBibleEntry(
                location_id="loc_cliff",
                canonical_name="Qing Mao Peak",
                description="misty jagged cliffside overlooking bamboo sea",
            )
        },
    )
    shot = ScreenplayShot(
        shot_index=0,
        scene_id="s1",
        location_id="loc_cliff",
        characters=[
            CharacterAppearanceRef(
                self_id="self_fy",
                persona_id="p_fy",
                expression="cold",
                pose="standing",
                screen_position="center",
            )
        ],
        action="gazing calmly at the approaching elders while clasping his hands behind his back in silence",
        props=["Spring Autumn Cicada jade vial", "blood-stained talisman"],
    )

    with loss_collector() as events:
        pos, _neg = build_shot_prompt(shot, bible_snapshot=snapshot)

    assert "Fang Yuan" in pos
    assert "black Daoist robe" in pos
    assert any(e.stage == "keyframes.prompt" and e.kind == "dropped_clauses" for e in events)


def test_staging_and_direction_strip_stall_and_marketplace_conflicts() -> None:
    conflicts = place_conflicts(
        "He stands near a wooden stall in a busy marketplace.",
        "Set: rocky cliffside path",
        "He stood at the cliff edge.",
    )
    assert conflicts == ["marketplace", "stall"]

    class _StubDirector:
        def complete(self, task, prompt, schema, **kwargs):
            val = PanelDirection(
                shot="medium",
                action="standing defiant",
                composition="Fang Yuan stands beside a wooden stall on the cliffside.",
                setting="a bustling marketplace square",
                location_detail="lanterns over a booth",
                mood="tense",
            )
            return MagicMock(value=val)

    with loss_collector() as events:
        directed = direct_beat(
            "Fang Yuan stood on the cliff edge.",
            staging="Set: narrow rocky cliffside path",
            cast={"Fang Yuan": "black hair"},
            novel_style="xianxia",
            client=_StubDirector(),
            novel_id="ri",
        )

    assert directed is not None
    assert "stall" not in directed.direction.composition.lower()
    assert "marketplace" not in directed.direction.setting.lower()
    assert "booth" not in directed.direction.location_detail.lower()
    assert any(e.stage == "render.direction" for e in events)


def test_compiler_fit_and_panel_plan_telemetry_align_and_enforce_must_keep(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    brief = PanelBrief(
        novel_id="ri",
        mode=OutputMode.COLOUR,
        shot="medium",
        staging="Set: jagged mountain cliff\nLight: cold overcast mist",
        composition="Fang Yuan stands at the cliff edge facing the elders.",
        location="bamboo mountain path",
        setting="misty ridge",
        lighting="dim dawn",
        action="facing the elders",
        mood="tense",
        camera="eye level",
        key_objects=["robe"],
        characters=[CharacterBrief(name="Fang Yuan", gender="male")],
    )
    profile = model_profile("z-image-turbo")
    with loss_collector() as events:
        compiled = _compile_composed(brief, profile, AppearanceInText.SHORT)

    for dropped_key in ("location", "setting", "lighting", "action", "mood", "camera", "key_objects"):
        assert dropped_key in compiled.dropped_fields
    assert any(e.stage == "render.compiler._compile_composed" for e in events)

    with (
        strict_loss_checks(must_keep=("misty canyon ridge",)),
        pytest.raises(MustKeepFieldDroppedError, match="misty canyon ridge"),
    ):
        fit_tiers_to_budget(
            [
                ["1boy", "solo", "long black hair", "cold narrow dark eyes"],
                ["misty canyon ridge"],
            ],
            limit=12,
        )

    with (
        strict_loss_checks(must_keep=("scar across left cheek",)),
        pytest.raises(MustKeepFieldDroppedError, match="scar across left cheek"),
    ):
        condense_clause("very long waist-length midnight black hair, cold eyes, scar across left cheek", limit=8)

    # PanelPlan in compiler mode no longer leaks legacy fit counts (before_fit < prompt_tokens),
    # and routes via compiled_route (z-image-turbo) without false-positive CLIP-77 overflow flags.
    from echotales.pipeline.pages.storyboard_art import StubZImageWorker
    from echotales.pipeline.render import compiled_route

    monkeypatch.setattr(
        config,
        "_settings",
        config.Settings(render_prompt_compiler=True, render_image_model="z-image-turbo"),
    )
    store = build_store(tmp_path / "panels.db")
    compiled_route.set_worker("z-image-turbo", StubZImageWorker())
    try:
        render_panels(
            "t",
            store,
            engine=_FakeNoobaiEngine(),
            out_dir=tmp_path / "out",
            version="v_test",
            max_panels=3,
            client=FakeDirector(),
        )
    finally:
        compiled_route.set_worker("z-image-turbo", None)
    rows = load_panel_plan(tmp_path / "out" / "ch1" / "v_test")
    assert rows
    for row in rows:
        assert row.prompt_tokens is not None
        assert row.prompt_tokens_before_fit == row.prompt_tokens
        assert row.dropped_clauses == []
        assert "clip_overflow_beyond_77" not in (row.dropped_fields or [])


class _FakeNoobaiEngine:
    name: str = "noobai"

    def render(self, request):
        return b"\x89PNG\r\n\x1a\n"

    def close(self) -> None:
        pass


def test_world_brief_and_screenplay_truncation_emit_loss_events() -> None:
    ctx = StoryContext(
        novel_id="n",
        chapter=1.0,
        block_index=0,
        recent_events=[
            f"Event {i}: something detailed happened at the mountain pass involving {TEXTS[1][1]}"
            for i in range(10)
        ],
    )
    with loss_collector() as events:
        brief = ctx.to_brief(max_chars=80)
    assert len(brief) <= 80
    assert any(e.stage == "world.to_brief" and e.kind == "truncation" for e in events)

    snap = StoryBibleSnapshot(novel_id="n", chapter=1.0)
    long_paras = "\n\n".join(f"Paragraph {i} with plain action." for i in range(30))
    with loss_collector() as events2:
        compile_screenplay("n", 1, [1.0], long_paras, snap, llm=None)
    assert any(e.stage == "screenplay.rule_based" and "paragraphs[25:]" in e.dropped_fields for e in events2)

    long_llm_client = MagicMock()
    long_llm_client.complete.return_value = "not json"
    with loss_collector() as events3:
        compile_screenplay("n", 1, [1.0], "x" * 5000, snap, llm=long_llm_client)
    assert any(e.stage == "screenplay.llm" and "chapter_text[4000:]" in e.dropped_fields for e in events3)
