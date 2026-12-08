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


# ---- K1 split: six small calls, one validator each (D71: local planner, ctx 8192) --------------------------------

def _part(name: str) -> dict:
    d = good()
    if name == "world":
        return {"genres": d["genres"], "world_bible_link": "w"}
    if name == "leak_list":
        return {"leak_list": d["leak_list"]}
    return d[name]


@pytest.mark.parametrize("name", gp.PARTS)
def test_every_part_accepts_a_valid_fragment(name):
    obj = gp.parse_part(name, _part(name))
    assert gp.validate_part(name, obj, EXC) == []


def test_part_names_cover_the_profile_exactly():
    assert gp.PARTS == ("world", "visual_style", "shot_grammar", "lettering_sfx", "voice_music", "leak_list")
    # A part set that drifted from GenreProfile would assemble into a profile that fails model_validate.
    assert set(gp.GenreProfile.model_fields) >= {"genres", "world_bible_link", "visual_style", "shot_grammar",
                                                 "lettering_sfx", "voice_music", "leak_list"}


@pytest.mark.parametrize("name,path", [("visual_style", "palette"), ("shot_grammar", "pacing"),
                                       ("lettering_sfx", "sfx_style"), ("voice_music", "music_direction")])
def test_part_rejects_empty_value_missing_and_fabricated_evidence(name, path):
    frag = _part(name)
    frag[path] = {"value": " ", "evidence": []}
    errs = gp.validate_part(name, gp.parse_part(name, frag), EXC)
    assert any(f"{name}.{path}: empty value" in e for e in errs)
    assert any(f"{name}.{path}: no evidence" in e for e in errs)
    frag[path] = {"value": "x", "evidence": ["this sentence is nowhere in the text"]}
    errs = gp.validate_part(name, gp.parse_part(name, frag), EXC)
    assert any("not found in excerpts" in e for e in errs)


def test_part_rejects_overlong_quote_at_parse_time():
    frag = _part("visual_style")
    frag["palette"]["evidence"] = ["x" * (gp.MAX_QUOTE + 1)]
    with pytest.raises(ValidationError):
        gp.parse_part("visual_style", frag)


def test_part_rejects_a_missing_field():
    frag = _part("visual_style")
    del frag["palette"]
    with pytest.raises(ValidationError):
        gp.parse_part("visual_style", frag)


def test_world_part_checks_weights_and_quotes():
    frag = _part("world")
    frag["genres"][0]["weight"] = 0.9
    errs = gp.validate_part("world", gp.parse_part("world", frag), EXC)
    assert any("weights sum" in e for e in errs)
    frag = _part("world")
    frag["genres"][1]["evidence"] = ["not in the excerpt at all"]
    errs = gp.validate_part("world", gp.parse_part("world", frag), EXC)
    assert any("genres[1]: quote not found" in e for e in errs)


def test_leak_part_rejects_in_world_term_empty_list_and_bad_quote():
    frag = _part("leak_list")
    frag["leak_list"][0]["term"] = "revolver"  # occurs in EXC, so it is in-world
    errs = gp.validate_part("leak_list", gp.parse_part("leak_list", frag), EXC)
    assert any("in-world" in e for e in errs)
    errs = gp.validate_part("leak_list", gp.parse_part("leak_list", {"leak_list": []}), EXC)
    assert any("leak_list: empty" in e for e in errs)
    frag = _part("leak_list")
    frag["leak_list"][0]["contrast_evidence"] = ["made up quote"]
    errs = gp.validate_part("leak_list", gp.parse_part("leak_list", frag), EXC)
    assert any("quote not found" in e for e in errs)


def test_parse_part_unwraps_a_single_key_wrapper():
    wrapped = {"visual_style": _part("visual_style")}
    assert gp.validate_part("visual_style", gp.parse_part("visual_style", wrapped), EXC) == []


def _llm_from(parts: dict, bad_first: set[str] = frozenset(), calls: list | None = None):
    seen: dict[str, int] = {}

    def llm(prompt: str) -> str:
        name = next(n for n in gp.PARTS if f"PART: {n}\n" in prompt)
        seen[name] = seen.get(name, 0) + 1
        if calls is not None:
            calls.append((name, prompt))
        if name in bad_first and seen[name] == 1:
            return "not json at all"
        return json.dumps(parts[name])

    return llm


