"""Tests for autonomous manhwa quality: elder hydration, critic pass, poem guard, beams, gutters, slicing, and checkpoints."""

from __future__ import annotations

import json
import threading
from http.client import HTTPConnection
from http.server import HTTPServer
from pathlib import Path

from echotales.core.enums import OBSERVER_SYSTEM, AssertedBy, Prominence, TargetKind, TruthStatus
from echotales.core.interval import POS_INF, Certainty, FuzzyInterval
from echotales.core.models import (
    Attribute,
    DiscoursePosition,
    Persona,
    Self,
    SelfPersonaBinding,
)
from echotales.core.store import Store
from echotales.pipeline.jobs import JobQueue
from echotales.pipeline.knowledge.affiliation_extract import (
    character_checkpoints,
    expand_group_cast,
)
from echotales.pipeline.pages.storyboard_render import choose_cuts
from echotales.pipeline.pages.storyboard_style import DEFAULT_STYLE
from echotales.pipeline.render.drama import drama_spec
from echotales.pipeline.storyboard.critic import deterministic_critic_pass
from echotales.pipeline.storyboard.inputs import ChapterInput, Scene
from echotales.pipeline.storyboard.schema import (
    CastMember,
    Layer,
    Letter,
    LetterKind,
    Panel,
    Purpose,
    Segment,
    Shape,
    Shot,
)
from echotales.pipeline.storyboard.validators import Report, WPanel, repair_v2
from echotales.pipeline.webview_server import NovelSource, Registry, make_handler


def _make_store_with_elder_and_states(tmp_path: Path) -> tuple[Store, str, str]:
    db_path = tmp_path / "test_manhwa.db"
    store = Store(str(db_path))
    novel_id = "n1"
    store.add_novel(novel_id, "Test Novel", "/tmp/test.txt", "txt")
    fy_id = f"{novel_id}:self:fy"
    fy_pid = f"{fy_id}:body1"
    elder_id = f"{novel_id}:self:elder_bo"
    elder_pid = f"{elder_id}:body1"

    store.add_self(
        Self(
            id=fy_id,
            novel_id=novel_id,
            canonical_label="Fang Yuan",
            prominence=Prominence.PRINCIPAL,
            first_attested_pos=DiscoursePosition(chapter=1, offset=0),
        )
    )
    store.add_persona(
        Persona(
            id=fy_pid,
            novel_id=novel_id,
            body_label="Fang Yuan",
            first_attested_pos=DiscoursePosition(chapter=1, offset=0),
        )
    )
    store.add_self_persona_binding(
        SelfPersonaBinding(
            self_id=fy_id,
            persona_id=fy_pid,
            interval=FuzzyInterval(from_lb=1.0, from_ub=1.0, to_lb=POS_INF, to_ub=POS_INF, certainty=Certainty.CERTAIN),
            learned_at_pos=DiscoursePosition(chapter=1, offset=0),
            observer_id=OBSERVER_SYSTEM,
        )
    )
    store.add_attribute(
        novel_id,
        Attribute(
            target_kind=TargetKind.PERSONA,
            target_id=fy_pid,
            key="current_condition",
            value="heavily wounded and bloodstained, severed left arm",
            interval=FuzzyInterval(from_lb=1.0, from_ub=1.0, to_lb=POS_INF, to_ub=POS_INF, certainty=Certainty.CERTAIN),
            learned_at_pos=DiscoursePosition(chapter=1, offset=3),
            observer_id=OBSERVER_SYSTEM,
            asserted_by=AssertedBy.NARRATOR,
            truth_status=TruthStatus.TRUE,
            confidence=0.95,
            evidence="Blood soaked his torn azure robe as he lost his left arm.",
        ),
    )

    store.add_self(
        Self(
            id=elder_id,
            novel_id=novel_id,
            canonical_label="Gu Yue Bo",
            prominence=Prominence.RECURRING,
            first_attested_pos=DiscoursePosition(chapter=4, offset=2),
        )
    )
    store.add_persona(
        Persona(
            id=elder_pid,
            novel_id=novel_id,
            body_label="Gu Yue Bo",
            first_attested_pos=DiscoursePosition(chapter=4, offset=2),
        )
    )
    store.add_self_persona_binding(
        SelfPersonaBinding(
            self_id=elder_id,
            persona_id=elder_pid,
            interval=FuzzyInterval(from_lb=4.0, from_ub=4.0, to_lb=POS_INF, to_ub=POS_INF, certainty=Certainty.CERTAIN),
            learned_at_pos=DiscoursePosition(chapter=4, offset=2),
            observer_id=OBSERVER_SYSTEM,
        )
    )
    store.add_attribute(
        novel_id,
        Attribute(
            target_kind=TargetKind.PERSONA,
            target_id=elder_pid,
            key="role",
            value="clan head",
            interval=FuzzyInterval(from_lb=4.0, from_ub=4.0, to_lb=POS_INF, to_ub=POS_INF, certainty=Certainty.CERTAIN),
            learned_at_pos=DiscoursePosition(chapter=4, offset=2),
            observer_id=OBSERVER_SYSTEM,
            asserted_by=AssertedBy.NARRATOR,
            truth_status=TruthStatus.TRUE,
            confidence=0.9,
            evidence="Clan Head Gu Yue Bo stroked his white beard.",
        ),
    )
    store.conn.commit()
    return store, novel_id, str(db_path)


