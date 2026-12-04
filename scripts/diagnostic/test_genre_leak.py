import json
from pathlib import Path

from scripts.diagnostic import genre_leak as gl
from scripts.diagnostic.genre_profile import GenreProfile

ROOT = Path(__file__).resolve().parents[2]


def test_counts_and_word_boundaries():
    r = gl.count_leaks(
        "a Katana and two smartphones, smartphone again", ["katana", "smartphone", "phone"]
    )
    assert r.hits == {"katana": 1, "smartphone": 2}  # 'phone' must not match inside 'smartphone'


def test_negated_mentions_counted_apart():
    r = gl.count_leaks(
        "brass revolver, no neon sign, without any hologram", ["neon sign", "hologram"]
    )
    assert r.count == 0 and r.negated == {"neon sign": 1, "hologram": 1}


def test_multiword_and_hyphen_variants():
    assert gl.count_leaks("a laser-pistol duel", ["laser pistol"]).count == 1


def test_aggregate_text_denominator_and_zero_fail():
    a = gl.aggregate_text(["clean", "has a katana", "clean too"], ["katana"])
    assert (a["denominator_prompts"], a["prompts_with_leak"], a["status"]) == (3, 1, "LEAK")
    assert gl.aggregate_text([], ["katana"])["status"] == "FAIL (0/0)"
    assert gl.aggregate_text(["x"], ["katana"])["status"] == "PASS"


def test_questions_and_images():
    prof = GenreProfile.model_validate(
        json.loads((ROOT / "data/diagnostic/K1_genre_profile_lotm.json").read_text())
    )
    qs = gl.vlm_questions(prof)
    assert len(qs) == len(prof.leak_list) and all(q["expected_clean"] == "no" for q in qs)
    assert (
        gl.parse_yes_no("Yes, a katana") is True
        and gl.parse_yes_no("no.") is False
        and gl.parse_yes_no("maybe") is None
    )
    agg = gl.aggregate_images(
        {"i1": {"katana": "no", "smartphone": "yes"}, "i2": {"katana": "no", "smartphone": "maybe"}}
    )
    assert (
        agg["images_with_leak"] == 1
        and agg["denominator_images"] == 2
        and agg["unparsed_answers"] == 1
    )
    assert gl.aggregate_images({})["status"] == "FAIL (0/0)"
