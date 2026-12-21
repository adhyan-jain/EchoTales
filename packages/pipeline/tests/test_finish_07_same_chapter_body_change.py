"""Spec 07: a body change inside one chapter, and exclusive chapter bounds on evidence.

RI ch1 changes body mid-chapter and the next sighting of the character is in the same chapter. The life-after rule
only read later chapters, so a one-chapter build rejected the change while a full build accepted it (prefix
parity), and every binding stamped whole-chapter `N` where `FuzzyInterval` expects the exclusive end `N + 1`.
Invented text only; no novel is read.
"""

from __future__ import annotations

from types import SimpleNamespace

from echotales.core.enums import (
    AliasType,
    BlockType,
    ReferenceMode,
    SpanType,
    TargetKind,
)
from echotales.core.interval import Certainty
from echotales.core.models import Block, Chapter, DiscoursePosition, Mention, Self, Span
from echotales.core.state import StateResolver
from echotales.core.store import Store
from echotales.pipeline.persona import build_personas
from echotales.pipeline.persona.split import (
    BodyChange,
    BodyChangeVerdict,
    SplitReport,
    _adjudicate,
    epochs_for,
    find_change_candidates,
)

CUE = "In short, it is the ability to be reborn."
ENTITY = "t:self1"


def _store(tmp_path, tag: str, *, present: list[int], later_chapters: int = 0, cue_block: int = 5) -> Store:
    store = Store(str(tmp_path / f"{tag}.db"))
    store.add_novel("t", "T", "x.epub", "generic")
    store.add_self(
        Self(
            id=ENTITY,
            novel_id="t",
            canonical_label="Mei",
            first_attested_pos=DiscoursePosition(chapter=1, offset=0),
        )
    )
    texts = [f"Block {i} went quietly." for i in range(10)]
    texts[cue_block] = CUE
    for number in range(1, later_chapters + 2):
        chapter_texts = texts if number == 1 else ["Mei walked on."]
        store.add_chapter(
            Chapter(
                novel_id="t",
                number=float(number),
                title=f"ch{number}",
                source_href=f"{number}.html",
                blocks=[Block(index=i, block_type=BlockType.PROSE, text=t) for i, t in enumerate(chapter_texts)],
            )
        )
        store.add_spans(
            [
                Span(
                    id=f"s{number}-{i}",
                    novel_id="t",
                    chapter=float(number),
                    block_index=i,
                    start=0,
                    end=len(t),
                    text=t,
                    span_type=SpanType.NARRATION_DESCRIPTION,
                )
                for i, t in enumerate(chapter_texts)
            ]
        )
    blocks_by_chapter = {1.0: present, **{float(n): [0] for n in range(2, later_chapters + 2)}}
    store.add_mentions(
        [
            Mention(
                id=f"m{ch:g}-{b}",
                novel_id="t",
                segment_id="s",
                chapter=ch,
                offset=0,
                block_index=b,
                text="Mei",
                alias_type=AliasType.RIGID_NAME,
                span_type=SpanType.NARRATION_ACTION,
                reference_mode=ReferenceMode.PRESENT,
                target_kind=TargetKind.SELF,
                target_id=ENTITY,
            )
            for ch, bs in blocks_by_chapter.items()
            for b in bs
        ]
    )
    store.conn.commit()
    return store


def _visible(store: Store, cutoff: tuple[int, int], pos: float) -> list[str]:
    res = StateResolver(store, "t").state_of(
        ENTITY,
        position=pos,
        knowledge_pos=DiscoursePosition(chapter=cutoff[0], offset=cutoff[1]),
        include_plausible=False,
    )
    return list(res.persona_ids)


def test_finish_07_single_chapter_body_change_confirmed_same_chapter(tmp_path) -> None:
    store = _store(tmp_path, "one", present=[2, 8])
    found = find_change_candidates(store, "t", ENTITY)
    assert len(found) == 1
    assert (found[0].confirmed_at, found[0].confirmed_block) == (1.0, 8)

    build_personas("t", store, prefix_causal=True)
    assert _visible(store, (1, 7), 1.5) == [f"{ENTITY}:body1"]
    assert _visible(store, (1, 8), 1.8) == [f"{ENTITY}:body2"]
    assert _visible(store, (1, 9), 1.2) == [f"{ENTITY}:body1"]


def test_finish_07_single_chapter_cue_without_later_mention_rejected(tmp_path) -> None:
    store = _store(tmp_path, "none", present=[2])
    report = SplitReport(novel_id="t")
    assert find_change_candidates(store, "t", ENTITY, report=report) == []
    assert report.rejected_no_life_after == 1


def test_finish_07_fractional_positions_certain_within_evidence_chapter_only(tmp_path) -> None:
    store = _store(tmp_path, "unsplit", present=[2], cue_block=5)
    build_personas("t", store)
    bindings = store.get_self_persona_bindings(self_id=ENTITY)
    assert len(bindings) == 1
    interval = bindings[0].interval
    assert interval.contains(1.0) is Certainty.CERTAIN
    assert interval.contains(1.5) is Certainty.CERTAIN
    assert interval.contains(1.99) is Certainty.CERTAIN
    assert interval.contains(2.0) is Certainty.PLAUSIBLE


def test_finish_07_adjudicate_preserves_confirmation_and_onset() -> None:
    change = BodyChange(
        chapter=1.0,
        block_index=5,
        story_pos=1.4,
        kind="rebirth",
        cue=CUE,
        passage="p",
        confirmed_at=1.0,
        confirmed_block=8,
        onset_block=4,
    )

    class Client:
        def complete(self, task, prompt, schema, *, system="", novel_id=""):  # type: ignore[no-untyped-def]
            return SimpleNamespace(value=BodyChangeVerdict(changed=True, kind="rebirth", new_body_label="", reason=""))

    confirmed: list[BodyChange] = []
    assert _adjudicate(None, "t", ENTITY, "Mei", change, client=Client(), report=None, confirmed=confirmed)  # type: ignore[arg-type]
    out = confirmed[0]
    assert (out.confirmed_at, out.confirmed_block, out.onset_block) == (1.0, 8, 4)
    assert out.source == "llm"


def test_finish_07_epochs_carry_confirmed_blocks() -> None:
    change = BodyChange(
        chapter=1.0, block_index=5, story_pos=1.5, kind="rebirth", cue=CUE, passage="p",
        confirmed_at=1.0, confirmed_block=8,
    )
    first, second = epochs_for(ENTITY, "Mei", 1.0, [change], last_pos=2.0)
    assert first.ended_confirmed_block == 8 and second.started_confirmed_block == 8


def test_finish_07_prefix_matches_full_for_same_chapter_change(tmp_path) -> None:
    prefix = _store(tmp_path, "prefix", present=[2, 8])
    full = _store(tmp_path, "full", present=[2, 8], later_chapters=2)
    a = find_change_candidates(prefix, "t", ENTITY)[0]
    b = find_change_candidates(full, "t", ENTITY)[0]
    assert (a.confirmed_at, a.confirmed_block) == (b.confirmed_at, b.confirmed_block) == (1.0, 8)

    build_personas("t", prefix, prefix_causal=True)
    build_personas("t", full, prefix_causal=True)
    for cutoff, pos in [((1, 7), 1.5), ((1, 8), 1.8), ((1, 9), 1.2)]:
        assert _visible(prefix, cutoff, pos) == _visible(full, cutoff, pos)
