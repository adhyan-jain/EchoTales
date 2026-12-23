import pytest
from echotales.pipeline.render.performer_slots import assign_group_casts, group_clause
from echotales.pipeline.storyboard.schema import Storyboard


def _board(narration_text, *, prev_emotion="hopeful", second_emotion=""):
    return Storyboard.model_validate({
        "novel_id": "invented",
        "chapter": 1,
        "segments": [{
            "segment_id": "s1",
            "chapter": 1,
            "block_from": 0,
            "block_to": 2,
            "layer": "present",
            "place": "council hall",
            "story_time": "evening",
        }],
        "panels": [
            {
                "panel_id": "p0",
                "segment_id": "s1",
                "layer": "present",
                "purpose": "beat",
                "shot": "wide",
                "emotion": prev_emotion,
                "visual": "The council elders listen.",
                "cast": [{"entity_id": "anon:elders", "name": "council elders"}],
                "source_blocks": [0],
            },
            {
                "panel_id": "p1",
                "segment_id": "s1",
                "layer": "present",
                "purpose": "beat",
                "shot": "medium",
                "emotion": second_emotion,
                "visual": "The council elders gather around Mira.",
                "cast": [
                    {"entity_id": "m", "name": "Mira"},
                    {"entity_id": "anon:elders", "name": "council elders"},
                ],
                "letters": [{"kind": "narration", "text": narration_text}],
                "source_blocks": [1],
            },
        ],
    })


@pytest.mark.parametrize("narration", [
    "A heavy worry settled over the hall.",
    "Fear gripped everyone in the chamber.",
    "The elders grew anxious as silence dragged on.",
    "Dread hung in the cold air.",
])
def test_group_panel_with_worried_or_fearful_narration_never_grins(narration):
    board = _board(narration)
    segments = {s.segment_id: s for s in board.segments}
    source_blocks = {0: "The council elders celebrated the harvest.", 1: narration}
    casts = assign_group_casts(board.panels, source_blocks, segments, {})
    gc = casts["p1"]
    clause = group_clause(gc, garment="")
    low = clause.casefold()
    assert not any(w in low for w in ("grin", "smile", "smiling", "delight", "eager")), clause


def test_a_mixed_crowd_and_later_panels_keep_their_own_feeling():
    board = _board("Some roared, some sneered, others looked on in fear.", prev_emotion="furious")
    segments = {s.segment_id: s for s in board.segments}
    assert assign_group_casts(board.panels, {}, segments, {})["p1"].feeling == "furious"

    board = _board("Fear gripped everyone.", prev_emotion="furious")
    later = board.panels[1].model_copy(update={"panel_id": "p2", "letters": []})
    casts = assign_group_casts([*board.panels, later], {}, segments, {})
    assert (casts["p1"].feeling, casts["p2"].feeling) == ("fear", "furious")
