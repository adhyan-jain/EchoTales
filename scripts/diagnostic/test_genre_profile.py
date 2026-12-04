import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from scripts.diagnostic import genre_profile as gp

EXC = ["The crimson moon hung above the gaslit street.", "He drew a brass revolver."]


def _claim(v, q):
    return {"value": v, "evidence": [q]}


def good() -> dict:
    return {
        "novel_id": "n",
        "genres": [
            {**_claim("gothic mystery", "crimson moon"), "weight": 0.6},
            {**_claim("period thriller", "brass revolver"), "weight": 0.4},
        ],
        "world_bible_link": "w",
        "visual_style": {
            k: _claim("x", "gaslit street")
            for k in ("line_weight", "shading", "palette", "lighting_mood", "format_convention")
        },
        "shot_grammar": {
            "typical_shots": _claim("close", "brass revolver"),
            "pacing": _claim("slow", "gaslit street"),
        },
        "lettering_sfx": {
            "balloon_style": _claim("a", "crimson moon"),
            "sfx_style": _claim("b", "crimson moon"),
        },
        "voice_music": {
            "voice_direction": _claim("a", "crimson moon"),
            "music_direction": _claim("b", "crimson moon"),
        },
        "leak_list": [
            {
                "term": "smartphone",
                "reason": "post-dates the setting",
                "contrast_evidence": ["gaslit street"],
            }
        ],
    }


def test_accepts_valid():
    p = gp.GenreProfile.model_validate(good())
    assert gp.validate_profile(p, EXC) == []


def test_rejects_missing_evidence_and_fabricated_quote():
    d = good()
    d["visual_style"]["palette"]["evidence"] = []
    d["shot_grammar"]["pacing"]["evidence"] = ["a quote that is not in the text"]
    errs = gp.validate_profile(gp.GenreProfile.model_validate(d), EXC)
    assert any("visual_style.palette: no evidence" in e for e in errs)
    assert any("shot_grammar.pacing: quote not found" in e for e in errs)


def test_long_quote_rejected_by_schema():
    d = good()
    d["genres"][0]["evidence"] = ["x" * 41]
    with pytest.raises(ValidationError):
        gp.GenreProfile.model_validate(d)


def test_leak_term_in_source_rejected():
    d = good()
    d["leak_list"].append(
        {"term": "revolver", "reason": "r", "contrast_evidence": ["brass revolver"]}
    )
    errs = gp.validate_profile(gp.GenreProfile.model_validate(d), EXC)
    assert any("in-world" in e for e in errs)


def test_weights_must_sum_to_one():
    d = good()
    d["genres"][0]["weight"] = 0.1
    assert any("weights" in e for e in gp.validate_profile(gp.GenreProfile.model_validate(d), EXC))


def test_induce_retries_with_feedback():
    calls: list[str] = []
    bad = good()
    bad["visual_style"]["palette"]["evidence"] = []

    def llm(prompt: str) -> str:
        calls.append(prompt)
        return "```json\n" + json.dumps(bad if len(calls) == 1 else good()) + "\n```"

    prof = gp.induce(EXC, llm, novel_id="n", induced_by="fake")
    assert len(calls) == 2 and "rejected for" in calls[1] and "visual_style.palette" in calls[1]
    assert prof.induced_by == "fake"


def test_induce_raises_when_never_valid():
    with pytest.raises(gp.ProfileRejected):
        gp.induce(EXC, lambda p: "no json here")


def test_module_has_no_genre_vocabulary():
    src = Path(gp.__file__).read_text().lower()
    for w in (
        "xianxia",
        "xuanhuan",
        "victorian",
        "cyberpunk",
        "steampunk",
        "cultivation",
        "gaslight",
    ):
        assert w not in src
