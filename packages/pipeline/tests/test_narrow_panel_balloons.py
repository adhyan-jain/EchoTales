from echotales.pipeline.pages import grammar_lettering as gl
from echotales.pipeline.pages.storyboard_style import StyleTable
from echotales.pipeline.storyboard.schema import Letter, LetterKind


def _setup(page_w=800):
    style = StyleTable(width=page_w, font_px=38, min_font_px=32)
    return style, style.layer("present")


def test_narrow_panel_widens_balloon_before_growing_tall():
    style, layer = _setup(800)
    panel_w, panel_h = 388, 560
    line = Letter(
        kind=LetterKind.SPEECH,
        text="Hold the gate shut until the night watch arrives from the lower bridge.",
        speaker_id="mira",
    )
    m = gl.measure(0, line, style, layer, panel_w=panel_w, panel_h=panel_h, carry_overflow=True, page_w=800)
    w, h = m.size
    # Widening should turn a tall narrow column into a compact box well inside the panel width.
    assert w > panel_w * 0.45
    assert w <= panel_w
    assert h <= w * 1.25


def test_long_line_splits_at_sentences_keeps_every_word_and_clears_face():
    style, layer = _setup(800)
    panel_w, panel_h = 388, 560
    text = (
        "The north sluice is already leaking badly. "
        "Two lanterns went out along the stairs. "
        "We have maybe ten minutes before the cellar floods."
    )
    line = Letter(kind=LetterKind.SPEECH, text=text, speaker_id="mira")
    m = gl.measure(0, line, style, layer, panel_w=panel_w, panel_h=panel_h, carry_overflow=True, page_w=800)
    parts = gl.split_oversized_balloon(m, style, layer, art_w=panel_w, art_h=panel_h)

    # Every word preserved in order.
    joined = " ".join(gl.letter_display_text(p.letter) for p in parts)
    assert joined.split() == text.split()
    # Split at sentence ends when possible.
    if len(parts) > 1:
        for part in parts[:-1]:
            assert gl.letter_display_text(part.letter).rstrip().endswith((".", "!", "?"))
    # Every chunk fits inside the narrow panel width.
    assert all(p.size[0] <= panel_w for p in parts)

    # Detected face in the centre of the narrow panel must stay completely clear.
    face = (130, 190, 260, 330)
    placed, over = gl.place_panel(
        "p_narrow", (0, 0, panel_w, panel_h), parts,
        style=style, layer=layer, weight=None,
        faces={"mira": face}, avoid_faces=[face],
        obstacles=[], centroid=None,
    )
    assert placed, f"expected at least one placed balloon, overflow={over}"
    for _cur, box, _tip in placed:
        x0, y0, x1, y1 = box
        # Strictly inside the panel.
        assert x0 >= 0 and y0 >= 0 and x1 <= panel_w and y1 <= panel_h
        # Does not overlap the detected face box.
        overlaps = x0 < face[2] and x1 > face[0] and y0 < face[3] and y1 > face[1]
        assert not overlaps, f"balloon {box} overlapped face {face}"

    # No word is dropped across placed + carried chunks.
    placed_words = " ".join(gl.letter_display_text(cur.letter) for cur, _, _ in placed).split()
    carried_words = " ".join(o.lost_text for o in over if o.reason == "carry_next_panel").split()
    assert placed_words + carried_words == text.split()


def test_costmap_never_returns_box_hanging_outside_panel():
    rect = (10, 20, 310, 220)
    cm = gl.CostMap(rect, cell=16, weight=None, faces=[], obstacles=[])
    for size in ((120, 50), (255, 45), (275, 40)):
        pos = cm.best(size, align=None, margin=12, prev_row=0)
        if pos is not None:
            x, y = pos
            assert rect[0] <= x and x + size[0] <= rect[2]
            assert rect[1] <= y and y + size[1] <= rect[3]


def test_a_centred_box_is_placed_beside_a_face_and_never_dropped():
    import numpy as np
    from echotales.pipeline.pages.grammar_lettering import CostMap

    cm = CostMap.__new__(CostMap)
    cm.rect, cm.cell, cm.rows, cm.cols = (0, 0, 400, 400), 8, 50, 50
    cm.cost, cm.occ, cm.faces = np.zeros((50, 50)), np.zeros((50, 50)), [(150, 0, 250, 200)]
    x, y = cm.best((120, 60), "center", 8, 0)
    assert x == 140 and y >= 200
    cm.faces = [(0, 0, 400, 400)]
    assert cm.best((120, 60), "center", 8, 0) is not None