def test_induce_split_assembles_a_valid_profile_with_one_call_per_part():
    calls: list = []
    res = gp.induce_split(EXC, _llm_from({n: _part(n) for n in gp.PARTS}, calls=calls), novel_id="n", induced_by="t")
    assert res.profile is not None and gp.validate_profile(res.profile, EXC) == []
    assert [c[0] for c in calls] == list(gp.PARTS)
    assert all(r.valid and r.attempts == 1 for r in res.parts.values())


def test_induce_split_retries_a_part_with_feedback_and_isolates_failures():
    calls: list = []
    parts = {n: _part(n) for n in gp.PARTS}
    parts["shot_grammar"]["pacing"]["evidence"] = ["never in the text"]  # stays invalid on both attempts
    res = gp.induce_split(EXC, _llm_from(parts, bad_first={"visual_style"}, calls=calls))
    assert res.parts["visual_style"].valid and res.parts["visual_style"].attempts == 2
    assert not res.parts["shot_grammar"].valid and res.parts["shot_grammar"].attempts == 2
    assert res.profile is None  # one bad part must not be papered over
    assert sum(r.valid for r in res.parts.values()) == 5
    retry = [p for n, p in calls if n == "shot_grammar"][1]
    assert "rejected" in retry and "quote not found" in retry


def test_part_prompts_name_one_part_and_stay_small():
    for n in gp.PARTS:
        p = gp.part_prompt(n, "EXCERPT-TEXT", "")
        assert f"PART: {n}\n" in p and "EXCERPT-TEXT" in p
        assert len(p) < 2500  # the six prompts exist because one 13-field schema overran a 4096 window



def test_part_prompt_asks_for_short_word_quotes():
    from scripts.diagnostic.genre_profile import part_prompt

    # Why: run 1 (ministral-3:8b, 0/42 parts valid) ignored "at most 40 characters"; it counts words better than characters.
    p = part_prompt("visual_style", "x", "")
    assert "3 to 8 words" in p


def test_part_prompt_shows_a_value_is_one_string():
    from scripts.diagnostic.genre_profile import part_prompt

    # Why: shot_grammar.typical_shots came back as a list in run 1 (ri, orv: "Input should be a valid string").
    assert "single string" in part_prompt("shot_grammar", "x", "")


def test_repair_fragment_trims_quotes_and_joins_values():
    from scripts.diagnostic.genre_profile import MAX_QUOTE, repair_fragment

    long_q = "the quick brown fox jumps over the lazy dog again and again"
    out = repair_fragment({"a": {"value": ["x", "y"], "evidence": [long_q]}})
    assert out["a"]["value"] == "x; y"
    assert len(out["a"]["evidence"][0]) <= MAX_QUOTE and long_q.startswith(out["a"]["evidence"][0])


# ---- K1 candidate-quote mode (run 4) -----------------------------------------------------------------------------

def test_extract_candidates_returns_verbatim_short_phrases():
    excerpts = [
        "The crimson moon hung above the gaslit street. He drew a brass revolver from his coat.",
        "Rain drummed on cobblestones, cold and relentless, as carriages rattled past.",
    ]
    cands = gp.extract_candidates(excerpts)
    assert len(cands) >= 3
    hay = gp._norm("\n".join(excerpts))
    for q in cands:
        words = q.split()
        assert 3 <= len(words) <= 8
        assert len(q) <= gp.MAX_QUOTE
        assert gp._norm(q) in hay


def test_extract_candidates_deduplicates_and_respects_max_candidates():
    excerpts = [f"Sentence number {i} has four words." for i in range(100)]
    excerpts.append("Sentence number 0 has four words.")  # duplicate
    cands = gp.extract_candidates(excerpts, max_candidates=20)
    assert len(cands) == 20
    assert len({gp._norm(q) for q in cands}) == 20


def test_resolve_candidate_ids_maps_valid_ids_and_flags_unknown():
    cands = ["crimson moon hung", "brass revolver", "gaslit street"]
    frag = {
        "palette": {"value": "dark", "evidence": ["Q1", "q3"]},
        "leak_list": [{"term": "laser", "reason": "modern", "contrast_evidence": [2, "Q2: brass revolver"]}],
    }
    resolved, errs = gp.resolve_candidate_ids(frag, cands)
    assert errs == []
    assert resolved["palette"]["evidence"] == ["crimson moon hung", "gaslit street"]
    assert resolved["leak_list"][0]["contrast_evidence"] == ["brass revolver", "brass revolver"]

    bad = {"palette": {"value": "dark", "evidence": ["Q99", "not an id", 0, True]}}
    _, bad_errs = gp.resolve_candidate_ids(bad, cands)
    assert len(bad_errs) == 4


