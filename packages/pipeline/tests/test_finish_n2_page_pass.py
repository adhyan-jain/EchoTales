import json
from copy import deepcopy

import pytest
from echotales.pipeline.pages import adapt_export
from echotales.pipeline.pages import grammar_lettering as gl
from echotales.pipeline.pages.storyboard_style import LayerStyle, StyleTable
from echotales.pipeline.render import anchor
from echotales.pipeline.storyboard.schema import (
    CastMember,
    Layer,
    Letter,
    LetterKind,
    Panel,
    Purpose,
    Shape,
    Storyboard,
)
from PIL import Image
from test_adapt_export import solid_art

_SPEAKER = CastMember(entity_id="speaker", name="Speaker")


def _panel(panel_id, *letters, text_only=False, segment="s", layer=Layer.PRESENT, cast=()):
    return Panel(
        panel_id=panel_id,
        segment_id=segment,
        layer=layer,
        purpose=Purpose.BEAT,
        shape=Shape.TEXT_ONLY if text_only else Shape.STANDARD,
        cast=list(cast),
        letters=list(letters),
    )


def _letter(text, kind=LetterKind.NARRATION, **kwargs):
    return Letter(kind=kind, text=text, source_span_id=f"span-{text}", **kwargs)


def _export(tmp_path, panels, plan=None, *, size=(120, 150)):
    board = Storyboard(novel_id="synthetic-page-pass", chapter=1, panels=panels)
    plan = plan if plan is not None else {"pages": [list(range(len(panels)))]}
    before_board, before_plan = board.model_dump(), deepcopy(plan)
    images = {
        p.panel_id: solid_art(tmp_path / f"{p.panel_id}.png", size)
        for p in panels
        if p.shape != Shape.TEXT_ONLY
    }
    result = adapt_export.export_adaptation(board, plan, images, tmp_path / "out", "comic")
    assert board.model_dump() == before_board and plan == before_plan
    assert [
        (r["panel_id"], r["index"], r["kind"], r["text"], r["source_span_id"])
        for r in result["letters"]
    ] == [
        (p.panel_id, i, letter.kind, letter.text, letter.source_span_id)
        for p in panels
        for i, letter in enumerate(p.letters)
    ]
    return result, result["formats"]["comic"]


@pytest.fixture(autouse=True)
def _synthetic_detector(monkeypatch):
    monkeypatch.setattr(anchor, "detect_panel_boxes", lambda _: None)


@pytest.fixture
def drawn_letters(monkeypatch):
    drawn = []
    draw = gl.draw_letter

    def record(frame, measured, box, tip, **kwargs):
        drawn.append((measured, box, tip, kwargs["layer"]))
        return draw(frame, measured, box, tip, **kwargs)

    monkeypatch.setattr(gl, "draw_letter", record)
    return drawn


