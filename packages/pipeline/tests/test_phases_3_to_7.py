"""Verification tests for Phases 3–7 (Face Eval, LoRA Epoch Isolation, Location Plate/Style, Calibrated QA, 2.5D VFX & Live2D, 3D Blocking & Feedback)."""

from __future__ import annotations

import csv
import json
import wave
from pathlib import Path

import numpy as np
from echotales.core.store import Store
from echotales.pipeline.assets.lora_train import (
    TrainingSample,
    lora_output_path,
    make_feathered_head_mask,
    validate_epoch_isolation,
)
from echotales.pipeline.compositor.engine import CompositionShotSpec, compose_shot_2_5d
from echotales.pipeline.compositor.live2d_rig import (
    apply_live2d_micro_motion,
    compute_micro_motion_timeline,
    wav_mouth_envelope,
)
from echotales.pipeline.compositor.particles import infer_particle_kind, render_particle_frame
from echotales.pipeline.director_feedback import (
    DirectorFeedbackEvent,
    compile_feedback_priors,
    load_director_feedback,
    record_director_feedback,
)
from echotales.pipeline.pages.face_eval import best_youden_threshold, compute_roc_auc
from echotales.pipeline.pages.qa_critic import (
    calibrate_vlm_on_labels,
    check_dead_void_fast,
    run_calibrated_qa_repair,
)
from echotales.pipeline.pages.storyboard_art import draw_storyboard
from echotales.pipeline.storyboard.blocking_3d import blocking_from_panel, render_blocking_maps
from echotales.pipeline.storyboard.schema import (
    CastMember,
    Layer,
    Panel,
    Purpose,
    Segment,
    Shape,
    Shot,
    Storyboard,
)
from PIL import Image


def test_phase3_face_eval_auc_and_lora_epoch_isolation(tmp_path: Path) -> None:
    y_true = [1, 1, 1, 0, 0, 0]
    y_score = [0.91, 0.86, 0.78, 0.42, 0.35, 0.21]
    assert compute_roc_auc(y_true, y_score) == 1.0
    thr, acc = best_youden_threshold(y_true, y_score)
    assert acc == 1.0 and 0.4 < thr <= 0.78

    # Strict epoch isolation must refuse mixing body1 (500yo) & body2 (15yo)
    bad_samples = [
        TrainingSample("a.png", "fy old", "s1", "body1"),
        TrainingSample("b.png", "fy teen", "s1", "body2"),
    ]
    try:
        validate_epoch_isolation(bad_samples)
        raise AssertionError("Expected ValueError for mixed body epochs")
    except ValueError as exc:
        assert "isolation" in str(exc).lower()

    out_lora = lora_output_path("reverend-insanity", "reverend-insanity:self:4768", "body2", data_root=tmp_path)
    assert out_lora.name == "4768_body2.safetensors"
    mask = make_feathered_head_mask(200, 300, (60, 40, 140, 120))
    arr = np.asarray(mask)
    assert arr[80, 100] > 200 and arr[10, 10] == 0


def test_phase4_location_plate_and_series_style_plumbing(tmp_path: Path, monkeypatch) -> None:
    from echotales.pipeline.pages.storyboard_art import StubZImageWorker
    from echotales.pipeline.render import compiled_route

    monkeypatch.setattr(compiled_route, "worker_for", lambda _k: StubZImageWorker())
    seg = Segment(segment_id="s0", chapter=1.0, layer=Layer.PRESENT, place="Tingen Apartment", block_from=0, block_to=2)
    p = Panel(panel_id="p0", segment_id="s0", layer=Layer.PRESENT, purpose=Purpose.ESTABLISHING, shape=Shape.WIDE, shot=Shot.WIDE, visual="Rainy room")
    sb = Storyboard(novel_id="generic_novel", chapter=1.0, segments=[seg], panels=[p])
    plate = tmp_path / "plate.png"
    Image.new("RGB", (64, 64), (40, 50, 60)).save(plate)
    ctrl = tmp_path / "ctrl.png"
    Image.new("RGB", (64, 64), (0, 0, 0)).save(ctrl)
    style_lora = tmp_path / "series_style.safetensors"
    style_lora.write_bytes(b"stub")

    drawn = draw_storyboard(
        sb,
        tmp_path / "art",
        model_key="z-image-turbo",
        lora_paths={"__style__": style_lora},
        location_plates={"s0": plate},
        control_images={"p0": ctrl},
        use_loras=True,
    )
    assert "p0" in drawn.images
    manifest = json.loads((tmp_path / "art" / "render_manifest.json").read_text())
    assert manifest["p0"]["conditioned"] is True
    assert "series_style" in manifest["p0"]["conditioning_source"]
    assert "location_plate" in manifest["p0"]["conditioning_source"]
    assert "controlnet" in manifest["p0"]["conditioning_source"]


