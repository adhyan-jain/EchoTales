"""Storyboard -> drama-compiled pictures -> FX'd webtoon (pages/storyboard_art.py), on the stub worker: no GPU, no model."""

from __future__ import annotations

import json

import pytest
from echotales.pipeline.pages import drama_fx
from echotales.pipeline.pages.storyboard_art import StubZImageWorker, compile_panel, draw_storyboard
from echotales.pipeline.pages.storyboard_render import render_storyboard_webtoon
from echotales.pipeline.pages.storyboard_style import StyleTable
from echotales.pipeline.persona.genre import style_lead
from echotales.pipeline.persona.prompt import count_tokens
from echotales.pipeline.render import compiled_route
from echotales.pipeline.render.compiler import CharacterBrief
from echotales.pipeline.storyboard.schema import (
    CastMember,
    Layer,
    Letter,
    LetterKind,
    Panel,
    Purpose,
    Segment,
    Shape,
    Shot,
    Storyboard,
)

HERO = CharacterBrief(name="Hero", gender="male", age_band="adult", appearance={"hair": "long black hair", "eyes": "dark eyes"},
                      attire="a torn green robe")
VISION = CharacterBrief(name="Vision", gender="male", age_band="youth", appearance={"hair": "long straight black hair"},
                        attire="a flowing white robe")
LOOKS = {"look_hero": HERO, "vision": VISION}


def _panel(pid: str, purpose: Purpose, shape: Shape, shot: Shot, visual: str, *, layer: Layer = Layer.PRESENT, cast=(), letters=()):
    return Panel(panel_id=pid, segment_id="s1", layer=layer, purpose=purpose, shape=shape, shot=shot, visual=visual,
                 cast=list(cast), letters=list(letters))


def _storyboard() -> Storyboard:
    return Storyboard(
        novel_id="", chapter=1,
        segments=[Segment(segment_id="s1", chapter=1, block_from=0, block_to=9, layer=Layer.PRESENT, place="a cliff at dusk",
                          palette="grim")],
        panels=[
            _panel("cold", Purpose.COLD_OPEN, Shape.BLEED, Shot.LOW_ANGLE, "the hero stands on the cliff, wind tearing his robe",
                   cast=[CastMember(entity_id="hero", name="Hero", look_id="look_hero")],
                   letters=[Letter(kind=LetterKind.SFX, text="BOOM")]),
            _panel("wide", Purpose.ESTABLISHING, Shape.WIDE, Shot.EXTREME_WIDE, "a bare cliff and a red dusk sky over a valley"),
            _panel("eyes", Purpose.EXTREME_CLOSE, Shape.WIDE, Shot.EXTREME_CLOSE,
                   "A pair of clear eyes stare out. A stern old face with a long beard."),
            _panel("inset", Purpose.REFERENCED_INSET, Shape.INSET, Shot.MEDIUM, "a calm young man in white, pictured in someone's mind",
                   layer=Layer.IMAGINED, cast=[CastMember(entity_id="vision", name="Vision")]),
            _panel("card", Purpose.TITLE_CARD, Shape.TEXT_ONLY, Shot.MEDIUM, "",
                   letters=[Letter(kind=LetterKind.NARRATION, text="Chapter One")]),
        ],
    )


@pytest.fixture
def drawn(tmp_path):
    compiled_route.set_worker("z-image-turbo", StubZImageWorker())
    yield draw_storyboard(_storyboard(), tmp_path / "art", LOOKS)
    compiled_route.set_worker("z-image-turbo", None)


def _text(drawn, pid: str) -> str:
    return " ".join(t for _, t in drawn.prompts[pid])


def test_text_only_card_is_not_drawn(drawn):
    assert set(drawn.images) == {"cold", "wide", "eyes", "inset"}
    assert "card" not in drawn.prompts and all(p.exists() for p in drawn.images.values())


def test_style_anchor_first_and_drama_before_identity(drawn):
    for pid, secs in drawn.prompts.items():
        assert secs[0][0] == "style", pid
    cold = _text(drawn, "cold")
    assert cold.startswith(style_lead("", people=True)[:60])
    labels = [k for k, _ in drawn.prompts["cold"]]
    assert labels.index("drama") < labels.index("character:Hero")
    assert "Hero is a man" in cold and "long black hair" in cold and "chiaroscuro" in cold


def test_cold_open_gets_peak_light_and_the_look(drawn):
    cold = _text(drawn, "cold")
    assert "low-angle" in cold and "saturated cold teal-green accent light" in cold and "dark eyes" in cold


def test_wide_establishing_has_no_people(drawn):
    wide = _text(drawn, "wide")
    assert not any(k.startswith("character:") for k, _ in drawn.prompts["wide"])
    assert "no bodies" in wide or "A wide" in wide
    assert "hanfu" not in wide and "mature faces" not in wide  # the people clause of the genre lead is gone