def test_consecutive_captions_prepend_to_next_art_and_last_captions_append(
    tmp_path,
    monkeypatch,
    drawn_letters,
):
    monkeypatch.setattr(
        anchor,
        "detect_panel_boxes",
        lambda _: {
            "faces": [(50, 120, 100, 180)],
            "persons": None,
        },
    )
    panels = [
        _panel("before"),
        _panel("opening", _letter("First caption.", speaker_id="speaker"), text_only=True),
        _panel("middle", _letter("Second caption.", LetterKind.TIME_PLACE), text_only=True),
        _panel("host", _letter("Host line.", LetterKind.SPEECH), cast=[_SPEAKER]),
        _panel("closing", _letter("Third caption."), text_only=True),
        _panel("last", _letter("Fourth caption."), text_only=True),
    ]
    result, comic = _export(tmp_path, panels, {"pages": [[0], [1, 2], [3], [4, 5]]})
    assert [item["panel_id"] for item in comic["layout"]] == ["before", "host"]
    assert comic["layout"][1]["folded_from"] == ["opening", "middle", "closing", "last"]
    assert result["plan"]["pages"] == [[0], [1]]
    assert result["plan"]["panel_ids"] == ["before", "host"]
    assert result["plan"]["folded_into"] == {p.panel_id: "host" for p in (panels[1:3] + panels[4:])}
    layout = json.loads((tmp_path / "out" / "export_layout.json").read_text())
    assert layout == {"plan": result["plan"], "formats": {"comic": comic["layout"]}}
    assert [gl.letter_display_text(m.letter) for m, _, _, _ in drawn_letters] == [
        "First caption.",
        "Second caption.",
        "Host line.",
        "Third caption.",
        "Fourth caption.",
    ]
    captions = [(m, box, tip) for m, box, tip, _ in drawn_letters if m.kind == LetterKind.NARRATION]
    assert len(captions) == 4
    assert all(m.letter.speaker_id is None and tip is None for m, _, tip in captions)
    positions = [(box[1], box[0]) for _, box, _ in captions]
    assert positions == sorted(positions)
    assert all(box[3] <= (800 * 150 // 120) // 3 for _, box, _ in captions)


@pytest.mark.parametrize(
    ("caption_layer", "art_layer"),
    [
        (Layer.IMAGINED, Layer.PRESENT),
        (Layer.PRESENT, Layer.IMAGINED),
        (Layer.PRESENT, Layer.PRESENT),
    ],
)
def test_caption_needs_a_host_in_its_segment_and_layer(tmp_path, caption_layer, art_layer):
    panels = [
        _panel("foreign-before", segment="different", layer=caption_layer),
        _panel("caption", _letter("An isolated beat."), text_only=True, layer=caption_layer),
        _panel("foreign-after", segment="different", layer=caption_layer),
    ]
    if caption_layer != art_layer:
        panels.append(_panel("other-layer", layer=art_layer))
    result, comic = _export(tmp_path, panels)
    assert [item["panel_id"] for item in comic["layout"]] == [p.panel_id for p in panels]
    assert not result["plan"]["folded_into"]


def test_imagined_caption_keeps_imagined_host_styling(tmp_path, drawn_letters):
    panels = [
        _panel("caption", _letter("A possible future."), layer=Layer.IMAGINED, text_only=True),
        _panel("host", layer=Layer.IMAGINED),
    ]
    _, comic = _export(tmp_path, panels)
    assert comic["layout"][0]["folded_from"] == ["caption"]
    assert drawn_letters[0][3].grade == "imagined"


def test_caption_prefers_the_next_eligible_host_in_its_layer(tmp_path):
    panels = [
        _panel("previous"),
        _panel("caption", _letter("The door closes."), text_only=True),
        _panel("imagined", layer=Layer.IMAGINED),
        _panel("later"),
    ]
    result, _ = _export(tmp_path, panels)
    assert result["plan"]["folded_into"] == {"caption": "later"}


def test_screen_structured_and_mixed_panels_keep_their_slots(tmp_path):
    screen = _letter("Score: 42\nRank: A", LetterKind.SCREEN)
    caption = _letter("A caption.")
    panels = [
        _panel("screen", screen, text_only=True),
        _panel("mixed-screen", caption, screen, text_only=True),
        _panel("mixed-dialogue", caption, _letter("Wait.", LetterKind.SPEECH), text_only=True),
        _panel("diagram", _letter("Core -> Conduit\nConduit -> Seal"), text_only=True),
        _panel("host"),
    ]
    plan = {
        "pages": [[0, 1, 2, 3, 4]],
        "panels": [{"panel_id": "diagram", "modalities": ["diagram"]}],
    }
    result, comic = _export(tmp_path, panels, plan)
    assert [item["panel_id"] for item in comic["layout"]] == [p.panel_id for p in panels]
    assert not result["plan"]["folded_into"]
    assert comic["layout"][1]["cards"][0]["kind"] == "screen"
    assert [r["font_px"] for r in result["letters"] if r["panel_id"] == "diagram"] == [21]


@pytest.mark.parametrize("silence", ["……", "...", "—", " \n\t"])
def test_silent_letters_keep_evidence_and_empty_pages_are_removed(tmp_path, drawn_letters, silence):
    rewritten = {"display_text": silence} if silence.strip() else {}
    panels = [
        _panel("before"),
        _panel(
            "silent", _letter("Evidence" if rewritten else silence, **rewritten), text_only=True
        ),
        _panel("empty", text_only=True),
        _panel("after", _letter(silence)),
    ]
    result, comic = _export(tmp_path, panels, {"pages": [[0], [1, 2], [3]]})
    assert result["plan"]["pages"] == [[0], [1]]
    assert result["plan"]["panel_ids"] == ["before", "after"]
    assert result["plan"]["dropped_panels"] == ["silent", "empty"]
    assert [(r["panel_id"], r["page"]) for r in comic["layout"]] == [("before", 1), ("after", 2)]
    assert all(
        r["display_omit"] and r["omitted"] and r["display_text"] == silence
        for r in result["letters"]
    )
    assert drawn_letters == []


def test_all_silent_export_retains_receipts_without_blank_pages(tmp_path):
    panels = [_panel("silent", _letter("……"), text_only=True)]
    result, comic = _export(tmp_path, panels)
    assert result["plan"]["pages"] == []
    assert comic["layout"] == comic["paths"] == []
    assert result["letters"][0]["display_omit"] is True


_BALLOON_SENTENCES = [
    "We should bring the spare keys and leave them by the side door so everybody can get inside after work",
    "If the weather clears before lunch we can take the longer road past the park and meet at the bridge",
    "For now keep the gate closed and call me when the others arrive because the front bell has stopped working",
]


@pytest.mark.parametrize(
    ("kind", "punctuation"),
    [
        (LetterKind.SPEECH, "."),
        (LetterKind.THOUGHT, ";"),
        (LetterKind.SPEECH, "—"),
    ],
)
def test_long_balloon_splits_at_boundaries_in_a_400px_tile(
    tmp_path,
    monkeypatch,
    drawn_letters,
    kind,
    punctuation,
):
    # Two columns plus the regular gutter give an exact 400 px art tile.
    monkeypatch.setattr(adapt_export, "_WIDTH", 824)
    monkeypatch.setattr(adapt_export, "_WORDY", 99)  # by itself this much talk now takes a whole row
    monkeypatch.setattr(
        anchor,
        "detect_panel_boxes",
        lambda _: {
            "faces": [(330, 125, 365, 160)],
            "persons": None,
        },
    )
    fragments = [line + punctuation for line in _BALLOON_SENTENCES]
    display = "  ".join(fragments)
    assert len(display.split()) == 60
    panels = [
        _panel(
            "talk",
            _letter("Source wording.", kind, display_text=display, speaker_id="speaker"),
            cast=[_SPEAKER],
        ),
        _panel("spare", _letter("Wait.", LetterKind.SPEECH)),
    ]
    # Thought balloons have more padding around the words and need taller art for three chunks.
    art_h = 900 if kind == LetterKind.THOUGHT else 590
    result, comic = _export(tmp_path, panels, size=(400, art_h))
    assert comic["layout"][0]["rect"][2] == 400
    # Widened balloons may hold two sentences each; a cut anywhere but a sentence end is the fault.
    pieces = result["letters"][0]["fragments"]
    assert 2 <= len(pieces) <= 3 and all(any(piece.endswith(end) for end in fragments) for piece in pieces)
    assert " ".join(result["letters"][0]["fragments"]) == " ".join(display.split())
    balloons = [x for x in drawn_letters if x[0].letter.source_span_id == "span-Source wording."]
    assert comic["overflow"] == []
    assert [gl.letter_display_text(m.letter) for m, _, _, _ in balloons] == pieces
    assert [m.continued for m, _, _, _ in balloons] == [False] + [True] * (len(pieces) - 1)
    assert balloons[0][2] is not None and all(tip is None for _, _, tip, _ in balloons[1:])
    for m, (x0, y0, x1, y1), _, _ in balloons:
        assert m.font_px >= 16
        assert (x1 - x0) * (y1 - y0) < 0.30 * 400 * art_h
        assert y1 - y0 <= 0.45 * art_h
    assert result["letters"][1]["fragments"] == ["Wait."]


def test_carried_balloon_fragments_cover_the_whole_display(tmp_path, drawn_letters):
    display = " ".join(line + "." for line in _BALLOON_SENTENCES * 2)
    panels = [_panel("talk", _letter("Source wording.", LetterKind.SPEECH, display_text=display))]
    result, comic = _export(tmp_path, panels, size=(400, 100))
    assert any(item["reason"] == "carry_next_panel" for item in comic["overflow"])
    fragments = result["letters"][0]["fragments"]
    assert " ".join(fragments) == display
    assert [gl.letter_display_text(m.letter) for m, _, _, _ in drawn_letters] == fragments


def test_export_avoids_faces_when_speaker_mapping_abstains(tmp_path, monkeypatch, drawn_letters):
    face = (10, 10, 220, 130)
    monkeypatch.setattr(
        anchor,
        "detect_panel_boxes",
        lambda _: {
            "faces": [face, (540, 200, 640, 310)],
            "persons": None,
        },
    )
    panel = _panel(
        "crowd", _letter("Wait.", LetterKind.SPEECH, speaker_id="speaker"), cast=[_SPEAKER]
    )
    _export(tmp_path, [panel])
    [(_, (x0, y0, x1, y1), tip, _)] = drawn_letters
    assert x0 >= face[2] or y0 >= face[3] or x1 <= face[0] or y1 <= face[1]
    assert tip is None


def test_tail_skips_an_unnamed_face_and_can_reach_its_own(monkeypatch):
    # Fix the balloon position so both calls use the same tail path.
    monkeypatch.setattr(gl.CostMap, "best", lambda *args: (16, 16))
    speaker = (113, 70, 153, 110)
    bystander = (94, 57, 103, 76)
    style, layer = StyleTable(width=800), LayerStyle()
    letter = _letter("Wait.", LetterKind.SPEECH, speaker_id="speaker")
    measured = gl.measure(0, letter, style, layer, panel_w=400, panel_h=400)

    def tip(avoid_faces):
        placements, _ = gl.place_panel(
            "p",
            (0, 0, 400, 400),
            [measured],
            style=style,
            layer=layer,
            weight=None,
            faces={"speaker": speaker},
            obstacles=[],
            centroid=None,
            avoid_faces=avoid_faces,
        )
        chunk, box, point = placements[0]
        if point is not None:
            extent = gl.draw_letter(
                Image.new("RGB", (400, 400)),
                chunk,
                box,
                point,
                style=style,
                layer=layer,
                on_dark=False,
            )
            assert extent != box
        return point

    assert tip([speaker]) is not None
    assert tip([speaker, bystander]) is None