def test_induce_split_with_candidates_resolves_ids_to_exact_text():
    cands = gp.extract_candidates(EXC)
    assert len(cands) >= 2

    def fake_llm(prompt: str) -> str:
        name = next(n for n in gp.PARTS if f"PART: {n}\n" in prompt)
        assert "CANDIDATES:" in prompt and "Q1:" in prompt
        if name == "world":
            return json.dumps({
                "genres": [
                    {"value": "gothic mystery", "weight": 0.6, "evidence": ["Q1"]},
                    {"value": "period thriller", "weight": 0.4, "evidence": ["Q2"]},
                ],
                "world_bible_link": "w",
            })
        if name == "leak_list":
            return json.dumps({
                "leak_list": [{"term": "smartphone", "reason": "modern", "contrast_evidence": ["Q2"]}]
            })
        part_fields = {
            "visual_style": ("line_weight", "shading", "palette", "lighting_mood", "format_convention"),
            "shot_grammar": ("typical_shots", "pacing"),
            "lettering_sfx": ("balloon_style", "sfx_style"),
            "voice_music": ("voice_direction", "music_direction"),
        }[name]
        return json.dumps({f: {"value": "x", "evidence": ["Q1"]} for f in part_fields})

    res = gp.induce_split(EXC, fake_llm, novel_id="n", induced_by="t", use_candidates=True)
    assert res.profile is not None
    assert gp.validate_profile(res.profile, EXC) == []
    assert res.profile.genres[0].evidence == [cands[0]]
    assert res.profile.leak_list[0].contrast_evidence == [cands[1]]


def test_induce_part_with_candidates_retries_on_unknown_id():
    calls: list[str] = []

    def fake_llm(prompt: str) -> str:
        calls.append(prompt)
        qid = "Q999" if len(calls) == 1 else "Q1"
        return json.dumps({
            "typical_shots": {"value": "close", "evidence": [qid]},
            "pacing": {"value": "slow", "evidence": ["Q1"]},
        })

    res = gp.induce_part("shot_grammar", EXC, fake_llm, max_attempts=2, use_candidates=True)
    assert res.valid and res.attempts == 2
    assert len(calls) == 2 and "Q999" in calls[1]


# ---- K1 run 5: schema repair -------------------------------------------------------------------------------------

def test_repair_fragment_wraps_string_evidence_into_list():
    out = gp.repair_fragment({
        "leak_list": [
            {"term": "laser", "reason": "modern", "contrast_evidence": "Q4"},
            {"term": "phone", "reason": "modern", "contrast_evidence": "   "},
        ],
        "pacing": {"value": "slow", "evidence": "Q1"},
    })
    assert out["leak_list"][0]["contrast_evidence"] == ["Q4"]
    assert out["leak_list"][1]["contrast_evidence"] == []
    assert out["pacing"]["evidence"] == ["Q1"]


def test_induce_part_oneshot_schema_repair_fixes_validation_error():
    calls: list[str] = []

    def fake_llm(prompt: str) -> str:
        calls.append(prompt)
        if len(calls) == 1:
            return json.dumps({
                "typical_shots": "medium close-ups",
                "pacing": "slow and deliberate",
            })
        assert "REPAIR" in prompt
        assert "medium close-ups" in prompt
        return json.dumps({
            "typical_shots": {"value": "medium close-ups", "evidence": ["Q1"]},
            "pacing": {"value": "slow and deliberate", "evidence": ["Q2"]},
        })

    res = gp.induce_part(
        "shot_grammar", EXC, fake_llm, max_attempts=1, repair=True, use_candidates=True
    )
    assert res.valid
    assert len(calls) == 2
    assert res.data["typical_shots"]["value"] == "medium close-ups"


def test_induce_part_oneshot_schema_repair_stays_validator_gated():
    calls: list[str] = []

    def fake_llm(prompt: str) -> str:
        calls.append(prompt)
        if len(calls) == 1:
            return json.dumps({"typical_shots": "close", "pacing": "slow"})
        # Repaired JSON matches schema shape, but cites an unknown candidate ID -> must still be rejected.
        return json.dumps({
            "typical_shots": {"value": "close", "evidence": ["Q999"]},
            "pacing": {"value": "slow", "evidence": ["Q1"]},
        })

    res = gp.induce_part(
        "shot_grammar", EXC, fake_llm, max_attempts=1, repair=True, use_candidates=True
    )
    assert not res.valid
    assert len(calls) == 2
    assert any("Q999" in e for e in res.errors)


