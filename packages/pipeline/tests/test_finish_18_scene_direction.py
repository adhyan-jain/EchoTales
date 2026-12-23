import json
from pathlib import Path

import pytest
from echotales.core.enums import OBSERVER_READER, TargetKind
from echotales.core.interval import FuzzyInterval
from echotales.core.models import Attribute, DiscoursePosition, Persona, Self, SelfPersonaBinding
from echotales.pipeline import adaptation, paths
from echotales.pipeline.bible.design import build_design_plan
from echotales.pipeline.storyboard.schema import CastMember, Letter, Panel, Segment, Storyboard
from test_finish_16_induction import add_chapter
from test_finish_16_induction import story_store as story_store
from test_finish_16_prompt import FakeQwenTokenizer, render
from test_finish_16_prompt import capture_requests as capture_requests

APPROVED = "Painted ink lineart and deep chiaroscuro, crimson clouds and red sky, wool coats and jade hair crowns, maritime era"
TECHNIQUE = (
    "Dark moody teal-and-ink painterly gouache artwork, uniform crisp sepia-black ink lineart, "
    "deep chiaroscuro two-tone shadows, rich atmospheric lighting, clean edge-to-edge full-bleed illustration."
)
WORLD = "Adventure world in an ancient coastal republic"
DRESS = "layered wide-sleeved coastal silk and linen robes, cloth waist sashes, bronze hair crowns"
LEAD_KIT = CastMember(entity_id="kit", name="Kit")
SPEAKER = CastMember(entity_id="invented:anon:reviewed:Speaker", name="Speaker")
ELDERS = CastMember(entity_id="invented:anon:reviewed:Elders", name="Elders")


def scene(name, place, start, end=None, **kwargs):
    return Segment(segment_id=name, chapter=3, layer="present", place=place,
                   block_from=start, block_to=start if end is None else end, **kwargs)


def panel(name, segment, blocks, visual="Kit waits.", cast=None, **kwargs):
    return Panel(panel_id=name, segment_id=segment, layer="present",
                 source_blocks=blocks, visual=visual, cast=[LEAD_KIT] if cast is None else cast, **kwargs)


def board(segments, panels):
    return Storyboard(novel_id="invented", chapter=3, segments=segments, panels=panels)


def attire(store, block, value):
    position = DiscoursePosition(chapter=3)
    interval = FuzzyInterval.point_known(3.0, 4.0)
    store.add_self(Self(id="kit", novel_id="invented", canonical_label="Kit", first_attested_pos=position))
    store.add_persona(Persona(id="body", novel_id="invented", body_label="Kit", first_attested_pos=position))
    store.add_self_persona_binding(SelfPersonaBinding(
        self_id="kit", persona_id="body", interval=interval, learned_at_pos=position, observer_id=OBSERVER_READER,
    ))
    store.add_attribute("invented", Attribute(
        target_kind=TargetKind.PERSONA, target_id="body", key="attire", value=value, interval=interval,
        learned_at_pos=DiscoursePosition(chapter=3, offset=block), observer_id=OBSERVER_READER,
    ))


def reviewed_facts(tmp_path, rules):
    path = paths.novel_root("invented", data_root=tmp_path) / "render_facts" / "ch3.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"source_key": "source", "reviewer": "Editor", "rules": rules}))


def rule(name, clause, block, **kwargs):
    return dict(name=name, clause=clause, first_block=block, last_block=block,
                disclosed_from=block, evidence_blocks=[block], **kwargs)


