import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

from echotales.core.enums import SpanType
from echotales.core.models import Span
from echotales.pipeline import adaptation
from echotales.pipeline.bible import design
from echotales.pipeline.render.anchor import face_receipt_identity
from echotales.pipeline.storyboard.inputs import ChapterInput
from echotales.pipeline.storyboard.schema import CastMember, Panel, Segment, Storyboard
from echotales.pipeline.storyboard.story_grounding import LSceneStateLedger, extract_scene_ledger
from test_finish_16_induction import add_chapter
from test_finish_16_induction import story_store as story_store
from test_finish_16_prompt import capture_requests as capture_requests
from test_finish_16_prompt import render

IONA = CastMember(entity_id="iona", name="Iona")
CABINET = "A tiered black cabinet holding memorial plaques stood at the front, with copper lamps on both sides."
LAMPS = "A tiered black cabinet holding memorial plaques, with copper lamps on both sides, stood by the steps."


def setup(store, blocks, *, place="chapel"):
    add_chapter(store, 1, *blocks)
    store.set_style_override("invented", "Victorian engraved linework", approved_by="Editor")
    segment = Segment(segment_id="s", chapter=1, block_from=0, block_to=len(blocks) - 1, layer="present", place=place)
    return Storyboard(novel_id="invented", chapter=1, segments=[segment])


def panel(name, block, visual="Iona kneels in prayer.", **kwargs):
    return Panel(panel_id=name, segment_id="s", layer="present", source_blocks=[block],
                 cast=[IONA], purpose="beat", visual=visual, **kwargs)


def assert_coverage(result, requests):
    receipts = json.loads(Path(result["manifest"]).read_text())["panels"]
    for request in requests:
        assert receipts[request["panel_id"]]["receipt"]["protected_coverage"] == {
            key: clause in request["prompt"] for key, clause in request["protected"].items()
        }


def test_objects_persist_from_disclosed_blocks(tmp_path, story_store, capture_requests):
    board = setup(story_store, ["Iona enters.", LAMPS, "Iona kneels in prayer.", "Iona bows her head."])
    board.panels = [panel("before", 0), panel("insert", 1), panel("prayer", 2), panel("bow", 3)]
    result = render(tmp_path, board, backend="zimage", store=story_store)
    assert_coverage(result, capture_requests)
    before, *present = capture_requests
    # The room's fixtures exist from its first panel (objects look ahead inside the place).
    assert "tiered black cabinet" in before["prompt"]
    for request in present:
        prompt = request["prompt"]
        assert "tiered black cabinet" in prompt and "memorial plaques" in prompt
        assert "copper lamps on both sides" in prompt
        assert "bronze" not in prompt
        assert any(key.startswith("scene_object") for key in request["protected"])


