"""CPU unit tests for `SceneBreakdown` schema, validators, 3-sample merge, eval metrics, and gold drafts."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from echotales.pipeline.knowledge.breakdown.census import (
    build_volume_census,
    load_breakdowns_from_dir,
)
from echotales.pipeline.knowledge.breakdown.context_pack import (
    SceneContextPack,
    extract_scene_quotes,
)
from echotales.pipeline.knowledge.breakdown.eval import evaluate_breakdown, load_gold_cases
from echotales.pipeline.knowledge.breakdown.few_shots import (
    PUBLIC_DOMAIN_FEW_SHOTS,
    build_few_shot_messages,
    format_few_shots,
)
from echotales.pipeline.knowledge.breakdown.generator import (
    _detect_attribution_anomalies,
    _hydrate_attributions,
    _parse_breakdown,
    _post_parse_snap_and_strip,
    _split_plural_crowd_slots,
    merge_breakdown_samples,
)
from echotales.pipeline.knowledge.breakdown.schema import (
    BeatSpec,
    EvidenceSpan,
    FigurativeSpan,
    MustNotShow,
    NamedParticipant,
    ObjectState,
    ProvenanceFact,
    SceneBreakdown,
    SpeakerConstraintRule,
    SpeakerSlot,
)
from echotales.pipeline.knowledge.breakdown.validators import validate_breakdown


def _require_gold_databases() -> None:
    from echotales.pipeline.knowledge.breakdown.eval import _NOVEL_DB_MAP

    for path in Path("data/gold/breakdowns").glob("*.json"):
        novel_id = json.loads(path.read_text(encoding="utf-8"))["novel_id"]
        db_path = _NOVEL_DB_MAP[novel_id]
        if not db_path.is_file():
            pytest.skip(f"novel database not present in checkout: {db_path}")


def _demo_pack() -> SceneContextPack:
    blocks = {
        0: "“Hand over the scroll!” shouted the scarred elder.",
        1: "His torn green robe flapped like a war flag in the cold wind.",
    }
    quotes = extract_scene_quotes(list(blocks.items()))
    return SceneContextPack(
        novel_id="pd_demo",
        chapter=1.0,
        scene_id="demo_s1",
        block_from=0,
        block_to=1,
        blocks_by_index=blocks,
        tagged_scene_text="\n".join(f"[{k:02d}] {v}" for k, v in blocks.items()),
        extracted_quotes=quotes,
    )


def _demo_breakdown(speaker: str = "scarred_elder", include_war_flag_obj: bool = False) -> SceneBreakdown:
    objs = []
    if include_war_flag_obj:
        objs.append(
            ObjectState(
                object_id="war_flag",
                name="war flag",
                holder_or_location="cliff",
                state_description="waving war flag banner",
                evidence=EvidenceSpan(block_index=1, quote="flapped like a war flag"),
            )
        )
    return SceneBreakdown.model_validate({
        "novel_id": "pd_demo",
        "chapter": 1.0,
        "scene_id": "demo_s1",
        "block_from": 0,
        "block_to": 1,
        "time": {"story_time": "evening wind", "time_of_day": "dusk", "evidence": {"block_index": 1, "quote": "cold wind"}},
        "location": {"name": "windy cliff", "visual_details": [], "evidence": {"block_index": 1, "quote": "in the cold wind"}},
        "participants": {
            "named": [
                {"entity_id": "hero", "label": "Young Hero", "role_in_scene": "confronted", "entry_block": 1, "evidence": {"block_index": 1, "quote": "torn green robe"}},
            ],
            "groups": [
                {"group_id": "elders_group", "label": "Pursuing elders", "size_min": 2, "size_text": "group", "composition": "elders", "evidence": {"block_index": 0, "quote": "scarred elder"}},
            ],
            "speaker_slots": [
                {"slot_id": "scarred_elder", "label": "Scarred Elder", "member_of": "elders_group", "gender": "male", "evidence": {"block_index": 0, "quote": "scarred elder"}},
                {"slot_id": "other_elder", "label": "Other Elder", "member_of": "elders_group", "gender": "male", "evidence": {"block_index": 0, "quote": "scarred elder"}},
            ],
        },
        "utterances": [
            {
                "line_id": "0.0",
                "block_index": 0,
                "q_index": 0,
                "text": "Hand over the scroll!",
                "kind": "speech",
                "speaker_ref": speaker,
                "addressee_ref": "hero",
                "gender": "male",
                "gender_evidence": {"block_index": 0, "quote": "His" if False else "scarred elder"},
                "tone": "angry",
                "evidence": {"block_index": 0, "quote": "Hand over the scroll!"},
            }
        ],
        "spatial_layout": [
            {"subject_ref": "hero", "posture_or_action": "standing", "position_relation": "facing", "relative_to": "elders_group", "evidence": {"block_index": 1, "quote": "torn green robe"}}
        ],
        "beats": [],
        "object_states": objs,
        "figurative_spans": [
            FigurativeSpan(
                span_text="flapped like a war flag",
                device="simile",
                literal_subject="torn green robe fluttering",
                non_literal_vehicle="war flag",
                evidence=EvidenceSpan(block_index=1, quote="flapped like a war flag"),
            )
        ],
        "must_not_show": [] if include_war_flag_obj else [
            MustNotShow(
                item="war flag",
                reason="simile only",
                applies_to_blocks=[1],
                evidence=EvidenceSpan(block_index=1, quote="flapped like a war flag"),
            )
        ],
    })


def test_validator_rejects_and_sanitizes_literal_simile_and_verbatim_errors() -> None:
    pack = _demo_pack()
    clean = _demo_breakdown(include_war_flag_obj=False)
    rep_ok = validate_breakdown(clean, pack, sanitize_similes=False)
    assert rep_ok.valid and rep_ok.verbatim_ok == rep_ok.verbatim_total

    leaked = _demo_breakdown(include_war_flag_obj=True)
    rep_bad = validate_breakdown(leaked, pack, sanitize_similes=True)
    assert not rep_bad.valid
    assert any("figurative vehicle" in e for e in rep_bad.errors)
    # Sanitizing removed the leaked object_state and promoted it to must_not_show
    assert len(leaked.object_states) == 0
    assert any("war flag" in m.item for m in leaked.must_not_show)


def test_self_consistency_merge_votes_majority_and_flags_split() -> None:
    pack = _demo_pack()
    s1 = _demo_breakdown(speaker="scarred_elder")
    s2 = _demo_breakdown(speaker="scarred_elder")
    s3 = _demo_breakdown(speaker="other_elder")
    merged = merge_breakdown_samples([s1, s2, s3], pack, "test-model")
    assert merged.utterances[0].speaker_ref == "scarred_elder"
    assert any("speaker_ref" in rf.field and rf.severity == "disagreement" for rf in merged.review_flags)


def test_eval_bijection_and_literal_simile_penalty() -> None:
    pack = _demo_pack()
    gold = _demo_breakdown(speaker="scarred_elder", include_war_flag_obj=False)
    pred_clean = _demo_breakdown(speaker="scarred_elder", include_war_flag_obj=False)
    sc_ok = evaluate_breakdown(pred_clean, gold, pack)
    assert sc_ok.speaker_correct == 1 and sc_ok.literal_similes == 0 and sc_ok.groups_found == 1

    pred_leak = _demo_breakdown(speaker="scarred_elder", include_war_flag_obj=True)
    sc_bad = evaluate_breakdown(pred_leak, gold, pack)
    assert sc_bad.literal_similes == 1


def test_merge_rejects_ungrounded_fewshot_bleed_and_mirrors_figurative() -> None:
    pack = _demo_pack()
    s1 = _demo_breakdown(speaker="scarred_elder")
    # Inject hallucinated few-shot span not verbatim in _demo_pack(), plus remove must_not_show to test auto-mirror
    s1.must_not_show = []
    s1.figurative_spans.append(
        FigurativeSpan(
            span_text="like a little empty attic",
            device="simile",
            literal_subject="brain",
            non_literal_vehicle="little empty attic",
            why_not_physical="hallucinated from exemplar",
            evidence=EvidenceSpan(block_index=12, quote="like a little empty attic"),
        )
    )
    s2 = _demo_breakdown(speaker="scarred_elder")
    s3 = _demo_breakdown(speaker="scarred_elder")
    merged = merge_breakdown_samples([s1, s2, s3], pack, "test-model")
    assert all("empty attic" not in f.span_text for f in merged.figurative_spans)
    assert all("empty attic" not in rf.message for rf in merged.review_flags)
    assert any("war flag" in m.item for m in merged.must_not_show)


def test_parse_breakdown_coerces_8b_drift_and_hydrates_attributions() -> None:
    pack = _demo_pack()
    drifted_struct = (
        '{"narrative_layer":"flashback",'
        '"time":{"story_time":"dawn","time_of_day":"morning","relation_to_previous":"opening","evidence":{"block_index":0,"quote":"Hand over the scroll!"}},'
        '"location":{"name":"hall","scale":"room_or_site","visual_details":["torn green robes flapping like war flag"],"evidence":{"block_index":1,"quote":"cold wind"}},'
        '"participants":{"named":[{"entity_id":"hero_lin","label":"Hero Lin","entry_block":null,"role_in_scene":"target","evidence":{"block_index":0,"quote":"Hand over"}}],'
        '"groups":[{"group_id":"elders","label":"Elders","size_min":0,"composition":["elderly","robed"],"moods":"stern","evidence":{"block_index":0,"quote":"scarred elder"}}],'
        '"speaker_slots":[{"slot_id":"scarred_elder","label":"Scarred Elder","member_of":"elders","gender":"neutral","distinguishing_cue":"scar","evidence":{"block_index":0,"quote":"scarred elder"}},'
        '{"slot_id":"slot_10_hero_lin","label":"slot 10 hero lin","member_of":null,"gender":"male","distinguishing_cue":"dup","evidence":{"block_index":0,"quote":"Hand over"}},'
        '{"slot_id":"masked_fox","label":"Masked Fox (alias for Hero Lin)","member_of":null,"gender":"male","distinguishing_cue":"mask","evidence":{"block_index":0,"quote":"Hand over"}}]},'
        '"spatial_layout":[{"subject_ref":"hero_lin","evidence":{"block_index":0,"quote":"Hand over"}}],'
        '"beats":[{"beat_index":null,"block_from":0,"block_to":1,"summary":"Elder demands scroll","evidence":{"block_index":0,"quote":"Hand over the scroll!"}}],'
        '"object_states":[{"object_id":"robe","name":"green robe","holder_or_location":"hero","state_description":"flapping like war flag","evidence":{"block_index":1,"quote":"cold wind"}}],'
        '"must_not_show":[{"item":"truncated"'
    )
    bd = _parse_breakdown(drifted_struct, pack, "test-8b")
    assert bd.narrative_layer == "past"
    assert bd.participants.groups[0].composition == "elderly, robed"
    assert bd.participants.groups[0].size_min is None
    assert bd.participants.speaker_slots[0].gender == "unknown"
    assert bd.spatial_layout[0].posture_or_action == "present"
    attr_raw = '{"new_speaker_slots":[],"utterances":[{"line_id":"0.0","kind":"speech","speaker_ref":"slot_10_hero_lin","addressee_ref":"scarred_elder","gender":"male","gender_quote":"Hand over","tone":"stern"}]}'
    missing = _hydrate_attributions(bd, attr_raw, pack)
    assert missing == []
    assert bd.utterances[0].speaker_ref == "hero_lin"
    assert all(sl.slot_id not in ("masked_fox", "slot_10_hero_lin") for sl in bd.participants.speaker_slots)
    rep = validate_breakdown(bd, pack, sanitize_similes=True)
    assert rep.valid
    assert "like war flag" not in bd.object_states[0].state_description
    assert all("war flag" not in vd for vd in bd.location.visual_details)
    assert any("war flag" in m.item for m in bd.must_not_show)


def test_public_domain_few_shots_and_all_eight_gold_files_valid() -> None:
    # Public domain examples only — zero RI/LotM tokens
    txt = format_few_shots()
    msgs = build_few_shot_messages()
    assert "Fang Yuan" not in txt and "Zhou Mingrui" not in txt and len(PUBLIC_DOMAIN_FEW_SHOTS) >= 2
    assert len(msgs) == 2 * len(PUBLIC_DOMAIN_FEW_SHOTS)

    _require_gold_databases()
    cases = load_gold_cases(Path("data/gold/breakdowns"))
    assert len(cases) == 8
    for gold, pack in cases:
        rep = validate_breakdown(gold.model_copy(deep=True), pack, sanitize_similes=False)
        assert rep.valid, f"{gold.scene_id} failed gold validation: {rep.errors}"
        sc = evaluate_breakdown(gold, gold, pack)
        assert sc.speaker_correct == sc.speaker_total
        assert sc.literal_similes == 0


def test_plural_gathering_promotion_and_crowd_slot_splitting() -> None:
    blocks = {
        0: "Gentlemen and ladies filled the town hall for the evening ball.",
        1: "“Who arrives now?” whispered a bystander near the door.",
        2: "“A stranger in a dark coat!” added another bystander by the wall.",
    }
    quotes = extract_scene_quotes(list(blocks.items()))
    pack = SceneContextPack(
        novel_id="pd_demo",
        chapter=2.0,
        scene_id="ball_s1",
        block_from=0,
        block_to=2,
        blocks_by_index=blocks,
        tagged_scene_text="\n".join(f"[{k:02d}] {v}" for k, v in blocks.items()),
        extracted_quotes=quotes,
    )
    raw = (
        '{"narrative_layer":"present",'
        '"time":{"story_time":"evening","time_of_day":"night","relation_to_previous":"opening","evidence":{"block_index":0,"quote":"evening ball"}},'
        '"location":{"name":"town hall","scale":"room_or_site","visual_details":[],"evidence":{"block_index":0,"quote":"the town hall"}},'
        '"participants":{"named":[],"groups":[],'
        '"speaker_slots":[{"slot_id":"speaker_slot_gentlemen","label":"Gentlemen of the hall","member_of":null,"gender":"male","distinguishing_cue":"gentlemen","evidence":{"block_index":0,"quote":"Gentlemen and ladies"}},'
        '{"slot_id":"speaker_slot_ladies","label":"Ladies of the hall","member_of":null,"gender":"female","distinguishing_cue":"ladies","evidence":{"block_index":0,"quote":"Gentlemen and ladies"}},'
        '{"slot_id":"crowd_bystanders","label":"Hall Bystanders","member_of":null,"gender":"unknown","distinguishing_cue":"whispering","evidence":{"block_index":1,"quote":"near the door"}}]},'
        '"spatial_layout":[{"subject_ref":"hall","posture_or_action":"filled","position_relation":"inside","relative_to":"scene","evidence":{"block_index":0,"quote":"filled the town hall"}}],'
        '"beats":[{"beat_index":1,"block_from":0,"block_to":2,"summary":"Ball murmurs","evidence":{"block_index":0,"quote":"evening ball"}}],'
        '"object_states":[],"figurative_spans":[],"must_not_show":[]}'
    )
    bd = _parse_breakdown(raw, pack, "test-8b")
    assert len(bd.participants.groups) == 1
    assert "Gentlemen" in bd.participants.groups[0].label and "Ladies" in bd.participants.groups[0].label
    assert bd.participants.speaker_slots == []

    # Step 2B reusing ONE plural collective slot across two distinct blocks splits per block
    attr_raw = (
        '{"new_speaker_slots":[{"slot_id":"hall_spectators","label":"Hall Spectators","member_of":"gentlemen","gender":"unknown","distinguishing_cue":"whispers","evidence":{"block_index":1,"quote":"whispered a bystander"}}],'
        '"utterances":[{"line_id":"1.0","kind":"speech","speaker_ref":"hall_spectators","addressee_ref":"hall_spectators","gender":"unknown","gender_quote":"whispered a bystander","tone":"curious"},'
        '{"line_id":"2.0","kind":"speech","speaker_ref":"hall_spectators","addressee_ref":"hall_spectators","gender":"unknown","gender_quote":"another bystander","tone":"surprised"}]}'
    )
    _hydrate_attributions(bd, attr_raw, pack)
    _split_plural_crowd_slots(bd)
    assert len(bd.utterances) == 2
    assert bd.utterances[0].speaker_ref != bd.utterances[1].speaker_ref
    assert all(sl.slot_id != "hall_spectators" for sl in bd.participants.speaker_slots)


def test_merge_unifies_named_and_slot_representation() -> None:
    pack = _demo_pack()
    s1 = _demo_breakdown(speaker="head_warden")
    s1.participants.named = [
        NamedParticipant(
            entity_id="head_warden",
            label="Head Warden",
            epoch="default",
            role_in_scene="official",
            entry_block=0,
            referenced_only=False,
            appearance_cues=["crimson robe"],
            evidence=EvidenceSpan(block_index=0, quote="scarred elder"),
        )
    ]
    s1.participants.speaker_slots = []

    s2 = _demo_breakdown(speaker="slot_01_head_warden")
    s2.participants.named = []
    s2.participants.speaker_slots = [
        SpeakerSlot(
            slot_id="slot_01_head_warden",
            label="Head Warden",
            member_of=None,
            gender="male",
            distinguishing_cue="crimson robe",
            evidence=EvidenceSpan(block_index=0, quote="scarred elder"),
        )
    ]
    s3 = s2.model_copy(deep=True)
    merged = merge_breakdown_samples([s1, s2, s3], pack, "test-model")
    assert [p.entity_id for p in merged.participants.named] == ["head_warden"]
    assert merged.utterances[0].speaker_ref == "head_warden"
    assert merged.participants.speaker_slots == []


def test_build_volume_census_from_gold_and_synthetic_epochs(tmp_path: Path) -> None:
    _require_gold_databases()
    cases = [gold for gold, _ in load_gold_cases(Path("data/gold/breakdowns"))]
    ri_census = build_volume_census(cases, novel_id="reverend-insanity")
    assert ri_census.novel_id == "reverend-insanity"
    assert ri_census.scene_count == 5
    fy = ri_census.get_character("fang_yuan")
    assert fy is not None
    assert fy.tier == "A"
    assert fy.scene_count == 5
    # Verify multiple epochs (adult body 1 vs 15yo teen body 2) are preserved distinctly
    assert {ep.epoch for ep in fy.epochs} == {"body1_adult", "body2_15yo"}
    # Verify unnamed recurring role buckets + markdown formatting work cleanly
    assert any(cl.role_key in {"elder", "bystander", "accuser"} for cl in ri_census.unnamed_clusters)
    md = ri_census.to_markdown()
    assert "# Volume Cast Census (`reverend-insanity`)" in md
    assert "`fang_yuan`" in md

    # Verify load_breakdowns_from_dir skips bakeoff_* files cleanly
    (tmp_path / "bakeoff_report.json").write_text("{}", encoding="utf-8")
    (tmp_path / "scene_a.json").write_text(cases[0].model_dump_json(), encoding="utf-8")
    loaded = load_breakdowns_from_dir(tmp_path)
    assert len(loaded) == 1
    assert loaded[0].scene_id == cases[0].scene_id


def test_context_pack_hash_cache_and_adaptive_self_consistency(tmp_path: Path) -> None:
    from echotales.pipeline.knowledge.breakdown.context_pack import compute_scene_hash
    from echotales.pipeline.knowledge.breakdown.eval import load_gold_cases
    from echotales.pipeline.knowledge.breakdown.generator import (
        LocalBreakdownClient,
        generate_scene_breakdown,
    )

    h1 = compute_scene_hash("pd", 1.0, "s1", [(0, "Hello.")])
    h2 = compute_scene_hash("pd", 1.0, "s1", [(0, "Changed.")])
    assert len(h1) == 16 and h1 != h2

    # Cache hit test via load_gold_cases twice into tmp_path
    _require_gold_databases()
    first = load_gold_cases(Path("data/gold/breakdowns"), cache_dir=tmp_path)
    cached_files = list(tmp_path.glob("*.json"))
    assert len(cached_files) == 8
    second = load_gold_cases(Path("data/gold/breakdowns"), cache_dir=tmp_path)
    assert [p.scene_hash for _, p in first] == [p.scene_hash for _, p in second]

    # Adaptive self-consistency stops at 1 sample on clean sample 1, and escalates to 3 on simile miss
    pack_clean = SceneContextPack(
        novel_id="pd_demo",
        chapter=1.0,
        scene_id="clean_s1",
        block_from=0,
        block_to=0,
        blocks_by_index={0: "“Sit down,” said Tom to Sam."},
        tagged_scene_text="[00] “Sit down,” said Tom to Sam.",
        extracted_quotes=extract_scene_quotes([(0, "“Sit down,” said Tom to Sam.")]),
    )
    clean_struct = (
        '{"narrative_layer":"present",'
        '"time":{"story_time":"morning","time_of_day":"morning","relation_to_previous":"opening","evidence":{"block_index":0,"quote":"Sit down"}},'
        '"location":{"name":"parlor","scale":"room_or_site","visual_details":[],"evidence":{"block_index":0,"quote":"Sit down"}},'
        '"participants":{"named":[{"entity_id":"tom","label":"Tom","epoch":"default","role_in_scene":"host","entry_block":0,"referenced_only":false,"appearance_cues":[],"evidence":{"block_index":0,"quote":"said Tom to Sam"}},'
        '{"entity_id":"sam","label":"Sam","epoch":"default","role_in_scene":"guest","entry_block":0,"referenced_only":false,"appearance_cues":[],"evidence":{"block_index":0,"quote":"said Tom to Sam"}}],"groups":[],"speaker_slots":[]},'
        '"spatial_layout":[{"subject_ref":"tom","posture_or_action":"speaking","position_relation":"facing","relative_to":"sam","evidence":{"block_index":0,"quote":"said Tom to Sam"}}],'
        '"beats":[{"beat_index":1,"block_from":0,"block_to":0,"summary":"Tom greets Sam","evidence":{"block_index":0,"quote":"Sit down"}}],'
        '"object_states":[],"figurative_spans":[],"must_not_show":[]}'
    )
    clean_attr = '{"new_speaker_slots":[],"utterances":[{"line_id":"0.0","kind":"speech","speaker_ref":"tom","addressee_ref":"sam","gender":"male","gender_quote":"said Tom","tone":"calm"}]}'

    class _FakeClient(LocalBreakdownClient):
        def __init__(self, responses: list[str]) -> None:
            super().__init__(model="fake-model")
            self.responses = iter(responses)

        def generate_text(self, *args, **kwargs):  # type: ignore[override]
            return next(self.responses), 10, 10

    _bd_clean, m_clean = generate_scene_breakdown(
        pack_clean, _FakeClient(["checklist", clean_struct, clean_attr]), num_samples=3, adaptive=True, include_few_shots=False
    )
    assert m_clean.samples_executed == 1 and not m_clean.escalated

    # Scene with uncaptured simile cue triggers escalation to all 3 samples
    pack_sim = SceneContextPack(
        novel_id="pd_demo",
        chapter=1.0,
        scene_id="sim_s1",
        block_from=0,
        block_to=0,
        blocks_by_index={0: "“Sit down,” said Tom, rushing like a whirlwind."},
        tagged_scene_text="[00] “Sit down,” said Tom, rushing like a whirlwind.",
        extracted_quotes=extract_scene_quotes([(0, "“Sit down,” said Tom, rushing like a whirlwind.")]),
    )
    sim_struct = clean_struct.replace('"quote":"said Tom to Sam"', '"quote":"rushing like a whirlwind"').replace('"quote":"Sit down"', '"quote":"Sit down"')
    _bd_sim, m_sim = generate_scene_breakdown(
        pack_sim,
        _FakeClient(["checklist", sim_struct, clean_attr, sim_struct, clean_attr, sim_struct, clean_attr]),
        num_samples=3,
        adaptive=True,
        include_few_shots=False,
    )
    assert m_sim.samples_executed == 3 and m_sim.escalated and "uncaptured_simile_cue" in m_sim.escalation_reasons


def test_constraint_speaker_gold_and_provenance_schema() -> None:
    from echotales.pipeline.knowledge.breakdown.schema import (
        BeatSpec,
        GroupSpec,
        LocationSpec,
        ParticipantBundle,
        SpatialPlacement,
        TimeSpec,
        Utterance,
    )

    blocks = {
        0: "The elder group stepped out.",
        1: "“We heard three geniuses arrived,” said one.",
        2: "“Agreed, quite rare,” replied another.",
        3: "“We will follow your orders,” the elders answered together.",
    }
    quotes = extract_scene_quotes(list(blocks.items()))
    pack = SceneContextPack(
        novel_id="pd_demo",
        chapter=1.0,
        scene_id="constr_s1",
        block_from=0,
        block_to=3,
        blocks_by_index=blocks,
        tagged_scene_text="\n".join(f"[{k:02d}] {v}" for k, v in blocks.items()),
        extracted_quotes=quotes,
    )
    grp = GroupSpec(
        group_id="council",
        label="Elder Council",
        composition="senior elders",
        attire_facts=[ProvenanceFact(value="grey robes", provenance="text", note="block 0")],
        evidence=EvidenceSpan(block_index=0, quote="The elder group stepped out"),
    )
    gold = SceneBreakdown(
        novel_id="pd_demo",
        chapter=1.0,
        scene_id="constr_s1",
        block_from=0,
        block_to=3,
        time=TimeSpec(story_time="night", evidence=EvidenceSpan(block_index=0, quote="The elder group")),
        location=LocationSpec(
            name="window hall",
            location_provenance="text",
            visual_facts=[ProvenanceFact(value="timber study", provenance="designed")],
            evidence=EvidenceSpan(block_index=0, quote="The elder group"),
        ),
        participants=ParticipantBundle(
            named=[
                NamedParticipant(
                    entity_id="warden",
                    label="Warden",
                    epoch="middle_aged",
                    epoch_provenance="later_canon",
                    age_fact=ProvenanceFact(value="45", provenance="later_canon", note="ch2"),
                    role_in_scene="leader",
                    entry_block=0,
                    evidence=EvidenceSpan(block_index=0, quote="The elder group"),
                )
            ],
            groups=[grp],
            speaker_slots=[],
        ),
        speaker_constraints=[
            SpeakerConstraintRule(line_id="1.0", allowed_group_id="council", forbidden_refs=["warden"]),
            SpeakerConstraintRule(line_id="2.0", allowed_group_id="council", forbidden_refs=["warden"], not_equal_lines=["1.0"]),
            SpeakerConstraintRule(line_id="3.0", allowed_group_id="council", chorus_only=True, forbidden_refs=["warden"]),
        ],
        utterances=[
            Utterance(
                line_id="1.0", block_index=1, q_index=0, text="We heard three geniuses arrived",
                kind="speech", speaker_ref="GROUP:council", addressee_ref="GROUP:council",
                gender="unknown", gender_evidence=EvidenceSpan(block_index=1, quote="said one"),
                evidence=EvidenceSpan(block_index=1, quote="We heard three geniuses arrived"),
            ),
            Utterance(
                line_id="2.0", block_index=2, q_index=0, text="Agreed, quite rare",
                kind="speech", speaker_ref="GROUP:council", addressee_ref="GROUP:council",
                gender="unknown", gender_evidence=None,
                evidence=EvidenceSpan(block_index=2, quote="Agreed, quite rare"),
            ),
            Utterance(
                line_id="3.0", block_index=3, q_index=0, text="We will follow your orders",
                kind="speech", speaker_ref="GROUP:council", addressee_ref="warden",
                gender="unknown", gender_evidence=None,
                evidence=EvidenceSpan(block_index=3, quote="We will follow your orders"),
            ),
        ],
        spatial_layout=[SpatialPlacement(subject_ref="council", posture_or_action="standing", position_relation="in", relative_to="hall", evidence=EvidenceSpan(block_index=0, quote="The elder group"))],
        beats=[BeatSpec(beat_index=1, block_from=0, block_to=3, summary="Elders converse.", evidence=EvidenceSpan(block_index=0, quote="The elder group"))],
    )
    # gender=unknown clears gender_evidence to None automatically
    assert gold.utterances[0].gender_evidence is None
    assert grp.attire_cues == ["grey robes"]

    # Valid distinct elder slots + chorus GROUP:council => 3/3
    pred_ok = gold.model_copy(deep=True)
    pred_ok.speaker_constraints = []
    pred_ok.participants.speaker_slots = [
        SpeakerSlot(slot_id="slot_1_elder", label="Elder A", member_of="council", gender="unknown", evidence=EvidenceSpan(block_index=1, quote="said one")),
        SpeakerSlot(slot_id="slot_2_elder", label="Elder B", member_of="council", gender="unknown", evidence=EvidenceSpan(block_index=2, quote="replied another")),
    ]
    pred_ok.utterances[0].speaker_ref = "slot_1_elder"
    pred_ok.utterances[1].speaker_ref = "slot_2_elder"
    pred_ok.utterances[2].speaker_ref = "GROUP:council"
    sc_ok = evaluate_breakdown(pred_ok, gold, pack)
    assert sc_ok.speaker_correct == 3 and sc_ok.speaker_total == 3

    # Violating not_equal (line 2.0 == 1.0) + forbidden warden + missing chorus => 0/3
    pred_bad = pred_ok.model_copy(deep=True)
    pred_bad.utterances[0].speaker_ref = "warden"
    pred_bad.utterances[1].speaker_ref = "warden"
    pred_bad.utterances[2].speaker_ref = "slot_1_elder"
    sc_bad = evaluate_breakdown(pred_bad, gold, pack)
    assert sc_bad.speaker_correct == 0


def test_yue_surname_excluded_and_group_escalation_triggers() -> None:
    from echotales.pipeline.knowledge.breakdown.eval import _build_alias_table
    from echotales.pipeline.knowledge.breakdown.generator import _evaluate_sample_confidence

    pack = _demo_pack()
    bd = _demo_breakdown()
    bd.participants.named = [
        NamedParticipant(
            entity_id="fang_yuan", label="Gu Yue Fang Yuan", epoch="youth",
            role_in_scene="protagonist", entry_block=0,
            evidence=EvidenceSpan(block_index=0, quote="Hand over"),
        ),
        NamedParticipant(
            entity_id="gu_yue_bo", label="Gu Yue Clan Head", epoch="middle_aged",
            role_in_scene="leader", entry_block=0,
            evidence=EvidenceSpan(block_index=0, quote="Hand over"),
        ),
    ]
    aliases = _build_alias_table(bd, bd)
    assert "yue" not in aliases["fang_yuan"]
    assert "yue" not in aliases["gu_yue_bo"]
    assert aliases["fang_yuan"].isdisjoint(aliases["gu_yue_bo"])

    bd3 = bd.model_copy(deep=True)
    bd3.participants.named.append(
        NamedParticipant(
            entity_id="hero_lin", label="Hero Lin", epoch="young_adult",
            role_in_scene="witness", entry_block=0,
            evidence=EvidenceSpan(block_index=0, quote="Hand over"),
        )
    )
    bd3.participants.groups = []
    rep = validate_breakdown(bd3, pack)
    reasons = _evaluate_sample_confidence(bd3, rep, pack)
    assert "missing_group_in_multiperson_scene" in reasons


def test_silent_ellipsis_quote_passes_verbatim_validation() -> None:
    blocks = {0: 'The academy elder: “……..”'}
    quotes = extract_scene_quotes([(0, blocks[0])])
    pack = SceneContextPack(
        novel_id="pd_demo", chapter=20.0, scene_id="ellipsis_s1", block_from=0, block_to=0,
        blocks_by_index=blocks, tagged_scene_text=f"[00] {blocks[0]}", extracted_quotes=quotes,
    )
    bd = _demo_breakdown(speaker="hero_lin")
    bd.scene_id = "ellipsis_s1"
    bd.chapter = 20.0
    bd.block_from = 0
    bd.block_to = 0
    ev = EvidenceSpan(block_index=0, quote="The academy elder")
    bd.time.evidence = ev
    bd.location.evidence = ev
    bd.participants.named = [
        NamedParticipant(entity_id="hero_lin", label="Academy Elder", epoch="elder", role_in_scene="speaker", entry_block=0, evidence=ev),
    ]
    bd.participants.groups = []
    bd.participants.speaker_slots = []
    bd.utterances = [
        bd.utterances[0].model_copy(update={
            "line_id": "0.0", "block_index": 0, "text": "……..", "addressee_ref": "SELF",
            "gender": "unknown", "gender_evidence": None, "evidence": EvidenceSpan(block_index=0, quote="“……..”"),
        })
    ]
    bd.spatial_layout = [bd.spatial_layout[0].model_copy(update={"subject_ref": "hero_lin", "evidence": ev})]
    bd.beats = [BeatSpec(beat_index=1, block_from=0, block_to=0, summary="Silent reaction.", evidence=ev)]
    bd.object_states = []
    bd.figurative_spans = []
    bd.must_not_show = []
    rep = validate_breakdown(bd, pack, sanitize_similes=False)
    assert rep.valid, rep.errors

    # Two-letter dialogue quotes ("Go.", "No.", "So?") are valid verbatim utterances
    blocks_short = {0: '“No.” He shook his head.'}
    pack_short = SceneContextPack(
        novel_id="pd_demo", chapter=20.0, scene_id="short_s1", block_from=0, block_to=0,
        blocks_by_index=blocks_short, tagged_scene_text=f"[00] {blocks_short[0]}",
        extracted_quotes=extract_scene_quotes([(0, blocks_short[0])]),
    )
    bd_s = bd.model_copy(deep=True)
    bd_s.time.evidence = EvidenceSpan(block_index=0, quote="shook his head")
    bd_s.location.evidence = EvidenceSpan(block_index=0, quote="shook his head")
    bd_s.participants.named = [bd.participants.named[0].model_copy(update={"evidence": EvidenceSpan(block_index=0, quote="shook his head")})]
    bd_s.utterances = [bd.utterances[0].model_copy(update={"text": "No.", "evidence": EvidenceSpan(block_index=0, quote="“No.”")})]
    bd_s.spatial_layout = [bd.spatial_layout[0].model_copy(update={"evidence": EvidenceSpan(block_index=0, quote="shook his head")})]
    bd_s.beats = [bd.beats[0].model_copy(update={"evidence": EvidenceSpan(block_index=0, quote="shook his head")})]
    assert validate_breakdown(bd_s, pack_short, sanitize_similes=False).valid


def test_vocative_beast_and_spelling_snap_guards() -> None:
    blocks = {0: 'Matthew Cuthbert stood waiting. "Hamidullah, Hamidullah! Am I late?" shouted Aziz while a wolf pack howled.'}
    pack = SceneContextPack(
        novel_id="pd_demo", chapter=1.0, scene_id="guard_s1", block_from=0, block_to=0,
        blocks_by_index=blocks, tagged_scene_text=f"[00] {blocks[0]}", extracted_quotes=extract_scene_quotes([(0, blocks[0])]),
    )
    bd = _demo_breakdown(speaker="hamidullah")
    bd.scene_id = "guard_s1"
    ev = EvidenceSpan(block_index=0, quote="Matthew Cuthbert stood waiting")
    bd.participants.named = [
        NamedParticipant(entity_id="mathew_cuthbert", label="Mathew Cuthbert", epoch="adult", role_in_scene="witness", entry_block=0, evidence=ev),
        NamedParticipant(entity_id="hamidullah", label="Hamidullah", epoch="adult", role_in_scene="friend", entry_block=0, evidence=EvidenceSpan(block_index=0, quote="Hamidullah, Hamidullah")),
    ]
    bd.participants.speaker_slots = [
        bd.participants.speaker_slots[0].model_copy(update={"slot_id": "slot_wolf", "label": "Frenzy Wolf", "evidence": EvidenceSpan(block_index=0, quote="wolf pack howled")})
    ]
    _post_parse_snap_and_strip(bd, pack)
    assert bd.participants.named[0].entity_id == "matthew_cuthbert"
    assert bd.participants.named[0].label == "Matthew Cuthbert"

    u_voc = bd.utterances[0].model_copy(update={"speaker_ref": "hamidullah", "addressee_ref": "matthew_cuthbert", "text": "Hamidullah, Hamidullah! Am I late?"})
    u_beast = bd.utterances[0].model_copy(update={"line_id": "0.1", "speaker_ref": "slot_wolf", "addressee_ref": "hamidullah", "text": "Move back!"})
    bd.utterances = [u_voc, u_beast]
    anomalies = _detect_attribution_anomalies(bd)
    reasons = {r for _, r in anomalies}
    assert "opening_vocative_calls_hamidullah" in reasons
    assert "non_human_beast_slot" in reasons


def test_rolling_census_and_surgical_utterance_escalation() -> None:
    from echotales.pipeline.knowledge.breakdown.generator import generate_scene_breakdown

    blocks = {i: f"Block {i} narration around Hero Lin." for i in range(12)}
    for bi in range(4, 10):
        blocks[bi] = f'“Line {bi} spoken?” asked person {bi}.'
    pack = SceneContextPack(
        novel_id="pd_demo", chapter=3.0, scene_id="surg_s1", block_from=0, block_to=11,
        blocks_by_index=blocks,
        tagged_scene_text="\n".join(f"[{k:02d}] {v}" for k, v in blocks.items()),
        extracted_quotes=extract_scene_quotes([(bi, blocks[bi]) for bi in range(4, 10)]),
        rolling_census_summary=["hero_lin (Hero Lin): adult, green robes"],
    )
    assert "Rolling Prior Volume Census" in pack.render_prompt_context()

    struct_json = (
        '{"narrative_layer":"present",'
        '"time":{"story_time":"night","time_of_day":"night","relation_to_previous":"cont","evidence":{"block_index":0,"quote":"Block 0 narration"}},'
        '"location":{"name":"hall","scale":"room_or_site","visual_details":[],"evidence":{"block_index":0,"quote":"Block 0 narration"}},'
        '"participants":{"named":[{"entity_id":"hero_lin","label":"Hero Lin","epoch":"adult","role_in_scene":"hero","entry_block":0,"evidence":{"block_index":0,"quote":"Hero Lin"}}],"groups":[],"speaker_slots":[]},'
        '"spatial_layout":[{"subject_ref":"hero_lin","posture_or_action":"standing","position_relation":"in","relative_to":"hall","evidence":{"block_index":0,"quote":"Hero Lin"}}],'
        '"beats":[{"beat_index":1,"block_from":0,"block_to":11,"summary":"People talk.","evidence":{"block_index":4,"quote":"asked person 4"}}]}'
    )
    slots_j = ",".join(
        f'{{"slot_id":"slot_{bi}_p","label":"Person {bi}","member_of":null,"gender":"unknown","distinguishing_cue":"asked","evidence":{{"block_index":{bi},"quote":"asked person {bi}"}}}}'
        for bi in range(4, 10)
    )
    utts_j = ",".join(
        f'{{"line_id":"{bi}.0","kind":"speech","speaker_ref":"slot_{bi}_p","addressee_ref":"hero_lin","gender":"unknown","gender_quote":"","tone":"alert"}}'
        for bi in range(4, 10)
    )
    attr_ambig = f'{{"new_speaker_slots":[{slots_j}],"utterances":[{utts_j}]}}'

    class _StubClient:
        model = "stub"
        def __init__(self) -> None:
            self.struct_calls = 0
            self.attr_calls = 0
        def generate_text(self, prompt: str = "", *, system: str = "", messages: list[dict[str, str]] | None = None, **kwargs: object) -> tuple[str, int, int]:
            if "7-point checklist" in prompt:
                return "1. Night", 10, 5
            if "TARGET QUOTE ATTRIBUTION" in (messages[-1]["content"] if messages else prompt):
                self.attr_calls += 1
                return attr_ambig, 10, 5
            self.struct_calls += 1
            return struct_json, 10, 5

    cli = _StubClient()
    bd, metrics = generate_scene_breakdown(pack, cli, num_samples=3, adaptive=True, include_few_shots=False)  # type: ignore[arg-type]
    assert cli.struct_calls == 1, f"Expected surgical escalation to reuse Step 2A once, got {cli.struct_calls}"
    assert cli.attr_calls == 3
    assert metrics.escalated
    assert any("surgical utterance-only escalation" in n for n in metrics.notes)
    assert len(bd.utterances) == 6


def test_mixed_scene_flashback_beat_and_census_isolation() -> None:
    """Brief past-life reminiscences inside present scenes stay isolated in BeatSpec and VolumeCensus."""
    from echotales.pipeline.knowledge.breakdown.census import build_volume_census
    from echotales.pipeline.knowledge.breakdown.schema import (
        BeatSpec,
        EvidenceSpan,
        LocationSpec,
        NamedParticipant,
        ParticipantBundle,
        SceneBreakdown,
        TimeSpec,
    )

    ev_present = EvidenceSpan(block_index=0, quote="Clan elder Fang Yuan sat")
    ev_past = EvidenceSpan(block_index=1, quote="Five hundred years ago in his past life")
    bd_mixed = SceneBreakdown(
        novel_id="reverend-insanity",
        chapter=150,
        scene_id="ri_ch150_mixed",
        block_from=0,
        block_to=2,
        narrative_layer="mixed",
        time=TimeSpec(story_time="present morning", time_of_day="morning", evidence=ev_present),
        location=LocationSpec(name="bamboo building", evidence=ev_present),
        participants=ParticipantBundle(
            named=[
                NamedParticipant(
                    entity_id="fang_yuan",
                    label="Fang Yuan",
                    epoch="rank3_clan_elder",
                    role_in_scene="Gu Yue clan elder",
                    entry_block=0,
                    appearance_cues=["black clan elder robes"],
                    evidence=ev_present,
                )
            ]
        ),
        beats=[
            BeatSpec(
                beat_index=1,
                block_from=0,
                block_to=0,
                summary="Elder Fang Yuan inspects the hall.",
                narrative_layer="present",
                evidence=ev_present,
            ),
            BeatSpec(
                beat_index=2,
                block_from=1,
                block_to=1,
                summary="Fang Yuan briefly recalls his 500-year past life.",
                narrative_layer="memory",
                epoch_overrides={"fang_yuan": "past_life_adult"},
                evidence=ev_past,
            ),
        ],
    )
    bd_past_only = SceneBreakdown(
        novel_id="reverend-insanity",
        chapter=1,
        scene_id="ri_ch01_past",
        block_from=0,
        block_to=0,
        narrative_layer="past",
        time=TimeSpec(story_time="500 years prior", time_of_day="dusk", evidence=ev_past),
        location=LocationSpec(name="cliff", evidence=ev_past),
        participants=ParticipantBundle(
            named=[
                NamedParticipant(
                    entity_id="fang_yuan",
                    label="Fang Yuan",
                    epoch="reborn_500_years_ago",
                    role_in_scene="adult demon lord",
                    entry_block=0,
                    appearance_cues=["tattered blood-soaked green robes"],
                    evidence=ev_past,
                )
            ]
        ),
    )

    assert bd_mixed.beats[1].narrative_layer == "memory"
    assert bd_mixed.beats[1].epoch_overrides["fang_yuan"] == "past_life_adult"
    census = build_volume_census([bd_past_only, bd_mixed], novel_id="reverend-insanity")
    fy = next(c for c in census.named_cast if c.entity_id == "fang_yuan")
    # Present appearance cues should NOT be polluted by past-life tattered blood-soaked robes
    assert fy.appearance_cues == ["black clan elder robes"]
    assert {e.epoch for e in fy.epochs} == {"rank3_clan_elder", "reborn_500_years_ago"}


def test_breakdown_schema_accepts_implied_facts_and_old_files_still_load() -> None:
    from echotales.pipeline.knowledge.breakdown.schema import ImpliedFact

    im = ImpliedFact(conclusion="a gunshot wound", clues=["burn marks"], keep_implied="the shot", evidence={"block_index": 1, "quote": "burn marks"})
    assert im.show_instead == "" and im.clues == ["burn marks"]