def test_repair_v2_poem_guard_cold_open_and_inset_cap() -> None:
    seg0 = Segment(
        segment_id="s0",
        chapter=1.0,
        layer=Layer.PAST,
        time_label="500 years later",
        place="Qing Mao Mountain cliffside",
        block_from=0,
        block_to=2,
        present_cast=[CastMember(entity_id="fy", name="Fang Yuan")],
    )
    seg1 = Segment(
        segment_id="s1",
        chapter=1.0,
        layer=Layer.PRESENT,
        time_label="Qing Mao Mountain",
        place="Gu Yue clan pavilion",
        block_from=3,
        block_to=6,
        present_cast=[CastMember(entity_id="crowd:clan-elder", name="Clan Elders")],
        referenced_cast=[
            CastMember(entity_id="ref1", name="Bai Ning Bing"),
            CastMember(entity_id="ref2", name="Gu Yue Chi Shan"),
        ],
    )
    inp = ChapterInput(
        novel_id="n1",
        chapter=1.0,
        blocks={
            0: "A bloody standoff on the mountain.",
            1: '"Fang Yuan you damn demon, just because you wanted to cultivate the Spring Autumn Cicada, you killed thousands!"',
            2: "He recited softly.",
            3: "In the Gu Yue pavilion, elders watched.",
            4: "Somebody mentioned Bai Ning Bing.",
            5: "Somebody mentioned Gu Yue Chi Shan.",
        },
        lines=[],
        roster=[],
        scenes=[Scene(0, 2, Layer.PAST), Scene(3, 5, Layer.PRESENT)],
    )
    wps = [
        WPanel(Panel(panel_id="p0", segment_id="s0", layer=Layer.PAST, purpose=Purpose.COLD_OPEN, shape=Shape.WIDE, shot=Shot.WIDE, source_blocks=[0], letters=[Letter(kind=LetterKind.SFX, text="WHOOSH")])),
        WPanel(Panel(panel_id="p1", segment_id="s0", layer=Layer.PAST, purpose=Purpose.DIALOGUE, shape=Shape.STANDARD, shot=Shot.MEDIUM_CLOSE, source_blocks=[1], cast=[CastMember(entity_id="crowd:elder", name="Elder")], letters=[Letter(kind=LetterKind.SPEECH, text="Fang Yuan you damn demon, just because you wanted to cultivate the Spring Autumn Cicada, you've gone and killed thousands of people!")])),
        WPanel(Panel(panel_id="p2", segment_id="s1", layer=Layer.PRESENT, purpose=Purpose.COLD_OPEN, shape=Shape.WIDE, shot=Shot.WIDE, source_blocks=[3], letters=[Letter(kind=LetterKind.SFX, text="PITTER PATTER")])),
        WPanel(Panel(panel_id="p3", segment_id="s1", layer=Layer.PRESENT, purpose=Purpose.REFERENCED_INSET, shape=Shape.INSET, shot=Shot.MEDIUM, source_blocks=[4], cast=[CastMember(entity_id="ref1", name="Bai Ning Bing")])),
        WPanel(Panel(panel_id="p4", segment_id="s1", layer=Layer.PRESENT, purpose=Purpose.REFERENCED_INSET, shape=Shape.INSET, shot=Shot.MEDIUM, source_blocks=[5], cast=[CastMember(entity_id="ref2", name="Gu Yue Chi Shan")])),
    ]
    report = Report()
    out = repair_v2(wps, [seg0, seg1], inp, {}, None, report)

    assert out[1].panel.letters[0].kind is LetterKind.SPEECH
    assert out[2].panel.purpose is Purpose.ESTABLISHING
    assert not any(lt.kind is LetterKind.SFX for lt in out[2].panel.letters)
    assert sum(1 for w in out if w.panel.purpose is Purpose.REFERENCED_INSET) == 1


