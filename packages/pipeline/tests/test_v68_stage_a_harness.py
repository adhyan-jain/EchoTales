"""Stage A tests: default-OFF baseline flags, sentinel evaluator, non-vacuous gates, and sentinel-only rendering."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import yaml
from echotales.core.store import Store
from echotales.pipeline.config import Settings, get_settings
from echotales.pipeline.eval.sentinel_eval import evaluate_sentinel_run
from echotales.pipeline.pages.face_eval import FaceCropResult
from echotales.pipeline.pages.storyboard_art import (
    StubZImageWorker,
    draw_storyboard,
    resolve_panel_cast_assets,
)
from echotales.pipeline.pages.storyboard_render import render_storyboard_webtoon
from echotales.pipeline.render import compiled_route
from echotales.pipeline.storyboard.critic import deterministic_critic_pass
from echotales.pipeline.storyboard.director import _detect_scenes
from echotales.pipeline.storyboard.inputs import ChapterInput, Line, RosterEntry, Scene
from echotales.pipeline.storyboard.qa_audits import apply_minor_cast_and_ledger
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
from echotales.pipeline.storyboard.story_grounding import (
    LedgerCharacterCondition,
    LSceneStateLedger,
    LSpeakerTag,
)
from echotales.pipeline.storyboard.validators import Report, WPanel, repair, repair_v2
from PIL import Image


def _synthetic_scene_and_input() -> tuple[Segment, ChapterInput]:
    seg = Segment(
        segment_id="s0",
        chapter=1.0,
        layer=Layer.PRESENT,
        place="Harbor Pier",
        block_from=0,
        block_to=3,
        present_cast=[CastMember(entity_id="n:lead", name="Kaelen", look="short dark hair, grey wool coat")],
    )
    inp = ChapterInput(
        novel_id="syn_novel",
        chapter=1.0,
        blocks={
            0: '"Who goes there?" a dockhand shouted into the fog.',
            1: "The village pavilion stood silent beside the bamboo grove in the rain.",
            2: "Harbor Pier",
        },
        lines=[
            Line(id="l0", block=0, kind="speech", text="Who goes there?", speaker_id=None, span_id="sp0"),
            Line(id="l1", block=1, kind="narration", text="The village pavilion stood silent beside the bamboo grove in the rain.", speaker_id=None, span_id="sp1"),
        ],
        scenes=[Scene(block_from=0, block_to=2, layer=Layer.PRESENT, place="", present_ids=["n:lead"])],
        roster=[RosterEntry(entity_id="n:lead", name="Kaelen", look="short dark hair, grey wool coat")],
    )
    return seg, inp


def test_stage_a_feature_flags_default_off() -> None:
    cfg = Settings()
    assert cfg.storyboard_forward_cast_completion is False
    assert cfg.storyboard_ledger_attire_injection is False
    assert cfg.storyboard_location_hint_keywords is False
    assert cfg.render_use_untrusted_loras is False


def test_default_off_stops_cast_guessing_attire_leak_hints_and_loras(tmp_path: Path, monkeypatch) -> None:
    seg, inp = _synthetic_scene_and_input()
    # 1. Location hint keyword list stays OFF when sc.place is empty
    class _EmptySceneClient:
        def complete(self, *a, **kw):
            from types import SimpleNamespace

            from echotales.pipeline.storyboard.plan_schema import LSceneList

            return SimpleNamespace(value=LSceneList(scenes=[]), latency_ms=0, prompt_tokens=0, completion_tokens=0)

    segs_detected = _detect_scenes(_EmptySceneClient(), inp, Report())
    assert segs_detected[0].place == ""

    # 2. Forward cast completion OFF: unresolved speaker never guesses present_cast[0]
    p_unknown = Panel(
        panel_id="p_unk",
        segment_id="s0",
        layer=Layer.PRESENT,
        purpose=Purpose.DIALOGUE,
        shape=Shape.STANDARD,
        shot=Shot.MEDIUM,
        cast=[],
        source_blocks=[0],
        letters=[Letter(kind=LetterKind.SPEECH, text="Who goes there?")],
    )
    rep = Report()
    out_wps = repair([WPanel(p_unknown)], [seg], inp, set(), rep)
    assert out_wps[0].panel.cast[0].entity_id.startswith("unresolved:")
    assert out_wps[0].panel.cast[0].entity_id != "n:lead"

    out_v2 = repair_v2([WPanel(p_unknown.model_copy(update={"cast": []}))], [seg], inp, {}, None, Report())
    dlg_p = next(w.panel for w in out_v2 if w.panel.panel_id == "p_unk")
    assert dlg_p.cast[0].entity_id.startswith("unresolved:")
    assert dlg_p.cast[0].entity_id != "n:lead"

    critic_out = deterministic_critic_pass(
        [WPanel(p_unknown.model_copy(update={"cast": []}))],
        [seg],
        inp,
        Report(),
    )
    assert critic_out[0].panel.cast[0].entity_id.startswith("unresolved:")

    # 3. Ledger attire injection OFF: lead's green cloak does NOT leak onto crowd or panel look
    st = Store(str(tmp_path / "syn.db"))
    st.add_novel("syn_novel", "Synthetic Novel", "s.epub", "mystery")
    wp_crowd = WPanel(
        Panel(
            panel_id="p_c",
            segment_id="s0",
            layer=Layer.PRESENT,
            purpose=Purpose.DIALOGUE,
            shape=Shape.STANDARD,
            shot=Shot.MEDIUM,
            cast=[CastMember(entity_id="crowd:1", name="Dockhand", invented=True, look="weathered dockworker")],
            source_blocks=[0],
            letters=[Letter(kind=LetterKind.SPEECH, text="Who goes there?")],
            visual="Dockhand shouts",
        )
    )
    wp_lead = WPanel(
        Panel(
            panel_id="p_l",
            segment_id="s0",
            layer=Layer.PRESENT,
            purpose=Purpose.HERO,
            shape=Shape.STANDARD,
            shot=Shot.MEDIUM,
            cast=[CastMember(entity_id="n:lead", name="Kaelen", look="short hair")],
            source_blocks=[1],
            visual="Kaelen stands still",
        )
    )
    ledger = LSceneStateLedger(
        segment_id="s0",
        characters=[
            LedgerCharacterCondition(
                character="Kaelen",
                entity_id="n:lead",
                age_band="elder",
                clothing="crimson ceremonial silk cloak",
                posture="kneeling in prayer",
            )
        ],
    )
    sp_tags = {"sp0": LSpeakerTag(ref="sp0", speaker_label="Dockhand", gender="male", emotion="angry", is_crowd=True)}
    apply_minor_cast_and_ledger([wp_crowd, wp_lead], [seg], st, inp, {"s0": ledger}, sp_tags)
    st.close()
    assert "crimson ceremonial silk cloak" not in wp_crowd.panel.cast[0].look.lower()
    assert "crimson ceremonial silk cloak" not in wp_lead.panel.cast[0].look.lower()
    assert "elder" not in wp_lead.panel.cast[0].look.lower()

    # 4. Untrusted LoRAs OFF by default in resolve_panel_cast_assets + draw_storyboard
    fake_lora = tmp_path / "n_lead_body1.safetensors"
    fake_lora.write_bytes(b"stub-lora")
    _refs, loras = resolve_panel_cast_assets(wp_lead.panel, seg, lora_paths={"n:lead": fake_lora, "__style__": fake_lora})
    assert loras == []

    monkeypatch.setattr(compiled_route, "worker_for", lambda _k: StubZImageWorker())
    sb = Storyboard(novel_id="syn_novel", chapter=1.0, segments=[seg], panels=[wp_lead.panel])
    draw_storyboard(sb, tmp_path / "art", lora_paths={"n:lead": fake_lora, "__style__": fake_lora})
    manifest = json.loads((tmp_path / "art" / "render_manifest.json").read_text())
    assert manifest["p_l"]["lora_adapters"] == []
    assert manifest["p_l"]["conditioned"] is False
    assert get_settings().render_use_untrusted_loras is False


def test_sentinel_eval_identity_occlusion_cards_and_non_vacuous(tmp_path: Path, monkeypatch) -> None:
    seg = Segment(
        segment_id="s0",
        chapter=1.0,
        layer=Layer.PRESENT,
        place="Harbor Pier",
        block_from=0,
        block_to=3,
        present_cast=[CastMember(entity_id="n:lead", name="Kaelen", persona_id="n:lead:body1")],
    )
    p_card = Panel(
        panel_id="p_card",
        segment_id="s0",
        layer=Layer.PRESENT,
        purpose=Purpose.TIME_PLACE_CARD,
        shape=Shape.TEXT_ONLY,
        shot=Shot.WIDE,
        letters=[Letter(kind=LetterKind.TIME_PLACE, text="HARBOR PIER")],
        source_blocks=[0],
    )
    p_hero = Panel(
        panel_id="p_hero",
        segment_id="s0",
        layer=Layer.PRESENT,
        purpose=Purpose.HERO,
        shape=Shape.STANDARD,
        shot=Shot.MEDIUM_CLOSE,
        cast=[CastMember(entity_id="n:lead", name="Kaelen", persona_id="n:lead:body1")],
        visual="Kaelen standing in the fog",
        letters=[Letter(kind=LetterKind.SPEECH, text="Watch the tide.")],
        source_blocks=[1],
    )
    p_crowd = Panel(
        panel_id="p_crowd",
        segment_id="s0",
        layer=Layer.PRESENT,
        purpose=Purpose.DIALOGUE,
        shape=Shape.STANDARD,
        shot=Shot.MEDIUM,
        cast=[CastMember(entity_id="crowd:watch", name="Watchman", invented=True)],
        visual="Watchman shouts on deck",
        letters=[Letter(kind=LetterKind.SPEECH, text="Raise the lantern!")],
        source_blocks=[2],
    )
    sb = Storyboard(novel_id="syn_novel", chapter=1.0, segments=[seg], panels=[p_card, p_hero, p_crowd])

    # Sentinel-only filtering draws ONLY selected panels
    monkeypatch.setattr(compiled_route, "worker_for", lambda _k: StubZImageWorker())
    run_dir = tmp_path / "run_new"
    drawn_subset = draw_storyboard(sb, run_dir / "art", panel_ids={"p_hero"})
    assert set(drawn_subset.images.keys()) == {"p_hero"}
    # Draw full for evaluation test
    drawn_all = draw_storyboard(sb, run_dir / "art")
    assert set(drawn_all.images.keys()) == {"p_hero", "p_crowd"}
    render_storyboard_webtoon(sb, drawn_all.images, run_dir)
    layout = json.loads((run_dir / "layout.json").read_text())
    assert "panels" in layout and len(layout["panels"]) == 3
    (run_dir / "storyboard_ch1.json").write_text(sb.model_dump_json(indent=1))

    # Create non-void textured images + synthetic refs
    for pid, seed in [("p_hero", 1), ("p_crowd", 2)]:
        arr = np.random.default_rng(seed).integers(30, 220, (512, 512, 3), dtype=np.uint8)
        Image.fromarray(arr).save(run_dir / "art" / f"{pid}.png")

    ref_lead = tmp_path / "ref_lead.png"
    ref_other = tmp_path / "ref_other.png"
    Image.new("RGB", (128, 128), (10, 80, 140)).save(ref_lead)
    Image.new("RGB", (128, 128), (180, 40, 40)).save(ref_other)

    spec_path = tmp_path / "syn_spec.yaml"
    spec_path.write_text(
        yaml.safe_dump({
            "novel_id": "syn_novel",
            "chapter": 1,
            "threshold_youden": 0.825,
            "locations_allowed": ["Harbor Pier"],
            "forbidden_card_substrings": ["INDOOR HALL"],
            "sentinels": [
                {
                    "id": "s1_hero",
                    "title": "Hero",
                    "block_range": [1, 1],
                    "purpose_hint": ["hero"],
                    "expected_cast": [{"entity_id": "n:lead", "epoch": "body1"}],
                    "forbidden_cast": [{"entity_id": "n:other", "epoch": "body1"}],
                    "expected_age_band": "young_adult",
                    "face_check": True,
                },
                {
                    "id": "s2_crowd",
                    "title": "Crowd",
                    "block_range": [2, 2],
                    "purpose_hint": ["dialogue"],
                    "expected_cast": [{"entity_id": "crowd:watch", "epoch": "present"}],
                    "forbidden_cast": [{"entity_id": "n:lead", "epoch": "body1"}],
                    "face_check": True,
                },
            ],
        }),
        encoding="utf-8",
    )

    def fake_detect(img_p):
        with Image.open(img_p) as im:
            c = im.convert("RGB")
            crop = c.crop((16, 16, min(112, c.width), min(112, c.height)))
        return [FaceCropResult(crop, True, 0.95, (180, 320, 320, 480), (190, 330, 310, 470))]

    def fake_embed(crop: Image.Image):
        arr = np.asarray(crop, dtype=np.float32)
        return arr.mean(axis=(0, 1))

    # Lead image yields blue-ish mean matching ref_lead; crowd image matches ref_other
    Image.new("RGB", (512, 512), (10, 80, 140)).save(run_dir / "art" / "p_hero.png")
    # Put faint texture so dead_void doesn't trip on constant color
    arr_h = np.full((512, 512, 3), [10, 80, 140], dtype=np.uint8)
    arr_h[::4, ::4] = [30, 110, 170]
    Image.fromarray(arr_h).save(run_dir / "art" / "p_hero.png")
    arr_c = np.full((512, 512, 3), [180, 40, 40], dtype=np.uint8)
    arr_c[::4, ::4] = [200, 60, 60]
    Image.fromarray(arr_c).save(run_dir / "art" / "p_crowd.png")

    def fake_sim(a, b):
        dist = float(np.linalg.norm(a - b))
        return max(0.0, 1.0 - dist / 200.0)

    cal_path = tmp_path / "cal.json"
    cal_path.write_text(json.dumps({"enabled_categories": ["wrong_gender", "prop_error", "dead_void"]}))

    rep_ok = evaluate_sentinel_run(
        spec_path,
        run_dir=run_dir,
        out_dir=tmp_path / "eval_ok",
        run_label="syn_test",
        explicit_refs={"n:lead:body1": ref_lead, "n:other:body1": ref_other},
        vlm_calibration_path=cal_path,
        detect_faces_fn=fake_detect,
        embed_fn=fake_embed,
        sim_fn=fake_sim,
    )
    assert rep_ok["metrics"]["identity_passed"] == 2
    assert rep_ok["metrics"]["cards_status"] == "PASS"
    assert rep_ok["metrics"]["occlusion_status"] == "PASS"
    assert Path(rep_ok["artifacts"]["sentinel_sheet"]).exists()
    # Uncalibrated apparent_age stays explicitly UNVERIFIED
    assert rep_ok["sentinels"][0]["vlm_checks"]["checks"]["apparent_age"].startswith("UNVERIFIED")
    assert rep_ok["overall_gate_passed"] is True

    # Non-vacuous check: 0 cards -> FAIL
    sb_no_cards = Storyboard(novel_id="syn_novel", chapter=1.0, segments=[seg], panels=[p_hero, p_crowd])
    (run_dir / "storyboard_ch1.json").write_text(sb_no_cards.model_dump_json(indent=1))
    rep_vac = evaluate_sentinel_run(
        spec_path,
        run_dir=run_dir,
        out_dir=tmp_path / "eval_vac",
        explicit_refs={"n:lead:body1": ref_lead, "n:other:body1": ref_other},
        vlm_calibration_path=cal_path,
        detect_faces_fn=fake_detect,
        embed_fn=fake_embed,
        sim_fn=fake_sim,
    )
    assert rep_vac["cards"]["vacuous"] is True
    assert rep_vac["metrics"]["cards_status"] == "FAIL"
    assert rep_vac["overall_gate_passed"] is False

    # Forbidden pipeline hint string on TIME_PLACE_CARD -> FAIL
    p_bad_card = Panel(
        panel_id="p_card_bad",
        segment_id="s0",
        layer=Layer.PRESENT,
        purpose=Purpose.TIME_PLACE_CARD,
        shape=Shape.TEXT_ONLY,
        shot=Shot.WIDE,
        letters=[Letter(kind=LetterKind.TIME_PLACE, text="INDOOR HALL OR VILLAGE QUARTERS, NIGHT RAIN")],
        source_blocks=[0],
    )
    sb_bad_card = Storyboard(novel_id="syn_novel", chapter=1.0, segments=[seg], panels=[p_bad_card, p_hero, p_crowd])
    (run_dir / "storyboard_ch1.json").write_text(sb_bad_card.model_dump_json(indent=1))
    rep_bad_card = evaluate_sentinel_run(
        spec_path,
        run_dir=run_dir,
        out_dir=tmp_path / "eval_bad_card",
        explicit_refs={"n:lead:body1": ref_lead, "n:other:body1": ref_other},
        vlm_calibration_path=cal_path,
        detect_faces_fn=fake_detect,
        embed_fn=fake_embed,
        sim_fn=fake_sim,
    )
    assert rep_bad_card["metrics"]["cards_status"] == "FAIL"

    # Occluded face eyes/mouth -> FAIL
    layout_occ = json.loads((run_dir / "layout.json").read_text())
    p_hero_rect = next(p["rect"] for p in layout_occ["panels"] if p["panel_id"] == "p_hero")
    layout_occ["letters"] = [
        {"panel_id": "p_hero", "kind": "speech", "box": p_hero_rect, "tail_tip": None, "font_px": 24},
    ]
    (run_dir / "layout.json").write_text(json.dumps(layout_occ))
    (run_dir / "storyboard_ch1.json").write_text(sb.model_dump_json(indent=1))
    rep_occ = evaluate_sentinel_run(
        spec_path,
        run_dir=run_dir,
        out_dir=tmp_path / "eval_occ",
        explicit_refs={"n:lead:body1": ref_lead, "n:other:body1": ref_other},
        vlm_calibration_path=cal_path,
        detect_faces_fn=fake_detect,
        embed_fn=fake_embed,
        sim_fn=fake_sim,
    )
    assert rep_occ["metrics"]["occlusion_failed"] >= 1
    assert rep_occ["metrics"]["occlusion_status"] == "FAIL"


def test_gold_sentinel_yaml_files_parse_cleanly() -> None:
    for fname, min_count in [("ri_ch1.yaml", 14), ("lotm_ch1.yaml", 7)]:
        p = Path("data/gold/sentinels") / fname
        assert p.exists(), f"Missing {p}"
        data = yaml.safe_load(p.read_text(encoding="utf-8"))
        assert len(data["sentinels"]) >= min_count
        assert data["locations_allowed"]