def test_absent_addressees_and_mentions_do_not_reach_any_prompt(
    tmp_path, story_store, capture_requests, monkeypatch,
):
    board = setup(story_store, [
        CABINET,
        '“Forebears, hear me,” Iona whispered. She prayed to the Forebears. Her late sister Delia was buried years ago.',
    ], place="hill shrine")
    board.panels = [panel(
        "prayer", 1, "Iona kneels in prayer to the Forebears. Delia watches.",
        shot_reason="Show the Forebears around Iona", match_cut_anchor="Delia beside the Forebears",
    )]
    build_design = design.build_design_plan
    artifact = tmp_path / "synthetic-face.asset"
    artifact.write_bytes(b"synthetic reference metadata")

    def design_with_approved_face(*args, **kwargs):
        plan = build_design(*args, **kwargs)
        plan["panels"]["prayer"]["face_anchors"] = [{
            "self_id": "iona", "persona_id": "iona-body", "asset_id": "face",
            "path": str(artifact), "sha256": hashlib.sha256(artifact.read_bytes()).hexdigest(),
            "source_type": "approved", "traits": {"distinguishing_features": "Delia and the Forebears", "eye_color": "grey"},
        }]
        return plan

    monkeypatch.setattr(design, "build_design_plan", design_with_approved_face)
    stub_batch = adaptation._render

    def render_with_face_capture(requests, backend):
        # The stub draws the panel but only Z-Image accepts indexed crop inputs.
        receipts = stub_batch([{key: value for key, value in row.items() if key != "face_anchors"}
                               for row in requests], backend)
        capture_requests[-len(requests):] = requests
        for row, receipt in zip(requests, receipts[0], strict=True):
            receipt["conditioning"].update(anchor="skipped", references=[], face_anchors=[
                dict(face_receipt_identity(face), box=None, status="skipped", reason="detectors_unavailable", seed=None)
                for face in row["face_anchors"]
            ])
        return receipts

    monkeypatch.setattr(adaptation, "_render", render_with_face_capture)
    monkeypatch.setattr(adaptation, "_embed", lambda _paths: ([], None, "synthetic"))
    result = render(tmp_path, board, backend="zimage", quality="high", store=story_store)
    request, = capture_requests
    assert_coverage(result, capture_requests)
    face, = request["face_anchors"]
    assert "eye color: grey" in face["prompt"]
    for value in [request["prompt"], *request["protected"].values(), face["prompt"]]:
        assert "forebears" not in value.casefold() and "delia" not in value.casefold()
    assert "kneels" in request["prompt"] and "memorial plaques" in request["prompt"]


def test_figurative_fire_does_not_supply_a_prop(tmp_path, story_store, capture_requests):
    board = setup(story_store, ["At sunset it looked as if the hill were on fire.", "The brass lamp's fire flickered."],
                  place="hillside")
    board.segments = [
        board.segments[0].model_copy(update={"block_to": 0}),
        board.segments[0].model_copy(update={"segment_id": "other", "block_from": 1, "place": "workroom"}),
    ]
    board.panels = [panel("hill", 0, "Iona watches the hillside."),
                    panel("workroom", 1).model_copy(update={"segment_id": "other"})]
    result = render(tmp_path, board, backend="zimage", store=story_store)
    assert_coverage(result, capture_requests)
    hill, workroom = capture_requests
    assert not any(word in hill["prompt"].casefold() for word in ("fiery", "crimson", "fire"))
    assert any("lamp" in clause.casefold() for key, clause in workroom["protected"].items()
               if key.startswith("scene_object"))


def test_later_destruction_leaves_ledger_and_dispatch_identical(tmp_path, story_store, capture_requests):
    board = setup(story_store, [CABINET, "Iona kneels."])
    board.panels = [panel("prayer", 1)]
    inp = ChapterInput("invented", 1, {0: CABINET, 1: "Iona kneels."}, [], [], [])

    class LedgerClient:
        def complete(self, *_args, **_kwargs):
            return SimpleNamespace(value=LSceneStateLedger(props=[{"name": "cabinet", "evidence_blocks": [0]}]))

    def snapshot():
        ledger = extract_scene_ledger(story_store, inp, board.segments[0], [], client=LedgerClient())
        run = render(tmp_path, board, backend="zimage", store=story_store)
        request = capture_requests[-1]
        assert_coverage(run, [request])
        render_inputs = {key: value for key, value in request.items() if key != "output_path"}
        return ledger.model_dump_json(), json.dumps(render_inputs)

    before = snapshot()
    future = "The cabinet was destroyed."
    add_chapter(story_store, 4, future)
    story_store.add_spans([Span(id="future", novel_id="invented", chapter=4, block_index=0, start=0,
                                end=len(future), span_type=SpanType.NARRATION_ACTION, text=future)])
    assert snapshot() == before
    assert "tiered black cabinet" in json.loads(before[1])["prompt"]