def test_eyes_only_close_adds_no_face_no_name_and_no_tinted_irises(drawn):
    eyes = _text(drawn, "eyes")
    assert not any(k.startswith("character:") for k, _ in drawn.prompts["eyes"])
    assert "one single pair of eyes" in eyes and "no forehead, no nose, no mouth, no second person, no figures" in eyes
    assert "beard" not in eyes  # the paragraph is cropped to eye sentences: "a stern old face with a long beard" is dropped
    assert "never tints the irises" in eyes
    assert "Hero" not in eyes and "cliff" not in eyes  # a frame of eyes has no place to name


def test_referenced_inset_is_an_isolated_subject_on_a_void(drawn):
    inset = _text(drawn, "inset")
    assert "isolated figure floating in a dark atmospheric charcoal-slate void" in inset
    assert "No room, no walls, no furniture" in inset
    assert "cliff" not in inset and not any(k in ("setting", "others") for k, _ in drawn.prompts["inset"])
    assert "young man" in inset  # gender and age come from the cast's look
    assert "Vision" in inset


def test_prompts_fit_the_text_window_and_keep_the_priority_sections(drawn):
    for pid, secs in drawn.prompts.items():
        text = " ".join(t for _, t in secs)
        assert count_tokens(text) <= 500, pid
        assert [k for k, _ in secs][:2] == ["style", "framing"] or secs[0][0] == "style"
    assert "drama" in [k for k, _ in drawn.prompts["eyes"]]


def test_a_long_scene_drops_setting_before_identity_or_drama():
    sb = _storyboard()
    sb.panels[0].visual = "the hero stands on the cliff. " + "Banners snap in the wind above the valley, " * 80
    comp = compile_panel(sb.panels[0], sb, LOOKS)
    labels = [s.label for s in comp.sections]
    assert count_tokens(comp.positive) <= 500
    assert {"style", "drama", "character:Hero"} <= set(labels) and "composition" not in labels


def test_fx_run_on_the_right_panels_by_default(tmp_path, drawn, monkeypatch):
    fx_panels, bursts = [], []
    real = drama_fx.apply_panel_fx
    monkeypatch.setattr(drama_fx, "apply_panel_fx", lambda img, p, **kw: (fx_panels.append(p.panel_id), real(img, p, **kw))[1])
    real_b = drama_fx.draw_burst_and_brush
    monkeypatch.setattr(drama_fx, "draw_burst_and_brush", lambda *a, **kw: (bursts.append(a[1].letter.text), real_b(*a, **kw))[1])
    render_storyboard_webtoon(_storyboard(), drawn.images, tmp_path / "out", StyleTable(width=500))
    assert fx_panels == ["cold", "wide", "eyes", "inset"]  # every picture, never the text-only card
    assert bursts == ["BOOM"]  # the burst and brush lettering sit behind the SFX only


def test_fx_off_switch(tmp_path, drawn, monkeypatch):
    called = []
    monkeypatch.setattr(drama_fx, "apply_panel_fx", lambda *a, **k: called.append(1))
    render_storyboard_webtoon(_storyboard(), drawn.images, tmp_path / "off", StyleTable(width=500), drama_fx=False)
    assert not called


def test_cli_draw_stub_writes_prompts_and_slices(tmp_path):
    from echotales.pipeline import cli

    sb = tmp_path / "sb.json"
    sb.write_text(_storyboard().model_dump_json())
    looks = tmp_path / "looks.json"
    looks.write_text(json.dumps({"look_hero": {"name": "Hero", "gender": "male"}}))
    out = tmp_path / "pages"
    try:
        rc = cli.main(["pages", "--novel", "x", "--storyboard", str(sb), "--draw", "stub", "--looks", str(looks), "--out", str(out)])
    finally:
        compiled_route.set_worker("z-image-turbo", None)
    assert rc == 0
    art = next(out.glob("*/art"))
    assert (art / "prompts.json").exists() and (art / "cold.png").exists()