def test_rejects_style_lead_with_content_or_scene_time_terms():
    d = good()
    d["visual_style"]["line_weight"] = _claim(
        "firm dark contour lines, heavier on armour-less robes and torn cloth", "gaslit street"
    )
    d["visual_style"]["shading"] = _claim(
        "hard cel shading plus painted blood and dusk glow", "gaslit street"
    )
    d["visual_style"]["lighting_mood"] = _claim(
        "sunset afterglow on a dying man, then rain-soft night with scattered warm lamps", "crimson moon"
    )
    errs = gp.validate_profile(gp.GenreProfile.model_validate(d), EXC)
    assert any("visual_style.line_weight" in e for e in errs)
    assert any("visual_style.shading" in e for e in errs)
    assert any("visual_style.lighting_mood" in e for e in errs)

    clean = good()
    clean["visual_style"]["line_weight"] = _claim("firm dark contour lines, thin on faces", "gaslit street")
    clean["visual_style"]["shading"] = _claim("hard cel shading, matte stone and wood surfaces", "gaslit street")
    clean["visual_style"]["palette"] = _claim("desaturated slate and muted earth tones", "gaslit street")
    clean["visual_style"]["lighting_mood"] = _claim("low-key high-contrast chiaroscuro", "gaslit street")
    assert gp.validate_profile(gp.GenreProfile.model_validate(clean), EXC) == []


def _good_world_setting() -> dict:
    return {
        "tech_level": "early_industrial_steam",
        "supernatural_or_magic": True,
        "real_world_analogue": _claim("late 19th-century European industrial city", "gaslit street"),
        "light_sources": [_claim("street lamp", "gaslit street")],
        "everyday_objects": [_claim("pocket timepiece", "brass revolver")],
        "dress": [_claim("linen shirt", "gaslit street")],
        "architecture": [_claim("stone townhouse", "gaslit street")],
        "transport": [_claim("steam carriage", "gaslit street")],
        "absent_things": ["smartphones", "electric neon signs"],
    }


def test_world_setting_part_accepts_valid():
    assert "world_setting" in gp.PART_MODELS
    assert "world_setting" in gp.ALL_PARTS
    assert gp.TECH_LEVELS == (
        "pre_industrial",
        "early_industrial_steam",
        "late_industrial_electric",
        "modern_digital",
        "futuristic",
    )
    obj = gp.parse_part("world_setting", _good_world_setting())
    assert gp.validate_part("world_setting", obj, EXC) == []


def test_world_setting_rejects_invalid_tech_level():
    bad = _good_world_setting()
    bad["tech_level"] = "steampunk_fantasy"
    with pytest.raises(ValidationError):
        gp.parse_part("world_setting", bad)


def test_world_setting_rejects_missing_or_fabricated_quote():
    bad = _good_world_setting()
    bad["real_world_analogue"]["evidence"] = []
    bad["light_sources"] = [_claim("street lamp", "not in the text at all")]
    bad["dress"] = []
    bad["absent_things"] = [""]
    obj = gp.parse_part("world_setting", bad)
    errs = gp.validate_part("world_setting", obj, EXC)
    assert any("real_world_analogue: no evidence" in e for e in errs)
    assert any("light_sources[0]: quote not found" in e for e in errs)
    assert any("dress: empty" in e for e in errs)
    assert any("absent_things[0]" in e for e in errs)


def test_world_setting_induce_part_with_candidates():
    ws = _good_world_setting()
    ws["real_world_analogue"]["evidence"] = ["Q1"]
    for k in ("light_sources", "everyday_objects", "dress", "architecture", "transport"):
        ws[k][0]["evidence"] = ["Q1"]

    res = gp.induce_part("world_setting", EXC, lambda _: json.dumps(ws), use_candidates=True)
    assert res.valid, res.errors
    assert res.data is not None
    assert res.data["tech_level"] == "early_industrial_steam"
    assert res.data["supernatural_or_magic"] is True
    assert res.data["light_sources"][0]["evidence"]