def test_place_change_ends_objects_within_the_same_segment(tmp_path, story_store, capture_requests):
    board = setup(story_store, [CABINET, "Iona kneels.", "Iona walked into the vestry.", "Iona pauses."])
    board.panels = [panel("chapel", 1), panel("crossing", 2, "Iona enters the vestry; copper lamps on both sides."), panel("vestry", 3)]
    result = render(tmp_path, board, backend="zimage", store=story_store)
    assert_coverage(result, capture_requests)
    chapel, crossing, vestry = capture_requests
    assert "cabinet" in chapel["prompt"]
    assert "vestry" in crossing["prompt"]
    for request in (crossing, vestry):
        assert not any(word in request["prompt"] for word in ("cabinet", "plaques", "lamps"))



def test_vocative_modifiers_do_not_supply_objects_or_hide_a_present_actor(tmp_path, story_store, capture_requests):
    board = setup(story_store, [
        '“Lanterns, bless me!” Iona whispered.',
        "Iona faced three tiers of lanterns' etched glass plaques.",
        'Robin sat beside Iona. “Robin, help me,” Iona said.',
    ])
    board.panels = [
        panel("address", 0, "Iona kneels. Lanterns gather around Iona."),
        panel("plaques", 1),
        panel("present", 2, "Robin sits beside Iona."),
    ]
    result = render(tmp_path, board, backend="zimage", store=story_store)
    assert_coverage(result, capture_requests)
    address, plaques, present = capture_requests
    assert "lanterns" not in address["prompt"].lower()
    assert not any("lanterns" in value.casefold() for key, value in address["protected"].items()
                   if key.startswith("scene_object"))
    assert "etched glass plaques" in plaques["prompt"] and "lanterns" not in plaques["prompt"].lower()
    assert "Robin sits beside Iona" in present["prompt"]


def test_source_quantity_and_spatial_relation_survive_dispatch(tmp_path, story_store, capture_requests):
    board = setup(story_store, [
        "Iona faced a tall oak cabinet with three tiers of glazed ceramic plaques and tin cups on both sides.",
        "Iona kneels.",
    ])
    board.panels = [panel("prayer", 1)]
    result = render(tmp_path, board, backend="zimage", store=story_store)
    assert_coverage(result, capture_requests)
    request, = capture_requests
    assert "tall oak cabinet with three tiers of glazed ceramic plaques" in request["prompt"]
    assert "tin cups on both sides" in request["prompt"]


SILAS = CastMember(entity_id="silas", name="Silas Rook")


def test_shouted_names_and_vocatives_never_remove_the_addressed_person(tmp_path, story_store, capture_requests):
    # A real chapter opened with shouts at its protagonist; every quoted name went
    # absent and the bare surname later matched the full name on following panels.
    board = setup(story_store, [
        '“Silas Rook, give it up!” a voice cried. “Old fool Rook, hand over the key!”',
        "Silas Rook gripped the rail.",
        "Silas Rook stepped back.",
    ])
    board.panels = [
        Panel(panel_id=f"p{i}", segment_id="s", layer="present", source_blocks=[i], cast=[SILAS],
              purpose="beat", visual="Silas Rook faces the crowd.") for i in range(3)
    ]
    result = render(tmp_path, board, backend="zimage", store=story_store)
    assert_coverage(result, capture_requests)
    assert len(capture_requests) == 3
    for request in capture_requests:
        assert "Silas Rook" in request["prompt"]


def test_prayer_addressee_is_never_drawn_or_negated(tmp_path, story_store, capture_requests):
    board = setup(story_store, [
        '“Forebears, please bless us!” Iona cried. She prayed to the Forebears.',
        "Iona bowed low.",
    ])
    board.panels = [panel("a", 0, "Iona prays to the Forebears."), panel("b", 1, "Iona bows. The Forebears watch.")]
    result = render(tmp_path, board, backend="zimage", store=story_store)
    assert_coverage(result, capture_requests)
    for request in capture_requests:
        for value in [request["prompt"], *request["protected"].values(), request.get("negative", "")]:
            assert "forebears" not in str(value).casefold()
        assert "no forebears" not in request["prompt"].casefold()