def test_approved_lead_and_wardrobe_at_dispatch(tmp_path, story_store, capture_requests):
    # Matched GPU panels after 591a1271 (2026-12-21) lost lineart and world context
    # without a grade, and assigned the attired lead a second robe.
    add_chapter(story_store, 3, "Kit waits.", "The hall is candlelit.", "A crowd gathers.",
                "Kit greets Ren.", "Kit watches the crowd.")
    story_store.set_style_override("invented", f"{TECHNIQUE} {WORLD}: {DRESS}.", approved_by="Editor")
    reviewed_facts(tmp_path, [rule("cliff_continuity", "Kit wears the same torn deep green robes throughout this cliff scene.", 0)])
    ren = CastMember(entity_id="ren", name="Ren")
    storyboard = board([
        scene("cliff", "cliff", 0), scene("hall", "assembly hall", 1), scene("square", "square", 2, 4),
    ], [
        panel("ungraded", "cliff", [0], purpose="beat"),
        panel("candlelit", "hall", [1], purpose="beat"),
        panel("crowd", "square", [2], "A crowd gathers.", [], purpose="beat"),
        panel("visual_attire", "square", [3], "Kit greets Ren, who is dressed in stitched leather armor.",
              [LEAD_KIT, ren], purpose="beat"),
        panel("background", "square", [4], "Kit in a patched coat watches the crowd.", purpose="beat"),
    ])
    result = render(tmp_path, storyboard, backend="zimage", store=story_store)
    ungraded, candlelit, crowd, visual_attire, background = [req["prompt"] for req in capture_requests]
    design = json.loads(Path(result["manifest"]).with_name("design.json").read_text())
    assert not design["diagnostics"]
    lead = f"{TECHNIQUE} {WORLD}"
    low_key = lead.replace("teal-and-ink", "ink") + ", Natural colour in soft directional light, deep shadows, "
    assert ungraded.startswith(low_key)
    assert "wears the same torn deep green robes throughout this cliff scene." in ungraded and ungraded.count("Kit") == 1
    assert "linen robes" not in ungraded
    assert candlelit.startswith(lead.replace("teal-and-ink", "amber-and-ink") + ", Warm amber-gold candle light on faces and cloth, deep umber-black shadows overhead, ")
    assert "wears layered wide-sleeved coastal silk and linen robes" in candlelit and candlelit.count("Kit") == 1
    assert crowd.startswith(low_key)
    assert f"crowd wears {DRESS}" in crowd
    assert "Kit wears layered wide-sleeved coastal silk and linen robes" in visual_attire
    assert "Ren wears" not in visual_attire and "Ren, who is dressed in stitched leather armor" in visual_attire
    assert "Kit wears" not in background and "crowd wears" in background


def test_lighting_dispatch_progression_locality_and_resume(tmp_path, story_store, capture_requests):
    add_chapter(
        story_store, 3, "Late afternoon sunlight falls on the bluff.", "The sun sets.", "Kit waits.",
        "Dusk deepens.", "The hall is candlelit.", "Kit waits.", "Night rain drums outside the corridor.",
        "Moonlight falls through the window.", "Kit waits.",
    )
    story_store.set_style_override("invented", APPROVED, approved_by="Editor")
    approval_history = story_store.list_style_overrides("invented")
    segments = [scene("bluff", "cliff", 0, 3), scene("hall", "assembly hall", 4, 5),
                scene("corridor", "covered corridor", 6), scene("window", "bedroom window", 7),
                scene("cut", "cliff", 8)]
    panels = [panel(f"p{i}", s, [i], purpose="beat")
              for i, s in enumerate(("bluff", "bluff", "bluff", "bluff", "hall", "hall", "corridor", "window", "cut"))]
    reviewed_facts(tmp_path, [
        rule("corridor", "Warm lantern glow along the corridor", 6, kind="setting", setting_scope="indoor"),
        rule("outside", "Sunset sky above the garden", 6, kind="setting", setting_scope="outdoor"),
    ])
    storyboard = board(segments, panels)
    result = render(tmp_path, storyboard, backend="zimage", store=story_store)
    run = Path(result["manifest"]).parent
    plan = json.loads((run / "sequence.json").read_text())
    design = json.loads((run / "design.json").read_text())
    assert [row["panel_id"] for row in plan["panels"]] == [p.panel_id for p in panels]
    grades = [row["lighting"] for row in plan["panels"]]
    assert "afternoon" in grades[0] and "sunset" in grades[1] and "dusk" in grades[3]
    assert grades[1] == grades[2] and grades[4] == grades[5] and grades[8] == "Natural colour in soft directional light, deep shadows"
    assert "candle" in grades[4] and "warm" in grades[4].lower()
    # The rain here is "outside the corridor" and audible; it encoded the R02 bug when this asserted rain light
    # in a covered corridor. An interior keeps its own lamp light and never takes weather without an opening.
    assert grades[6] == "Warm amber-gold lantern light on faces and cloth, deep umber-black shadows overhead" and "rain" not in grades[6]
    assert "moonlight" in grades[7] and "cool" in grades[7].lower()
    assert len(set(grades)) == 7

    manifest = json.loads((run / "manifest.json").read_text())
    tokenizer = FakeQwenTokenizer()
    for p, grade, request in zip(panels, grades, capture_requests, strict=True):
        prompt = request["prompt"]
        style = design["panels"][p.panel_id]["world_style"]
        assert "ink lineart" in style["lead"] and "chiaroscuro" in style["lead"] and "maritime era" in style["lead"]
        assert prompt.startswith(style["lead"])
        if grade:
            assert prompt.startswith(f"{style['lead']}, {grade}, ")
            assert prompt.count(grade) == 1
        # The 2026-12-21 matched GPU run showed that grading the entire lead
        # erased approved rendering instructions. Only the palette colour yields.
        assert ("clouds and sky" if grade else "crimson clouds and red sky") in style["lead"]
        assert ("crimson" in style["lead"] or "red sky" in style["lead"]) is (not grade)
        if p.segment_id in {"hall", "corridor", "window"}:
            assert "garden" not in prompt
        receipt = manifest["panels"][p.panel_id]["receipt"]
        assert receipt["protected_coverage"] == {k: v in prompt for k, v in request["protected"].items()}
        if grade:
            assert receipt["protected_coverage"]["lighting"]
        template = tokenizer.apply_chat_template(
            [{"role": "user", "content": prompt}], tokenize=False, add_generation_prompt=True, enable_thinking=True,
        )
        assert len(tokenizer(template)["input_ids"]) <= adaptation._prompt_token_limit("zimage")

    resumed = render(tmp_path, storyboard, backend="zimage", store=story_store, resume=True)
    assert resumed["manifest"] == result["manifest"]
    assert len(capture_requests) == len(panels)
    assert story_store.list_style_overrides("invented") == approval_history


