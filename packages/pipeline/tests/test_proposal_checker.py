"""Hybrid pronoun proposals: cluster mapping, checker constraints, promotion, reversibility (invented names only)."""

from __future__ import annotations

import re

from echotales.core.enums import (
    AliasType,
    BlockType,
    HypothesisStatus,
    ReferenceMode,
    ResolutionMethod,
    SpanType,
    TargetKind,
)
from echotales.core.models import Block, Chapter, DiscoursePosition, Mention, Self
from echotales.core.store import Store
from echotales.pipeline.anaphora import proposal_checker as pc
from echotales.pipeline.anaphora.speaker_model import SpeakerModel

TEXT = "Miss Ann met Mr. Bo . She smiled . He frowned . "


def _span(word: str, nth: int = 1) -> tuple[int, int]:
    pos = -1
    for _ in range(nth):
        pos = TEXT.index(word, pos + 1)
    return pos, pos + len(word)


def _store(text: str = TEXT, names: tuple = (("Miss Ann", 1, "n:ann"), ("Mr. Bo", 1, "n:bo")), pronouns: tuple = (("She", 1), ("He", 1))):
    st = Store(":memory:")
    st.add_novel("n", "N", "n.epub", "generic")
    for sid, nm in (("n:ann", "Miss Ann"), ("n:bo", "Mr. Bo")):
        st.add_self(Self(id=sid, novel_id="n", kind=TargetKind.SELF, canonical_label=nm, first_attested_pos=DiscoursePosition(chapter=1)))
    st.add_chapter(Chapter(novel_id="n", number=1.0, title="c", source_href="c", blocks=[Block(index=0, block_type=BlockType.PROSE, text=text)]))
    ms = []
    for i, (w, _nth, tgt) in enumerate(names):
        a, _ = (text.index(w), 0)
        ms.append(_m(i, w, a, tgt, AliasType.RIGID_NAME))
    for j, (w, _nth) in enumerate(pronouns):
        ms.append(_m(100 + j, w, re.search(rf"\b{w}\b", text).start(), None, AliasType.GENERIC_DESCRIPTOR))
    st.add_mentions(ms)
    st.conn.commit()
    return st


def _m(i: int, text: str, off: int, target: str | None, alias: AliasType) -> Mention:
    return Mention(
        id=f"n:1:m{i}", novel_id="n", segment_id="s", chapter=1.0, offset=off, text=text, alias_type=alias,
        span_type=SpanType.NARRATION_ACTION, reference_mode=ReferenceMode.PRESENT,
        target_kind=TargetKind.SELF if target else None, target_id=target, local_group_id=f"g{i}" if target else None,
        block_index=0, entity_label="character", end_offset=off + len(text),
    )


def _scorer(**coef: float) -> SpeakerModel:
    names = sorted(coef)
    return SpeakerModel(names, [0.0] * len(names), [1.0] * len(names), [coef[n] for n in names], -2.0)


FC = {1.0: [[_span("Miss Ann"), _span("She")], [_span("Mr. Bo"), _span("He")]]}


def _run(st, clusters=FC, **kw):
    props, n = pc.build_proposals(st, "n", clusters, chapters=[1.0], **kw)
    return props, n


def test_cluster_maps_to_self_by_names_and_pronoun_is_linked_via_promotion() -> None:
    st = _store()
    props, n = _run(st)
    assert n == 2 and {(p.mention.text, p.self_id) for p in props} == {("She", "n:ann"), ("He", "n:bo")}
    rep = pc.apply_proposals(st, "n", props, _scorer(fc_vote=5.0), min_p=0.9)
    assert rep.promoted == 2 and rep.by_source["fcoref"] == 2
    linked = {m.text: (m.target_id, m.method) for m in st.get_mentions("n", 1.0) if m.text in ("She", "He")}
    assert linked == {"She": ("n:ann", ResolutionMethod.PRONOUN_PROPOSAL), "He": ("n:bo", ResolutionMethod.PRONOUN_PROPOSAL)}
    hyp = st.get_hypothesis("hyp:n:1:m100:n:ann")
    assert hyp.status is HypothesisStatus.PROMOTED and hyp.kind == "MENTION_ENTITY"
    assert st.projection_support_for("n:1:m100")[0][0] == hyp.id


def test_below_operating_point_nothing_is_linked_but_hypotheses_are_kept() -> None:
    st = _store()
    props, _ = _run(st)
    rep = pc.apply_proposals(st, "n", props, _scorer(fc_vote=0.5), min_p=0.9)
    assert rep.promoted == 0 and rep.with_candidate == 2
    assert all(m.target_id is None for m in st.get_mentions("n", 1.0) if m.text in ("She", "He"))
    assert len(st.list_hypotheses("n", kind="MENTION_ENTITY", status=HypothesisStatus.ACTIVE)) == 2


def test_gender_violation_is_rejected_never_linked() -> None:
    st = _store()
    bad = {1.0: [[_span("Miss Ann"), _span("He")]]}  # an external merge error: he -> Miss Ann
    props, _ = _run(st, bad, use_discourse=False)
    assert props[0].violations == ["gender"]
    rep = pc.apply_proposals(st, "n", props, _scorer(fc_vote=9.0), min_p=0.1)
    assert rep.promoted == 0 and rep.rejected_by_checker == 1 and rep.violations == {"gender": 1}
    assert st.get_hypothesis("hyp:n:1:m101:n:ann").status is HypothesisStatus.REJECTED


