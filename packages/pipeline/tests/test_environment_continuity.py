import hashlib
import json
from pathlib import Path

import pytest
from echotales.pipeline.adaptation import _receipt_matches_request, adapt_board
from echotales.pipeline.paths import novel_root
from echotales.pipeline.render.continuity import audit_continuity, plan_continuity
from echotales.pipeline.render.engine import render_batch
from echotales.pipeline.storyboard.schema import Storyboard
from PIL import Image, ImageChops, ImageDraw


def fixture(root):
    board = Storyboard.model_validate({
        "novel_id": "window-fixture", "chapter": 1,
        "segments": [{"segment_id": "room", "chapter": 1, "block_from": 0,
                      "block_to": 4, "layer": "present", "place": "a room"}],
        "panels": [{"panel_id": f"p{i}", "segment_id": "room", "layer": "present",
                    "purpose": "beat", "visual": "Ada stands left of the window",
                    "source_blocks": [i], "cast": [{"entity_id": "ada", "name": "Ada"},
                                                     {"entity_id": "bo", "name": "Bo"}]}
                   for i in range(2)],
    })
    assets = novel_root(board.novel_id, data_root=root) / "continuity"
    assets.mkdir(parents=True)
    plate = Image.new("RGB", (512, 768), (101, 87, 64))
    draw = ImageDraw.Draw(plate)
    draw.rectangle((280, 70, 480, 400), fill=(20, 45, 95))
    draw.line((380, 70, 380, 400), fill="gold", width=7)
    plate.save(assets / "room.png")
    mask = Image.new("L", plate.size, 0)
    ImageDraw.Draw(mask).rectangle((10, 130, 250, 750), fill=255)
    mask.save(assets / "actor.png")

    def asset(name):
        return {"path": name, "sha256": hashlib.sha256((assets / name).read_bytes()).hexdigest()}

    contract = {"require_locked_backgrounds": True,
                "sets": [{"set_id": "room-v1", "segment_id": "room", "layer": "present",
                          "available_from_block": 0, "art_direction": "night; fixed blue window on the right",
                          "views": [{"view_id": "front", "camera": "fixed frontal room view",
                                     "shot": "medium", "plate": asset("room.png")}]}],
                "panels": {f"p{i}": {"set_id": "room-v1", "view_id": "front",
                                       "editable_mask": asset("actor.png"), "visible_cast": ["ada"]}
                           for i in range(2)}}
    path = assets / "ch1.json"
    path.write_text(json.dumps(contract))
    return board, path, contract


def test_integrated_locked_window_off_camera_speaker_and_resume(tmp_path, monkeypatch):
    from echotales.pipeline import adaptation

    board, path, _ = fixture(tmp_path)
    dispatches = []
    original = adaptation._render

    def render(requests, backend):
        dispatches.extend(requests)
        return original(requests, backend)

    monkeypatch.setattr(adaptation, "_render", render)
    result = adapt_board(board, data_root=tmp_path, quality="preview", fmt="both")
    manifest = json.loads(Path(result["manifest"]).read_text())
    assert manifest["continuity_summary"] == {
        "background_locked": 2, "unconstrained": 0, "semantic_verification": "unverified"}
    with Image.open(path.parent / "room.png") as image:
        plate = image.convert("RGB")
    with Image.open(path.parent / "actor.png") as image:
        protected_mask = ImageChops.invert(image)
    for request in dispatches:
        assert "Ada" in request["protected"]["cast"]
        assert "Bo" not in request["protected"]["cast"]
        assert "cast_count" not in request["protected"]
        with Image.open(request["output_path"]) as image:
            delta = ImageChops.difference(image.convert("RGB"), plate)
            assert ImageChops.multiply(delta, protected_mask.convert("RGB")).getbbox() is None
            assert delta.getbbox() is not None
        receipt = manifest["panels"][request["panel_id"]]["receipt"]
        assert _receipt_matches_request(receipt, request, "stub")
        damaged = dict(receipt, background_preservation=None)
        assert not _receipt_matches_request(damaged, request, "stub")
    assert len(board.panels[0].cast) == 2  # Scene cast and dialogue remain intact.
    dispatches.clear()
    assert adapt_board(board, data_root=tmp_path, quality="preview", fmt="both", resume=True)["out_dir"] == result["out_dir"]
    assert dispatches == []
    (path.parent / "room.png").write_bytes(b"changed plate")
    with pytest.raises(ValueError, match="hash mismatch"):
        adapt_board(board, data_root=tmp_path, quality="preview", resume=True)
    assert dispatches == []