def test_first_block_withheld_quoted_and_hypothetical_lights(tmp_path, story_store, capture_requests):
    add_chapter(story_store, 3, '“A torch burns,” Kit said. If a lantern were lit, it would help.',
                "Moonlight fills the room.", "A candle burns.", "Kit waits.")
    segments = [scene("hall", "hall", 0, 3)]
    panels = [
        panel("before", "hall", [0, 1], "Moonlight fills the room.", purpose="beat"),
        panel("hidden", "hall", [2], "A candle burns beside Kit.", purpose="beat", withheld=True),
        panel("after", "hall", [3], purpose="beat"),
    ]
    story_store.set_style_override("invented", APPROVED, approved_by="Editor")
    reviewed_facts(tmp_path, [rule("hidden", "A candle burns at dusk", 2, kind="setting", setting_scope="indoor")])
    result = render(tmp_path, board(segments, panels), backend="zimage", store=story_store)
    plan = json.loads(Path(result["manifest"]).with_name("sequence.json").read_text())
    assert [row["lighting"] for row in plan["panels"]] == ["Muted warm amber ambient light, deep umber shadows", "", "Muted warm amber ambient light, deep umber shadows"]
    for request in capture_requests:
        assert not any(source in request["prompt"].lower() for source in ("moonlight", "lantern", "torch", "candle", "dusk"))


@pytest.mark.parametrize("approved", [
    APPROVED,
    json.dumps({"medium": "Painted ink lineart and deep chiaroscuro", "palette": "crimson",
                "dress": "wool coats and jade hair crowns", "era": "maritime era"}),
])
def test_wardrobe_is_actor_scoped_and_face_uses_only_style(tmp_path, story_store, capture_requests, approved):
    add_chapter(story_store, 3, "Kit waits with a visitor.", "Kit buttons the torn green robe. The visitor turns.",
                "Kit waits with the visitor.", "The visitor raises a hand.")
    attire(story_store, 1, "torn green robe")
    story_store.set_style_override("invented", approved, approved_by="Editor")
    reviewed_facts(tmp_path, [rule("kit_cloak", "Kit wears patched canvas", 2, kind="wardrobe", entity_id="kit")])
    panels = [
        panel("earlier", "hall", [0], "Kit waits with a visitor.", [LEAD_KIT, SPEAKER], purpose="beat"),
        panel("mixed", "hall", [1], "Kit buttons the torn green robe.", [LEAD_KIT, SPEAKER], purpose="beat"),
        panel("reviewed", "hall", [2], "Kit waits with the visitor.", [LEAD_KIT, SPEAKER], purpose="beat"),
        panel("solo", "hall", [3], "The visitor raises a hand.", [SPEAKER], purpose="beat"),
    ]
    storyboard = board([scene("hall", "hall", 0, 3)], panels)
    result = render(tmp_path, storyboard, backend="zimage", store=story_store)
    earlier, mixed, reviewed, solo = [req["prompt"] for req in capture_requests]
    assert "torn green robe" not in earlier
    assert "Kit: attire: torn green robe" in mixed
    assert "Speaker wears wool coats" in mixed
    assert "present characters: Speaker" in solo and "wears wool coats" in solo and solo.count("Speaker") == 1
    assert "Kit wears patched canvas" in reviewed
    assert "Kit wears wool coats" not in reviewed + mixed
    assert "jade hair crowns" not in earlier + mixed + reviewed
    style = json.loads(Path(result["manifest"]).with_name("design.json").read_text())["panels"]["mixed"]
    face = adaptation._face_prompt(storyboard.panels[1], LEAD_KIT, {"lighting": "Cool moonlight"}, style, {}, None)
    assert face.startswith(style["world_style"]["lead"] + ", Cool moonlight, close-up portrait")
    assert not any(term in face for term in ("wool coats", "jade hair crowns", "torn green robe"))


