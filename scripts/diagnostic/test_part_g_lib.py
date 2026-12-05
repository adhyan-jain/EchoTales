import numpy as np
import pytest

from scripts.diagnostic import part_g_lib as g


def test_tone_roots_and_compound():
    assert g.tone_to_emotion("furious") == ("anger", 3, "furious")
    assert g.tone_to_emotion("calm_no_regret")[0] == "serenity"
    assert g.tone_to_emotion("dread_ominous")[0] == "fear"
    assert g.tone_to_emotion("respectful") == ("neutral", 1, "respectful")
    assert g.tone_to_emotion("zzz") == ("neutral", 1, None)
    assert g.tone_to_emotion(None) == ("neutral", 1, None)


def test_coverage_reports_unmapped():
    c = g.tone_coverage(["furious", "furious", "zzz", "polite"])
    assert c["distinct"] == 3 and c["emotional"] == 1 and c["neutral_known"] == 1 and c["unmapped"] == ["zzz"]


def test_turbo_tag_gates_weak_tones():
    assert g.turbo_tag_for("anger", 3) == "[angry]"
    assert g.turbo_tag_for("anger", 1) == ""
    assert g.turbo_tag_for("sadness", 2) == ""
    assert g.turbo_tag_for("whisper", 1) == "[whispering]"
    assert g.turbo_tag_for("neutral", 3) == ""


def test_ser_accuracy_excludes_undefined_and_zero_denominator():
    rows = [{"category": "rage", "predicted": "ang"}, {"category": "rage", "predicted": "neu"},
            {"category": "fear", "predicted": "ang"}, {"category": "calm", "predicted": None}]
    r = g.ser_accuracy(rows)
    assert (r["correct"], r["scored"], r["excluded"], r["accuracy"]) == (1, 2, 2, 0.5)
    assert g.ser_accuracy([{"category": "fear", "predicted": "ang"}])["accuracy"] is None


def test_semitone_range_octave_and_sparse():
    f0 = np.concatenate([np.full(50, 100.0), np.full(50, 200.0)])
    assert g.semitone_range(f0) == pytest.approx(12.0, abs=0.01)
    assert g.semitone_range(np.array([100.0, np.nan])) is None


def test_rms_range_and_peak_and_clip():
    sr = 16000
    t = np.arange(sr) / sr
    y = np.sin(2 * np.pi * 200 * t) * np.where(t < 0.5, 0.1, 0.5)
    assert g.rms_db_range(y, sr) > 10
    assert g.true_peak_db(np.array([0.5, -1.0])) == pytest.approx(0.0)
    assert g.clip_fraction(np.array([1.0, 0.2, -1.0, 0.1])) == 0.5
    assert g.rms_db_range(np.zeros(10), sr) is None


def test_cohens_d():
    assert g.cohens_d([3, 4, 5], [1, 2, 3]) == pytest.approx(2.0)
    assert g.cohens_d([1], [2, 3]) is None
    assert g.cohens_d([1, 1], [1, 1]) is None


def test_tag_spoken():
    assert g.tag_spoken("he said laughs loudly", "[laugh]")
    assert not g.tag_spoken("ha ha ha", "[laugh]")


def test_duck_envelope_lowers_then_recovers():
    sr = 8000
    active = np.zeros(sr * 2, bool)
    active[sr // 2 : sr] = True
    env = g.duck_envelope(active, sr, depth_db=-12.0)
    assert env[:100].min() > 0.99
    assert env[sr - 200] < g.db_to_lin(-12.0) * 1.1
    assert env[-1] > 0.95


def test_voice_activity_marks_tone_not_silence():
    sr = 16000
    y = np.concatenate([np.zeros(sr), 0.3 * np.sin(np.arange(sr) * 0.1)])
    va = g.voice_activity(y, sr)
    assert not va[:sr // 2].any() and va[-sr // 2 :].all()


def test_limiter_holds_ceiling():
    y = np.sin(np.linspace(0, 50, 20000)) * 2.0
    out = g.soft_limiter(y, ceiling_db=-1.0)
    assert np.abs(out).max() <= g.db_to_lin(-1.0) + 1e-6


def test_room_tone_level_and_determinism():
    a, b = g.room_tone(1.0, 16000, -58.0, seed=1), g.room_tone(1.0, 16000, -58.0, seed=1)
    assert np.array_equal(a, b)
    assert 20 * np.log10(np.sqrt((a**2).mean())) == pytest.approx(-58.0, abs=0.5)


def test_blind_trials_hide_condition_and_are_reproducible():
    conds = {"x": [f"x{i}.wav" for i in range(6)], "y": [f"y{i}.wav" for i in range(6)]}
    pub, key = g.blind_trials(conds, seed=3)
    pub2, key2 = g.blind_trials(conds, seed=3)
    assert pub == pub2 and key == key2 and len(pub) == 6
    assert all("x" not in p["A"] and "y" not in p["A"] for p in pub)
    assert {k["A"] for k in key.values()} == {"x", "y"}
    with pytest.raises(ValueError):
        g.blind_trials({"x": ["a"]})


def test_procedural_beds_have_expected_shape():
    w = g.wind_bed(2.0, 8000, seed=2)
    assert w.size == 16000 and np.sqrt((w**2).mean()) == pytest.approx(1.0, abs=1e-6)
    assert np.array_equal(w, g.wind_bed(2.0, 8000, seed=2))
    f = g.robe_flap(8000)
    assert np.abs(f).max() == pytest.approx(1.0) and np.abs(f[-200:]).max() < 0.05
    assert np.abs(g.gong(8000)).max() == pytest.approx(1.0)


def test_voice_activity_keeps_input_length():
    y = np.ones(16000 + 123) * 0.3
    assert g.voice_activity(y, 16000).size == y.size
