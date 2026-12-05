"""Pure-function tests for the manga page layout engine (no GPU, no images)."""

import itertools

import pytest

from scripts.diagnostic import manga_pages as m


def _overlap(a, b):
    return not (a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1])


@pytest.mark.parametrize("n", [4, 5, 6])
def test_layout_count_bounds_no_overlap(n):
    rs = m.page_layout(n)
    assert len(rs) == n
    for r in rs:
        assert r[0] >= m.MARGIN and r[1] >= m.MARGIN and r[2] <= m.PAGE_W - m.MARGIN and r[3] <= m.PAGE_H - m.MARGIN
        assert r[2] > r[0] and r[3] > r[1]
    for i, a in enumerate(rs):
        for b in rs[i + 1:]:
            assert not _overlap(a, b)


@pytest.mark.parametrize("n", [4, 5, 6])
def test_layout_reads_right_to_left_then_down(n):
    rs = m.page_layout(n)
    for a, b in itertools.pairwise(rs):
        same_row = a[1] == b[1]
        assert (a[0] > b[0]) if same_row else (b[1] >= a[3])  # same row: next panel is to the left; else it is below


def test_layout_gutters_are_exact_and_page_is_filled():
    rs = m.page_layout(6)
    assert max(r[3] for r in rs) == m.PAGE_H - m.MARGIN
    row = [r for r in rs if r[1] == rs[0][1]]
    assert row[0][0] - row[1][2] == m.GUTTER


def test_layout_unknown_count_raises():
    with pytest.raises(KeyError):
        m.page_layout(3)


def test_cover_crop_box_matches_aspect_and_stays_inside():
    for src, dst in (((768, 960), (900, 400)), ((896, 768), (400, 700)), ((500, 500), (500, 500))):
        x0, y0, x1, y1 = m.cover_crop_box(src, dst, 0.9, 0.05)
        assert 0 <= x0 < x1 <= src[0] and 0 <= y0 < y1 <= src[1]
        assert abs((x1 - x0) / (y1 - y0) - dst[0] / dst[1]) < 0.01


def test_cover_crop_box_focus_moves_crop():
    top = m.cover_crop_box((768, 960), (900, 400), 0.5, 0.0)
    bot = m.cover_crop_box((768, 960), (900, 400), 0.5, 1.0)
    assert top[1] == 0 and bot[3] == 960


def test_map_point_inside_panel_and_clamped():
    panel = (100, 200, 500, 600)
    assert m.map_point((50, 50), (0, 0, 100, 100), panel) == (300, 400)
    assert m.map_point((-500, 900), (0, 0, 100, 100), panel) == (100, 600)


def test_truncate_words():
    assert m.truncate_words("one two three", 9) == "one two three"
    t = m.truncate_words("a b c d e f g h i j k", 9)
    assert t.endswith("...") and len(t.split()) == 9


def test_wrap_text_respects_width_and_keeps_long_word():
    meas = len  # one pixel per character
    out = m.wrap_text("aa bb cc dd", 5, meas)
    assert out == ["aa bb", "cc dd"]
    assert m.wrap_text("abcdefghij kk", 5, meas) == ["abcdefghij", "kk"]
    assert m.wrap_text("", 5, meas) == []


def test_place_bubbles_inside_panel_in_order():
    panel = (100, 100, 500, 400)
    rs = m.place_bubbles(panel, [(260, 110), (240, 100)])
    for r in rs:
        assert panel[0] <= r[0] < r[2] <= panel[2] and panel[1] <= r[1] < r[3] <= panel[3]
    assert rs[0][1] < rs[1][1] and rs[0][2] > rs[1][2]  # first bubble is higher and further right (read first)


def test_place_bubbles_never_leaves_small_panel():
    panel = (0, 0, 300, 200)
    for r in m.place_bubbles(panel, [(280, 120), (280, 120)]):
        assert r[1] >= 0 and r[3] <= 200


def test_tail_tip_stops_short_and_never_overshoots():
    assert m.tail_tip((0, 0), (100, 0), 30) == (70, 0)
    assert m.tail_tip((0, 0), (10, 0), 30) == (5, 0)  # target closer than the stop distance: half way, not behind the bubble


def test_segment_hits_rect():
    assert m.segment_hits_rect((0, 0), (100, 100), (40, 40, 60, 60))
    assert not m.segment_hits_rect((0, 0), (100, 0), (40, 40, 60, 60))


def test_place_bubbles_avoids_the_face_box_and_stays_inside():
    panel = (0, 0, 400, 500)
    face = (250, 20, 390, 200)  # top-right occupied, so the stack must move to another corner
    out = m.place_bubbles(panel, [(200, 100)], face)
    assert m._overlap_area(out[0], face) == 0
    assert out[0][0] >= 16 and out[0][2] <= 384 and out[0][1] >= 16 and out[0][3] <= 484
