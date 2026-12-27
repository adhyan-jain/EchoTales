from echotales.pipeline.storyboard.schema import Shot, Storyboard
from echotales.pipeline.storyboard.sequence import plan_sequence


def _board(panels, place="stone hall"):
    return Storyboard.model_validate({
        "novel_id": "invented",
        "chapter": 1,
        "segments": [{
            "segment_id": "s1",
            "chapter": 1,
            "block_from": 0,
            "block_to": len(panels),
            "layer": "present",
            "place": place,
            "story_time": "afternoon",
        }],
        "panels": panels,
    })


def _p(pid, visual, cast=("m",), shot="medium", block=0):
    return {
        "panel_id": pid,
        "segment_id": "s1",
        "layer": "present",
        "purpose": "beat",
        "shot": shot,
        "visual": visual,
        "cast": [{"entity_id": cid, "name": cid.title()} for cid in cast],
        "source_blocks": [block],
    }


def test_four_quiet_panels_vary_shot_and_subject_from_own_text():
    board = _board([
        _p("p0", "Mira waits beside the table", block=0),
        _p("p1", "Mira's hands fold a strip of linen", block=1),
        _p("p2", "Mira stares at the brass lantern", block=2),
        _p("p3", "Mira turns away toward the corridor", block=3),
        _p("p4", "Mira sits quietly in the shadow", block=4),
    ])
    plan = plan_sequence(board)
    by_id = {row["panel_id"]: row for row in plan["panels"]}

    # Consecutive varied shots must not repeat.
    shots = [by_id[f"p{i}"]["shot"] for i in range(5)]
    assert all(shots[i] != shots[i - 1] for i in range(1, len(shots)))
    assert by_id["p1"]["subject_focus"] == "hands"
    assert "brass lantern" in by_id["p2"]["subject_focus"]
    assert by_id["p3"]["subject_focus"] == "back view"
    assert by_id["p4"]["subject_focus"] == "wide view"
    # Subjects come only from each panel's own text, never neighboring panels.
    assert "brass lantern" not in by_id["p1"].get("subject_focus", "")
    assert "linen" not in by_id["p2"].get("subject_focus", "")


def test_forced_identical_shots_run_is_still_broken():
    board = _board([
        _p("p0", "Bram rests against the pillar", block=0),
        _p("p1", "Bram grips his wooden cane", block=1),
        _p("p2", "Bram looks at the closed gate", block=2),
        _p("p3", "Bram walks away along the wall", block=3),
    ])
    forced = {f"p{i}": (Shot.MEDIUM,) for i in range(4)}
    plan = plan_sequence(board, subject_shots=forced)
    shots = [row["shot"] for row in plan["panels"]]
    assert len(set(shots)) >= 3
    assert all(shots[i] != shots[i - 1] for i in range(1, len(shots)))
    assert plan["panels"][1]["subject_focus"] == "hands"
    assert "closed gate" in plan["panels"][2]["subject_focus"]
    assert plan["panels"][3]["subject_focus"] == "back view"


def test_three_panel_run_is_untouched():
    board = _board([
        _p("p0", "Mira waits beside the table", block=0),
        _p("p1", "Mira's hands fold a strip of linen", block=1),
        _p("p2", "Mira stares at the brass lantern", block=2),
    ])
    plan = plan_sequence(board)
    assert all("subject_focus" not in row for row in plan["panels"])


def test_different_cast_breaks_run():
    board = _board([
        _p("p0", "Mira waits", cast=("m",), block=0),
        _p("p1", "Mira's hands twitch", cast=("m",), block=1),
        _p("p2", "Bram stares at the brass lantern", cast=("b",), block=2),
        _p("p3", "Mira turns away", cast=("m",), block=3),
    ])
    plan = plan_sequence(board)
    assert all("subject_focus" not in row for row in plan["panels"])