def test_world_setting_assembled_in_induce_split():
    calls: list[str] = []

    def fake_llm(prompt: str) -> str:
        name = next(n for n in gp.ALL_PARTS if f"PART: {n}\n" in prompt)
        calls.append(name)
        if name == "world_setting":
            return json.dumps(_good_world_setting())
        if name == "world":
            return json.dumps({"genres": [{**_claim("mystery", "crimson moon"), "weight": 1.0}], "world_bible_link": "w"})
        if name == "leak_list":
            return json.dumps({"leak_list": [{"term": "smartphone", "reason": "anachronistic", "contrast_evidence": ["gaslit street"]}]})
        fields = gp.PART_MODELS[name].model_fields
        return json.dumps({f: _claim("x", "gaslit street") for f in fields})

    res = gp.induce_split(EXC, fake_llm, novel_id="n", induced_by="t", parts=gp.ALL_PARTS)
    assert res.profile is not None
    assert res.profile.world_setting is not None
    assert res.profile.world_setting.tech_level == "early_industrial_steam"
    assert calls == list(gp.ALL_PARTS)


def test_tech_level_induced_deterministically_from_evidenced_artifacts():
    # Prompt must not ask LLM to pick the tech_level enum directly
    keys_str, _ = gp.PART_SPEC["world_setting"]
    assert "tech_level" not in keys_str
    assert "tech_artifacts" in keys_str

    # Pre-industrial artifacts -> pre_industrial
    pre_ws = gp.parse_part(
        "world_setting",
        {
            "supernatural_or_magic": True,
            "real_world_analogue": _claim("ancient mountain village", "gaslit street"),
            "tech_artifacts": [_claim("oil lamp", "gaslit street"), _claim("iron sword", "gaslit street")],
            "light_sources": [_claim("candle", "gaslit street")],
            "everyday_objects": [_claim("wooden scroll", "gaslit street")],
            "dress": [_claim("linen tunic", "gaslit street")],
            "architecture": [_claim("timber hall", "gaslit street")],
            "transport": [_claim("horse carriage", "gaslit street")],
            "absent_things": [],
        },
    )
    assert pre_ws.tech_level == "pre_industrial"

    # Early industrial steam (even with one rare electric mention, dominant evidence wins, not max)
    steam_ws = gp.parse_part(
        "world_setting",
        {
            "supernatural_or_magic": True,
            "real_world_analogue": _claim("1880s industrial city", "gaslit street"),
            "tech_artifacts": [
                _claim("gas lamp", "gaslit street"),
                _claim("revolver", "brass revolver"),
                _claim("steam engine", "gaslit street"),
                _claim("pocket watch", "gaslit street"),
                _claim("electric spark", "gaslit street"),
            ],
            "light_sources": [_claim("gaslight", "gaslit street")],
            "everyday_objects": [_claim("pocket timepiece", "brass revolver")],
            "dress": [_claim("linen shirt", "gaslit street")],
            "architecture": [_claim("brick terrace", "gaslit street")],
            "transport": [_claim("steam railway", "gaslit street")],
            "absent_things": [],
        },
    )
    assert steam_ws.tech_level == "early_industrial_steam"

    # Late industrial electric
    elec_ws = gp.parse_part(
        "world_setting",
        {
            "supernatural_or_magic": False,
            "real_world_analogue": _claim("1890s city", "gaslit street"),
            "tech_artifacts": [
                _claim("telegraph", "gaslit street"),
                _claim("telephone", "gaslit street"),
                _claim("electric light", "gaslit street"),
            ],
            "light_sources": [_claim("electric lamp", "gaslit street")],
            "everyday_objects": [_claim("photograph", "gaslit street")],
            "dress": [_claim("wool coat", "gaslit street")],
            "architecture": [_claim("brick townhouse", "gaslit street")],
            "transport": [_claim("hansom cab", "gaslit street")],
            "absent_things": [],
        },
    )
    assert elec_ws.tech_level == "late_industrial_electric"

    # Modern digital
    mod_ws = gp.parse_part(
        "world_setting",
        {
            "supernatural_or_magic": True,
            "real_world_analogue": _claim("2010s metropolis", "gaslit street"),
            "tech_artifacts": [
                _claim("smartphone", "gaslit street"),
                _claim("subway train", "gaslit street"),
                _claim("computer", "gaslit street"),
            ],
            "light_sources": [_claim("fluorescent light", "gaslit street")],
            "everyday_objects": [_claim("cellphone", "gaslit street")],
            "dress": [_claim("suit", "gaslit street")],
            "architecture": [_claim("office tower", "gaslit street")],
            "transport": [_claim("metro", "gaslit street")],
            "absent_things": [],
        },
    )
    assert mod_ws.tech_level == "modern_digital"
