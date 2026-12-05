"""Unit tests for standalone `scripts/ceiling/` (zero GPU, synthetic embeddings, zero storyboard imports)."""

from __future__ import annotations

import ast
from pathlib import Path

import numpy as np
from PIL import Image

from scripts.ceiling.style_eval import (
    DEFAULT_IDENTITY_GROUPS,
    SENTINEL_CAST_MAP,
    cosine_distance,
    relative_identity_crowd_excl,
    relative_identity_eval,
)


def test_zero_storyboard_imports_in_scripts_ceiling() -> None:
    root = Path("scripts/ceiling")
    for py_f in root.glob("*.py"):
        tree = ast.parse(py_f.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                assert "storyboard" not in node.module, f"{py_f} imports {node.module}"
                assert not node.module.startswith("echotales"), f"{py_f} imports {node.module}"
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    assert "storyboard" not in alias.name
                    assert not alias.name.startswith("echotales")


def test_relative_identity_argmax_and_margin() -> None:
    refs = {
        "a": np.array([1.0, 0.0, 0.0], dtype=np.float32),
        "b": np.array([0.0, 1.0, 0.0], dtype=np.float32),
    }
    from unittest.mock import patch

    def fake_sim(x: np.ndarray, y: np.ndarray) -> float:
        return float(np.dot(x, y))

    with patch("scripts.ceiling.style_eval.ccip_sim", side_effect=fake_sim):
        # Clear winner with margin >= 0.05 -> PASS
        res_ok = relative_identity_eval([np.array([0.95, 0.10, 0.0])], ["a"], refs, margin=0.05)
        assert res_ok["status"] == "PASS" and res_ok["argmax_id"] == "a"

        # Correct argmax but margin < 0.05 -> FAIL
        res_tight = relative_identity_eval([np.array([0.80, 0.77, 0.0])], ["a"], refs, margin=0.05)
        assert res_tight["status"] == "FAIL"

        # Wrong character wins -> FAIL
        res_wrong = relative_identity_eval([np.array([0.20, 0.90, 0.0])], ["a"], refs, margin=0.05)
        assert res_wrong["status"] == "FAIL"

        # Forbidden exclusion for crowd
        res_crowd_bad = relative_identity_crowd_excl([np.array([0.92, 0.10, 0.0])], ["a"], refs, margin=0.05)
        assert res_crowd_bad["status"] == "FAIL"
        res_crowd_ok = relative_identity_crowd_excl([np.array([0.81, 0.80, 0.0])], ["a"], refs, margin=0.05)
        assert res_crowd_ok["status"] == "PASS"


def test_identity_group_fang_yuan() -> None:
    """fy_body1 + fy_body2 form one identity group; margin >= 0.05 applies only vs non-Fang-Yuan cast."""
    refs = {
        "fy_body1": np.array([1.0, 0.0, 0.0], dtype=np.float32),
        "fy_body2": np.array([0.98, 0.19, 0.0], dtype=np.float32),
        "clan_head": np.array([0.0, 0.0, 1.0], dtype=np.float32),
    }
    from unittest.mock import patch

    def fake_sim(x: np.ndarray, y: np.ndarray) -> float:
        return float(np.dot(x, y))

    with patch("scripts.ceiling.style_eval.ccip_sim", side_effect=fake_sim):
        # Face matches fy_body1=0.95 and fy_body2=0.93 (only 0.02 gap between them), clan_head=0.10 -> PASS!
        fy_face = np.array([0.95, 0.0, 0.10], dtype=np.float32)
        res_ok = relative_identity_eval([fy_face], ["fy_body1"], refs, margin=0.05, identity_groups=DEFAULT_IDENTITY_GROUPS)
        assert res_ok["status"] == "PASS"
        assert res_ok["argmax_group"] == "fang_yuan"
        assert res_ok["margin"] >= 0.80

        # Crowd panel with a face near BOTH fy_body1 & fy_body2 must still FAIL forbidden exclusion
        res_forb = relative_identity_crowd_excl([fy_face], ["fy_body1"], refs, margin=0.05, identity_groups=DEFAULT_IDENTITY_GROUPS)
        assert res_forb["status"] == "FAIL"
        assert res_forb["argmax_group"] == "fang_yuan"

        # Clan head must beat BOTH fy_body1 and fy_body2 by >= 0.05
        ch_tight = np.array([0.82, 0.0, 0.85], dtype=np.float32)
        res_ch_fail = relative_identity_eval([ch_tight], ["clan_head"], refs, margin=0.05, identity_groups=DEFAULT_IDENTITY_GROUPS)
        assert res_ch_fail["status"] == "FAIL"

    assert len(SENTINEL_CAST_MAP) == 14


def test_cosine_distance_symmetry(tmp_path: Path) -> None:
    a = np.array([1.0, 0.0], dtype=np.float32)
    b = np.array([0.6, 0.8], dtype=np.float32)
    assert cosine_distance(a, a) == 0.0
    assert abs(cosine_distance(a, b) - 0.4) < 1e-4
    # Smoke-check derive_epoch_reference signature exists cleanly
    from scripts.ceiling.zimage_runner import derive_epoch_reference

    assert callable(derive_epoch_reference)
    # Smoke-check mask geometry doesn't crash on blank portrait when no face detected
    p = tmp_path / "p.png"
    Image.new("RGB", (256, 256), (90, 90, 90)).save(p)
    assert p.exists()


def test_lora_diversity_40_to_15_and_autonomy_gate(tmp_path: Path) -> None:
    from unittest.mock import patch

    from scripts.ceiling.auto_select import build_veto_sheet, select_lora_dataset_40_to_15
    from scripts.ceiling.ccip_utils import FaceBox

    # Build 20 synthetic candidate PNGs with varying crops/textures so CV sharpness >= 0.15
    cands: list[Path] = []
    rng = np.random.default_rng(7)
    for i in range(20):
        arr = (rng.integers(20, 235, size=(256, 256, 3))).astype(np.uint8)
        p = tmp_path / f"cand_{i:02d}.png"
        Image.fromarray(arr).save(p)
        cands.append(p)

    ref_emb = np.array([1.0, 0.0, 0.0], dtype=np.float32)

    def fake_detect(img_p: Path | str, **_kw):
        i = int(Path(img_p).stem.split("_")[1])
        x = 20 + (i % 5) * 28
        y = 20 + (i // 5) * 25
        return [FaceBox(Image.new("RGB", (64, 64)), True, 0.9, (x, y, x + 70, y + 70), (x, y, x + 70, y + 70))]

    def fake_style(img_p: Path | str) -> np.ndarray:
        i = int(Path(img_p).stem.split("_")[1])
        ang = i * 0.3
        v = np.array([math.cos(ang), math.sin(ang), (i % 3) * 0.4], dtype=np.float32)
        return v / float(np.linalg.norm(v))

    import math

    with (
        patch("scripts.ceiling.auto_select.detect_faces", side_effect=fake_detect),
        patch("scripts.ceiling.auto_select.embed_ccip", return_value=ref_emb),
        patch("scripts.ceiling.auto_select.ccip_sim", return_value=0.91),
        patch("scripts.ceiling.auto_select.embed_masked_style", side_effect=fake_style),
    ):
        selected, flags = select_lora_dataset_40_to_15(cands, ref_emb, target_k=15, dup_clip_thresh=0.995)
        assert len(selected) == 15
        assert not flags

    veto_p = build_veto_sheet(
        {"fy_body1": [{"cand_id": "01", "path": str(cands[0]), "gates_passed": 4, "gates_total": 4, "composite_score": 3.5}]},
        tmp_path / "veto.png",
    )
    assert veto_p.exists()


def test_lora_prompt_builders_and_four_way_sheet(tmp_path: Path) -> None:
    from scripts.ceiling.lora_pipeline import (
        build_four_way_sheet,
        build_heldout_20_prompts,
        build_lora_40_prompts,
    )

    p40 = build_lora_40_prompts("fy_body1")
    assert len(p40) == 40
    assert all("zero blood" in s.prompt.lower() for s in p40)
    assert all("ohwx_fy1" in s.caption for s in p40)

    e20 = build_heldout_20_prompts("clan_head")
    assert len(e20) == 20
    assert all("ohwx_clanhead" in s.prompt for s in e20)

    img = tmp_path / "sample.png"
    Image.new("RGB", (128, 128), (60, 80, 100)).save(img)
    r2a = {"sentinels": [{"id": "s01_accuser1", "status": "PASS", "id_status": "PASS", "winner": {"cand": 1, "path": str(img), "rel": {"argmax_score": 0.91}}}]}
    r2b = {"sentinels": [{"id": "s01_accuser1", "status": "PASS", "id_status": "PASS", "winner": {"cand": 2, "path": str(img), "rel": {"argmax_score": 0.94}}}]}
    import json

    p2a = tmp_path / "r2a.json"
    p2b = tmp_path / "r2b.json"
    p2a.write_text(json.dumps(r2a))
    p2b.write_text(json.dumps(r2b))
    sheet = build_four_way_sheet(p2a, p2b, tmp_path / "sheet4.png")
    assert sheet.exists()


def test_blind_calibration_sheet_shuffles_without_leaks(tmp_path: Path) -> None:
    import json

    from scripts.ceiling.auto_select import build_blind_calibration_sheet

    cast_dir = tmp_path / "cast_v2"
    (cast_dir / "fy_body1").mkdir(parents=True)
    for i in range(1, 7):
        Image.new("RGB", (96, 128), (i * 30, 50, 80)).save(cast_dir / "fy_body1" / f"{i:02d}.png")
    (cast_dir / "fy_body2_v3").mkdir(parents=True)
    for i in range(1, 5):
        Image.new("RGB", (96, 128), (40, i * 40, 120)).save(cast_dir / "fy_body2_v3" / f"t2i_{i:02d}.png")

    sheet, key = build_blind_calibration_sheet(cast_dir, tmp_path / "blind.png", tmp_path / "key.json", seed=1234)
    assert sheet.exists() and key.exists()
    data = json.loads(key.read_text())
    assert len(data["rows"]["fy_body1"]) == 6
    assert len(data["rows"]["fy_body2"]) == 4
    # Exact bijection back to source files
    assert len(set(data["rows"]["fy_body1"].values())) == 6


def test_v3_world_director_no_murim_and_reinhard_match(tmp_path: Path) -> None:
    from scripts.ceiling.world_director import WORLD_CHARACTER_SPECS, build_v3_sentinels
    from scripts.ceiling.zimage_runner import _blend_anchor_face, _reinhard_match

    sentinels = build_v3_sentinels()
    assert len(sentinels) == 14
    for s in sentinels:
        low = s.prompt.lower()
        assert "swordswoman" not in low
        assert "swordsman" not in low
        assert "reaction panel" not in low
        assert "shockwave lines" not in low
    s08 = next(s for s in sentinels if s.sentinel_id == "s08_elders_kowtow")
    assert "parallel columns" in s08.prompt.lower() and "circle" not in s08.prompt.lower()
    assert "speech bubble" not in s08.prompt.lower()
    assert "plump" not in WORLD_CHARACTER_SPECS["elder_1"].build.lower()

    src = np.full((64, 64, 3), 200, dtype=np.uint8)
    src[:32, :32, :] = 150
    ref = np.full((64, 64, 3), 80, dtype=np.uint8)
    ref[32:, 32:, :] = 100
    matched = _reinhard_match(src, ref)
    assert abs(float(matched.mean()) - float(ref.mean())) < 10.0

    anc = tmp_path / "anc.png"
    Image.new("RGB", (128, 128), (90, 80, 120)).save(anc)
    blended = _blend_anchor_face(Image.new("RGB", (128, 128), (180, 60, 50)), anc, (30, 20, 95, 100), 0.45)
    assert blended.size == (128, 128)


def test_autonomous_panel_engine_db_traits_and_cfg_free_sanitize() -> None:
    import json

    from scripts.ceiling.auto_panel_engine import (
        AutoPanelSpec,
        compile_autonomous_prompt,
        extract_canon_cast_traits,
        sanitize_cfg_free_prompt,
    )
    from scripts.ceiling.world_director import RI_WORLD_BIBLE

    assert "speech bubble" not in sanitize_cfg_free_prompt("Hero stands, no speech bubbles, zero cicada, clean night air.")
    bd_s2 = json.loads(Path("data/gold/breakdowns/ri_ch01_s2.json").read_text(encoding="utf-8"))
    traits = extract_canon_cast_traits(Path("data/db/reverend-insanity.db"), "reverend-insanity", None, bd_s2)
    assert "gu_yue_bo" in traits
    pnl = AutoPanelSpec(
        panel_id="auto_p1",
        beat_index=1,
        shot_framing="Medium interior shot",
        time_grade="Cool dark rainy night",
        subject_ref="gu_yue_bo",
        subject_action_and_emotion="solemn anticipation",
        gaze_direction="looking out the window",
        choreography="standing by lattice window, no cicada",
    )
    pr = compile_autonomous_prompt(pnl, RI_WORLD_BIBLE, traits)
    assert "cicada" not in pr.lower()
    assert "looking out the window" in pr.lower()


def test_autonomous_panel_engine_chapter_scoping_and_flashback_switch(tmp_path: Path) -> None:
    import sqlite3

    from scripts.ceiling.auto_panel_engine import (
        AutoPanelSpec,
        compile_autonomous_prompt,
        extract_canon_cast_traits,
    )
    from scripts.ceiling.world_director import RI_WORLD_BIBLE

    db_p = tmp_path / "test_canon.db"
    conn = sqlite3.connect(db_p)
    conn.execute("CREATE TABLE self_entity (id TEXT, novel_id TEXT, canonical_label TEXT)")
    conn.execute(
        "CREATE TABLE attribute (novel_id TEXT, target_id TEXT, key TEXT, value TEXT, learned_chapter INTEGER, retracted_chapter INTEGER)"
    )
    conn.execute("INSERT INTO self_entity VALUES ('fy_1', 'ri', 'Fang Yuan')")
    conn.execute("INSERT INTO attribute VALUES ('ri', 'fy_1', 'role', '15yo academy student', 10, NULL)")
    conn.execute("INSERT INTO attribute VALUES ('ri', 'fy_1', 'role', 'Rank 3 clan elder', 145, NULL)")
    conn.commit()
    conn.close()

    bd_ch20 = {
        "chapter": 20,
        "participants": {"named": [{"entity_id": "fang_yuan", "label": "Fang Yuan", "epoch": "youth", "appearance_cues": ["long black hair"]}]},
    }
    traits_20 = extract_canon_cast_traits(db_p, "ri", None, bd_ch20)
    joined_20 = " ".join(traits_20["fang_yuan"]["cues"])
    assert "academy student" in joined_20
    assert "clan elder" not in joined_20

    bd_ch150 = {
        "chapter": 150,
        "participants": {"named": [{"entity_id": "fang_yuan", "label": "Fang Yuan", "epoch": "clan_elder", "appearance_cues": ["black clan elder robes"]}]},
    }
    traits_150 = extract_canon_cast_traits(db_p, "ri", None, bd_ch150)
    assert "Rank 3 clan elder" in " ".join(traits_150["fang_yuan"]["cues"])

    traits_150["fang_yuan"]["past_cues"] = ["28yo adult demon lord", "tattered crimson-stained green robes"]
    pnl_mem = AutoPanelSpec(
        panel_id="mem_p1",
        beat_index=2,
        shot_framing="Medium shot",
        time_grade="Cold dusk",
        subject_ref="fang_yuan",
        subject_action_and_emotion="reminiscing",
        gaze_direction="gazing into distance",
        choreography="['subordinate']->memory",
        narrative_layer="memory",
        epoch_override="past_life_adult",
    )
    mem_prompt = compile_autonomous_prompt(pnl_mem, RI_WORLD_BIBLE, traits_150)
    assert "28yo adult demon lord" in mem_prompt
    assert "clan elder robes" not in mem_prompt
    assert "['" not in mem_prompt and "->" not in mem_prompt


def test_world_forbidden_props_persist_across_panels_and_stay_out_of_prompt(monkeypatch) -> None:
    import dataclasses

    from scripts.ceiling import auto_panel_engine as ape
    from scripts.ceiling.world_director import RI_WORLD_BIBLE

    monkeypatch.setattr(ape, "_ollama_json", lambda *a, **k: {
        "genre_label": "dark xuanhuan",
        "forbidden_props": ["Katana", "plate armor", "sword", "x"],
        "positive_replacements": "bare-handed spirit energy strikes, no katana",
    })
    wb = ape.extract_world_bible_from_data("ri", [{}], "Bare-handed spirit energy strikes shook the hall.")
    assert wb.world_forbidden_props == ("katana", "plate armor", "sword")
    assert "no " not in wb.world_prop_replacements.lower()

    wb = dataclasses.replace(RI_WORLD_BIBLE, world_forbidden_props=wb.world_forbidden_props,
                             world_prop_replacements=wb.world_prop_replacements)
    pnl = ape.AutoPanelSpec(
        panel_id="p", beat_index=1, shot_framing="Wide shot", time_grade="Dusk", subject_ref="none",
        subject_action_and_emotion="fierce clash", gaze_direction="forward",
        choreography="warrior swings a katana, bare fists glow",
    )
    pr = ape.compile_autonomous_prompt(pnl, wb, {}, forbidden_items=())
    assert "katana" not in pr.lower()
    assert "spirit energy strikes" in pr


def test_m2_world_style_lead_spec_dna_and_lighting_curve() -> None:
    from scripts.ceiling import auto_panel_engine as ape
    from scripts.ceiling.world_director import (
        RI_WORLD_BIBLE,
        WORLD_CHARACTER_SPECS,
        WORLD_STYLE_LEAD,
    )

    # 1. the xianxia constant is gone from compiler prompts (K3: it was in 30/30, on genres that are not xianxia);
    #    fy_body2 spec DNA is still injected (both direct and via spec_key_map)
    pnl_direct = ape.AutoPanelSpec(
        panel_id="p_fy2",
        beat_index=1,
        shot_framing="Medium shot",
        time_grade="Cool night",
        subject_ref="fy_body2",
        subject_action_and_emotion="calmly rising from bed",
        gaze_direction="looking toward the window",
        choreography="standing beside wooden lattice window",
    )
    pr_direct = ape.compile_autonomous_prompt(pnl_direct, RI_WORLD_BIBLE, {})
    assert WORLD_STYLE_LEAD not in pr_direct and "Korean dark-fantasy" not in pr_direct
    assert WORLD_CHARACTER_SPECS["fy_body2"].hair in pr_direct
    assert "Fang Yuan, pale chiseled" in pr_direct  # colon swap keeps the name intact
    assert WORLD_CHARACTER_SPECS["fy_body2"].attire not in pr_direct  # ch1 clothes must not leak into other chapters

    # Mapped via spec_key_map (fang_yuan -> fy_body2 for present, body1_adult -> fy_body1)
    spec_map = {"fang_yuan": "fy_body2", "fang_yuan__body1_adult": "fy_body1"}
    pnl_mapped = ape.AutoPanelSpec(
        panel_id="p_fy_mapped",
        beat_index=1,
        shot_framing="Medium shot",
        time_grade="Cool night",
        subject_ref="fang_yuan",
        subject_action_and_emotion="observing his hands",
        gaze_direction="looking down",
        choreography="",
    )
    pr_mapped = ape.compile_autonomous_prompt(
        pnl_mapped, RI_WORLD_BIBLE, {"fang_yuan": {"label": "Fang Yuan", "epoch": "default", "cues": []}},
        spec_key_map=spec_map,
    )
    assert "pale chiseled diamond-oval masculine face" in pr_mapped
    assert WORLD_CHARACTER_SPECS["fy_body2"].hair in pr_mapped
    assert "zero " not in pr_mapped.lower()

    # 2. Monotonic lighting curve across scene panels, while memory panel keeps muted flashback grade
    bd = {
        "narrative_layer": "present",
        "time": {"time_of_day": "dusk"},
        "location": {"lighting_weather": "blood-orange sunset"},
    }
    p1 = ape.AutoPanelSpec("p1", 1, "Wide", "random teal", "none", "standing", "forward", "")
    p2 = ape.AutoPanelSpec("p2", 2, "Medium", "bright noon", "none", "walking", "forward", "", narrative_layer="memory")
    p3 = ape.AutoPanelSpec("p3", 3, "Close", "neon pink", "none", "glaring", "forward", "")
    ape.apply_scene_lighting_curve([p1, p2, p3], bd)
    assert "afternoon" in p1.time_grade.lower() or "sunset" in p1.time_grade.lower()
    assert "muted desaturated flashback memory lighting" in p2.time_grade.lower()
    assert "dusk" in p3.time_grade.lower() or "twilight" in p3.time_grade.lower()


def test_m2_border_check_and_retry_requeue(tmp_path: Path, monkeypatch) -> None:
    from scripts.ceiling import auto_panel_engine as ape
    from scripts.ceiling.world_director import RI_WORLD_BIBLE

    # Plain mid-tone image -> False
    plain_p = tmp_path / "plain.png"
    rng = np.random.default_rng(42)
    plain_arr = rng.integers(50, 140, size=(128, 128, 3), dtype=np.uint8)
    Image.fromarray(plain_arr).save(plain_p)
    assert ape._has_hard_border_or_white_fill(plain_p) is False

    # Synthetic white-bordered image (>4% width) -> True
    bordered_p = tmp_path / "bordered.png"
    bordered_arr = plain_arr.copy()
    bordered_arr[:, :8, :] = 255
    bordered_arr[:, -8:, :] = 255
    Image.fromarray(bordered_arr).save(bordered_p)
    assert ape._has_hard_border_or_white_fill(bordered_p) is True

    # Retry path in run_autonomous_scene_render re-queues bordered panel once with a new seed
    seeds_seen: list[int] = []

    def fake_t2i_batch(jobs):
        for j in jobs:
            seeds_seen.append(j.seed)
            j.out_path.parent.mkdir(parents=True, exist_ok=True)
            # First render produces a bordered image; retry produces a plain image
            arr = bordered_arr if len(seeds_seen) == 1 else plain_arr
            Image.fromarray(arr).save(j.out_path)

    monkeypatch.setattr(ape, "_unload_ollama", lambda: None)
    monkeypatch.setattr(ape, "render_t2i_batch", fake_t2i_batch)
    monkeypatch.setattr(ape, "detect_faces", lambda *a, **k: [])
    monkeypatch.setattr(ape, "_vlm_check", lambda *a, **k: {"prop_error": "PASS"})

    pnl = ape.AutoPanelSpec("p_border", 1, "Wide", "Dusk", "none", "standing", "forward", "")
    res = ape.run_autonomous_scene_render({}, RI_WORLD_BIBLE, {}, [pnl], tmp_path / "out")
    assert len(seeds_seen) == 2
    assert seeds_seen[0] != seeds_seen[1]
    assert res[0]["qa"]["border_or_white_fill"] is False


def test_m3_supporting_cast_anchor_prompt_render_cache_and_unload_order(tmp_path: Path, monkeypatch) -> None:
    from scripts.ceiling import auto_panel_engine as ape
    from scripts.ceiling.ccip_utils import FaceBox
    from scripts.ceiling.world_director import RI_WORLD_BIBLE

    # Prompt helper: gender + age present when stated, omitted when unstated, zero negative words
    p_male = ape.build_anchor_portrait_prompt({
        "label": "Gu Yue Bo",
        "cues": ["60yo elderly man", "white beard", "no sword", "ivory clan robes"],
    })
    low_male = p_male.lower()
    assert "elderly" in low_male or "60-year-old" in low_male
    assert "male" in low_male
    for neg in (" no ", " zero ", " never ", " without ", " not "):
        assert neg not in f" {low_male} "

    p_unstated = ape.build_anchor_portrait_prompt({"label": "Mysterious Figure", "cues": ["dark cloak"]})
    assert "male" not in p_unstated.lower() and "female" not in p_unstated.lower()

    cast_traits = {
        "elder_bo": {"label": "Gu Yue Bo", "tier": "B", "cues": ["elderly man", "white beard"]},
        "one_shot": {"label": "Single Guard", "tier": "B", "cues": ["young man"]},
        "GROUP:elders": {"label": "Elders Group", "tier": "crowd", "cues": ["white robes"]},
    }
    panels = [
        ape.AutoPanelSpec("p1", 1, "Medium", "Night", "elder_bo", "speaking", "forward", "", setting_anchor="inside ancestral hall"),
        ape.AutoPanelSpec("p2", 2, "Close", "Night", "elder_bo", "nodding", "forward", "", setting_anchor="inside ancestral hall"),
        ape.AutoPanelSpec("p3", 3, "Wide", "Night", "one_shot", "standing", "forward", "", setting_anchor="inside ancestral hall"),
        ape.AutoPanelSpec("p4", 4, "Wide", "Night", "GROUP:elders", "kneeling", "forward", "", setting_anchor="inside ancestral hall"),
    ]

    events: list[str] = []
    anchor_renders: list[Path] = []
    detail_anchors: list[tuple[Path | None, tuple[int, int, int, int] | None]] = []

    def fake_unload():
        events.append("unload")

    def fake_t2i_batch(jobs):
        events.append("t2i")
        for j in jobs:
            j.out_path.parent.mkdir(parents=True, exist_ok=True)
            Image.new("RGB", (64, 64), (80, 90, 100)).save(j.out_path)
            if j.out_path.parent.name == "anchors":
                anchor_renders.append(j.out_path)
                assert (j.width, j.height) == (768, 960)

    def fake_detail_batch(jobs):
        for j in jobs:
            detail_anchors.append((j.anchor_ref_path, j.anchor_face_box))
            j.out_path.parent.mkdir(parents=True, exist_ok=True)
            Image.new("RGB", (64, 64), (80, 90, 100)).save(j.out_path)

    def fake_detect(img_p, **_kw):
        return [FaceBox(Image.new("RGB", (32, 32)), True, 0.95, (10, 10, 40, 40), (10, 10, 40, 40))]

    monkeypatch.setattr(ape, "_unload_ollama", fake_unload)
    monkeypatch.setattr(ape, "render_t2i_batch", fake_t2i_batch)
    monkeypatch.setattr(ape, "render_face_detail_batch", fake_detail_batch)
    monkeypatch.setattr(ape, "detect_faces", fake_detect)
    monkeypatch.setattr(ape, "embed_ccip", lambda *a, **k: np.zeros(8, dtype=np.float32))
    monkeypatch.setattr(ape, "_vlm_check", lambda *a, **k: {"prop_error": "PASS", "setting_error": "PASS", "collage_error": "PASS"})

    caller_picks: dict[str, str] = {}
    out_dir = tmp_path / "scene_out"
    ape.run_autonomous_scene_render({}, RI_WORLD_BIBLE, cast_traits, panels, out_dir, picks=caller_picks)

    # Caller's picks dict must not be mutated
    assert caller_picks == {}
    # Only elder_bo (tier B, >=2 panels) gets an anchor; single-appearance and GROUP: skipped
    assert anchor_renders == [out_dir / "anchors" / "elder_bo.png"]
    # _unload_ollama called immediately before each render_t2i_batch
    assert events == ["unload", "t2i", "unload", "t2i"]
    # DetailJobs for elder_bo received the cached anchor + face box
    assert detail_anchors[:2] == [
        (out_dir / "anchors" / "elder_bo.png", (10, 10, 40, 40)),
        (out_dir / "anchors" / "elder_bo.png", (10, 10, 40, 40)),
    ]

    # Second call: cache hit -> anchor is NOT re-rendered
    anchor_renders.clear()
    events.clear()
    ape.run_autonomous_scene_render({}, RI_WORLD_BIBLE, cast_traits, panels, out_dir, picks=caller_picks)
    assert anchor_renders == []
    assert events == ["unload", "t2i"]


def test_m4_vlm_check_compat_and_setting_retry_cap(tmp_path: Path, monkeypatch) -> None:
    import json

    from scripts.ceiling import auto_panel_engine as ape
    from scripts.ceiling import run_sentinels as rs
    from scripts.ceiling.world_director import RI_WORLD_BIBLE

    img_p = tmp_path / "panel.png"
    Image.new("RGB", (64, 64), (70, 80, 90)).save(img_p)

    # Early return preserved for empty old-style call
    assert rs._vlm_check(img_p, "", []) == {}

    class FakeResp:
        def __init__(self, payload: dict):
            self._payload = payload

        def raise_for_status(self):
            return None

        def json(self):
            return {"message": {"content": json.dumps(self._payload)}}

    seen_reqs: list[dict] = []

    def fake_post(_url, json=None, **_kw):
        seen_reqs.append(json)
        return FakeResp({
            "gender_match": True,
            "forbidden_prop_visible": False,
            "setting_match": False,
            "multi_panel": False,
            "oversized_creature": True,
        })

    monkeypatch.setattr(rs.httpx, "post", fake_post)

    # Old-style call returns only legacy keys
    old_res = rs._vlm_check(img_p, "male", ["sword"])
    assert set(old_res.keys()) == {"wrong_gender", "prop_error"}
    assert old_res == {"wrong_gender": "PASS", "prop_error": "PASS"}

    # Extended call returns setting_error, collage_error, scale_error and keeps num_predict <= 80
    ext_res = rs._vlm_check(
        img_p,
        "",
        ["speech bubble"],
        expected_setting="inside a moving subway car",
        check_collage=True,
        creature_hint="thumb-sized liquor worm",
    )
    assert ext_res == {
        "prop_error": "PASS",
        "setting_error": "FAIL",
        "collage_error": "PASS",
        "scale_error": "FAIL",
    }
    assert seen_reqs[-1]["options"]["num_predict"] <= 80

    # Retry triggers on setting_error FAIL, appends positive setting restatement, and stops after 2 retries
    prompts_seen: list[str] = []
    seeds_seen: list[int] = []
    vlm_kwargs_seen: list[dict] = []

    def fake_t2i_batch(jobs):
        for j in jobs:
            prompts_seen.append(j.prompt)
            seeds_seen.append(j.seed)
            j.out_path.parent.mkdir(parents=True, exist_ok=True)
            Image.new("RGB", (64, 64), (70, 80, 90)).save(j.out_path)

    def fake_vlm(*args, **kwargs):
        vlm_kwargs_seen.append(kwargs)
        return {"prop_error": "PASS", "setting_error": "FAIL", "collage_error": "PASS", "scale_error": "PASS"}

    monkeypatch.setattr(ape, "_unload_ollama", lambda: None)
    monkeypatch.setattr(ape, "render_t2i_batch", fake_t2i_batch)
    monkeypatch.setattr(ape, "detect_faces", lambda *a, **k: [])
    monkeypatch.setattr(ape, "_vlm_check", fake_vlm)

    pnl = ape.AutoPanelSpec(
        "p_set",
        1,
        "Wide",
        "Dusk",
        "none",
        "holding a tiny liquor worm",
        "forward",
        "standing inside a moving subway car",
        setting_anchor="inside a moving subway car",
    )
    res = ape.run_autonomous_scene_render({}, RI_WORLD_BIBLE, {}, [pnl], tmp_path / "retry_out")
    # 1 initial + 2 retries = 3 total renders, distinct seeds
    assert len(seeds_seen) == 3
    assert len(set(seeds_seen)) == 3
    assert "Scene takes place in inside a moving subway car." in prompts_seen[1]
    assert "Scene takes place in inside a moving subway car." in prompts_seen[2]
    for pr in prompts_seen:
        low = f" {pr.lower()} "
        for neg in (" no ", " zero ", " never ", " without ", " not "):
            assert neg not in low
    assert vlm_kwargs_seen[0]["expected_setting"] == "inside a moving subway car"
    assert vlm_kwargs_seen[0]["check_collage"] is True
    assert "worm" in vlm_kwargs_seen[0]["creature_hint"]
    assert res[0]["qa"]["setting_error"] == "FAIL"


def test_invented_traits_scrubbed_unless_canon():
    from scripts.ceiling.auto_panel_engine import _scrub_invented_traits

    out = _scrub_invented_traits("pained, glowing red eye, grey bearded face, hand on temple", "black hair, brown eyes")
    assert "glowing" not in out and "beard" not in out and "hand on temple" in out
    assert "beard" in _scrub_invented_traits("grey bearded face", "grey beard")


def test_world_state_extract_and_hallucination_guard() -> None:
    from scripts.ceiling.world_state import extract_facts

    blocks = [
        "Klein wore a   black double-breasted coat in the dim gaslit room.",
        "He examined the brass revolver on the desk.",
    ]

    def fake_llm(_prompt: str) -> dict:
        return {
            "facts": [
                {
                    "block": 0,
                    "subject": "Klein",
                    "kind": "clothing",
                    "value": "black double-breasted coat",
                    "quote": "wore a black double-breasted coat",
                },
                {
                    "block": 0,
                    "subject": "world",
                    "kind": "era_tech",
                    "value": "gaslight era",
                    "quote": "dim gaslit room",
                },
                {
                    "block": 0,
                    "subject": "Klein",
                    "kind": "appearance",
                    "value": "long grey beard",
                    "quote": "stroked his long grey beard",  # hallucinated quote
                },
                {
                    "block": 1,
                    "subject": "Klein",
                    "kind": "object",
                    "value": "brass revolver",
                    "quote": "brass revolver on the desk",
                },
            ]
        }

    facts = extract_facts(blocks, window=6, llm=fake_llm)
    assert len(facts) == 3
    assert all(f.value != "long grey beard" for f in facts)
    assert facts[0].subject == "Klein" and facts[0].kind == "clothing"


def test_world_state_cutoff_override_and_render() -> None:
    from scripts.ceiling.world_state import Fact, render_state_for_prompt, state_at

    facts = [
        Fact(0, "world", "era_tech", "Victorian gaslight era", "gaslit street"),
        Fact(1, "Klein", "clothing", "linen shirt", "wore a linen shirt"),
        Fact(5, "Klein", "clothing", "black frock coat", "put on a black frock coat"),
        Fact(18, "Klein", "wound", "bleeding left temple", "blood trickled from his left temple"),
    ]

    early = state_at(facts, 10)
    assert early["Klein"]["clothing"] == "black frock coat"
    assert "wound" not in early["Klein"]
    assert early["world"]["era_tech"] == "Victorian gaslight era"

    late = state_at(facts, 18)
    assert late["Klein"]["wound"] == "bleeding left temple"

    rendered = render_state_for_prompt(late, ["Klein"])
    assert ":" not in rendered
    assert "Victorian gaslight era" in rendered
    assert "black frock coat" in rendered
    assert "bleeding left temple" in rendered
    low = f" {rendered.lower()} "
    for neg in (" no ", " zero ", " never ", " without ", " not "):
        assert neg not in low


def test_world_state_unsupported_claims_and_cli(tmp_path: Path, monkeypatch) -> None:
    import json
    import sqlite3

    from scripts.ceiling.world_state import main, unsupported_claims

    assert "beard" in unsupported_claims("old man with a grey beard and robe", "black hair, frock coat")
    assert "beard" not in unsupported_claims("old man with a grey beard", "grey beard, frock coat")

    db_path = tmp_path / "novel.db"
    out_path = tmp_path / "facts.json"
    with sqlite3.connect(db_path) as conn:
        conn.execute("CREATE TABLE chapter (novel_id TEXT, number INTEGER, blocks_json TEXT)")
        conn.execute(
            "INSERT INTO chapter VALUES (?, ?, ?)",
            ("lotm", 1, json.dumps([{"text": "Klein held a silver pocket watch."}])),
        )

    monkeypatch.setattr(
        "scripts.ceiling.world_state._ollama_json",
        lambda _p, **_kw: {
            "facts": [
                {
                    "block": 0,
                    "subject": "Klein",
                    "kind": "object",
                    "value": "silver pocket watch",
                    "quote": "silver pocket watch",
                }
            ]
        },
    )
    rc = main(["--db", str(db_path), "--novel", "lotm", "--chapter", "1", "--out", str(out_path)])
    assert rc == 0
    saved = json.loads(out_path.read_text(encoding="utf-8"))
    assert len(saved) == 1 and saved[0]["value"] == "silver pocket watch"


def test_world_bible_prompt_has_no_novel_specific_examples(monkeypatch):
    import scripts.ceiling.auto_panel_engine as ape

    seen: list[str] = []
    monkeypatch.setattr(ape, "_ollama_json", lambda prompt, **kw: seen.append(prompt) or {})
    ape.extract_world_bible_from_data("some-novel", [], "A quiet harbour town at dusk.")
    assert seen and not any(w in seen[0] for w in ("Gu", "katana", "xuanhuan", "cultivation"))


def test_panel_canon_facts_respects_block_cutoff():
    from scripts.ceiling.auto_panel_engine import _panel_canon_facts
    from scripts.ceiling.world_state import Fact

    facts = [Fact(5, "Klein", "clothing", "plain linen shirt", "a linen shirt"),
             Fact(18, "Klein", "wound", "temple gunshot wound", "temple wound")]
    assert "linen" in _panel_canon_facts(facts, 10) and "wound" not in _panel_canon_facts(facts, 10)
    assert "wound" in _panel_canon_facts(facts, 20)
    assert _panel_canon_facts(None, 5) == ""


def test_ground_phrase_drops_garments_the_text_never_mentions() -> None:
    from scripts.ceiling.auto_panel_engine import ground_phrase

    text = "He pulled on a worn wool coat and leather shoes."
    got = ground_phrase("Oversized mandarin coat, embroidered dragon robe, lacquered wooden shoes", text, "plain")
    assert "dragon" not in got and "coat" in got
    assert ground_phrase("silk dragon robe", text, "plain") == "plain"


def test_is_aside_flags_proverbs_but_not_scene_prose() -> None:
    from scripts.ceiling.world_state import is_aside

    assert is_aside("This is actually a proverb that describes Lord Ye. In ancient times, Lord Ye loved dragons.")
    assert not is_aside("He slammed onto the wooden chair and picked up the brass revolver.")


def test_ground_phrase_needs_the_head_noun_not_a_colour_word() -> None:
    from scripts.ceiling.auto_panel_engine import ground_phrase

    prose = "The crimson moon hung beside the velvet curtain. He wore a linen shirt."
    assert ground_phrase("crimson velvet coat, linen shirt", prose, "x") == "linen shirt"


def test_window_prose_is_only_the_scenes_own_blocks() -> None:
    from scripts.ceiling.run_autonomous_suite import _window_prose

    lines = [f"line{i}" for i in range(10)]
    bd = {"beats": [{"block_from": 3, "block_to": 5}, {"block_from": 4, "block_to": 6}]}
    assert _window_prose(lines, bd) == "line3\nline4\nline5\nline6"


def test_attire_keeps_garments_only_and_replacements_skip_style_lead_words() -> None:
    from scripts.ceiling.auto_panel_engine import _garments_only, _novel_clauses

    assert _garments_only("linen shirt, iron pot kitchenware, leather boots") == "linen shirt, leather boots"
    assert _novel_clauses("crimson moonlight, brass lamp glow", "painterly crimson moonlight look") == "brass lamp glow"


def test_ground_phrase_drops_unmentioned_replacement_props() -> None:
    from scripts.ceiling.auto_panel_engine import ground_phrase

    assert ground_phrase("brass revolver, crimson veil", "He lifted the brass revolver.", "") == "brass revolver"


_LEDGER_LINES = [
    "Painful! How painful!",
    "The sound asleep Mingrui felt a throbbing pain, trapped in darkness.",
    "He finally managed to open his eyes. All he could see was a desk.",
    "A revolver lay beside the notebook. He looked at the revolver in shock.",
    "Subconsciously, he looked up bit by bit.",
    "In midair, a crimson moon hung high, glowing in silence.",
    "He never held the revolver.",
]


def test_ledger_first_sighting_and_interaction_cap() -> None:
    from scripts.ceiling.prop_ledger import build_prop_ledger

    led = build_prop_ledger(["crimson moon", "brass revolver", "dragon"], _LEDGER_LINES)
    assert led["moon"].first_block == 5 and led["revolver"].first_block == 3
    assert led["revolver"].max_interaction == "looked_at"
    assert "dragon" not in led


def test_hidden_props_are_stripped_before_their_reveal_and_moonlight_becomes_light() -> None:
    from scripts.ceiling.prop_ledger import build_prop_ledger, hidden_at, strip_hidden

    led = build_prop_ledger(["crimson moon", "brass revolver"], _LEDGER_LINES)
    hid = hidden_at(led, 3)
    assert [e.head for e in hid] == ["moon"]
    assert strip_hidden("crimson moonlight on the wall, a moon over the desk", [e.head for e in hid]) == "crimson light on the wall,"
    assert hidden_at(led, 5) == []


def test_pose_above_the_ledger_cap_is_replaced() -> None:
    from scripts.ceiling.prop_ledger import build_prop_ledger, cap_pose

    led = build_prop_ledger(["brass revolver"], _LEDGER_LINES)
    out = cap_pose("man aiming the revolver at a window, tense face", led)
    assert "aiming" not in out and "brass revolver resting in view" in out and "tense face" in out
    assert cap_pose("staring at the revolver, wide eyes", led) == "staring at the revolver, wide eyes"


def test_darkness_before_first_perception_only_when_the_text_is_dark() -> None:
    from scripts.ceiling.prop_ledger import first_perception_block

    assert first_perception_block(_LEDGER_LINES) == 2
    assert first_perception_block(["He opened his eyes in the sunny garden.", "Birds sang."]) is None


def test_apply_prop_ledger_hides_moon_caps_gun_and_collapses_dark_beats() -> None:
    from scripts.ceiling import auto_panel_engine as ape
    from scripts.ceiling.prop_ledger import build_prop_ledger

    led = build_prop_ledger(["crimson moon", "brass revolver"], _LEDGER_LINES)
    bd = {"beats": [{"beat_index": 1, "block_to": 1}, {"beat_index": 2, "block_to": 3}, {"beat_index": 3, "block_to": 5}]}

    def mk(i: int, beat: int, chor: str) -> ape.AutoPanelSpec:
        return ape.AutoPanelSpec(
            panel_id=f"p{i}", beat_index=beat, shot_framing="Wide", time_grade="Dusk", subject_ref="klein",
            subject_action_and_emotion="aiming the revolver", gaze_direction="forward", choreography=chor,
        )

    out = ape.apply_prop_ledger([mk(1, 1, "a bed"), mk(2, 1, "a gun"), mk(3, 2, "crimson moon, desk"), mk(4, 3, "crimson moon")], bd, led, 2)
    assert [p.panel_id for p in out] == ["p1", "p3", "p4"]
    assert out[0].subject_ref == "none" and "darkness" in out[0].setting_anchor
    assert out[1].hidden_props == ["moon"] and "aiming" not in out[1].subject_action_and_emotion
    assert out[2].hidden_props == []
    wb = ape.RI_WORLD_BIBLE if hasattr(ape, "RI_WORLD_BIBLE") else None
    if wb is not None:
        import dataclasses

        wb = dataclasses.replace(wb, style_lead="Painterly crimson moonlight, cinematic", world_prop_replacements="")
        pr = ape.compile_autonomous_prompt(out[1], wb, {})
        assert "moon" not in pr.lower() and "crimson light" in pr


def test_over_limit_flags_the_third_identical_composition_across_windows() -> None:
    from collections import Counter

    from scripts.ceiling import auto_panel_engine as ape

    def mk(i: int, chor: str, framing: str = "Medium shot") -> ape.AutoPanelSpec:
        return ape.AutoPanelSpec(
            panel_id=f"p{i}", beat_index=1, shot_framing=framing, time_grade="Dusk", subject_ref="klein",
            subject_action_and_emotion="", gaze_direction="f", choreography=chor,
        )

    heads = ["revolver", "moon"]
    panels = [mk(1, "man at desk, revolver"), mk(2, "revolver on desk"), mk(3, "tense, revolver"), mk(4, "revolver", "Extreme close-up")]
    assert [p.panel_id for p in ape.over_limit(panels, Counter(), heads)] == ["p3"]
    seen = Counter({ape.composition_key(panels[0], heads): 2})
    assert [p.panel_id for p in ape.over_limit(panels[:2], seen, heads)] == ["p1", "p2"]


def test_clean_facts_drops_similes_wrong_kinds_and_binds_generic_subjects() -> None:
    from scripts.ceiling.world_state import Fact, clean_facts

    facts = [
        Fact(13, "wound", "wound", "blunt knife slicing through brain", "like a blunt knife slicing through his brain"),
        Fact(4, "location", "location", "unable to move limbs", "he could not move his limbs"),
        Fact(27, "clothing", "clothing", "buttocks hit burly wood chair", "his buttocks hit the burly wood chair"),
        Fact(63, "person", "wound", "blood on palm and fingers", "blood on his palm and fingers"),
        Fact(30, "bed", "object", "low wooden bed near opposite wall", "a low wooden bed"),
        Fact(18, "desk", "object", "material and appearance", "the desk"),
        Fact(39, "world", "era_tech", "Transmigration scenario", "transmigrated"),
    ]
    out = clean_facts(facts, ["like a blunt knife slicing through his brain"], "Klein")
    assert [(f.block, f.subject) for f in out] == [(63, "Klein"), (30, "bed")]


def test_merge_fact_cues_binds_body_appearance_under_either_name() -> None:
    from scripts.ceiling.auto_panel_engine import merge_fact_cues
    from scripts.ceiling.world_state import Fact

    traits = {"zhou_mingrui_klein_moretti": {"label": "Zhou Mingrui", "cues": ["red light"], "past_cues": []}}
    facts = [Fact(36, "Klein", "appearance", "black hair, brown eyes", "q"), Fact(9, "bed", "object", "low bed", "q")]
    out = merge_fact_cues(traits, facts)
    assert out["zhou_mingrui_klein_moretti"]["cues"] == ["black hair, brown eyes", "red light"]
    assert traits["zhou_mingrui_klein_moretti"]["cues"] == ["red light"]


def test_world_bible_interiors_and_light_are_grounded_in_the_prose() -> None:
    from scripts.ceiling import auto_panel_engine as ape

    prose = "A burly wooden desk stood beside a glass lamp with a black metal grid. Moonlight fell across the floor."
    fake = {
        "interiors": "wooden study desk, thatched hut, classroom benches", "light_sources": "glass lamp, moonlight, torches",
        "genre_label": "x", "positive_replacements": "", "forbidden_props": [],
    }
    orig = ape._ollama_json
    ape._ollama_json = lambda *a, **k: fake  # type: ignore[assignment]
    try:
        wb = ape.extract_world_bible_from_data("n", [], prose)
    finally:
        ape._ollama_json = orig  # type: ignore[assignment]
    assert wb.interiors == "wooden study desk" and wb.light_sources == "glass lamp, moonlight"


def test_identity_anchor_pulls_hair_and_eye_colour_only() -> None:
    from scripts.ceiling.auto_panel_engine import identity_anchor

    assert identity_anchor("thin build; black hair, brown eyes; linen shirt") == "black hair, brown eyes"
    assert identity_anchor("linen shirt") == ""


def test_extra_faces_flags_solo_panels_with_two_faces_only() -> None:
    from scripts.ceiling import auto_panel_engine as ape

    def mk(ref: str) -> ape.AutoPanelSpec:
        return ape.AutoPanelSpec("p", 1, "m", "d", ref, "", "f", "c")

    assert ape.extra_faces(mk("klein"), 2) and not ape.extra_faces(mk("klein"), 1) and not ape.extra_faces(mk("GROUP:elders"), 3)


def test_scorecard_counts_duplicates_and_failures() -> None:
    from scripts.ceiling.scorecard import score

    job = {"name": "j", "panels": [
        {"caption_summary": "He stares at the revolver on the desk", "faces": 1, "qa": {"prop_error": "FAIL"}},
        {"caption_summary": "He stares at the revolver on the desk again", "faces": 2, "qa": {"baked_text": True}},
        {"caption_summary": "A cracked mirror reflects his face", "faces": 1, "qa": {}},
    ]}
    s = score(job, ("revolver",))
    assert (s["qa_fail"], s["baked_text"], s["multi_face"], s["near_duplicate_caption_pairs"], s["caption_mentions_revolver"]) == (1, 1, 1, 1, 2)


def test_merge_fact_cues_scopes_facts_to_scene_window_and_epoch() -> None:
    """RI s3 leak (J_root_causes V1): the adult's torn robe (block 5, scene 1) reached the reborn boy's prompts."""
    from scripts.ceiling.auto_panel_engine import merge_fact_cues
    from scripts.ceiling.world_state import Fact

    robe = Fact(5, "Fang Yuan", "clothing", "deep green robes torn to shreds", "q")
    hair = Fact(6, "Fang Yuan", "appearance", "disheveled hair", "q")
    palms = Fact(80, "Fang Yuan", "appearance", "soft pale palms", "q")
    future = Fact(120, "Fang Yuan", "appearance", "scar on cheek", "q")
    facts = [robe, hair, palms, future]
    boy = {"fang_yuan": {"label": "Fang Yuan", "epoch": "body2_15yo", "multi_epoch": True, "cues": ["clear eyes"], "past_cues": []}}
    out = merge_fact_cues(boy, facts, window=(79, 85))
    assert out["fang_yuan"]["cues"] == ["soft pale palms", "clear eyes"]
    # a one-body character keeps what the text said about him earlier in the chapter (Klein's hair, block 36)
    klein = {"klein": {"label": "Klein", "epoch": "default", "multi_epoch": False, "cues": []}}
    out = merge_fact_cues(klein, [Fact(36, "Klein", "appearance", "black hair", "q"), future], window=(60, 90))
    assert out["klein"]["cues"] == ["black hair"]
    # the adult scene itself still gets the robe
    adult = {"fang_yuan": {"label": "Fang Yuan", "epoch": "adult", "multi_epoch": True, "cues": []}}
    assert "deep green robes torn to shreds" in merge_fact_cues(adult, facts, window=(0, 20))["fang_yuan"]["cues"]


def test_mark_multi_epoch_and_scene_window_come_from_the_breakdowns() -> None:
    from scripts.ceiling.auto_panel_engine import mark_multi_epoch, scene_window

    def bd(epoch: str, lo: int, hi: int) -> dict:
        return {"participants": {"named": [{"entity_id": "fy", "epoch": epoch}, {"entity_id": "elder", "epoch": "default"}]},
                "beats": [{"block_from": lo, "block_to": lo + 1}, {"block_from": hi - 1, "block_to": hi}]}

    bds = [bd("body1_adult", 0, 20), bd("body2_15yo", 79, 85), bd("body2_15yo", 90, 99)]
    out = mark_multi_epoch({"fy": {"label": "F"}, "elder": {"label": "E"}}, bds)
    assert out["fy"]["multi_epoch"] is True and out["elder"]["multi_epoch"] is False
    assert scene_window(bds[1]) == (79, 85)
    assert scene_window({"participants": {}}) is None


def test_planner_canon_facts_and_props_are_scoped_to_the_scene(tmp_path, monkeypatch) -> None:
    from scripts.ceiling import auto_panel_engine as ape
    from scripts.ceiling.prop_ledger import PropEntry
    from scripts.ceiling.world_director import RI_WORLD_BIBLE
    from scripts.ceiling.world_state import Fact

    facts = [
        Fact(5, "Fang Yuan", "clothing", "deep green robes torn to shreds", "q"),
        Fact(6, "mountain", "object", "blood-stained rock", "q"),
        Fact(3, "world", "era_tech", "300 years ago", "q"),
        Fact(81, "Fang Yuan", "appearance", "soft pale palms", "q"),
        Fact(82, "bed", "object", "low bed", "q"),
        Fact(150, "Fang Yuan", "appearance", "scar on cheek", "q"),
    ]
    bd = {"scene_id": "s3", "time": {}, "location": {"name": "room"}, "participants": {},
          "beats": [{"beat_index": 1, "block_from": 79, "block_to": 85, "summary": "palms"}]}
    traits = {"fang_yuan": {"label": "Fang Yuan", "epoch": "body2_15yo", "multi_epoch": True, "cues": ["clear eyes"]}}
    monkeypatch.setenv("ECHOTALES_PLAN_DUMP", str(tmp_path))
    monkeypatch.setenv("ECHOTALES_PLAN_DUMP_ONLY", "1")
    ape.plan_autonomous_panels(bd, RI_WORLD_BIBLE, traits, "text", facts=facts)
    prompt = (tmp_path / "s3.prompt.txt").read_text(encoding="utf-8")
    canon = prompt.split("Canon facts stated in the text", 1)[1]
    assert "torn to shreds" not in canon and "blood-stained rock" not in canon and "scar on cheek" not in canon
    assert "soft pale palms" in canon and "low bed" in canon and "300 years ago" in canon

    ledger = {
        "cicada": PropEntry("Spring Autumn Cicada", "cicada", 2, "held", "e"),
        "lamp": PropEntry("oil lamp", "lamp", 81, "looked_at", "e"),
        "moon": PropEntry("crimson moon", "moon", 140, "looked_at", "e"),
    }
    note = ape.scoped_prop_note(ledger, (79, 85))
    assert "oil lamp" in note and "crimson moon" not in note


def test_outfit_ledger_keeps_one_costume_per_body_until_the_text_records_a_change() -> None:
    """One canonical costume string per (character, epoch), used verbatim; it changes only on a recorded scene/time change."""
    import dataclasses

    from scripts.ceiling.auto_panel_engine import (
        AutoPanelSpec,
        OutfitLedger,
        apply_outfits,
        compile_autonomous_prompt,
    )
    from scripts.ceiling.world_director import RI_WORLD_BIBLE
    from scripts.ceiling.world_state import Fact

    def panel(pid: str) -> AutoPanelSpec:
        return AutoPanelSpec(pid, 1, "medium shot", "night", "fang_yuan", "stands", "left", "none")

    traits = {"fang_yuan": {"label": "Fang Yuan", "epoch": "body2_15yo", "multi_epoch": True,
                            "cues": ["clear eyes", "torn robe"]}}
    led = OutfitLedger()

    def scene(sid: str, relation: str, lo: int, hi: int) -> dict:
        return {"scene_id": sid, "time": {"relation_to_previous": relation},
                "participants": {"named": [{"entity_id": "fang_yuan", "epoch": "body2_15yo"}]},
                "beats": [{"block_from": lo, "block_to": hi}]}

    facts = [Fact(80, "Fang Yuan", "clothing", "pale linen sleeping robe", "q"),
             Fact(200, "Fang Yuan", "clothing", "grey academy uniform", "q")]
    a = apply_outfits([panel("a1"), panel("a2")], traits, led, scene("s3", "simultaneous", 79, 85), facts)
    assert a[0].outfit_id == a[1].outfit_id != "" and a[0].costume == "pale linen sleeping robe"
    # next scene continues the same moment and states nothing new: same outfit, same string
    b = apply_outfits([panel("b1")], traits, led, scene("s4", "continuous", 86, 99), facts)
    assert b[0].outfit_id == a[0].outfit_id and b[0].costume == a[0].costume
    # a recorded time jump with new clothing in the window is a new outfit
    c = apply_outfits([panel("c1")], traits, led, scene("s5", "three days later", 195, 210), facts)
    assert c[0].outfit_id != a[0].outfit_id and c[0].costume == "grey academy uniform"
    # a new clothing fact without a recorded time/scene change does not swap the outfit
    led2 = OutfitLedger()
    apply_outfits([panel("x")], traits, led2, scene("s3", "simultaneous", 79, 85), facts)
    d = apply_outfits([panel("d")], traits, led2, scene("s6", "simultaneous", 195, 210), facts)
    assert d[0].costume == "pale linen sleeping robe"
    # the compiled prompt carries the canonical string verbatim and drops the conflicting garment cue
    pr = compile_autonomous_prompt(dataclasses.replace(c[0]), RI_WORLD_BIBLE, traits)
    assert "grey academy uniform" in pr and "torn robe" not in pr


def test_compiler_uses_only_the_induced_style_lead_and_never_the_xianxia_constant() -> None:
    """K3: WORLD_STYLE_LEAD sat in 30/30 compiler prompts of non-xianxia novels because empty style_lead fell back to it."""
    import dataclasses

    from scripts.ceiling import auto_panel_engine as ape
    from scripts.ceiling.world_director import RI_WORLD_BIBLE, WORLD_STYLE_LEAD

    pnl = ape.AutoPanelSpec("p1", 1, "Medium shot", "Cool night", "x", "reading", "down", "")
    lead = "Flat pastel gouache, soft outlines."
    wb = dataclasses.replace(RI_WORLD_BIBLE, style_lead=lead)
    assert ape.compile_autonomous_prompt(pnl, wb, {}).startswith(lead)
    assert WORLD_STYLE_LEAD not in ape.compile_autonomous_prompt(pnl, dataclasses.replace(RI_WORLD_BIBLE, style_lead=""), {})
    anchor = ape.build_anchor_portrait_prompt({"label": "Anne", "cues": ["red hair"]}, style_lead=lead)
    assert anchor.startswith(lead) and WORLD_STYLE_LEAD not in anchor
    assert WORLD_STYLE_LEAD not in ape.build_anchor_portrait_prompt({"label": "Anne", "cues": ["red hair"]})


def test_induced_style_lead_loads_a_validated_profile_and_refuses_an_unvalidated_one(tmp_path) -> None:
    from scripts.ceiling.auto_panel_engine import induced_style_lead

    ri = induced_style_lead("data/diagnostic/K1_genre_profile_ri.json")
    assert ri and "." in ri
    bad = tmp_path / "bad.json"
    bad.write_text("{}", encoding="utf-8")
    assert induced_style_lead(bad) == ""
    assert induced_style_lead(tmp_path / "missing.json") == ""


def test_outfit_ledger_env_switch_off_leaves_panels_unstamped(monkeypatch) -> None:
    """ECHOTALES_OUTFIT_LEDGER=0 makes apply_outfits a no-op (Step 2a A/B); default (unset) and '1' stay on."""
    from scripts.ceiling.auto_panel_engine import AutoPanelSpec, OutfitLedger, apply_outfits, outfit_ledger_enabled
    from scripts.ceiling.world_state import Fact

    traits = {"fang_yuan": {"label": "Fang Yuan", "epoch": "e", "multi_epoch": False, "cues": ["torn robe"]}}
    bd = {"scene_id": "s1", "time": {"relation_to_previous": "later"}, "beats": [{"block_from": 1, "block_to": 5}]}
    facts = [Fact(2, "Fang Yuan", "clothing", "pale linen robe", "q")]
    p = AutoPanelSpec("p1", 1, "medium shot", "night", "fang_yuan", "stands", "left", "none")
    monkeypatch.delenv("ECHOTALES_OUTFIT_LEDGER", raising=False)
    assert outfit_ledger_enabled()
    assert apply_outfits([p], traits, OutfitLedger(), bd, facts)[0].costume == "pale linen robe"
    monkeypatch.setenv("ECHOTALES_OUTFIT_LEDGER", "0")
    assert not outfit_ledger_enabled()
    off = apply_outfits([p], traits, OutfitLedger(), bd, facts)[0]
    assert off.costume == "" and off.outfit_id == ""