def test_bidirectional_cast_gate_catches_missing_and_overfilled():
    from echotales.pipeline.pages.storyboard_art import audit_compiled_prompts
    from echotales.pipeline.storyboard.schema import (
        CastMember,
        Letter,
        LetterKind,
        Panel,
        Purpose,
        Segment,
        Shape,
        Storyboard,
    )

    hero = CastMember(entity_id="n:hero", name="Hero", persona_id="n:hero:body1")
    outsider = CastMember(entity_id="n:outsider", name="Outsider")
    seg = Segment(segment_id="s1", chapter=1.0, block_from=0, block_to=5, layer="present", place="hall", present_cast=[hero], referenced_cast=[outsider])
    p_empty = Panel(
        panel_id="p_empty", segment_id="s1", layer="present", purpose=Purpose.REACTION, shape=Shape.STANDARD,
        cast=[], visual="eyes widen in shock", letters=[Letter(kind=LetterKind.SPEECH, text="Hey", speaker_id="n:hero")],
    )
    p_over = Panel(
        panel_id="p_over", segment_id="s1", layer="present", purpose=Purpose.BEAT, shape=Shape.STANDARD,
        cast=[outsider], visual="Outsider walks into the hall",
    )
    p_inset = Panel(
        panel_id="p_inset", segment_id="s1", layer="imagined", purpose=Purpose.REFERENCED_INSET, shape=Shape.INSET,
        cast=[outsider], visual="portrait of Outsider",
    )
    sb = Storyboard(novel_id="n", chapter=1.0, segments=[seg], panels=[p_empty, p_over, p_inset])
    defects = audit_compiled_prompts(sb, {})
    assert any("p_empty: character/dialogue panel has empty cast" in d for d in defects)
    assert any("p_over: over-filled cast n:outsider" in d for d in defects)
    assert not any("p_inset" in d for d in defects)


def test_reference_and_lora_plumbing_honest_conditioned_flag(tmp_path):
    from echotales.pipeline.pages.storyboard_art import StubZImageWorker, draw_storyboard
    from echotales.pipeline.storyboard.schema import (
        CastMember,
        Panel,
        Purpose,
        Segment,
        Shape,
        Storyboard,
    )

    ref_img = tmp_path / "ref_hero.png"
    ref_img.write_bytes(b"\x89PNG\r\n\x1a\nfakeref")
    lora_file = tmp_path / "hero_body2.safetensors"
    lora_file.write_bytes(b"safetensors_stub")

    hero_uncond = CastMember(entity_id="n:hero", name="Hero", persona_id="n:hero:body1")
    hero_lora = CastMember(entity_id="n:hero", name="Hero", persona_id="n:hero:body2")
    seg = Segment(segment_id="s1", chapter=1.0, block_from=0, block_to=5, layer="present", place="hall", present_cast=[hero_uncond])
    p1 = Panel(panel_id="p1", segment_id="s1", layer="present", purpose=Purpose.BEAT, shape=Shape.STANDARD, cast=[hero_uncond], visual="Hero enters")
    p2 = Panel(panel_id="p2", segment_id="s1", layer="present", purpose=Purpose.BEAT, shape=Shape.STANDARD, cast=[hero_lora], visual="Young Hero enters")
    sb = Storyboard(novel_id="n", chapter=1.0, segments=[seg], panels=[p1, p2])

    seen_reqs = []

    class RecordingStub(StubZImageWorker):
        def generate_many(self, requests, sections_list, *, greyscale: bool = False):
            seen_reqs.extend(requests)
            return super().generate_many(requests, sections_list, greyscale=greyscale)

    compiled_route.set_worker("z-image-turbo", RecordingStub())
    try:
        draw_storyboard(
            sb, tmp_path / "art", {},
            ref_paths={"n:hero:present": ref_img},
            lora_paths={"n:hero@n:hero:body2": lora_file},
            use_loras=True,
        )
    finally:
        compiled_route.set_worker("z-image-turbo", None)

    assert len(seen_reqs) == 2
    assert len(seen_reqs[0].reference_images_b64) == 1
    assert seen_reqs[0].lora_adapters == []
    assert seen_reqs[1].lora_adapters and seen_reqs[1].lora_adapters[0][1] == str(lora_file)
    manifest = json.loads((tmp_path / "art" / "render_manifest.json").read_text())
    assert manifest["p1"]["conditioned"] is False
    assert manifest["p2"]["conditioned"] is True
    assert "lora:" in manifest["p2"]["conditioning_source"]


