import json
from pathlib import Path

import pytest
from echotales.pipeline import adaptation
from echotales.pipeline.storyboard.schema import Shape
from echotales.pipeline.workers_local import fit_size
from test_finish_16_prompt import FakeQwenTokenizer, make_board, render
from test_finish_16_prompt import capture_requests as capture_requests


@pytest.mark.parametrize(("shape", "aspect", "expected"), [
    (Shape.STANDARD, "2:3", (768, 1152)),
    (Shape.WIDE, "16:9", (1280, 704)),
    (Shape.TALL, "9:16", (704, 1280)),
])
def test_zimage_resolution_reaches_dispatch_and_survives_fit_size(
    tmp_path, capture_requests, shape, aspect, expected,
):
    board = make_board()
    board.panels[0].shape = shape
    result = render(tmp_path, board, backend="zimage")
    request, = capture_requests
    sequence = json.loads((Path(result["out_dir"]) / "sequence.json").read_text())
    assert sequence["panels"][0]["aspect_ratio"] == aspect
    assert (request["width"], request["height"]) == expected
    assert fit_size(*expected) == expected


@pytest.mark.parametrize("backend", ["zimage", "klein", "stub"])
def test_locked_plate_dimensions_win(backend):
    assert adaptation._render_dimensions(
        backend, "2:3", {"width": 640, "height": 832, "locked_background": {"plate": {}}},
    ) == (640, 832)


@pytest.mark.parametrize("backend", ["klein", "stub"])
@pytest.mark.parametrize(("aspect", "expected"), [("16:9", (1024, 576)), ("9:16", (576, 1024)), ("2:3", (512, 768))])
def test_other_backends_keep_existing_dimensions(backend, aspect, expected):
    assert adaptation._render_dimensions(backend, aspect, {"locked_background": None}) == expected


def test_oversized_appearance_and_rationale_leave_essentials_and_template_room(
    tmp_path, capture_requests, monkeypatch,
):
    from echotales.pipeline.bible import design

    original = design.build_design_plan

    def giant_design(*args, **kwargs):
        result = original(*args, **kwargs)
        info = result["panels"]["p"]
        info["design_clauses"] = {"m": "oversizedappearance " * 150}
        info["world_style"]["lighting"] = "paper lantern"
        return result

    monkeypatch.setattr(design, "build_design_plan", giant_design)
    board = make_board()
    board.panels[0].shot_reason = "oversizedrationale " * 450
    render(tmp_path, board, backend="zimage")
    request, = capture_requests
    for clause in (
        "painterly webtoon artwork", " shot", "Mira", "stone chamber", "folds an envelope",
        "late afternoon", "paper lantern",
    ):
        assert clause in request["prompt"]
    for clause in ("oversizedappearance", "oversizedrationale"):
        assert clause not in request["prompt"]
    assert set(request["protected"]).isdisjoint({"m", "directing_rationale"})


def test_injectable_budget_counter_counts_template_overhead():
    from echotales.pipeline.persona.prompt import fit_tiers_to_budget

    assert fit_tiers_to_budget(
        [["cast and action"], ["low priority wording"]], 512,
        token_counter=lambda text: 507 + len(text.split()),
    ) == "cast and action"


def test_dispatched_prompt_accounts_for_template_overhead(tmp_path, capture_requests):
    from echotales.pipeline.render.coverage import check_token_limit

    board = make_board()
    rationale = " ".join(["rationale"] * 390)
    board.panels[0].shot_reason = rationale
    render(tmp_path, board, backend="zimage")
    request, = capture_requests
    assert len((request["prompt"] + ", " + rationale).split()) < 440
    assert rationale not in request["prompt"]
    assert check_token_limit(FakeQwenTokenizer(), request["prompt"], thinking=True) <= 512
