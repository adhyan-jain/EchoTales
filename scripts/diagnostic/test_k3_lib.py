from scripts.diagnostic import k3_lib as k
from scripts.diagnostic.genre_profile import GenreProfile


def _profile() -> GenreProfile:
    c = lambda v: {"value": v, "evidence": ["q"]}  # noqa: E731
    return GenreProfile.model_validate(
        {
            "novel_id": "x",
            "genres": [{"value": "g", "evidence": ["q"], "weight": 1.0}],
            "visual_style": {
                "line_weight": c("fine pen lines"),
                "shading": c("soft watercolour wash."),
                "palette": c("muted pastels"),
                "lighting_mood": c("warm afternoon light"),
                "format_convention": c("strip"),
            },
            "shot_grammar": {"typical_shots": c("a"), "pacing": c("b")},
            "lettering_sfx": {"balloon_style": c("a"), "sfx_style": c("b")},
            "voice_music": {"voice_direction": c("a"), "music_direction": c("b")},
            "leak_list": [{"term": "Smartphone", "reason": "r", "contrast_evidence": ["q"]}],
        }
    )


def test_normalize_source_folds_curly_quotes_and_illustrations():
    t = "‘Hi,’ said _he_. [Illustration:\n x]\n\n\n\n“ok”"
    out = k.normalize_source(t)
    assert out == "'Hi,' said he.\n\n\"ok\""


def test_join_paragraph_lines():
    assert k.join_paragraph_lines("a\nb\n\nc\nd") == "a b\n\nc d"


def test_style_lead_uses_only_four_claims_and_no_double_period():
    s = k.style_lead_from_profile(_profile())
    assert s == "fine pen lines. soft watercolour wash. muted pastels. warm afternoon light."
    assert "strip" not in s


def test_leak_terms_lowercased_deduped():
    assert k.leak_terms(_profile()) == ("smartphone",)


def test_attribute_leak_names_every_part_and_empty_means_renderer_prior():
    parts = {"style_lead": "a smartphone glow", "planner": "man at desk", "constant": "smartphones"}
    assert k.attribute_leak("smartphone", parts) == ["style_lead", "constant"]
    assert k.attribute_leak("katana", parts) == []


def test_constants_in_prompt_clause_level():
    consts = {
        "LEAD": "Dark moody crimson-and-ink painterly webtoon artwork, clean edge-to-edge full-bleed illustration."
    }
    p = "Dark moody crimson-and-ink painterly webtoon artwork, a girl reads. Clean edge-to-edge full-bleed illustration"
    hits = k.constants_in_prompt(p, consts)
    assert len(hits["LEAD"]) == 2
    assert k.constants_in_prompt("a girl reads", consts) == {}


def test_pass_rates_denominators_and_not_applicable():
    js = [
        {
            "cast": True,
            "setting": True,
            "attire": True,
            "must_not_show": True,
            "leak": True,
            "style": True,
        },
        {
            "cast": False,
            "setting": True,
            "attire": None,
            "must_not_show": True,
            "leak": True,
            "style": True,
        },
        {
            "cast": True,
            "setting": False,
            "attire": True,
            "must_not_show": None,
            "leak": False,
            "style": True,
        },
    ]
    r = k.pass_rates(js)
    assert (r["cast"].num, r["cast"].den) == (2, 3)
    assert (r["attire"].num, r["attire"].den) == (2, 2)
    assert (r["overall"].num, r["overall"].den) == (1, 3)


def test_pass_rates_empty_is_fail_not_zero_percent():
    r = k.pass_rates([])
    assert r["overall"].text == "FAIL (0/0)"
    assert k.pass_rates([{"cast": None}])["overall"].den == 0


def test_validate_shot_meta():
    shots = [{"cast": ["a"], "expected_people": 1}] * 6
    assert k.validate_shot_meta(shots, ["a", "b"]) == []
    bad = [{"cast": ["zz"], "expected_people": "2"}, *shots[:4]]
    errs = k.validate_shot_meta(bad, ["a"])
    assert any("expected 6 shots" in e for e in errs)
    assert any("not in gold" in e for e in errs)
    assert any("expected_people" in e for e in errs)


def test_genres_registry_marks_held_out():
    assert {g for g, v in k.GENRES.items() if v["held_out"]} == {"dracula", "wotw"}


def test_contact_sheet_stays_under_budget_with_missing_images(tmp_path):
    """The sheet must still build and fit the 300 KB commit budget when no scratch images exist (CI has none)."""
    from scripts.diagnostic import k3_contact

    out = tmp_path / "sheet.jpg"
    size = k3_contact.build(out)
    assert 0 < size <= k3_contact.BUDGET
