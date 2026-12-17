from __future__ import annotations

from echotales.pipeline.pages.adapt_export import export_adaptation
from echotales.pipeline.pages.infographics import (
    extract_structured_graphic,
    render_infographic_card,
    screen_card,
)
from echotales.pipeline.storyboard.schema import (
    Layer,
    Letter,
    LetterKind,
    Panel,
    Purpose,
    Shape,
    Storyboard,
)


def test_extract_structured_graphic_covers_relation_timeline_and_stats() -> None:
    rel = extract_structured_graphic("North Watch -> River Gate (supply)\nRiver Gate -> Citadel")
    assert rel is not None
    assert rel["kind"] == "relation_graph"
    assert rel["schematic"] is True
    assert rel["nodes"] == ["North Watch", "River Gate", "Citadel"]

    tl = extract_structured_graphic("Year 1: Entered the academy\nYear 3: Passed the outer trial")
    assert tl is not None
    assert tl["kind"] == "timeline"
    assert len(tl["steps"]) == 2

    stats = extract_structured_graphic("Vitality: 80 / 100\nFocus: 50%")
    assert stats is not None
    assert stats["kind"] == "stat_table"
    assert stats["rows"][0]["ratio"] == 0.8
    assert stats["rows"][1]["ratio"] == 0.5

    assert extract_structured_graphic("She walked quietly through the rain.") is None


def test_render_infographic_card_and_export_integration(tmp_path) -> None:
    plain = screen_card("Plain notice", 480)
    assert plain.size[0] == 480

    for text in (
        "Sector A -> Sector B (gate)",
        "1. First seal broken\n2. Second seal opened",
        "Rank: Tier 2\nReserve: 40 / 100",
    ):
        card = render_infographic_card(text, 560, modalities=("diagram",))
        assert card.width == 560 and card.height > 80

    board = Storyboard(
        novel_id="synthetic",
        chapter=1,
        panels=[
            Panel(
                panel_id="p0",
                segment_id="s1",
                layer=Layer.PRESENT,
                purpose=Purpose.BEAT,
                shape=Shape.TEXT_ONLY,
                letters=[
                    Letter(
                        kind=LetterKind.NARRATION,
                        text="Core -> Conduit (pulse)\nConduit -> Seal",
                        source_span_id="sp0",
                    )
                ],
            )
        ],
    )
    plan = {
        "pages": [[0]],
        "panels": [{"panel_id": "p0", "modalities": ["caption", "diagram"]}],
    }
    res = export_adaptation(board, plan, {}, tmp_path, "comic")
    assert res["formats"]["comic"]["paths"]
