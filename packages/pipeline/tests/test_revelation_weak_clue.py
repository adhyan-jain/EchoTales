"""A corrective clue from a non-PRIMARY frame, a low-reliability source or a refuted/unresolved claim must not repair world truth
(replan "Truth must be a layered object"; black-box repair finding: 16/16 such clues rewrote canonical rows)."""

from __future__ import annotations

import pytest

from echotales.core.enums import FrameType, HypothesisStatus, Modality
from echotales.core.models import DiscoursePosition as P
from echotales.core.models import NarrativeSegment
from echotales.core.representation import ClaimObservation, Hypothesis
from echotales.core.store import Store
from echotales.pipeline.resolve.revelation import Revelation, RevelationKind, apply_revelation

N = "n"


def _build(frame: FrameType, *, rel: float | None = None, modality: Modality = Modality.ASSERTED, refuted: bool = False,
           parent: FrameType | None = None):
    s = Store(":memory:")
    s.add_novel(N, "t", "p", "a")
    segs = [NarrativeSegment(id="fr", novel_id=N, chapter_from=1, offset_from=0, chapter_to=30, offset_to=0, story_seq_from=1,
                             story_seq_to=30, frame_type=frame, parent_segment_id="outer" if parent else None, frame_reliability=rel)]
    if parent:
        segs.append(NarrativeSegment(id="outer", novel_id=N, chapter_from=1, offset_from=0, chapter_to=30, offset_to=0,
                                     story_seq_from=1, story_seq_to=30, frame_type=parent))
    s.add_segments(segs)
    s.add_ledger_observation(ClaimObservation(id="clue", novel_id=N, chapter_from=8, discourse_pos=P(chapter=8), frame_id="fr",
                                              predicate="says", modality=modality, extractor="t", extractor_version="1",
                                              source_ref="x", applies_to="x", value="v"))
    if refuted:
        s.refute_claim("clue", P(chapter=8), "t")
    world: set[str] = set()

    def w(h: Hypothesis) -> str:
        world.add(h.candidate_id)
        return h.candidate_id

    for hid, cand, sc in (("h1", "Old", 0.9), ("h2", "New", 0.4)):
        s.add_hypothesis(Hypothesis(id=hid, novel_id=N, kind="identity", subject_id="x", candidate_id=cand, score=sc,
                                    support=["e1"], created_pos=P(chapter=1)))
    s.promote_hypothesis("h1", w, P(chapter=1))
    return s, world, w


def _run(s, w, **kw):
    return apply_revelation(s, N, Revelation(RevelationKind.IDENTITY_REVELATION, P(chapter=9), "clue", contradicts=["h1"],
                                             supports=["h2"], **kw), writers={"identity": w}, retractors={"identity": lambda r: None})


@pytest.mark.parametrize("kw", [
    {"frame": FrameType.DREAM}, {"frame": FrameType.MEMORY}, {"frame": FrameType.PREDICTION}, {"frame": FrameType.DOCUMENT},
    {"frame": FrameType.THOUGHT, "parent": FrameType.DREAM},  # nested frame inherits the outer non-primary
    {"frame": FrameType.PRIMARY, "rel": 0.1},
    {"frame": FrameType.PRIMARY, "refuted": True},
    {"frame": FrameType.PRIMARY, "modality": Modality.SUSPECTED},
])
def test_weak_clue_defers_and_leaves_world_alone(kw):
    s, world, w = _build(**kw)
    res = _run(s, w, holders=["alice"])
    assert res.status == "deferred" and res.projected_refs == [] and res.retracted_refs == []
    assert world == {"Old"}
    assert s.get_hypothesis("h1").status is HypothesisStatus.PROMOTED
    h2 = s.get_hypothesis("h2")
    assert h2.status is HypothesisStatus.ACTIVE and "clue" in h2.support
    beliefs = s.list_epistemic_states(N)
    assert [(b.agent_id, b.proposition_ref) for b in beliefs] == [("alice", "identity:x->New")]


def test_weak_clue_keeps_earlier_beliefs_and_is_idempotent():
    s, _, w = _build(FrameType.DREAM)
    _run(s, w, holders=["alice"])
    _run(s, w, holders=["alice"])
    assert len(s.list_epistemic_states(N)) == 1


def test_primary_reliable_supported_clue_still_repairs():
    s, world, w = _build(FrameType.PRIMARY, rel=0.9)
    s.support_claim("clue", P(chapter=8), "t")
    res = _run(s, w)
    assert res.status == "repaired" and "New" in world
    assert s.get_hypothesis("h1").status is HypothesisStatus.REJECTED
