from echotales.pipeline.bible.world_style import scene_style
from echotales.pipeline.storyboard.schema import Panel, Segment
from test_finish_16_induction import FakeLLM, add_chapter
from test_finish_16_induction import story_store as story_store
from test_finish_16_prompt import make_board


def claim(value):
    return {"value": value, "evidence": ["Synthetic evidence."]}


def test_world_style_uses_palette_and_dress_without_global_architecture_or_format():
    segment = Segment(segment_id="s", chapter=1, layer="present", block_from=0, block_to=0, place="stone chamber")
    panel = Panel(panel_id="p", segment_id="s", layer="present", purpose="beat", source_blocks=[0], visual="A figure sits")
    outputs = []
    for palette, dress in [("copper green", "wool coats"), ("violet and blue", "silk jackets")]:
        style = scene_style(segment, panel, extracted_facts={
            "real_world_analogue": claim("maritime era"),
            "dress": [claim(dress)],
            "architecture": [claim("limestone viaduct")],
            "everyday_objects": [claim("wooden ladle")],
            "light_sources": [claim("paper lantern")],
            "visual_style": {
                "palette": claim(palette), "lighting_mood": claim("soft shadows, paper lantern"),
                "format_convention": claim("vertical split screen"),
            },
        })
        lead = style["lead"]
        assert lead.startswith(f"painterly webtoon artwork, {palette}")
        assert lead.index(palette) < lead.index("soft shadows")
        assert style["wardrobe_defaults"] == [dress]
        assert dress not in lead
        for phrase in ("limestone viaduct", "wooden ladle", "paper lantern", "vertical split screen"):
            assert phrase not in lead
        outputs.append(lead)
    assert outputs[0] != outputs[1]


def test_lights_require_whole_phrase_in_disclosed_panel_blocks():
    segment = Segment(segment_id="s", chapter=1, layer="present", block_from=0, block_to=3, place="stone chamber")
    panel = Panel(panel_id="p", segment_id="s", layer="present", purpose="beat", source_blocks=[0, 1], visual="A figure sits")
    facts = {
        "setting": "mountain trail, mortar joints",
        "architecture": [claim("mountain trail")],
        "light_sources": [claim("paper lantern"), claim("torch"), claim("electric bulb")],
    }
    blocks = {
        0: "A PAPER-LANTERN glows beside a torchbearer.",
        1: "An electric bulb hangs over the desk.",
        2: "A torch burns at the mountain trail.",
    }
    indoor = scene_style(segment, panel, extracted_facts=facts, source_blocks=blocks)
    assert indoor["scope"] == "indoor"
    assert indoor["setting"] == "mortar joints"
    assert indoor["lighting"] == "paper lantern"
    outdoor_segment = segment.model_copy(update={"place": "mountain trail"})
    outdoor_panel = panel.model_copy(update={"source_blocks": [2]})
    outdoor = scene_style(outdoor_segment, outdoor_panel, extracted_facts=facts, source_blocks=blocks)
    assert outdoor["scope"] == "outdoor"
    assert outdoor["lighting"] == "torch"
    hidden = panel.model_copy(update={"withheld": True})
    assert scene_style(segment, hidden, extracted_facts=facts, source_blocks=blocks)["lighting"] == ""


def test_design_plan_discloses_induced_claims_at_their_first_evidence_block(tmp_path, story_store):
    from echotales.pipeline.bible.design import build_design_plan
    from echotales.pipeline.bible.world_profile import load_or_induce_world_profile

    add_chapter(story_store, 1, "A figure sits.", "A hidden face turns.")
    add_chapter(
        story_store, 2, "Rain strikes. Copper green tiles. Wool coats gather. Soft shadows fall. A paper lantern glows.",
    )
    profile = load_or_induce_world_profile(story_store, "invented", client=FakeLLM())
    assert profile.status == "accepted"

    def style(board):
        # Ticket 18 grounds segment.story_time directly; isolate world_profile block disclosure here.
        board.segments[0].story_time = ""
        return build_design_plan(
            story_store, board, data_root=tmp_path, quality="standard", world_profile=profile,
        )["panels"]["p"]["world_style"]

    before = style(make_board())
    assert before["lighting"] == "Muted warm amber ambient light, deep umber shadows"
    assert "copper green" not in before["lead"] and "wool coats" not in before["lead"]
    later_board = make_board(chapter=2)
    after = style(later_board)
    assert "paper lantern" in after["lighting"]
    # Spec 18 moves global dress to wardrobe_defaults and lets grounded grade suppress global palette.
    assert "copper green" not in after["lead"] and "wool coats" not in after["lead"]
    assert after["wardrobe_defaults"] == ["wool coats"]
    later_board.panels[0].withheld = True
    hidden = style(later_board)
    assert hidden == {**before, "lighting": ""}  # a withheld panel is never lit
    overridden = build_design_plan(
        story_store, make_board(chapter=2), data_root=tmp_path, quality="standard",
        world_profile=profile, style_override="charcoal ink",
    )
    assert overridden["panels"]["p"]["world_style"]["lead"] == "charcoal ink"
