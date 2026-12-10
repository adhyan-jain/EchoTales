"""Provisional chain entities: checker, promotion, reversibility, cross-chapter merge (invented names only)."""

from __future__ import annotations

from echotales.core.enums import (
    AliasType,
    BlockType,
    EntityStatus,
    HypothesisStatus,
    ReferenceMode,
    ResolutionMethod,
    SpanType,
    TargetKind,
)
from echotales.core.models import Block, Chapter, DiscoursePosition, Mention, NarrativeSegment, Self
from echotales.core.store import Store
from echotales.pipeline.anaphora import provisional_chains as pcn
from echotales.pipeline.anaphora.speaker_model import SpeakerModel

TEXT = "The old tinker walked on. He hummed . Zed met Quill . Then he left . She waved ."


def _span(word: str, text: str = TEXT, nth: int = 1) -> tuple[int, int]:
    pos = -1
    for _ in range(nth):
        pos = text.index(word, pos + 1)
    return pos, pos + len(word)


def _mention(i: int, text: str, off: int, target: str | None, alias: AliasType, ch: float = 1.0) -> Mention:
    return Mention(
        id=f"n:{ch}:m{i}", novel_id="n", segment_id="s", chapter=ch, offset=off, text=text, alias_type=alias,
        span_type=SpanType.NARRATION_ACTION, reference_mode=ReferenceMode.PRESENT,
        target_kind=TargetKind.SELF if target else None, target_id=target, local_group_id=f"g{i}" if target else None,
        block_index=0, entity_label="character", end_offset=off + len(text),
    )


def _store(texts: dict[float, str] | None = None) -> Store:
    texts = texts or {1.0: TEXT}
    st = Store(":memory:")
    st.add_novel("n", "N", "n.epub", "generic")
    st.add_self(Self(id="n:zed", novel_id="n", kind=TargetKind.SELF, canonical_label="Zed", first_attested_pos=DiscoursePosition(chapter=1)))
    for ch, t in texts.items():
        st.add_chapter(Chapter(novel_id="n", number=ch, title="c", source_href="c", blocks=[Block(index=0, block_type=BlockType.PROSE, text=t)]))
        st.add_segments([NarrativeSegment(id=f"seg{ch}", novel_id="n", chapter_from=ch, offset_from=0, chapter_to=ch, offset_to=0, story_seq_from=int(ch), story_seq_to=int(ch))])
    ms = [_mention(1, "Zed", TEXT.index("Zed"), "n:zed", AliasType.RIGID_NAME)]
    for j, w in enumerate(("He", "he", "She")):
        a = TEXT.index("Then he") + 5 if w == "he" else _span(w)[0]
        ms.append(_mention(10 + j, w, a, None, AliasType.GENERIC_DESCRIPTOR))
    st.add_mentions(ms)
    st.conn.commit()
    return st


def _scorer(p_logit: float) -> SpeakerModel:
    return SpeakerModel(["log_spans"], [0.0], [1.0], [0.0], p_logit)


_HE = TEXT.index("Then he") + 5
TINKER = [_span("The old tinker"), _span("He"), (_HE, _HE + 2)]
CLUSTERS = {1.0: [TINKER, [_span("Zed"), _span("Quill")]]}


def test_unmapped_chain_becomes_provisional_self_with_all_mentions_linked() -> None:
    st = _store()
    cands, rep = pcn.build_chain_candidates(st, "n", CLUSTERS, chapters=[1.0])
    assert rep.mapped_to_self == 1 and len(cands) == 1 and not cands[0].violations  # the Zed chain has a Self
    r = pcn.apply_chains(st, "n", cands, _scorer(3.0), min_p=0.9)
    assert r.promoted == 1 and r.mentions_created == 1 and r.mentions_linked == 2  # "The old tinker" had no mention
    pid = "n:prov:1:0"
    s = st.get_self(pid)
    assert s.status is EntityStatus.PROVISIONAL and s.canonical_label == "The old tinker"
    linked = {m.text: m.method for m in st.get_mentions("n", 1.0) if m.target_id == pid}
    assert linked == {"The old tinker": ResolutionMethod.PROPOSAL_CHAIN, "He": ResolutionMethod.PROPOSAL_CHAIN, "he": ResolutionMethod.PROPOSAL_CHAIN}
    hyp = st.get_hypothesis(f"hyp:chain:1:0:{pid}")
    assert hyp.kind == "NEW_ENTITY" and hyp.status is HypothesisStatus.PROMOTED


def test_below_threshold_keeps_hypothesis_but_creates_nothing() -> None:
    st = _store()
    cands, _ = pcn.build_chain_candidates(st, "n", CLUSTERS, chapters=[1.0])
    r = pcn.apply_chains(st, "n", cands, _scorer(-3.0), min_p=0.9)
    assert r.promoted == 0 and st.get_self("n:prov:1:0") is None
    assert st.list_hypotheses("n", kind="NEW_ENTITY", status=HypothesisStatus.ACTIVE)