def test_deterministic_critic_pass_common_sense_fixes(tmp_path: Path) -> None:
    from echotales.pipeline.storyboard.qa_audits import compute_phase2_metrics
    from echotales.pipeline.storyboard.story_grounding import (
        LedgerCharacterCondition,
        LedgerProp,
        LSceneStateLedger,
        LSpeakerTag,
        StoryFact,
    )

    seg0 = Segment(
        segment_id="s0",
        chapter=1.0,
        layer=Layer.PAST,
        time_label="Sunset",
        place="Cliffside",
        block_from=0,
        block_to=3,
        present_cast=[CastMember(entity_id="fy", name="Protagonist", look="dark battle robes")],
    )
    seg1 = Segment(
        segment_id="s1",
        chapter=1.0,
        layer=Layer.PRESENT,
        time_label="Night",
        place="Stone Hall",
        block_from=4,
        block_to=6,
        present_cast=[
            CastMember(entity_id="e1", name="Leader A", look="middle-aged leader, white robes"),
            CastMember(entity_id="e2", name="Council B", look="grey hair"),
        ],
    )
    inp = ChapterInput(
        novel_id="generic_test",
        chapter=1.0,
        blocks={
            0: "Warriors shouted at the wounded protagonist on the rock.",
            1: "She screamed back with fierce hatred.",
            2: "Looking at the sunset, the protagonist lightly laughed and recited a poem.",
            3: "Boom! A blinding blast engulfed the protagonist.",
            4: "The middle-aged leader knelt in white ceremonial robes facing tablets.",
            5: "The council discussed the prodigy in the hall.",
            6: "A setup fact: the third-generation prodigy has A-grade talent.",
        },
        lines=[],
        roster=[],
        scenes=[Scene(0, 3, Layer.PAST), Scene(4, 6, Layer.PRESENT)],
    )
    wps = [
        WPanel(Panel(
            panel_id="p0", segment_id="s0", layer=Layer.PAST, purpose=Purpose.DIALOGUE,
            shape=Shape.STANDARD, shot=Shot.CLOSE, source_blocks=[0],
            cast=[CastMember(entity_id="fy", name="Protagonist")],
            visual="Over-the-shoulder shot of Protagonist facing the horizon",
            letters=[Letter(kind=LetterKind.SFX, text="BOOM")],
        )),
        WPanel(Panel(
            panel_id="p1", segment_id="s0", layer=Layer.PAST, purpose=Purpose.CROWD_INDIVIDUAL,
            shape=Shape.STANDARD, shot=Shot.MEDIUM_CLOSE, source_blocks=[1],
            cast=[CastMember(entity_id="crowd:1", name="Accuser")],
            visual="A man yells across the rocks",
            letters=[Letter(kind=LetterKind.SPEECH, text="You destroyed my home!", source_span_id="sp1")],
        )),
        WPanel(Panel(
            panel_id="p2", segment_id="s0", layer=Layer.PAST, purpose=Purpose.HERO,
            shape=Shape.STANDARD, shot=Shot.EXTREME_CLOSE, source_blocks=[2],
            cast=[],
            visual="extreme close-up on a pair of eyes",
            letters=[
                Letter(kind=LetterKind.NARRATION, text="He lightly laughed as wind whipped past."),
                Letter(kind=LetterKind.POEM, text="Mountains stand against the sky."),
            ],
        )),
        WPanel(Panel(
            panel_id="p3", segment_id="s1", layer=Layer.PRESENT, purpose=Purpose.ESTABLISHING,
            shape=Shape.WIDE, shot=Shot.WIDE, source_blocks=[4],
            cast=[CastMember(entity_id="e1", name="Leader A", look="")],
            visual="Leader A stands in the hall",
            letters=[Letter(kind=LetterKind.SFX, text="PITTER PATTER")],
        )),
        WPanel(Panel(
            panel_id="p4", segment_id="s1", layer=Layer.PRESENT, purpose=Purpose.BEAT,
            shape=Shape.STANDARD, shot=Shot.MEDIUM_CLOSE, source_blocks=[5],
            cast=[CastMember(entity_id="e2", name="Council B", look="")],
            visual="Council B holds a dormant heirloom glowing in his bedroom",
        )),
    ]
    st = Store(str(tmp_path / "p2.db"))
    st.add_novel("generic_test", "Generic Novel", "g.epub", "generic")
    from echotales.pipeline.storyboard.inputs import Line
    inp.lines = [Line(id="l1", block=1, kind="speech", text="You destroyed my home!", span_id="sp1")]
    facts = [StoryFact(fact_id="f_setup", source_blocks=[6], summary="Third-generation prodigy has A-grade talent", is_setup=True)]
    ledgers = {
        "s0": LSceneStateLedger(segment_id="s0"),
        "s1": LSceneStateLedger(
            segment_id="s1",
            characters=[LedgerCharacterCondition(character="Leader A", entity_id="e1", age_band="middle-aged", clothing="white ceremonial robes", posture="kneeling with eyes closed")],
            props=[LedgerProp(name="dormant heirloom", visible=False, symbolic_only=True, canon_uncertain=True, evidence_blocks=[5])],
            required_environment=["ancestor memorial tablets"],
        ),
    }
    speaker_tags = {"l1": LSpeakerTag(ref="l1", speaker_label="Female Accuser", gender="female", emotion="rage", is_crowd=True)}
    report = Report()
    out = deterministic_critic_pass(wps, [seg0, seg1], inp, report, store=st, story_facts=facts, speaker_tags=speaker_tags, ledgers=ledgers)
    st.close()

    # Premature BOOM & ungrounded rain dropped; single-cast OTS rewritten; female speaker bound via tag; setup fact restored
    assert not any(lt.kind is LetterKind.SFX for lt in out[0].panel.letters)
    assert "over-the-shoulder" not in out[0].panel.visual.lower()
    assert out[1].panel.emotion == "rage"
    assert "woman" in out[1].panel.cast[0].look.lower() or "female" in out[1].panel.cast[0].look.lower()
    assert not any(lt.kind is LetterKind.NARRATION for lt in out[2].panel.letters)
    assert out[2].panel.cast[0].entity_id == "fy"
    assert "eyes" not in out[2].panel.visual.lower()
    assert not any(lt.kind is LetterKind.SFX for lt in out[3].panel.letters)
    assert "tablets" in out[3].panel.visual.lower()
    assert "dormant heirloom" not in out[4].panel.visual.lower()
    metrics = compute_phase2_metrics(
        type("SB", (), {"panels": [w.panel for w in out]})(),
        inp, facts, ledgers, crowd_stats={"distinct_crowd_looks": 1, "speaking_crowd_slots": 1},
    )
    assert metrics["missing_setup_facts"] == 0
    assert metrics["ots_with_lt2_cast"] == 0
    assert metrics["ledger_contradictions"] == 0
    assert metrics["unanchored_additions"] == 0


