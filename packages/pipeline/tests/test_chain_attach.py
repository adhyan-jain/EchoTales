"""Chain-nominal attachment and multi-source proposal counting (synthetic names only)."""

from __future__ import annotations

from echotales.core.enums import (
    AliasType,
    BlockType,
    HypothesisStatus,
    ReferenceMode,
    ResolutionMethod,
    SpanType,
    TargetKind,
)
from echotales.core.models import Block, Chapter, DiscoursePosition, Mention, NarrativeSegment, Self
from echotales.core.store import Store
from echotales.pipeline.anaphora import chain_attach as ca
from echotales.pipeline.anaphora import proposal_checker as pc
from echotales.pipeline.anaphora import provisional_chains as pcn

TEXT = "Zed met the old tinker . Zed saw the tall stranger . The tinker hummed . Mrs. Quill left ."


def _span(word: str, nth: int = 1) -> tuple[int, int]:
    pos = -1
    for _ in range(nth):
        pos = TEXT.index(word, pos + 1)
    return pos, pos + len(word)


def _m(i: int, text: str, off: int, target: str | None, alias: AliasType, label: str = "character") -> Mention:
    return Mention(
        id=f"n:m{i}", novel_id="n", segment_id="s", chapter=1.0, offset=off, text=text, alias_type=alias,
        span_type=SpanType.NARRATION_ACTION, reference_mode=ReferenceMode.PRESENT,
        target_kind=TargetKind.SELF if target else None, target_id=target, local_group_id=f"g{i}" if target else None,
        block_index=0, entity_label=label, end_offset=off + len(text),
    )


def _store() -> Store:
    st = Store(":memory:")
    st.add_novel("n", "N", "n.epub", "generic")
    for sid, lab in (("n:zed", "Zed"), ("n:quill", "Mrs. Quill")):
        st.add_self(Self(id=sid, novel_id="n", kind=TargetKind.SELF, canonical_label=lab, first_attested_pos=DiscoursePosition(chapter=1)))
    st.add_chapter(Chapter(novel_id="n", number=1.0, title="c", source_href="c", blocks=[Block(index=0, block_type=BlockType.PROSE, text=TEXT)]))
    st.add_segments([NarrativeSegment(id="seg", novel_id="n", chapter_from=1.0, offset_from=0, chapter_to=1.0, offset_to=0, story_seq_from=1, story_seq_to=1)])
    st.add_mentions([
        _m(1, "Zed", _span("Zed")[0], "n:zed", AliasType.RIGID_NAME),
        _m(2, "Zed", _span("Zed", 2)[0], "n:zed", AliasType.RIGID_NAME),
        _m(3, "Mrs. Quill", _span("Mrs. Quill")[0], "n:quill", AliasType.RIGID_NAME),
        _m(4, "the tall stranger", _span("the tall stranger")[0], None, AliasType.GENERIC_DESCRIPTOR),
    ])
    st.conn.commit()
    return st


def _src(*clusters):
    return {1.0: [list(c) for c in clusters]}


def test_nominals_of_a_mapped_chain_attach_and_retract() -> None:
    st = _store()
    cl = [_span("Zed"), _span("the old tinker"), _span("the tall stranger"), _span("The tinker")]
    atts, rep = ca.build_attachments(st, "n", {"fcoref": _src(cl)}, chapters=[1.0])
    assert rep.used_clusters == 1 and len(atts) == 3 and not any(a.violations for a in atts)
    ca.apply_attachments(st, "n", atts)
    linked = {m.text: m for m in st.get_mentions("n", 1.0) if m.target_id == "n:zed" and m.method is ResolutionMethod.PROPOSAL_CHAIN}
    assert set(linked) == {"the old tinker", "the tall stranger", "The tinker"}
    assert linked["the tall stranger"].id == "n:m4"  # reused the detected, unresolved mention
    pcn.retract_provisional_chains(st, "n")
    after = {m.id: m for m in st.get_mentions("n", 1.0)}
    assert after["n:m4"].target_id is None and len(after) == 4 and st.get_self("n:zed") is not None
    assert st.get_hypothesis(f"hyp:attach:{atts[0].key}:n:zed").status is HypothesisStatus.ACTIVE


def test_split_cluster_gender_and_long_span_are_rejected() -> None:
    st = _store()
    split = [_span("Zed"), _span("Mrs. Quill"), _span("the old tinker")]
    atts, rep = ca.build_attachments(st, "n", {"fcoref": _src(split)}, chapters=[1.0])
    assert atts == [] and rep.skipped_split == 1
    honorific = [_span("Zed"), (TEXT.index("Mrs. Quill"), TEXT.index("Mrs. Quill") + 4)]
    a2, _ = ca.build_attachments(st, "n", {"fcoref": _src(honorific)}, chapters=[1.0])
    # "Mrs." is not a Self-linked name span of its own here, so it is a candidate; Zed has no gender vote -> allowed
    assert all("gender" not in a.violations for a in a2)
    long_span = (TEXT.index("saw the"), TEXT.index("hummed") + 6)
    a3, _ = ca.build_attachments(st, "n", {"fcoref": _src([_span("Zed"), long_span])}, chapters=[1.0])
    assert any("too_long" in a.violations for a in a3)


def test_two_sources_agree_and_min_sources_gate() -> None:
    st = _store()
    cl1 = [_span("Zed"), _span("the old tinker")]
    cl2 = [_span("Zed", 2), _span("the old tinker"), _span("The tinker")]
    atts, _ = ca.build_attachments(st, "n", {"fcoref": _src(cl1), "booknlp": _src(cl2)}, chapters=[1.0])
    both = [a for a in atts if a.text == "the old tinker"]
    assert len(both) == 1 and sorted(both[0].sources) == ["booknlp", "fcoref"]
    rep = ca.apply_attachments(st, "n", atts, min_sources=2)
    assert rep.promoted == 1 and rep.mentions_created == 1


def test_conflicting_sources_reject_the_span() -> None:
    st = _store()
    a = [_span("Zed"), _span("the old tinker")]
    b = [_span("Mrs. Quill"), _span("the old tinker")]
    atts, _ = ca.build_attachments(st, "n", {"fcoref": _src(a), "booknlp": _src(b)}, chapters=[1.0])
    assert atts and all("source_conflict" in x.violations for x in atts)


def test_proposal_n_sources_counts_distinct_systems() -> None:
    p = pc.Proposal(mention=None, self_id="x", feats={}, sources=["fcoref:1:0", "booknlp:1:2", "fcoref:1:3", "discourse:third"])  # type: ignore[arg-type]
    assert p.n_sources == 3
