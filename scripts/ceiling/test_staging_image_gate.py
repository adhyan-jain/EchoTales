"""Unit tests for staging_layout and staging_image_gate."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from PIL import Image

from scripts.ceiling.ccip_utils import FaceBox, PersonBox
from scripts.ceiling.staging_image_gate import count_behind_focus_overlaps, evaluate_image_staging
from scripts.ceiling.staging_layout import needs_layout_controlnet, render_staging_layout_depth


def _fake_face(box: tuple[int, int, int, int]) -> FaceBox:
    return FaceBox(Image.new("RGB", (16, 16)), True, 0.9, box, box)


def test_layout_controlnet_selection_and_generation(tmp_path: Path) -> None:
    st_solo = SimpleNamespace(population="solo", bg_relation="none", formation="none")
    assert not needs_layout_controlnet(st_solo)

    st_rows = SimpleNamespace(population="crowd", bg_relation="ritual_same_direction", formation="rows_facing_focus")
    assert needs_layout_controlnet(st_rows)
    out = tmp_path / "rows.png"
    im = render_staging_layout_depth(st_rows, 512, 640, out_path=out)
    assert out.exists()
    assert im.size == (512, 640)

    st_standoff = SimpleNamespace(population="crowd", bg_relation="hostile_far_side", formation="standoff_two_sides")
    assert needs_layout_controlnet(st_standoff)
    im2 = render_staging_layout_depth(st_standoff, 512, 640)
    assert im2.size == (512, 640)


def test_image_staging_solo_pass_and_fail(tmp_path: Path) -> None:
    img = tmp_path / "p.png"
    Image.new("RGB", (512, 640)).save(img)
    st = SimpleNamespace(sentinel_id="s_solo", population="solo", bg_relation="none", formation="none")

    res_ok = evaluate_image_staging(st, img, persons=[PersonBox(0.9, (100, 100, 400, 600))], faces=[_fake_face((200, 120, 300, 220))])
    assert res_ok.passed and res_ok.rule == "solo"

    res_fail = evaluate_image_staging(
        st,
        img,
        persons=[PersonBox(0.9, (100, 100, 400, 600)), PersonBox(0.7, (320, 150, 460, 500))],
        faces=[_fake_face((200, 120, 300, 220))],
    )
    assert not res_fail.passed and res_fail.person_count == 2


def test_image_staging_faceless_bg_and_ritual_rows(tmp_path: Path) -> None:
    img = tmp_path / "p.png"
    Image.new("RGB", (512, 640)).save(img)

    st_bg = SimpleNamespace(sentinel_id="s_bg", population="solo_faceless_bg", bg_relation="allied_behind", formation="none")
    assert evaluate_image_staging(
        st_bg,
        img,
        persons=[PersonBox(0.9, (120, 100, 360, 600)), PersonBox(0.5, (20, 180, 90, 400))],
        faces=[_fake_face((200, 120, 280, 200))],
    ).passed
    assert not evaluate_image_staging(
        st_bg,
        img,
        persons=[PersonBox(0.9, (120, 100, 360, 600)), PersonBox(0.6, (20, 180, 90, 400))],
        faces=[_fake_face((200, 120, 280, 200)), _fake_face((30, 190, 70, 230))],
    ).passed

    st_ritual = SimpleNamespace(sentinel_id="s_ritual", population="crowd", bg_relation="ritual_same_direction", formation="rows_facing_focus")
    assert evaluate_image_staging(
        st_ritual,
        img,
        persons=[PersonBox(0.85, (200, 240, 310, 380)), PersonBox(0.8, (100, 420, 220, 600)), PersonBox(0.78, (290, 420, 410, 600))],
        faces=[],
    ).passed
    assert not evaluate_image_staging(
        st_ritual,
        img,
        persons=[PersonBox(0.85, (200, 240, 310, 380)), PersonBox(0.8, (100, 420, 220, 600))],
        faces=[_fake_face((220, 250, 260, 290)), _fake_face((140, 440, 180, 480))],
    ).passed


def test_nobody_behind_focus_overlap() -> None:
    # Overlapping secondary figure behind foreground focus -> 1 overlap
    p_overlap = [PersonBox(0.9, (100, 100, 400, 600)), PersonBox(0.7, (250, 180, 430, 500))]
    assert count_behind_focus_overlaps(p_overlap) == 1
    # Disjoint two-side standoff -> 0 overlaps
    p_disjoint = [PersonBox(0.9, (40, 150, 210, 600)), PersonBox(0.8, (320, 220, 470, 540))]
    assert count_behind_focus_overlaps(p_disjoint) == 0


def test_ritual_pose_skeleton_generated(tmp_path: Path) -> None:
    from scripts.ceiling.staging_layout import render_staging_pose_image

    st_rows = SimpleNamespace(population="crowd", bg_relation="ritual_same_direction", formation="rows_facing_focus")
    out = tmp_path / "pose.png"
    im = render_staging_pose_image(st_rows, 512, 640, out_path=out)
    assert out.exists()
    assert im.size == (512, 640)
    # Non-black pixels drawn for skeletons
    assert im.getextrema()[0][1] > 0


def test_crowd_hostile_far_side_allows_rank_overlap(tmp_path: Path) -> None:
    img = tmp_path / "crowd.png"
    Image.new("RGB", (512, 640)).save(img)
    st = SimpleNamespace(sentinel_id="s05", population="crowd", bg_relation="hostile_far_side", formation="standoff_two_sides")
    # Crowd in ranks on the far side naturally has overlapping 2D person boxes
    persons = [
        PersonBox(0.9, (180, 160, 320, 520)),
        PersonBox(0.85, (230, 170, 360, 510)),
        PersonBox(0.8, (100, 180, 210, 500)),
    ]
    res = evaluate_image_staging(st, img, persons=persons, faces=[])
    assert res.passed, res.detail


def test_small_group_allied_conversing_passes(tmp_path: Path) -> None:
    img = tmp_path / "group.png"
    Image.new("RGB", (512, 640)).save(img)
    st = SimpleNamespace(sentinel_id="s09", population="small_group", bg_relation="allied_behind", formation="none")
    persons = [
        PersonBox(0.9, (100, 120, 260, 580)),
        PersonBox(0.88, (210, 130, 360, 570)),
        PersonBox(0.82, (340, 140, 470, 560)),
    ]
    res = evaluate_image_staging(st, img, persons=persons, faces=[])
    assert res.passed, res.detail