def test_subject_projection_keeps_lettering_and_requires_attributed_evidence(tmp_path, story_store, capture_requests):
    add_chapter(
        story_store, 3, 'An elderly woman stepped out from the crowd and shouted, “Leave!”',
        "The elders kowtowed in rows.", 'An older man said, “Come inside.”',
        'Kit said, “Listen.” An older man stood behind Kit.', "The elders prayed.",
        'A young man said, “My older brother is away.”', 'The captain said, “Wait.”',
        "The elders watched a visitor kneel.", 'The crowd shouted in unison, “Leave!”',
    )
    story_store.set_style_override("invented", APPROVED, approved_by="Editor")

    def speech(text, by, block):
        return [Letter(kind="speech", text=text, speaker_id=by.entity_id, source_span_id=f"line-{block}")]

    panels = [
        panel("crowd", "square", [0], "Kit stands in the crowd.", [LEAD_KIT, SPEAKER], purpose="dialogue",
              letters=speech("Leave!", SPEAKER, 0)),
        panel("kneel", "hall", [1], "The elders gather.", [ELDERS], purpose="beat", shot="close"),
        panel("older", "hall", [2], "A man speaks.", [SPEAKER], purpose="dialogue",
              letters=speech("Come inside.", SPEAKER, 2)),
        panel("named", "hall", [3], "Kit speaks.", [LEAD_KIT, SPEAKER], purpose="dialogue",
              letters=speech("Listen.", LEAD_KIT, 3)),
        panel("prayer", "hall", [4], "The elders pray.", [ELDERS], purpose="beat"),
        panel("young", "hall", [5], "A young man speaks.", [SPEAKER], purpose="dialogue",
              letters=speech("My older brother is away.", SPEAKER, 5)),
        panel("rank", "hall", [6], "The captain speaks.", [SPEAKER], purpose="dialogue",
              letters=speech("Wait.", SPEAKER, 6)),
        panel("visitor", "hall", [7], "The elders watch.", [ELDERS], purpose="beat"),
        panel("chorus", "hall", [8], "The crowd shouts.", [LEAD_KIT, SPEAKER], purpose="dialogue",
              letters=speech("Leave!", SPEAKER, 8)),
    ]
    storyboard = board([scene("square", "square", 0), scene("hall", "hall", 1, 8)], panels)
    result = render(tmp_path, storyboard, backend="zimage", store=story_store)
    crowd, kneel, older, named, prayer, young, rank, visitor, chorus = capture_requests
    assert "elderly woman" in crowd["prompt"] and "Kit" not in crowd["prompt"]
    assert "Leave!" not in crowd["prompt"]
    assert "wool coats" in crowd["prompt"]
    assert "kneeling" in kneel["protected"]["actor_action"] and "foreheads pressed to the floor" in kneel["protected"]["actor_action"] and "rows" in kneel["prompt"]
    assert any(f"{shot} shot" in kneel["prompt"] for shot in ("wide", "overhead"))
    assert "older man" in older["prompt"]
    assert "Kit" in named["prompt"] and "older man" not in named["prompt"]
    assert "actor_action" not in prayer["protected"] and "actor_action" not in visitor["protected"]
    assert "older" not in young["prompt"] and "older" not in rank["prompt"]
    assert "Kit" in chorus["prompt"]
    plan = json.loads(Path(result["manifest"]).with_name("sequence.json").read_text())
    assert plan["panels"][0]["protected"]["letter_0_speaker_id"] == SPEAKER.entity_id
    assert plan["panels"][0]["protected"]["letter_0_source_span_id"] == "line-0"
    assert storyboard.panels[0].cast == [LEAD_KIT, SPEAKER]


@pytest.mark.parametrize("approved", [
    "Ink linework with a crimson palette and embroidered jackets",
    "Adventure world in an ancient coastal republic: wool coats, a harbor with red sails.",
    "An ancient coastal republic with wool coats.",
    "In the ancient republic the dockworkers wear wool coats.",
])
def test_ambiguous_legacy_wardrobe_is_diagnosed(tmp_path, story_store, approved):
    storyboard = board([scene("hall", "hall", 0)], [panel("p", "hall", [0], purpose="beat")])
    plan = build_design_plan(story_store, storyboard, data_root=tmp_path, quality="standard",
                             style_override=approved, source_blocks={0: "The hall is candlelit."})
    assert plan["diagnostics"]
    style = plan["panels"]["p"]["world_style"]
    assert style["lighting"] == "Warm amber-gold candle light on faces and cloth, deep umber-black shadows overhead"
    assert style["lead"] == approved
    assert not style["wardrobe_defaults"]


