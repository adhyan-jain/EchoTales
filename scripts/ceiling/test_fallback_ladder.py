"""Step 5 fallback ladder: synthetic shot tables only, zero GPU, zero real novel text."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import pytest

from scripts.ceiling import fallback_ladder as fl

MD = """## D3 shot reliability (8 samples per shot type)
| shot type | identity | attire | must_not_show | shot type achieved | pass (identity+attire+must_not_show) |
|---|---|---|---|---|---|
| single_cu | 8/8 | 8/8 | 8/8 | 8/8 | 8/8 |
| single_ms | 7/8 | 8/8 | 8/8 | 8/8 | 7/8 |
| two_shot | 0/8 | 7/8 | 8/8 | 8/8 | 0/8 |
| ots | 7/8 | 8/8 | 8/8 | 8/8 | 7/8 |
| crowd_wide | n/a (no named cast) | 1/8 | 8/8 | 8/8 | 1/8 |
| establishing | n/a (no named cast) | 8/8 | 0/8 | 7/8 | 0/8 |

## D1 notes
| other | 1/2 |
"""

TABLE = {"single_cu": (8, 8), "single_ms": (7, 8), "two_shot": (0, 8), "ots": (7, 8), "crowd_wide": (1, 8), "establishing": (0, 8)}


@dataclass
class P:
    panel_id: str = "p1"
    shot_framing: str = "medium shot"
    subject_ref: str = "hero"
    subject_action_and_emotion: str = ""
    setting_anchor: str = ""
    is_extreme_closeup: bool = False


def test_parse_table_reads_last_column_and_stops_at_next_section() -> None:
    assert fl.parse_shot_table(MD) == TABLE


def test_parse_table_missing_section_raises() -> None:
    with pytest.raises(ValueError):
        fl.parse_shot_table("# nothing here")


def test_reliability_zero_denominator_is_zero_not_crash() -> None:
    assert fl.reliability({"ots": (0, 0)}, "ots") == 0.0
    assert fl.reliability(TABLE, "single_cu") == 1.0


@pytest.mark.parametrize(
    "framing,ref,xcu,expected",
    [
        ("Extreme close-up of an eye", "hero", True, "single_cu"),
        ("close-up on his face", "hero", False, "single_cu"),
        ("Medium dramatic webtoon shot", "hero", False, "single_ms"),
        ("over-the-shoulder shot", "hero", False, "ots"),
        ("two-shot of both men", "hero", False, "two_shot"),
        ("wide shot of the square", "GROUP:crowd", False, "crowd_wide"),
        ("wide establishing shot", "none", False, "establishing"),
    ],
)
def test_classify_shot(framing: str, ref: str, xcu: bool, expected: str) -> None:
    assert fl.classify_shot(framing, ref, xcu) == expected


def test_two_shot_steps_down_to_ots_which_keeps_both_people() -> None:
    p = P(shot_framing="two-shot", subject_action_and_emotion="argue", setting_anchor="hall")
    assert fl.next_shot(p, "two_shot", TABLE, tried=()) == "ots"


def test_never_steps_to_a_less_reliable_shot() -> None:
    p = P(shot_framing="crowd", subject_ref="GROUP:x", setting_anchor="square")
    # crowd_wide 1/8; establishing 0/8 is worse and also drops nothing named, but must not be chosen
    assert fl.next_shot(p, "crowd_wide", TABLE, tried=()) is None


def test_single_cu_has_nowhere_to_go() -> None:
    assert fl.next_shot(P(is_extreme_closeup=True), "single_cu", TABLE, tried=()) is None


def test_ms_with_body_action_cannot_drop_to_close_up() -> None:
    p = P(subject_action_and_emotion="kneels and bows", setting_anchor="temple")
    assert fl.next_shot(p, "single_ms", TABLE, tried=()) is None


def test_ms_with_no_action_or_setting_may_drop_to_close_up() -> None:
    p = P(subject_action_and_emotion="", setting_anchor="")
    assert fl.next_shot(p, "single_ms", TABLE, tried=()) == "single_cu"


def test_named_cast_is_never_dropped_for_a_castless_shot() -> None:
    p = P(subject_ref="hero", subject_action_and_emotion="", setting_anchor="")
    t = dict(TABLE, establishing=(8, 8), crowd_wide=(8, 8))
    assert fl.next_shot(p, "single_ms", t, tried=()) == "single_cu"  # not establishing/crowd


def test_tried_shots_are_excluded() -> None:
    p = P(subject_action_and_emotion="", setting_anchor="")
    assert fl.next_shot(p, "single_ms", TABLE, tried=("single_cu",)) is None


def test_tie_breaks_by_canonical_order_deterministically() -> None:
    t = dict(TABLE, two_shot=(7, 8))
    p = P(shot_framing="two-shot", setting_anchor="hall")
    # ots ties two_shot's own 7/8; the failed shot itself is never re-picked
    assert fl.next_shot(p, "two_shot", t, tried=()) == "ots"


def test_failure_reasons_lists_each_failing_gate() -> None:
    qa = {"prop_error": "FAIL", "setting_error": "PASS", "extra_faces": True, "baked_text": False}
    assert fl.failure_reasons(qa) == ["prop_error", "extra_faces"]
    assert fl.failure_reasons({}) == []


def test_fallback_panel_rewrites_framing_and_logs(tmp_path: Path) -> None:
    p = P(shot_framing="two-shot", setting_anchor="hall", subject_action_and_emotion="argue")
    log = tmp_path / "sub" / "fb.jsonl"
    new, ev = fl.fallback_panel(p, {"extra_faces": True}, TABLE, tried=(), log_path=log)
    assert new is not p and p.shot_framing == "two-shot"
    assert fl.classify_shot(new.shot_framing, new.subject_ref, new.is_extreme_closeup) == "ots"
    rows = [json.loads(x) for x in log.read_text().splitlines()]
    assert rows == [ev]
    assert ev["panel_id"] == "p1" and ev["from_shot"] == "two_shot" and ev["to_shot"] == "ots"
    assert ev["reason"] == ["extra_faces"]


def test_fallback_panel_logs_exhaustion_and_returns_none(tmp_path: Path) -> None:
    log = tmp_path / "fb.jsonl"
    new, ev = fl.fallback_panel(P(is_extreme_closeup=True), {"baked_text": True}, TABLE, tried=(), log_path=log)
    assert new is None and ev["to_shot"] is None
    assert json.loads(log.read_text())["to_shot"] is None


def test_extreme_close_up_flag_follows_target_shot() -> None:
    p = P(subject_action_and_emotion="", setting_anchor="")
    new, _ = fl.fallback_panel(p, {"baked_text": True}, TABLE, tried=(), log_path=None)
    assert new is not None and new.is_extreme_closeup is True


def test_ladder_is_off_by_default_and_env_enables(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ECHOTALES_FALLBACK_LADDER", raising=False)
    assert fl.ladder_enabled() is False
    for v in ("1", "true", "on"):
        monkeypatch.setenv("ECHOTALES_FALLBACK_LADDER", v)
        assert fl.ladder_enabled() is True
    monkeypatch.setenv("ECHOTALES_FALLBACK_LADDER", "0")
    assert fl.ladder_enabled() is False


def test_module_has_no_novel_specific_strings() -> None:
    src = Path(fl.__file__).read_text(encoding="utf-8").lower()
    for word in ("fang", "yuan", "klein", "lotm", "reverend"):
        assert word not in src