def test_mixed_cluster_is_split_by_nearest_preceding_name() -> None:
    st = _store()
    mixed = {1.0: [[_span("Miss Ann"), _span("Mr. Bo"), _span("She"), _span("He")]]}
    props, _ = _run(st, mixed, use_discourse=False)
    by = {p.mention.text: p for p in props}
    assert by["She"].self_id == "n:bo" and "gender" in by["She"].violations  # nearest name is Bo: the gender check catches it
    assert by["He"].self_id == "n:bo" and not by["He"].violations
    assert by["He"].feats["fc_split"] == 1.0 and by["He"].feats["fc_purity"] == 0.5


def test_quote_role_first_person_is_never_the_addressee() -> None:
    text = 'Miss Ann met Mr. Bo . "Take me home , Mr. Bo , " said Miss Ann . '
    st = _store(text, names=(("Miss Ann", 1, "n:ann"), ("Mr. Bo", 1, "n:bo")), pronouns=(("me", 1),))
    # a second Mr. Bo (vocative) and the trailing Miss Ann make Bo the addressee, Ann the speaker
    extra = [_m(10, "Mr. Bo", text.index("Mr. Bo", 25), "n:bo", AliasType.RIGID_NAME),
             _m(11, "Miss Ann", text.rindex("Miss Ann"), "n:ann", AliasType.RIGID_NAME)]
    st.add_mentions(extra)
    st.conn.commit()
    me = (text.index(" me ") + 1, text.index(" me ") + 3)
    props, _ = _run(st, {1.0: [[(text.index("Mr. Bo"), text.index("Mr. Bo") + 6), me]]}, use_discourse=False)
    assert props and props[0].self_id == "n:bo" and "quote_role_first_is_addressee" in props[0].violations


def test_chapter_locality_blocks_a_self_with_no_earlier_mention() -> None:
    text = "She smiled . Miss Ann left . "
    st = _store(text, names=(("Miss Ann", 1, "n:ann"),), pronouns=(("She", 1),))
    props, _ = _run(st, {1.0: [[(text.index("Miss Ann"), text.index("Miss Ann") + 8), (0, 3)]]}, use_discourse=False)
    assert props[0].violations == ["chapter_locality"]  # cataphora is outside the past-only contract


def test_retract_is_reversible_and_touches_nothing_else() -> None:
    st = _store()
    before_bind = st.conn.execute("SELECT count(*) FROM alias_binding").fetchone()[0]
    before_selves = st.conn.execute("SELECT count(*) FROM self_entity").fetchone()[0]
    props, _ = _run(st)
    pc.apply_proposals(st, "n", props, _scorer(fc_vote=5.0), min_p=0.9)
    assert pc.retract_proposal_links(st, "n") == 2
    assert all(m.target_id is None and m.method is None for m in st.get_mentions("n", 1.0) if m.text in ("She", "He"))
    assert st.projection_support_for("n:1:m100") == []
    assert st.get_hypothesis("hyp:n:1:m100:n:ann").status is HypothesisStatus.ACTIVE
    assert st.conn.execute("SELECT count(*) FROM alias_binding").fetchone()[0] == before_bind
    assert st.conn.execute("SELECT count(*) FROM self_entity").fetchone()[0] == before_selves
    # a re-run after retraction links again (idempotent hypotheses)
    props, _ = _run(st)
    assert pc.apply_proposals(st, "n", props, _scorer(fc_vote=5.0), min_p=0.9).promoted == 2


def test_discourse_proposal_is_harvested_then_retracted() -> None:
    text = 'Mr. Bo looked at Miss Ann .  " I am tired , " said Mr. Bo . '
    st = _store(text, names=(("Mr. Bo", 1, "n:bo"), ("Miss Ann", 1, "n:ann")), pronouns=(("I", 1),))
    st.add_mentions([_m(20, "Mr. Bo", text.rindex("Mr. Bo"), "n:bo", AliasType.RIGID_NAME)])
    st.conn.commit()
    props, _ = _run(st, {})
    assert [(p.mention.text, p.self_id, p.sources) for p in props] == [("I", "n:bo", ["discourse:verb_adjacent"])]
    assert not [m for m in st.get_mentions("n", 1.0) if m.method == ResolutionMethod.PRONOUN_DISCOURSE]


def test_cannot_link_with_the_quote_speaker_rejects_a_first_person_candidate_but_cluster_clash_does_not() -> None:
    from echotales.core.models import CannotLinkConstraint

    text = 'Miss Ann met Mr. Bo . " I am here , " said Miss Ann . '
    st = _store(text, names=(("Miss Ann", 1, "n:ann"), ("Mr. Bo", 1, "n:bo")), pronouns=(("I", 1),))
    st.add_mentions([_m(11, "Miss Ann", text.rindex("Miss Ann"), "n:ann", AliasType.RIGID_NAME)])
    st.add_cannot_link(CannotLinkConstraint(id="c1", novel_id="n", self_a="n:ann", self_b="n:bo", reason="different people"))
    st.conn.commit()
    i = text.index(" I ") + 1
    bo = text.index("Mr. Bo")
    props, _ = _run(st, {1.0: [[(bo, bo + 6), (i, i + 1)]]}, use_discourse=False)
    assert props[0].self_id == "n:bo" and "cannot_link" in props[0].violations
    # a cluster that names both Selves is not rejected wholesale: the clash is a scorer feature
    ann = text.index("Miss Ann")
    props, _ = _run(st, {1.0: [[(ann, ann + 8), (bo, bo + 6), (i, i + 1)]]}, use_discourse=False)
    assert props[0].feats["fc_cannot_link"] == 1.0