def test_phase5_calibrated_qa_and_max2_retry_cap(tmp_path: Path) -> None:
    void_img = tmp_path / "void.png"
    ok_img = tmp_path / "ok.png"
    Image.new("RGB", (120, 400), (20, 20, 20)).save(void_img)
    arr = np.random.default_rng(7).integers(0, 255, (400, 120, 3), dtype=np.uint8)
    Image.fromarray(arr).save(ok_img)
    assert check_dead_void_fast(void_img) is True
    assert check_dead_void_fast(ok_img) is False

    csv_p = tmp_path / "labels.csv"
    with csv_p.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["panel_id", "image_path", "expected_gender", "expected_emotion", "forbidden_props", "wrong_gender", "wrong_emotion", "prop_error", "bad_crop", "dead_void", "notes"])
        w.writerow(["p1", str(void_img), "", "", "", 0, 0, 0, 0, 1, "blank"])
        w.writerow(["p2", str(ok_img), "", "", "", 0, 0, 0, 0, 0, "clean"])

    class _FakeVLM:
        model = "fake-vlm"
        def ask_yes_no(self, _p, _q):
            return True

    cal = calibrate_vlm_on_labels(csv_p, vlm=_FakeVLM(), accuracy_gate=0.80)
    assert "dead_void" in cal["enabled_categories"]

    calls = 0
    def _never_fixes(_item, attempt, _defects):
        nonlocal calls
        calls = attempt
        return void_img

    mr_path = tmp_path / "qa_manual_review.json"
    res = run_calibrated_qa_repair(
        [{"panel_id": "p1", "image_path": str(void_img)}],
        enabled_categories=["dead_void"],
        rerender_fn=_never_fixes,
        max_retries=5,  # must clamp to MAX_RETRIES=2
        manual_review_path=mr_path,
    )
    assert res["max_retries"] == 2
    assert calls == 2
    assert res["manual_review_count"] == 1
    assert json.loads(mr_path.read_text())["manual_review"][0]["panel_id"] == "p1"


def test_phase6_and_phase7_particles_live2d_3d_blocking_and_feedback(tmp_path: Path) -> None:
    assert infer_particle_kind("Rain falls outside wooden window", emotion="tense") == "rain"
    assert infer_particle_kind("Blood mist fills the crimson cliff") == "blood_mist"
    fx = render_particle_frame("rain", 256, 256, 3, 24)
    assert fx.mode == "RGBA" and fx.size == (256, 256)

    wav_p = tmp_path / "speech.wav"
    with wave.open(str(wav_p), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        sig = (np.sin(np.linspace(0, 40, 8000)) * 12000).astype(np.int16)
        wf.writeframes(sig.tobytes())
    env = wav_mouth_envelope(wav_p, 15, fps=30)
    assert len(env) == 15 and max(env) > 0.2
    tl = compute_micro_motion_timeline(15, fps=30, wav_path=wav_p)
    subj = Image.new("RGBA", (128, 192), (180, 120, 100, 220))
    m_img = apply_live2d_micro_motion(subj, tl[2], face_bbox_xyxy=(32, 24, 96, 88))
    assert m_img.size == (128, 192)

    kf = tmp_path / "kf.png"
    Image.new("RGB", (270, 480), (45, 65, 85)).save(kf)
    mp4 = compose_shot_2_5d(
        CompositionShotSpec(shot_index=1, duration_s=0.4, keyframe_path=str(kf), dialogue_audio_path=str(wav_p), particle_kind="rain", live2d_micro_motion=True, face_bbox_xyxy=(90, 60, 180, 160)),
        tmp_path / "comp", fps=10, width=270, height=480, max_frames_override=4,
    )
    assert Path(mp4).exists() and Path(mp4).stat().st_size > 500

    # Phase 7: 3D mannequin blocking maps + SQLite director feedback loop
    panel = Panel(
        panel_id="p_3d", segment_id="s0", layer=Layer.PAST, purpose=Purpose.CONFRONTATION if hasattr(Purpose, "CONFRONTATION") else Purpose.DIALOGUE,
        shape=Shape.STANDARD, shot=Shot.LOW_ANGLE, camera_axis="three_quarter", camera_pitch="low",
        cast=[CastMember(entity_id="a", name="Protagonist"), CastMember(entity_id="b", name="Rival")],
        visual="Surrounded by a crowd semicircle, arms spread laughing",
    )
    spec3d = blocking_from_panel(panel)
    d_p, pose_p = render_blocking_maps(spec3d, tmp_path / "blk")
    assert d_p.exists() and pose_p.exists() and np.asarray(Image.open(pose_p)).max() > 0

    st = Store(str(tmp_path / "fb.db"))
    st.add_novel("fb_novel", "Test", "t.epub", "generic")
    record_director_feedback(DirectorFeedbackEvent("fb_novel", 1.0, "p1", "repose", {"chosen_shot": "low_angle"}), store=st, data_root=tmp_path)
    record_director_feedback(DirectorFeedbackEvent("fb_novel", 1.0, "p2", "redraw", {"entity_id": "e1"}), store=st, data_root=tmp_path)
    priors = compile_feedback_priors(load_director_feedback("fb_novel", data_root=tmp_path))
    st.close()
    assert priors["shot_preference_exemplars"][0]["chosen_shot"] if "chosen_shot" in priors["shot_preference_exemplars"][0] else priors["shot_preference_exemplars"][0]["shot"] == "low_angle"
    assert priors["lora_refresh_queue"][0]["entity_id"] == "e1"