def test_wardrobe_checks_continuity_and_unscoped_reviewed_clauses(
    tmp_path, story_store, capture_requests, monkeypatch,
):
    from echotales.pipeline.render import continuity

    add_chapter(story_store, 3, "Kit waits.", "Kit waits again.", "The crowd gathers.")
    story_store.set_style_override("invented", APPROVED, approved_by="Editor")
    reviewed_facts(tmp_path, [
        rule("reviewed_jacket", "Kit remains in the patched jacket.", 1, kind="wardrobe"),
        rule("reviewed_uniform", "The crowd wears canvas uniforms.", 2, kind="wardrobe"),
    ])
    plan_continuity = continuity.plan_continuity

    def plan_with_attire(*args, **kwargs):
        plan = plan_continuity(*args, **kwargs)
        plan["panels"]["first"]["protected"]["set_art_direction"] = "Maintain Kit's blue clothes from the previous shot."
        return plan

    monkeypatch.setattr(continuity, "plan_continuity", plan_with_attire)
    storyboard = board([scene("hall", "hall", 0, 2)], [
        panel("first", "hall", [0], purpose="beat"),
        panel("second", "hall", [1], purpose="beat"),
        panel("group", "hall", [2], "The crowd gathers.", [], purpose="beat"),
    ])
    render(tmp_path, storyboard, backend="zimage", store=story_store)
    continuity_prompt, reviewed_prompt, group_prompt = [request["prompt"] for request in capture_requests]
    assert "Maintain Kit's blue clothes from the previous shot." in continuity_prompt
    assert "remains in the patched jacket." in reviewed_prompt and reviewed_prompt.count("Kit") == 1
    assert "The crowd wears canvas uniforms." in group_prompt
    assert "wool coats" not in continuity_prompt + reviewed_prompt + group_prompt


def test_corridor_age_solo_accessory_guard_and_invalid_json_cli(tmp_path, story_store, capture_requests):
    from echotales.pipeline.cli import main

    add_chapter(
        story_store, 3,
        "Kit pauses alone.",
        'An older man in the corridor said, “Come inside.”',
        'A grey-haired elder said, “Stay.”',
        'An elder in the crowd said, “Wait.”',
    )
    story_store.set_style_override("invented", APPROVED, approved_by="Editor")

    def speech(text, block):
        return [Letter(kind="speech", text=text, speaker_id=SPEAKER.entity_id, source_span_id=f"c-{block}")]

    panels = [
        panel("kit_solo", "hall", [0], "Kit pauses alone.", [LEAD_KIT], purpose="beat"),
        panel("corridor_older", "corridor", [1], "A speaker calls out.", [LEAD_KIT, SPEAKER], purpose="dialogue",
              letters=speech("Come inside.", 1)),
        panel("grey_elder", "corridor", [2], "An elder speaks.", [SPEAKER], purpose="dialogue",
              letters=speech("Stay.", 2)),
        panel("bare_elder", "corridor", [3], "Kit stands in the crowd.", [LEAD_KIT, SPEAKER], purpose="dialogue",
              letters=speech("Wait.", 3)),
    ]
    storyboard = board([scene("hall", "hall", 0), scene("corridor", "covered corridor", 1, 3)], panels)
    render(tmp_path, storyboard, backend="zimage", store=story_store)
    kit_solo, corridor_older, grey_elder, bare_elder = capture_requests
    assert "wears wool coats" in kit_solo["prompt"] and kit_solo["prompt"].count("Kit") == 1
    assert "jade hair crowns" not in kit_solo["prompt"]
    assert "older man" in corridor_older["prompt"]
    assert "grey-haired elder" in grey_elder["prompt"]
    # Rank title "elder" alone must not promote an age cue without explicit appearance evidence.
    assert "elder" not in bare_elder["prompt"].lower() and "Kit" not in bare_elder["prompt"]
    assert "single individual speaker" in bare_elder["prompt"]
    assert main(["--db", str(story_store.path), "bible", "style", "--novel", "invented",
                 "--set", '{"unknown_key": "x"}', "--approved-by", "Editor"]) == 2
    assert story_store.get_style_override("invented")["text"] == APPROVED