def test_phase1_void_gate_bubble_cap_and_youth_style(tmp_path):
    from echotales.pipeline.pages.storyboard_render import (
        choose_cuts,
        find_empty_voids,
        render_storyboard_webtoon,
    )
    from echotales.pipeline.pages.storyboard_style import StyleTable
    from echotales.pipeline.persona.genre import style_lead
    from echotales.pipeline.storyboard.critic import enforce_bubble_word_limit
    from echotales.pipeline.storyboard.schema import (
        Letter,
        LetterKind,
        Panel,
        Purpose,
        Segment,
        Shape,
        Storyboard,
    )
    from PIL import Image

    assert "adult proportions" not in style_lead("reverend-insanity", young=True)
    assert "youthful teen proportions" in style_lead("reverend-insanity", young=True)

    long_speech = " ".join(["word"] * 42) + ". Another sentence to push well past twenty five words easily!"
    fixed = enforce_bubble_word_limit(
        [
            Letter(kind=LetterKind.TIME_PLACE, text="ANCESTRAL HALL,"),
            Letter(kind=LetterKind.THOUGHT, text="Fang Yuan sighed inward as he watched the rain."),
            Letter(kind=LetterKind.SPEECH, text=long_speech),
        ],
        cast_names=("Fang Yuan",),
    )
    assert fixed[0].text == "ANCESTRAL HALL"
    assert fixed[1].kind is LetterKind.NARRATION
    assert all(len(lt.text.split()) <= 25 for lt in fixed if lt.kind is LetterKind.SPEECH)

    # Empty TEXT_ONLY card should be dropped cleanly, leaving zero >=300px empty voids
    seg = Segment(segment_id="s1", chapter=1.0, block_from=0, block_to=3, layer="present", place="cliff")
    empty_card = Panel(panel_id="p_empty_card", segment_id="s1", layer="present", purpose=Purpose.COLD_OPEN, shape=Shape.TEXT_ONLY, letters=[])
    p1 = Panel(panel_id="p1", segment_id="s1", layer="present", purpose=Purpose.BEAT, shape=Shape.STANDARD, visual="Hero on cliff")
    p2 = Panel(panel_id="p2", segment_id="s1", layer="present", purpose=Purpose.BEAT, shape=Shape.STANDARD, visual="Hero laughs")
    for pid in ("p1", "p2"):
        # Textured synthetic art so void variance gate only fires on flat dead empty bands
        im = Image.effect_noise((600, 500), 30.0).convert("RGB")
        im.save(tmp_path / f"{pid}.png")
    slices = render_storyboard_webtoon(
        Storyboard(novel_id="reverend-insanity", chapter=1.0, segments=[seg], panels=[empty_card, p1, p2]),
        {"p1": tmp_path / "p1.png", "p2": tmp_path / "p2.png"},
        tmp_path / "out",
        StyleTable(width=500),
    )
    voids = find_empty_voids([(sp.name, Image.open(sp)) for sp in slices])
    assert voids == []
    # Panel interior cut protection
    cuts = choose_cuts(2000, [], [(550, 620), (1250, 1320)], StyleTable(width=500), panel_rects=[(50, 550), (620, 1250), (1320, 1950)])
    for c in cuts:
        assert not (60 < c < 540 or 630 < c < 1240 or 1330 < c < 1940)


def test_point0_cache_key_invalidates_and_tracks_reused_vs_rerendered(tmp_path):
    from echotales.pipeline.pages.storyboard_art import StubZImageWorker, draw_storyboard
    from echotales.pipeline.storyboard.schema import (
        CastMember,
        Panel,
        Purpose,
        Segment,
        Shape,
        Storyboard,
    )

    hero = CastMember(entity_id="n:hero", name="Hero", persona_id="n:hero:body1")
    seg = Segment(segment_id="s1", chapter=1.0, block_from=0, block_to=5, layer="present", place="hall", present_cast=[hero])
    p1 = Panel(panel_id="p1", segment_id="s1", layer="present", purpose=Purpose.BEAT, shape=Shape.STANDARD, cast=[hero], visual="Hero stands")
    sb = Storyboard(novel_id="n", chapter=1.0, segments=[seg], panels=[p1])

    calls = 0

    class CountingStub(StubZImageWorker):
        def generate_many(self, requests, sections_list, *, greyscale: bool = False):
            nonlocal calls
            calls += len(requests)
            return super().generate_many(requests, sections_list, greyscale=greyscale)

    art_dir = tmp_path / "art"
    compiled_route.set_worker("z-image-turbo", CountingStub())
    try:
        r1 = draw_storyboard(sb, art_dir, {}, use_cache=True)
        assert r1.rerendered == 1 and r1.reused == 0 and calls == 1

        # Exact same prompt/model/seed/loras -> cache hit
        r2 = draw_storyboard(sb, art_dir, {}, use_cache=True)
        assert r2.rerendered == 0 and r2.reused == 1 and calls == 1

        # Changing prompt must invalidate cache key and force fresh render
        sb.panels[0].visual = "Hero sits by the window"
        r3 = draw_storyboard(sb, art_dir, {}, use_cache=True)
        assert r3.rerendered == 1 and r3.reused == 0 and calls == 2

        # Changing LoRA file bytes/mtime must invalidate cache key too
        lf = tmp_path / "hero_body1.safetensors"
        lf.write_bytes(b"v1")
        r4 = draw_storyboard(sb, art_dir, {}, lora_paths={"n:hero@n:hero:body1": lf}, use_cache=True, use_loras=True)
        assert r4.rerendered == 1 and r4.reused == 0 and calls == 3
    finally:
        compiled_route.set_worker("z-image-turbo", None)
    manifest = json.loads((art_dir / "render_manifest.json").read_text())
    assert manifest["_summary"]["panels_rerendered"] == 1
    assert manifest["_summary"]["panels_reused_from_cache"] == 0
