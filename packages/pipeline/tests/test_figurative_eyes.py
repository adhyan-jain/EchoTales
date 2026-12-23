import pytest
from echotales.pipeline.adaptation import _natural_eye_gaze
from echotales.pipeline.render import expressions
from echotales.pipeline.render.performer_slots import _NORMAL


@pytest.mark.parametrize("text", [
    "His eyes gleam in the shadow",
    "gleaming eyes under dark brows",
    "Her eyes shine with resolve",
    "shining eyes",
    "eyes glinting coldly",
    "glinting eyes",
])
def test_figurative_eye_gleam_becomes_sharp_lit_gaze(text):
    out = _natural_eye_gaze(text)
    assert "sharp, lit gaze" in out.casefold()
    assert not any(w in out.casefold() for w in ("gleam", "shine", "shining", "glint"))


def test_real_glow_in_text_or_source_is_preserved():
    assert _natural_eye_gaze("His eyes gleam", "His eyes literally glowed with pale fire.") == "His eyes gleam"
    assert _natural_eye_gaze("glowing eyes emitting light") == "glowing eyes emitting light"
    assert _natural_eye_gaze("His sword gleamed") == "His sword gleamed"


def test_expressions_and_performer_slots_avoid_glow_triggers():
    assert _NORMAL["gleaming"] == "sharp, lit gaze"
    for _pat, faces in expressions._FAMILIES:
        for cue in faces:
            low = cue.casefold()
            assert not any(
                w in low for w in ("eyes blazing", "eyes shining", "eyes glinting", "eyes burning")
            ), f"figurative glow cue remained: {cue!r}"
