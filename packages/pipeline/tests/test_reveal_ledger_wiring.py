"""WP12 Part B: narrator reveals reach the WP9 weak-clue gate through the ledger (flag `reveal_ledger_repair`).

Synthetic novel only. Before this wiring `detect_reveals` wrote no ledger row, so a reveal inside a dream frame
could never be classed as a weak clue in the real pipeline.
"""

from __future__ import annotations

import pytest

from echotales.core.enums import (
    AliasType, FrameType, HypothesisStatus, ReferenceMode, SpanType, TargetKind,
)
from echotales.core.models import (
    Block, BlockType, Chapter, DiscoursePosition as P, Mention, NarrativeSegment, Self, Span,
)
from echotales.core.representation import Hypothesis
from echotales.core.store import Store
from echotales.pipeline.resolve.detect_reveals import detect_reveals

TEXT = "This was none other than Corvin Halde."


def _store(tmp_path, frame: FrameType, reliability: float | None = None) -> tuple[Store, set[str]]:
    s = Store(str(tmp_path / "t.db"))
    s.add_novel("t", "T", "x.epub", "generic")
    s.add_chapter(Chapter(novel_id="t", number=1.0, title="T", source_href="a.html",
                          blocks=[Block(index=0, block_type=BlockType.PROSE, text=TEXT)]))
    s.add_self(Self(id="t:self1", novel_id="t", canonical_label="Corvin Halde",
                    first_attested_pos=P(chapter=1.0, offset=0), kind=TargetKind.SELF))
    s.add_spans([Span(id="sp0", novel_id="t", chapter=1.0, block_index=0, start=0, end=len(TEXT),
                      span_type=SpanType.NARRATION_DESCRIPTION, text=TEXT)])
    s.add_mentions([Mention(id="m0", novel_id="t", segment_id="s", chapter=1.0, offset=0, block_index=0, text="Corvin Halde",
                            alias_type=AliasType.RIGID_NAME, span_type=SpanType.NARRATION_DESCRIPTION,
                            reference_mode=ReferenceMode.PRESENT, target_kind=TargetKind.SELF, target_id="t:self1")])
    s.add_segments([NarrativeSegment(id="seg", novel_id="t", chapter_from=1, offset_from=0, chapter_to=1, offset_to=10_000,
                                     story_seq_from=1, story_seq_to=1, frame_type=frame, frame_reliability=reliability)])
    world: set[str] = set()

    def writer(h: Hypothesis) -> str:
        ref = f"identity:{h.subject_id}->{h.candidate_id}"
        world.add(ref)
        return ref

    s.add_hypothesis(Hypothesis(id="h1", novel_id="t", kind="identity", subject_id="the stranger", candidate_id="t:wrong",
                                score=0.9, created_pos=P(chapter=1)))
    s.add_hypothesis(Hypothesis(id="h2", novel_id="t", kind="identity", subject_id="the stranger", candidate_id="t:self1",
                                score=0.8, created_pos=P(chapter=1)))
    s.promote_hypothesis("h1", writer, P(chapter=1))
    s.conn.commit()
    return s, world


def _run(store: Store, world: set[str]):
    def writer(h: Hypothesis) -> str:
        ref = f"identity:{h.subject_id}->{h.candidate_id}"
        world.add(ref)
        return ref

    return detect_reveals(store, "t", ledger_repair=True, writers={"identity": writer})


def test_reveal_in_primary_frame_repairs_world(tmp_path) -> None:
    store, world = _store(tmp_path, FrameType.PRIMARY)
    rep = _run(store, world)
    assert rep.ledger_claims == 1 and rep.repairs == {"repaired": 1}
    assert "identity:the stranger->t:self1" in world
    assert store.get_hypothesis("h1").status is HypothesisStatus.REJECTED
    claim = store.get_ledger_observation(next(c for c in [f"claim:{e.id}" for e in store.iter_events()]
                                              if store.get_ledger_observation(c)))
    assert claim.frame_id == "seg"


def test_reveal_in_dream_frame_does_not_repair_world(tmp_path) -> None:
    store, world = _store(tmp_path, FrameType.DREAM)
    rep = _run(store, world)
    assert rep.ledger_claims == 1 and rep.repairs == {"deferred": 1}
    assert world == {"identity:the stranger->t:wrong"}
    assert store.get_hypothesis("h1").status is HypothesisStatus.PROMOTED


def test_reveal_in_unreliable_primary_frame_is_deferred(tmp_path) -> None:
    store, world = _store(tmp_path, FrameType.PRIMARY, reliability=0.3)
    assert _run(store, world).repairs == {"deferred": 1}


def test_flag_off_is_the_old_behaviour(tmp_path) -> None:
    store, world = _store(tmp_path, FrameType.PRIMARY)
    rep = detect_reveals(store, "t", ledger_repair=False)
    assert rep.resolved == 1 and rep.ledger_claims == 0 and rep.repairs == {}
    assert store.get_hypothesis("h1").status is HypothesisStatus.PROMOTED


def test_setting_defaults_off() -> None:
    from echotales.pipeline.config import Settings

    assert Settings.model_fields["reveal_ledger_repair"].default is False


def test_rerun_does_not_repeat_the_repair(tmp_path) -> None:
    store, world = _store(tmp_path, FrameType.PRIMARY)
    _run(store, world)
    again = _run(store, world)
    assert again.already_logged == 1 and again.repairs == {}
