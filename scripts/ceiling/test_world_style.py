"""Unit tests for deterministic world_setting -> style lead and negative prompt builder."""

from __future__ import annotations

from pathlib import Path

from scripts.ceiling import world_style as ws_mod

NOVEL_NOUNS = (
    "cultivation",
    "robes",
    "ancestral",
    "gaslight",
    "victorian",
    "fang yuan",
    "klein",
    "xianxia",
    "xuanhuan",
)


def _fake_ws(
    tech_level: str,
    analogue: str,
    lights: list[str],
    objects: list[str] | None = None,
    absent: list[str] | None = None,
) -> dict:
    return {
        "tech_level": tech_level,
        "supernatural_or_magic": False,
        "real_world_analogue": {"value": analogue, "evidence": ["q"]},
        "light_sources": [{"value": x, "evidence": ["q"]} for x in lights],
        "everyday_objects": [{"value": x, "evidence": ["q"]} for x in (objects or [])],
        "dress": [],
        "architecture": [],
        "transport": [],
        "absent_things": absent or [],
    }


def test_shared_code_has_no_novel_nouns():
    src = Path(ws_mod.__file__).read_text(encoding="utf-8").lower()
    for noun in NOVEL_NOUNS:
        assert noun not in src, f"novel noun {noun!r} found in {ws_mod.__file__}"


def test_style_lead_differs_per_tech_level_and_keeps_v3_detail():
    n_pre = _fake_ws("pre_industrial", "mountain clan village", ["oil lamp", "hearth fire"])
    n_steam = _fake_ws("early_industrial_steam", "1860s industrial port", ["lantern", "coal stove"])
    n_mod = _fake_ws("modern_digital", "2010s metropolis", ["subway fluorescent", "phone screen"])

    leads = [ws_mod.build_world_style_lead(n) for n in (n_pre, n_steam, n_mod)]
    assert len(set(leads)) == 3
    for lead in leads:
        assert lead.startswith(ws_mod.V3_DETAIL_TAIL)
        assert "uniform crisp sepia-black ink lineart" in lead
        assert "deep chiaroscuro two-tone shadows" in lead
        assert "rich atmospheric lighting" in lead
        assert "clean edge-to-edge full-bleed illustration" in lead
    assert "pre-industrial" not in leads[0].lower()
    # Book-wide light sources must not be dumped into the style lead
    assert "oil lamp" not in leads[0]
    assert "lantern" not in leads[1]
    assert "subway fluorescent" not in leads[2]


def test_negative_prompt_follows_tech_level_ordering():
    levels = (
        "pre_industrial",
        "early_industrial_steam",
        "late_industrial_electric",
        "modern_digital",
        "futuristic",
    )
    negs = [set(ws_mod.build_tech_negative_terms(_fake_ws(lvl, "test", []))) for lvl in levels]
    # Strict monotonic subset: higher tech levels have fewer anachronism negatives.
    for i in range(len(levels) - 1):
        assert negs[i + 1] < negs[i], f"{levels[i + 1]} should have strictly fewer negatives than {levels[i]}"

    early_steam_neg = ws_mod.build_tech_negative_prompt(_fake_ws("early_industrial_steam", "test", []))
    assert "electric light" in early_steam_neg
    assert "automobile" in early_steam_neg
    assert "smartphone" in early_steam_neg
    assert "neon sign" in early_steam_neg
    # Steam-era items are NOT negative for early_industrial_steam
    assert "steam engine" not in early_steam_neg


def test_clockwork_contraptions_excluded_unless_in_text():
    no_gears = _fake_ws("early_industrial_steam", "port city", ["lantern"], objects=["pocket watch"])
    neg_no_gears = ws_mod.build_tech_negative_prompt(no_gears)
    assert "clockwork gears" in neg_no_gears
    assert "brass contraption" in neg_no_gears

    with_gears = _fake_ws("early_industrial_steam", "clockwork city", ["lantern"], objects=["brass gears", "clockwork"])
    neg_with_gears = ws_mod.build_tech_negative_prompt(with_gears)
    assert "clockwork gears" not in neg_with_gears
    assert "brass contraption" not in neg_with_gears


def test_absent_things_included_in_negative_prompt():
    ws = _fake_ws("early_industrial_steam", "port city", ["lantern"], absent=["motorcar", "radio"])
    neg = ws_mod.build_tech_negative_prompt(ws)
    assert "motorcar" in neg
    assert "radio" in neg