@pytest.mark.parametrize("case", ["future", "wrong_layer", "unknown_actor", "missing", "duplicate_view", "wrong_segment"])
def test_scope_and_incomplete_contracts_fail_before_render(tmp_path, case):
    board, path, contract = fixture(tmp_path)
    if case == "future":
        contract["sets"][0]["available_from_block"] = 1
    elif case == "wrong_layer":
        contract["sets"][0]["layer"] = "memory"
    elif case == "unknown_actor":
        contract["panels"]["p0"]["visible_cast"] = ["intruder"]
    elif case == "missing":
        del contract["panels"]["p0"]
    elif case == "duplicate_view":
        contract["sets"][0]["views"] *= 2
    else:
        board.panels[0].segment_id = "elsewhere"
    path.write_text(json.dumps(contract))
    with pytest.raises(ValueError):
        plan_continuity(board, path)


@pytest.mark.parametrize("case", ["all_editable", "all_locked", "soft_mask", "resized", "escape"])
def test_bad_assets_are_rejected(tmp_path, case):
    board, path, contract = fixture(tmp_path)
    mask = path.parent / "actor.png"
    if case == "escape":
        contract["sets"][0]["views"][0]["plate"]["path"] = "../outside.png"
    else:
        image = Image.new("L", (512, 768) if case != "resized" else (64, 64),
                          {"all_editable": 255, "all_locked": 0, "soft_mask": 128, "resized": 0}[case])
        image.save(mask)
        digest = hashlib.sha256(mask.read_bytes()).hexdigest()
        for binding in contract["panels"].values():
            binding["editable_mask"]["sha256"] = digest
    path.write_text(json.dumps(contract))
    with pytest.raises(ValueError):
        plan_continuity(board, path)


def test_no_contract_reports_missing_pixel_continuity(tmp_path):
    board, path, _ = fixture(tmp_path)
    path.unlink()
    plan = plan_continuity(board, path)
    assert plan["unconstrained"] == 2
    assert plan["background_locked"] == 0


def test_engine_rejects_changed_dimensions_before_output(tmp_path):
    board, path, _ = fixture(tmp_path)
    spec = plan_continuity(board, path)["panels"]["p0"]["locked_background"]
    request = {"panel_id": "p0", "prompt": "Ada", "protected": {"actor": "Ada"},
               "width": 256, "height": 384, "seed": 1, "references": [],
               "locked_background": spec, "output_path": str(tmp_path / "output.png")}
    with pytest.raises(ValueError, match="dimensions"):
        render_batch([request], backend="stub")
    assert not (tmp_path / "output.png").exists()


def test_final_pixel_audit_rejects_changed_locked_window(tmp_path):
    board, path, _ = fixture(tmp_path)
    plan = plan_continuity(board, path)
    images = {}
    for panel_id in ("p0", "p1"):
        image = Image.open(path.parent / "room.png").convert("RGB")
        target = tmp_path / f"{panel_id}.png"
        image.save(target)
        images[panel_id] = target
    assert audit_continuity(plan, images)["status"] == "passed"
    image.putpixel((380, 100), (255, 0, 0))
    image.save(images["p1"])
    audit = audit_continuity(plan, images)
    assert audit["status"] == "failed"
    assert audit["critical_failures"][0]["panel_id"] == "p1"
    assert audit["critical_failures"][0]["locked_region_mismatched_pixels"] == 1


def test_editable_mask_cannot_overwrite_declared_window(tmp_path):
    board, path, contract = fixture(tmp_path)
    view = contract["sets"][0]["views"][0]
    view["protected_regions"] = [{"name": "window", "box": [280, 70, 480, 400]}]
    path.write_text(json.dumps(contract))
    assert plan_continuity(board, path)["background_locked"] == 2
    view["protected_regions"] = [{"name": "window", "box": [0, 0, 480, 400]}]
    path.write_text(json.dumps(contract))
    with pytest.raises(ValueError, match="overlaps protected region"):
        plan_continuity(board, path)


def test_single_locked_pixel_does_not_qualify_as_background_preservation(tmp_path):
    board, path, contract = fixture(tmp_path)
    mask = Image.new("L", (512, 768), 255)
    mask.putpixel((0, 0), 0)
    target = path.parent / "actor.png"
    mask.save(target)
    digest = hashlib.sha256(target.read_bytes()).hexdigest()
    for binding in contract["panels"].values():
        binding["editable_mask"]["sha256"] = digest
    path.write_text(json.dumps(contract))
    with pytest.raises(ValueError, match="at least 5%"):
        plan_continuity(board, path)