def test_checker_rejects_mixed_gender_impersonal_and_personless_chains() -> None:
    st = _store()
    bad = {1.0: [[_span("He"), _span("She")], [_span("The old tinker"), _span("Then")], [_span("The old tinker"), _span("walked")]]}
    cands, _ = pcn.build_chain_candidates(st, "n", bad, chapters=[1.0])
    assert "mixed_gender" in cands[0].violations
    assert "no_person_evidence" in cands[1].violations and "no_person_evidence" in cands[2].violations
    r = pcn.apply_chains(st, "n", cands, _scorer(9.0), min_p=0.1)
    assert r.promoted == 0 and r.rejected == 3
    assert st.get_hypothesis(f"hyp:{cands[0].id}:n:prov:1:0").status is HypothesisStatus.REJECTED


def test_plural_and_singular_pronouns_and_it_are_rejected() -> None:
    text = "The old tinker said we are they and it ran ."
    st = _store({1.0: text})
    cl = {1.0: [[_span("The old tinker", text), _span("we", text), _span("they", text)], [_span("The old tinker", text), _span("it", text), _span("he", text.replace("The", "He", 1))]]}
    cands, _ = pcn.build_chain_candidates(st, "n", cl, chapters=[1.0])
    assert "mixed_number" not in cands[0].violations  # we + they are both plural
    assert "impersonal_pronoun" in cands[1].violations


def test_retract_restores_the_store_exactly() -> None:
    st = _store()
    before = [(m.id, m.target_id, m.method) for m in st.get_mentions("n", 1.0)]
    cands, _ = pcn.build_chain_candidates(st, "n", CLUSTERS, chapters=[1.0])
    pcn.apply_chains(st, "n", cands, _scorer(3.0), min_p=0.9)
    assert pcn.retract_provisional_chains(st, "n") == 3
    assert [(m.id, m.target_id, m.method) for m in st.get_mentions("n", 1.0)] == before
    assert st.get_self("n:prov:1:0") is None
    assert st.get_hypothesis("hyp:chain:1:0:n:prov:1:0").status is HypothesisStatus.ACTIVE


def _two_chapters(shared_name: bool, same_gender: bool = True):
    a = "Maro the ferryman arrived . He rowed on . He slept ."
    b = ("Maro the ferryman came back . He rowed on ." if same_gender else "Maro the ferryman came back . She rowed on .") if shared_name else "The ferryman came back . He rowed on ."
    st = Store(":memory:")
    st.add_novel("n", "N", "n.epub", "generic")
    for ch, t in ((1.0, a), (2.0, b)):
        st.add_chapter(Chapter(novel_id="n", number=ch, title="c", source_href="c", blocks=[Block(index=0, block_type=BlockType.PROSE, text=t)]))
        st.add_segments([NarrativeSegment(id=f"seg{ch}", novel_id="n", chapter_from=ch, offset_from=0, chapter_to=ch, offset_to=0, story_seq_from=int(ch), story_seq_to=int(ch))])
    ms = []
    for ch, t in ((1.0, a), (2.0, b)):
        for j, w in enumerate(("He", "She", "he")):
            if w in t:
                ms.append(_mention(j, w, t.index(w), None, AliasType.GENERIC_DESCRIPTOR, ch))
    st.add_mentions(ms)
    cl = {1.0: [[(0, 4), (a.index("He"), a.index("He") + 2), (a.rindex("He"), a.rindex("He") + 2)]],
          2.0: [[(0, 4) if shared_name else (0, 12), (b.index("He") if "He" in b else b.index("She"), (b.index("He") if "He" in b else b.index("She")) + (2 if "He" in b else 3))]]}
    cands, _ = pcn.build_chain_candidates(st, "n", cl)
    pcn.apply_chains(st, "n", cands, _scorer(9.0), min_p=0.5)
    return st


def test_cross_chapter_merge_needs_a_shared_name_and_two_contexts() -> None:
    st = _two_chapters(shared_name=True)
    assert pcn.merge_provisional_by_designation(st, "n") == 1
    assert st.get_self("n:prov:2:0").status is EntityStatus.MERGED and st.get_self("n:prov:2:0").merged_into == "n:prov:1:0"
    assert {m.target_id for m in st.get_mentions("n") if m.method is ResolutionMethod.PROPOSAL_CHAIN} == {"n:prov:1:0"}
    pcn.retract_provisional_chains(st, "n")
    assert st.conn.execute("SELECT count(*) FROM self_entity").fetchone()[0] == 0


def test_a_shared_description_or_a_gender_clash_never_merges() -> None:
    assert pcn.merge_provisional_by_designation(_two_chapters(shared_name=False), "n") == 0  # "the ferryman" is surface only
    assert pcn.merge_provisional_by_designation(_two_chapters(shared_name=True, same_gender=False), "n") == 0