def test_drama_restraint_and_slice_gutter_penalty() -> None:
    calm_elder_panel = Panel(
        panel_id="p_calm", segment_id="s1", layer=Layer.PRESENT, purpose=Purpose.HERO,
        shape=Shape.STANDARD, shot=Shot.WIDE, visual="Elders converse calmly by lantern light in the hall",
    )
    motion_dry_panel = Panel(
        panel_id="p_dry", segment_id="s0", layer=Layer.PAST, purpose=Purpose.HERO,
        shape=Shape.WIDE, shot=Shot.WIDE, visual="Blinding explosion shatters the mountain rock, debris flying",
    )
    calm_spec = drama_spec(calm_elder_panel)
    dry_spec = drama_spec(motion_dry_panel, text="wind debris shatters rock")
    assert "teal-green" not in " ".join(calm_spec.drama_sentences)
    assert "rain" not in " ".join(dry_spec.drama_sentences).lower()

    g0 = DEFAULT_STYLE.slice_min + 60
    g1 = DEFAULT_STYLE.slice_min + 160
    cuts = choose_cuts(4000, [], [(g0, g1)], DEFAULT_STYLE)
    assert cuts and g0 <= cuts[0] <= g1


def test_expand_group_cast_and_checkpoints_route(tmp_path: Path) -> None:
    store, novel_id, db_path = _make_store_with_elder_and_states(tmp_path)
    hydrated_ids = expand_group_cast(store, novel_id, 1.0, "The Gu Yue elders convened at night.", [])
    assert f"{novel_id}:self:elder_bo" in hydrated_ids

    cps = character_checkpoints(store, novel_id, f"{novel_id}:self:fy")
    assert any(cp.kind == "NEW_CHANGE" and "severed left arm" in cp.marks for cp in cps)

    source = NovelSource(novel_id=novel_id, label="Test", db_path=Path(db_path))
    registry = Registry([source], corrections_dir=tmp_path / "corr")
    httpd = HTTPServer(("127.0.0.1", 0), make_handler(registry, JobQueue()))
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        conn = HTTPConnection("127.0.0.1", httpd.server_address[1])
        conn.request("GET", f"/api/novels/{novel_id}/characters/{novel_id}:self:fy/checkpoints")
        resp = conn.getresponse()
        assert resp.status == 200
        body = json.loads(resp.read().decode("utf-8"))
        assert body["self_id"] == f"{novel_id}:self:fy"
        assert len(body["checkpoints"]) >= 2
        # Strict JSON compliance for browser JSON.parse (no NaN/Infinity)
        json.dumps(body, allow_nan=False)
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=2.0)
        store.close()


