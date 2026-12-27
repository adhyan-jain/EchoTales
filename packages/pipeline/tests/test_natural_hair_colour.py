import pytest
from echotales.pipeline.adaptation import _natural_hair_colour


@pytest.mark.parametrize(("text", "expected"), [
    ("red hair tied back", "dark auburn-red hair tied back"),
    ("a red-haired elder", "a dark auburn-red-haired elder"),
    ("hair color: red", "hair color: dark auburn-red"),
    ("long blue hair", "long dark slate-blue hair"),
    ("purple hair in a braid", "dark muted plum hair in a braid"),
    ("green beard", "dark muted olive-green beard"),
    ("orange hair", "muted copper-ginger hair"),
])
def test_bare_vivid_hair_colour_becomes_natural_shade(text, expected):
    assert _natural_hair_colour(text) == expected


@pytest.mark.parametrize("text", [
    "dark red hair",
    "muted slate-blue hair",
    "black hair",
    "white hair",
    "grey hair",
    "brown hair",
    "red cloak over white robes",
    "glowing red hair",
])
def test_already_natural_glowing_or_non_hair_colours_stay_unchanged(text):
    assert _natural_hair_colour(text) == text


def test_source_stating_glow_keeps_original_colour():
    assert _natural_hair_colour("red hair", "His red hair glowed like hot coals.") == "red hair"
    assert _natural_hair_colour("blue hair", "Her blue hair pulsed with pale luminescence.") == "blue hair"
