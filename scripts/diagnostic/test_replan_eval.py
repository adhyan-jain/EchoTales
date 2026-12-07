"""Unit tests for replan_eval timing aggregation."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from scripts.diagnostic import replan_eval as reval


def test_arm_timing_counts_only_manifest_frames_and_latest_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    log_p = tmp_path / "run_log.jsonl"
    rows = [
        # Archived v1 run (should be superseded by v2 for frames in manifest)
        {"arm": "REPLAN", "book": "ri", "phase": "image", "sid": "s01", "k": 0, "seconds": 100.0, "peak_alloc_gib": 5.5, "peak_reserved_gib": 7.0},
        {"arm": "REPLAN", "book": "ri", "phase": "image", "sid": "s02", "k": 0, "seconds": 120.0, "peak_alloc_gib": 5.5, "peak_reserved_gib": 7.0},
        # Non-image row and other-arm row
        {"arm": "REPLAN", "phase": "encode", "n": 2, "seconds": 50.0},
        {"arm": "OFF", "book": "ri", "phase": "image", "sid": "s01", "k": 0, "seconds": 99.0, "peak_alloc_gib": 5.0, "peak_reserved_gib": 6.0},
        # Current v2 run
        {"arm": "REPLAN", "book": "ri", "phase": "image", "sid": "s01", "k": 0, "seconds": 20.0, "peak_alloc_gib": 5.2, "peak_reserved_gib": 7.1},
        {"arm": "REPLAN", "book": "ri", "phase": "image", "sid": "s02", "k": 0, "seconds": 30.0, "peak_alloc_gib": 5.6, "peak_reserved_gib": 7.2},
        # Stale frame not in current manifest
        {"arm": "REPLAN", "book": "ri", "phase": "image", "sid": "s99_old", "k": 0, "seconds": 200.0, "peak_alloc_gib": 6.0, "peak_reserved_gib": 8.0},
    ]
    log_p.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    monkeypatch.setattr(reval, "RUN_LOG", log_p)

    manifest_keys = {("ri", "s01", 0), ("ri", "s02", 0)}
    timing = reval._arm_timing("REPLAN", manifest_keys)
    assert timing["n"] == 2
    assert timing["mean_s"] == 25.0
    assert timing["median_s"] == 30.0
    assert timing["peak_alloc_gib"] == 5.6
    assert timing["peak_reserved_gib"] == 7.2


def _build_prompts_in_subprocess(hashseed: str) -> list[dict[str, object]]:
    """Run _build_replan_jobs() in an isolated Python subprocess with the given PYTHONHASHSEED."""
    code = (
        "import json; "
        "from scripts.diagnostic import replan_eval as r; "
        "jobs = r._build_replan_jobs(); "
        "print(json.dumps([{'book': b, 'sid': s, 'k': k, 'prompt': p, 'wh': list(wh), 'seed': sd} "
        "for b, s, k, p, wh, sd in jobs], ensure_ascii=False))"
    )
    env = dict(os.environ)
    env["PYTHONHASHSEED"] = hashseed
    env["ECHOTALES_REPLAN"] = "1"
    env["ECHOTALES_LLM_MODE"] = "stub"
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(reval.ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(proc.stdout)


def test_replan_prompts_are_deterministic_across_subprocesses_and_drop_ungrounded_props() -> None:
    """Two separate subprocesses with different PYTHONHASHSEED must emit byte-identical prompts without ungrounded LotM props."""
    run_a = _build_prompts_in_subprocess("0")
    run_b = _build_prompts_in_subprocess("42")
    assert len(run_a) == 63
    assert run_a == run_b

    lotm_prompts = [row["prompt"] for row in run_a if row["book"] == "lotm"]
    assert len(lotm_prompts) == 21
    for prompt in lotm_prompts:
        low = str(prompt).lower()
        assert "velvet-lined crimson veil" not in low
        assert "crimson veil" not in low
        assert "enchanted ink" not in low


def test_extract_world_bible_drops_figurative_crimson_veil(monkeypatch: pytest.MonkeyPatch) -> None:
    """extract_world_bible_from_data must drop figurative vehicles like 'velvet-lined crimson veil' even when 'veil' is in prose."""
    from scripts.ceiling import auto_panel_engine as eng

    monkeypatch.setattr(
        eng,
        "_ollama_json",
        lambda *_a, **_kw: {
            "forbidden_props": ["smartphone", "monitor"],
            "positive_replacements": "Hand-forged brass, velvet-lined crimson veil",
            "attire_aesthetic": "Linen shirt",
        },
    )
    breakdowns = [
        {
            "figurative_spans": [
                {"span_text": "crimson veil-like moonlight", "non_literal_vehicle": "crimson veil"},
            ],
            "must_not_show": [{"item": "crimson veil"}],
        }
    ]
    prose = "Zhou Mingrui wore a linen shirt. The desk was covered in a layer of crimson 'veil'."
    wb = eng.extract_world_bible_from_data("lord-of-the-mysteries", breakdowns, prose)
    assert "veil" not in wb.world_prop_replacements.lower()
    assert "Hand-forged brass" not in wb.world_prop_replacements  # 'brass' not in this short prose
    assert "linen shirt" in wb.attire_aesthetic.lower()


def test_ollama_json_respects_stub_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    """_ollama_json must return {} without network calls when ECHOTALES_LLM_MODE=stub."""
    from scripts.ceiling import auto_panel_engine as eng

    monkeypatch.setenv("ECHOTALES_LLM_MODE", "stub")
    monkeypatch.setattr(
        eng.urllib.request,
        "urlopen",
        lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("network call in stub mode")),
    )
    assert eng._ollama_json("hello") == {}



def test_replan_eval_reuses_v3_anchor_detailer_helper_and_leaves_lotm_unanchored(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """RI jobs reuse run_v3_sentinels.build_face_detail_job with cast_v2 picks and blend 0.52; LotM stays unanchored."""
    from PIL import Image

    from scripts.ceiling import run_v3_sentinels as v3
    from scripts.ceiling.ccip_utils import FaceBox

    assert hasattr(v3, "load_anchor_picks"), "run_v3_sentinels must expose load_anchor_picks helper"
    assert hasattr(v3, "build_face_detail_job"), "run_v3_sentinels must expose build_face_detail_job helper"
    assert hasattr(reval, "build_ri_detail_jobs"), "replan_eval must expose build_ri_detail_jobs"

    fake_raw = tmp_path / "pre_detail" / "ri"
    fake_out = tmp_path / "out" / "ri"
    fake_raw.mkdir(parents=True)
    for sid in ("s01_accuser1", "s12_reborn_eyes_match_cut", "s10_bai_ning_bing_inset"):
        Image.new("RGB", (128, 128), (120, 120, 120)).save(fake_raw / f"{sid}_s0.png")

    monkeypatch.setattr(
        v3,
        "detect_faces",
        lambda _p: [FaceBox(crop=Image.new("RGB", (60, 60)), detected=True, confidence=0.9, pad_box=(16, 16, 84, 84), raw_box=(20, 20, 80, 80))],
    )

    picks = {"accuser_male": tmp_path / "accuser_male.png"}
    picks["accuser_male"].write_bytes(b"fake")
    boxes = {"accuser_male": (10, 10, 50, 50)}

    ri_items = [
        ("ri", "s01_accuser1", 0, "prompt s01", (768, 960), 7001, fake_raw / "s01_accuser1_s0.png", fake_out / "s01_accuser1_s0.png"),
        ("ri", "s12_reborn_eyes_match_cut", 0, "prompt s12", (768, 896), 7012, fake_raw / "s12_reborn_eyes_match_cut_s0.png", fake_out / "s12_reborn_eyes_match_cut_s0.png"),
        ("ri", "s10_bai_ning_bing_inset", 0, "prompt s10", (640, 832), 7010, fake_raw / "s10_bai_ning_bing_inset_s0.png", fake_out / "s10_bai_ning_bing_inset_s0.png"),
    ]
    det_jobs = reval.build_ri_detail_jobs(ri_items, picks=picks, anchor_boxes=boxes)

    # s12 has skip_face_detail=True so it is copied, not detailed; s01 and s10 get DetailJobs.
    assert [j.out_path.name for j in det_jobs] == ["s01_accuser1_s0.png", "s10_bai_ning_bing_inset_s0.png"]
    assert (fake_out / "s12_reborn_eyes_match_cut_s0.png").exists()

    s01_job = det_jobs[0]
    assert s01_job.anchor_ref_path == picks["accuser_male"]
    assert s01_job.anchor_face_box == (10, 10, 50, 50)
    assert s01_job.anchor_blend == 0.52
    assert s01_job.strength == 0.45
    assert s01_job.seed == 7001 + 500

    s10_job = det_jobs[1]
    assert s10_job.anchor_ref_path is None
    assert s10_job.anchor_blend == 0.52