def test_cicada_ancestral_ritual_twin_and_cut_guarantees(tmp_path: Path) -> None:
    from echotales.core.enums import BlockType
    from echotales.core.models import Block, Chapter
    from echotales.pipeline.assets.character_ref import get_twin_partner, link_twin_identities
    from echotales.pipeline.render.compiler import character_brief

    store, novel_id, _db_path = _make_store_with_elder_and_states(tmp_path)
    fz_id = f"{novel_id}:self:fz"
    fz_pid = f"{fz_id}:body1"
    store.add_self(Self(id=fz_id, novel_id=novel_id, canonical_label="Fang Zheng", prominence=Prominence.PRINCIPAL, first_attested_pos=DiscoursePosition(chapter=2, offset=0)))
    store.add_persona(Persona(id=fz_pid, novel_id=novel_id, body_label="Fang Zheng", first_attested_pos=DiscoursePosition(chapter=2, offset=0)))
    store.add_self_persona_binding(SelfPersonaBinding(self_id=fz_id, persona_id=fz_pid, interval=FuzzyInterval(from_lb=2.0, from_ub=2.0, to_lb=POS_INF, to_ub=POS_INF, certainty=Certainty.CERTAIN), learned_at_pos=DiscoursePosition(chapter=2, offset=0), observer_id=OBSERVER_SYSTEM))
    store.add_chapter(Chapter(novel_id=novel_id, number=2.0, title="Twins", source_href="ch2.html", blocks=[Block(index=0, block_type=BlockType.PROSE, text="Fang Zheng was Fang Yuan's twin younger brother, identical in face yet timid.")]))
    store.conn.commit()
    try:
        assert link_twin_identities(store, novel_id) == 1
        assert get_twin_partner(store, novel_id, fz_id) == "Fang Yuan"
        fz_brief = character_brief(store, novel_id, fz_id, 2.0)
        assert fz_brief.same_face_as == "Fang Yuan"
    finally:
        store.close()

    # Critic: cicada staging + source-grounded environment cues + duplicate line removal + no raw speech leak into visual
    seg0 = Segment(segment_id="s0", chapter=1.0, layer=Layer.PAST, time_label="Sunset", place="Cliffside", block_from=0, block_to=1, present_cast=[CastMember(entity_id="fy", name="Fang Yuan")])
    seg1 = Segment(segment_id="s1", chapter=1.0, layer=Layer.PRESENT, time_label="Night", place="Ancestral hall", block_from=2, block_to=4, present_cast=[CastMember(entity_id="e1", name="Gu Yue Bo", look="elderly clan head")])
    inp = ChapterInput(
        novel_id="n1",
        chapter=1.0,
        blocks={
            0: "Fang Yuan laughed with the Spring Autumn Cicada.",
            1: "Boom! Explosion.",
            2: '"Ancestors, please bless us! We pray to the clan ancestors!"',
            3: '"Listen carefully!"',
            4: '"Listen carefully!"',
        },
        lines=[],
        roster=[],
        scenes=[Scene(0, 1, Layer.PAST), Scene(2, 4, Layer.PRESENT)],
    )
    wps = [
        WPanel(Panel(panel_id="c0", segment_id="s0", layer=Layer.PAST, purpose=Purpose.DIALOGUE, shape=Shape.STANDARD, shot=Shot.MEDIUM_CLOSE, source_blocks=[0], cast=[CastMember(entity_id="fy", name="Fang Yuan")], visual="Fang Yuan looks at the sky", letters=[Letter(kind=LetterKind.THOUGHT, text="If the Spring Autumn Cicada works, I shall rise again!")])),
        WPanel(Panel(panel_id="c1", segment_id="s1", layer=Layer.PRESENT, purpose=Purpose.REACTION, shape=Shape.TALL, shot=Shot.WIDE, source_blocks=[2], cast=[CastMember(entity_id="e1", name="Gu Yue Bo")], visual="He kneels.", letters=[Letter(kind=LetterKind.SPEECH, text="Ancestors, please bless us!")])),
        WPanel(Panel(panel_id="c2", segment_id="s1", layer=Layer.PRESENT, purpose=Purpose.DIALOGUE, shape=Shape.STANDARD, shot=Shot.MEDIUM_CLOSE, source_blocks=[3], cast=[CastMember(entity_id="e1", name="Gu Yue Bo")], visual="", letters=[Letter(kind=LetterKind.SPEECH, text="Listen carefully!")])),
        WPanel(Panel(panel_id="c3", segment_id="s1", layer=Layer.PRESENT, purpose=Purpose.DIALOGUE, shape=Shape.STANDARD, shot=Shot.MEDIUM_CLOSE, source_blocks=[4], cast=[CastMember(entity_id="e1", name="Gu Yue Bo")], visual="", letters=[Letter(kind=LetterKind.SPEECH, text="Listen carefully!")])),
    ]
    from echotales.pipeline.storyboard.story_grounding import LedgerProp, LSceneStateLedger
    test_ledgers = {
        "s0": LSceneStateLedger(
            segment_id="s0",
            props=[LedgerProp(name="Spring Autumn Cicada", visible=True, evidence_blocks=[0])],
        ),
        "s1": LSceneStateLedger(
            segment_id="s1",
            required_environment=["memorial tablets", "incense burner"],
        ),
    }
    out = deterministic_critic_pass(wps, [seg0, seg1], inp, Report(), ledgers=test_ledgers)
    assert "cicada" in out[0].panel.visual.lower()
    # The source asks the ancestors for a blessing but does not establish
    # physical tablets or incense. The ledger's general environment label is
    # not enough to inject those objects into the panel.
    assert "memorial tablets" not in out[1].panel.visual.lower()
    assert "incense" not in out[1].panel.visual.lower()
    assert "Listen carefully" not in out[2].panel.visual
    assert sum("listen carefully" in lt.text.lower() for w in out for lt in w.panel.letters) == 1
    assert len(out) == 3  # empty duplicate panel pruned

    # Expanded gutter search avoids bisecting panels when gutter is just outside slice_max (e.g. y=1850)
    cuts = choose_cuts(3000, [], [(1820, 1900)], DEFAULT_STYLE)
    assert cuts and 1820 <= cuts[0] <= 1900

    # Dark charcoal-slate IMAGINED panel (no white mist bleed) + headroom on CLOSE shot
    bnb = Panel(panel_id="p_bnb", segment_id="s1", layer=Layer.IMAGINED, purpose=Purpose.REFERENCED_INSET, shape=Shape.INSET, shot=Shot.MEDIUM_CLOSE, visual="Bai Ning Bing")
    bnb_spec = drama_spec(bnb)
    assert "dark atmospheric" in " ".join(bnb_spec.drama_sentences) and "charcoal-slate" in " ".join(bnb_spec.drama_sentences)
    head_p = Panel(panel_id="p_head", segment_id="s0", layer=Layer.PAST, purpose=Purpose.DIALOGUE, shape=Shape.STANDARD, shot=Shot.CLOSE, cast=[CastMember(entity_id="fy", name="Fang Yuan")], visual="Fang Yuan speaks")
    assert "headroom" in " ".join(drama_spec(head_p).drama_sentences).lower()