def test_cabinet_and_lamps_persist_to_prayer_panel(tmp_path, story_store, capture_requests):
    board = setup(story_store, [
        "A tall black cabinet held three tiers of memorial plaques. Copper lamps burned on both sides of the plaques.",
        "Iona kneels in prayer.",
    ])
    board.panels = [panel("prayer", 1)]
    result = render(tmp_path, board, backend="zimage", store=story_store)
    assert_coverage(result, capture_requests)
    request, = capture_requests
    prompt = request["prompt"]
    assert "tall black cabinet" in prompt and "memorial plaques" in prompt and "Copper lamps" in prompt
    assert not any(value.casefold().startswith("sides") for key, value in request["protected"].items()
                   if key.startswith("scene_object"))


def test_abstract_time_and_person_phrases_yield_no_objects():
    from echotales.pipeline.storyboard.scene_objects import block_evidence

    for text in (
        "It had a rich touch of history.",
        "He waited for a short while.",
        "The boy's qualifications were poor.",
        "She was lost in deep thoughts.",
        "For a short period of two years the boy had two only descendants.",
    ):
        assert block_evidence(text).objects == [], text


def test_leaving_a_place_clears_objects_and_sets_no_destination():
    from echotales.pipeline.storyboard.scene_objects import block_evidence

    leaving = block_evidence("They walked out of the chapel.")
    assert leaving.destination == "" and not leaving.objects
    assert block_evidence("They walked into the vestry.").destination == "vestry"


def test_leaving_drops_earlier_objects_and_place(tmp_path, story_store, capture_requests):
    board = setup(story_store, [CABINET, "Iona kneels.", "They walked out of the chapel.", "Iona pauses."])
    board.panels = [panel("inside", 1), panel("outside", 3)]
    result = render(tmp_path, board, backend="zimage", store=story_store)
    assert_coverage(result, capture_requests)
    inside, outside = capture_requests
    assert "cabinet" in inside["prompt"]
    assert "cabinet" not in outside["prompt"] and "place" not in outside["protected"]


def test_time_weather_and_abstract_nouns_are_never_absent():
    from echotales.pipeline.storyboard.scene_objects import block_evidence

    evidence = block_evidence(
        "The night breeze carried the scent of the ceremony. Today was the end of the year, and purity mattered. "
        "“Remember the way, remember the night,” she said."
    )
    assert not evidence.absent


def test_absent_term_inside_a_cast_name_is_dropped():
    from echotales.pipeline.storyboard.scene_objects import absent_pattern

    assert absent_pattern({"Rook"}, set(), {"Silas Rook"}) is None
    assert absent_pattern({"Rook"}, {"Silas Rook"}) is None
    assert absent_pattern({"Forebears"}, set(), {"Silas Rook"}).search("the Forebears")


def objects_of(text):
    from echotales.pipeline.storyboard.scene_objects import block_evidence

    return [item.phrase for item in block_evidence(text).objects]


def test_blocked_owner_is_cut_but_source_modifiers_stay():
    from echotales.pipeline.storyboard.scene_objects import (
        absent_pattern,
        block_evidence,
        scene_object_phrases,
    )

    evidence = block_evidence(
        "Three tiers of a tall black case, all housing memorial plaques of the Forebears, stood at the front.")
    phrases = scene_object_phrases(evidence.objects, absent_pattern({"Forebears"}, set()))
    assert "memorial plaques" in phrases and not any("forebears" in p.casefold() for p in phrases)


def test_fronted_place_puts_the_following_subject_there():
    assert "copper incense" in objects_of("On both sides of the plaques was copper incense, the smoke rising.")
    assert "bronze bell" in objects_of("Behind the altar stood a bronze bell.")


