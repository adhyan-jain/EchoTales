import pytest
from echotales.pipeline.adaptation import _explicit_kowtow
from echotales.pipeline.render.expressions import face_seen
from echotales.pipeline.render.subjects import _collective_pose
from echotales.pipeline.storyboard.schema import CastMember, Panel


@pytest.mark.parametrize("text", [
    "Mira kowtows before the altar",
    "Bram kowtowed to the elder",
    "The kneeling novices kowtowing",
    "a deep kowtow",
])
def test_kowtow_expands_to_kneeling_forehead_to_floor(text):
    out = _explicit_kowtow(text)
    low = out.casefold()
    assert "kneel" in low
    assert "forehead" in low
    assert "floor" in low
    assert "kowtow" not in low
    assert "bow" not in low
    # The rewritten pose must also hide the face so expression cues do not lift the head up.
    assert face_seen("steady eyes, firm mouth", out) == ""


def test_collective_kowtow_describes_kneeling_with_foreheads_to_floor():
    panel = Panel(
        panel_id="p1",
        segment_id="s1",
        layer="present",
        purpose="beat",
        visual="The attendants pray.",
        cast=[CastMember(entity_id="anon:attendants", name="attendants")],
        source_blocks=[0],
    )
    pose = _collective_pose(panel, "All the attendants kowtowed in rows.")
    low = pose.casefold()
    assert "kneel" in low
    assert "foreheads" in low
    assert "floor" in low
    assert "in rows" in low
    assert "bow" not in low