def test_victorian_mystery_generalization_and_zero_ri_hardcodes(tmp_path: Path) -> None:
    """Verify Phase 2 engine works identically on non-xianxia Victorian prose and has 0 RI hardcodes."""
    from echotales.pipeline.pages.storyboard_art import Looks, panel_brief
    from echotales.pipeline.render.compiler import CharacterBrief
    from echotales.pipeline.storyboard.inputs import Line
    from echotales.pipeline.storyboard.qa_audits import compute_phase2_metrics
    from echotales.pipeline.storyboard.story_grounding import (
        LedgerCharacterCondition,
        LedgerProp,
        LSceneStateLedger,
        LSpeakerTag,
        StoryFact,
    )

    src_dir = Path(__file__).resolve().parents[1] / "src" / "echotales" / "pipeline" / "storyboard"
    forbidden = ("Fang Yuan", "Cicada", "Gu Yue", "Bai Ning Bing", "Qing Mao", "Fang Zhi")
    for fname in ("story_grounding.py", "minor_cast.py", "qa_audits.py", "critic.py"):
        body = (src_dir / fname).read_text(encoding="utf-8")
        for tok in forbidden:
            assert tok not in body, f"Forbidden RI hardcode {tok!r} found in {fname}"

    seg = Segment(
        segment_id="lotm_s0",
        chapter=1.0,
        layer=Layer.PRESENT,
        time_label="Crimson moonlight",
        place="Tingen apartment",
        block_from=0,
        block_to=3,
        present_cast=[CastMember(entity_id="km", name="Klein", look="young man, wool suit")],
    )
    inp = ChapterInput(
        novel_id="victorian_test",
        chapter=1.0,
        blocks={
            0: "Klein woke at the wooden desk scattered with open notebooks under crimson moonlight.",
            1: "A brass revolver lay on the desk beside his ink-stained fingers.",
            2: "A female neighbor knocked outside the landing door, frantic about the rent.",
            3: "Setup fact: Klein realized he had transmigrated into Zhou Mingrui's body after a ritual.",
        },
        lines=[Line(id="l_nb", block=2, kind="speech", text="Mr. Moretti, are you awake yet?", span_id="sp_nb")],
        roster=[],
        scenes=[Scene(0, 3, Layer.PRESENT)],
    )
    wps = [
        WPanel(Panel(
            panel_id="v0", segment_id="lotm_s0", layer=Layer.PRESENT, purpose=Purpose.ESTABLISHING,
            shape=Shape.WIDE, shot=Shot.WIDE, source_blocks=[0, 1],
            cast=[CastMember(entity_id="km", name="Klein")],
            visual="Over-the-shoulder shot of Klein staring at a wooden desk and a brass revolver",
        )),
        WPanel(Panel(
            panel_id="v1", segment_id="lotm_s0", layer=Layer.PRESENT, purpose=Purpose.CROWD_INDIVIDUAL,
            shape=Shape.STANDARD, shot=Shot.MEDIUM_CLOSE, source_blocks=[2],
            cast=[CastMember(entity_id="crowd:1", name="Neighbor")],
            visual="A man knocks anxiously at the hall door",
            letters=[Letter(kind=LetterKind.SPEECH, text="Mr. Moretti, are you awake yet?", source_span_id="sp_nb")],
        )),
        WPanel(Panel(
            panel_id="v2", segment_id="lotm_s0", layer=Layer.PRESENT, purpose=Purpose.BEAT,
            shape=Shape.STANDARD, shot=Shot.MEDIUM, source_blocks=[1],
            cast=[CastMember(entity_id="km", name="Klein")],
            visual="Klein holds the cursed amulet glowing beside the revolver",
        )),
    ]
    ledgers = {
        "lotm_s0": LSceneStateLedger(
            segment_id="lotm_s0",
            characters=[LedgerCharacterCondition(character="Klein", entity_id="km", age_band="middle-aged", clothing="white linen shirt and waistcoat", posture="sitting at desk")],
            props=[
                LedgerProp(name="brass revolver", visible=True, evidence_blocks=[1]),
                LedgerProp(name="cursed amulet", visible=False, canon_uncertain=True, symbolic_only=True, evidence_blocks=[1]),
            ],
            required_environment=["wooden desk with notebooks", "crimson moonlight"],
        )
    }
    facts = [StoryFact(fact_id="f_tr", source_blocks=[3], summary="Klein transmigrated into Zhou Mingrui's body", is_setup=True)]
    sp_tags = {"l_nb": LSpeakerTag(ref="l_nb", speaker_label="Neighbor Woman", gender="female", emotion="wary", is_crowd=True)}
    st = Store(str(tmp_path / "lotm.db"))
    st.add_novel("victorian_test", "Victorian Mystery", "v.epub", "mystery")
    out = deterministic_critic_pass(wps, [seg], inp, Report(), store=st, story_facts=facts, speaker_tags=sp_tags, ledgers=ledgers)
    st.close()

    assert "over-the-shoulder" not in out[0].panel.visual.lower()
    assert "cursed amulet" not in out[2].panel.visual.lower()
    assert "woman" in out[1].panel.cast[0].look.lower() or "female" in out[1].panel.cast[0].look.lower()
    m = compute_phase2_metrics(type("SB", (), {"panels": [w.panel for w in out]})(), inp, facts, ledgers)
    assert m["missing_setup_facts"] == 0 and m["ots_with_lt2_cast"] == 0 and m["ledger_contradictions"] == 0

    # Scene-grounded ledger attire/age_band must override stale fallback dossier CharacterBrief
    stale_looks: Looks = {
        "km": CharacterBrief(name="Klein", gender="male", age_band="elder", age_years=80, attire="black trenchcoat"),
    }
    ledger_panel = Panel(
        panel_id="ov0", segment_id="lotm_s0", layer=Layer.PRESENT, purpose=Purpose.DIALOGUE,
        shape=Shape.STANDARD, shot=Shot.MEDIUM,
        cast=[CastMember(entity_id="km", name="Klein", look="middle-aged, white linen shirt", look_source="ledger")],
        visual="Klein stands near the desk",
    )
    pb = panel_brief(ledger_panel, seg, stale_looks, "victorian_test")
    assert pb.characters[0].age_band == "middle-aged"
    assert pb.characters[0].age_years == 0
    assert "white linen shirt" in pb.characters[0].attire.lower()