def test_events_sounds_and_durations_are_not_objects():
    for text in ("A grand ceremony was being held.", "He let out a loud cough.", "For two years the hall slept.",
                 "It had been two years.", "A grand ceremony took place in the hall.", "A long vigil began at the shrine."):
        assert not any(w in " ".join(objects_of(text)) for w in ("ceremony", "cough", "years", "vigil")), text


def test_clothing_is_wardrobe_not_scenery():
    for text in ("The elders were clothed in ceremonial white robes.", "She wore loose white garments.",
                 "He was in deep green robes.", "They stood dressed in pale grey coats."):
        assert not any(w in " ".join(objects_of(text)) for w in ("robes", "garments", "coats")), text


def test_air_body_and_energy_are_not_objects():
    text = ("The mountain breeze blew. Fresh moist air of the mountain filled the hall. "
            "His body ached on the mat. A blinding surge of energy rose in the hall.")
    joined = " ".join(objects_of(text))
    for word in ("breeze", "air", "body", "surge", "energy"):
        assert word not in joined


def test_group_of_people_is_cast_not_scenery():
    from echotales.pipeline.storyboard.scene_objects import block_evidence, scene_object_phrases

    evidence = block_evidence("The clan elders stood in the old hall.")
    assert "clan elders" in [o.phrase for o in evidence.objects]
    assert scene_object_phrases(evidence.objects, people=frozenset({"elders"})) == []  # the room itself is the place clause, not a scene object


def test_ranking_prefers_own_block_then_nearest_then_longest():
    from echotales.pipeline.storyboard.scene_objects import SceneObject, scene_object_phrases

    objects = [
        SceneObject("grey stone floor", "floor", 0, 2),
        SceneObject("tall black case", "case", 1, 2),
        SceneObject("copper incense", "incense", 1, 2),
        SceneObject("three tiers of memorial plaques", "tiers", 1, 2),
        SceneObject("bronze bell", "bell", 2, 2),
    ]
    assert scene_object_phrases(objects, first=2) == ["bronze bell", "three tiers of memorial plaques", "tall black case", "copper incense"]
    assert scene_object_phrases(objects, first=3)[0] == "bronze bell"


def test_plain_vocatives_and_common_nouns_are_never_absent():
    from echotales.pipeline.storyboard.scene_objects import block_evidence

    evidence = block_evidence(
        "Demon, 300 years ago you came here! “Demon, 300 years ago you killed them,” he said. "
        "Parents would sigh as the late hour passed. If the pity grew, the year would end."
    )
    assert not evidence.absent


def test_objects_look_ahead_within_the_place_but_not_past_it(tmp_path, story_store, capture_requests):
    board = setup(story_store, [
        "Iona kneels in prayer.",
        "A tall black cabinet held three tiers of memorial plaques. Copper lamps burned on both sides of the plaques.",
        "They walked out of the chapel.",
        "A tin bucket stood by the gate.",
        "Iona waits.",
    ])
    board.panels = [panel("prayer", 0), panel("after", 4)]
    result = render(tmp_path, board, backend="zimage", store=story_store)
    assert_coverage(result, capture_requests)
    prayer, after = capture_requests
    assert "tall black cabinet" in prayer["prompt"] and "memorial plaques" in prayer["prompt"]
    assert not any(word in after["prompt"] for word in ("cabinet", "plaques", "lamps"))


def test_construction_strength_outranks_nearness_and_manner_phrases_lose():
    from echotales.pipeline.storyboard.scene_objects import block_evidence, scene_object_phrases

    evidence = block_evidence(
        "Iona acted in a similar fashion. A tall black case held three tiers of memorial plaques. "
        "She waited in silence beside the old stone altar in the cold hall."
    )
    assert not any("fashion" in o.phrase or "silence" in o.phrase for o in evidence.objects)
    phrases = scene_object_phrases(evidence.objects, first=0)
    assert "tall black case" in phrases[:2] and "three tiers of memorial plaques" in phrases
    assert phrases.index("old stone altar") > phrases.index("tall black case")
    assert "cold hall" not in phrases
