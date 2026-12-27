"""Synthetic checks for speaker tails, lettering legibility, and overflow."""

import sys
from itertools import pairwise
from types import SimpleNamespace

import numpy as np
from echotales.pipeline.pages import grammar_lettering as gl
from echotales.pipeline.pages.storyboard_style import LayerStyle, StyleTable
from echotales.pipeline.render import anchor
from echotales.pipeline.storyboard.schema import CastMember, Letter, LetterKind
from PIL import Image, ImageDraw


def test_finish_03_cached_detector_and_fallback(monkeypatch, caplog):
    loads = []
    downloads = []
    session_config = {}

    def inference_session(path, *, sess_options, providers):
        loads.append((path, providers))
        return SimpleNamespace(run=lambda *_: [np.zeros((1, 5, 1))])

    def download(repo, filename, *, local_files_only):
        downloads.append((repo, filename, local_files_only))
        return filename

    ort = SimpleNamespace(
        InferenceSession=None,
        SessionOptions=lambda: SimpleNamespace(add_session_config_entry=session_config.__setitem__),
    )
    monkeypatch.setitem(sys.modules, "onnxruntime", ort)
    monkeypatch.setitem(sys.modules, "huggingface_hub", SimpleNamespace(hf_hub_download=download))
    monkeypatch.setattr(ort, "InferenceSession", inference_session)
    monkeypatch.setattr(anchor, "_warned_no_detector", False, raising=False)
    loader = getattr(anchor, "_load_session", None)
    if loader:
        loader.cache_clear()
    picture = Image.new("RGB", (64, 64))
    try:
        assert anchor.detect_faces(picture) == anchor.detect_faces(picture) == []
        assert loads == [("face_detect_v1.4_s/model.onnx", ["CPUExecutionProvider"])]
        assert session_config == {"session.intra_op.allow_spinning": "0"}
        assert downloads == [("deepghs/anime_face_detection", "face_detect_v1.4_s/model.onnx", True)]
        loader.cache_clear()

        def unavailable(*args, **kwargs):
            raise OSError("detector unavailable")

        monkeypatch.setattr(ort, "InferenceSession", unavailable)
        assert anchor.safe_detect_faces(picture) is None
        assert anchor.detect_panel_boxes(picture) == {"faces": None, "persons": None}
        assert len([r for r in caplog.records if r.name == anchor.__name__]) == 1
        assert anchor.map_faces_to_cast(
            [{"self_id": "a", "index": 0}], None, None
        ) == {}
    finally:
        if loader:
            loader.cache_clear()


def test_finish_03_speaker_mapping_and_no_sole_face_guess():
    left, right = (30, 40, 60, 80), (240, 60, 270, 90)
    box = (10, 10, 80, 30)
    assert gl.tail_target(box, {"a": left}, "off-panel", [left], (50, 70), 12) is None
    assert gl.tail_target(box, {}, "off-panel", [], (50, 70), 12) is None
    assert gl.tail_target(box, {"a": left}, "a", [left], None, 12) == (45, 42)

    cast = [CastMember(entity_id="b", name="B"), CastMember(entity_id="a", name="A")]
    blocking = {"actors": [{"entity_id": "b", "position": "right"}, {"entity_id": "a", "position": "left"}]}
    assert gl.map_speakers_to_boxes(cast, [right, left], spatial_blocking=blocking) == {"a": left, "b": right}
    assert gl.map_speakers_to_boxes(cast, [left, right]) == {}
    assert gl.map_speakers_to_boxes(cast, None, spatial_blocking=blocking) == {}
    assert gl.map_speakers_to_boxes(cast[:1], [left, right], [(200, 50, 300, 180)]) == {"b": right}
    blocking["actors"][1]["position"] = "right"
    assert gl.map_speakers_to_boxes(cast, [left, right], spatial_blocking=blocking) == {}


def test_finish_03_tail_clearance_and_blocking(monkeypatch):
    style = StyleTable(width=800)
    layer = LayerStyle()
    speech = Letter(kind=LetterKind.SPEECH, text="Wait", speaker_id="a")
    caption = Letter(kind=LetterKind.NARRATION, text="Later")
    first = gl.Measured(0, speech, speech.kind, ["WAIT"], 20, (60, 32))
    second = gl.Measured(1, caption, caption.kind, ["Later"], 20, (72, 44))
    rect = (0, 0, 440, 240)
    speaker = (360, 92, 400, 132)

    def place(measured, faces):
        return gl.place_panel("p", rect, measured, style=style, layer=layer, weight=None,
                              faces=faces, obstacles=[], centroid=None, redo=lambda m, _: m)[0]

    placed = place([first, second], {"a": speaker})
    assert len(placed) == 2
    _, first_box, tip = placed[0]
    assert tip is not None
    _, (x0, y0, x1, y1), _ = placed[1]
    cx, cy = (first_box[0] + first_box[2]) / 2, (first_box[1] + first_box[3]) / 2
    for x in range(first_box[2] + 1, tip[0]):
        y = cy + (tip[1] - cy) * (x - cx) / (tip[0] - cx)
        assert not (x0 <= x <= x1 and y0 <= y <= y1)

    # Pin the boxes so the target ray would pierce a bystander or an earlier balloon.
    monkeypatch.setattr(gl.CostMap, "best", lambda *args: (16, 16))
    assert place([first], {"a": speaker, "b": (108, 40, 148, 72)})[0][2] is None
    positions = iter([(108, 40), (16, 16)])
    monkeypatch.setattr(gl.CostMap, "best", lambda *args: next(positions))
    assert place([second, first], {"a": speaker})[1][2] is None


def test_finish_03_legible_font_floor():
    speech = Letter(kind=LetterKind.SPEECH, text="A long line " * 80)
    style = StyleTable(width=388, min_font_px=12)
    for page_w, minimum in [(800, 16), (1200, 24), (1600, 32)]:
        m = gl.measure(0, speech, style, LayerStyle(), panel_w=388, panel_h=250,
                       page_w=page_w, scale_down=0.78)
        assert m.font_px >= minimum


def test_finish_03_overflow_splits_without_dropping_text():
    words = [f"Word{i}," for i in range(400)]
    speech = Letter(kind=LetterKind.SPEECH, text=" ".join(words), speaker_id="a", source_span_id="evidence")
    style = StyleTable(width=800)
    layer = LayerStyle()
    dimensions = {"panel_w": 388, "panel_h": 260, "page_w": 800}
    m = gl.measure(0, speech, style, layer, **dimensions, carry_overflow=True)
    assert m.lost and m.lost.split() == words[-len(m.lost.split()):]
    chunks = gl.split_measured(m, style, layer, **dimensions)
    assert len(chunks) > 1 and not chunks[-1].lost
    assert all(c.letter.speaker_id == "a" and c.letter.source_span_id == "evidence" for c in chunks)
    assert all(c.lines and "..." not in " ".join(c.lines) for c in chunks)
    # Speech is set in capitals, so lines compare upper-cased; `lost` stays in source case.
    assert [word for c in chunks for line in c.lines for word in line.split()] == [w.upper() for w in words]

    short = gl.measure(0, speech.model_copy(update={"text": " ".join(words[:24])}), style, layer,
                       panel_w=388, panel_h=600, max_h=80, carry_overflow=True)
    assert short.lost
    placed, overflow = gl.place_panel("p", (0, 0, 388, 600), [short], style=style, layer=layer,
                                     weight=None, faces={"a": (300, 80, 320, 110)}, obstacles=[], centroid=None)
    assert len(placed) > 1 and placed[0][2] is not None and all(tip is None for _, _, tip in placed[1:])
    assert all(item.reason == "continued" for item in overflow)
    assert [word for chunk, _, _ in placed for line in chunk.lines for word in line.split()] == [w.upper() for w in words[:24]]

    # A full panel must carry the unread text exactly once, including any measured remainder.
    blocked, overflow = gl.place_panel("p", (0, 0, 388, 260), [m], style=style, layer=layer, weight=None,
                                      faces={}, obstacles=[(0, 0, 388, 260)], centroid=None)
    assert not blocked
    assert [(item.reason, item.lost_text) for item in overflow] == [("carry_next_panel", speech.text)]


def test_finish_03_display_text_drawn_preserves_evidence_text(monkeypatch):
    class DisplayLetter(Letter):
        display_text: str | None = None

    letter = DisplayLetter(kind=LetterKind.SHOUT, text="Evidence line", display_text="Visible words",
                           source_span_id="span-03")
    style = StyleTable(width=800)
    layer = LayerStyle()
    m = gl.measure(0, letter, style, layer, panel_w=388, panel_h=260)
    drawn = []
    monkeypatch.setattr(ImageDraw.ImageDraw, "text", lambda self, xy, text, **kwargs: drawn.append(text))
    gl.draw_letter(Image.new("RGB", (388, 260)), m, (30, 30, 30 + m.size[0], 30 + m.size[1]),
                   None, style=style, layer=layer, on_dark=False)
    assert " ".join(drawn) == "VISIBLE WORDS"
    assert letter.text == "Evidence line" and letter.source_span_id == "span-03"

    _, overflow = gl.place_panel("p", (0, 0, 388, 260), [m], style=style, layer=layer, weight=None,
                                 faces={}, obstacles=[(0, 0, 388, 260)], centroid=None)
    assert [(item.reason, item.lost_text) for item in overflow] == [("carry_next_panel", "Visible words")]
    assert gl.letter_display_text(letter.model_copy(update={"display_text": ""})) == "Evidence line"


def test_a_footnote_number_is_evidence_but_is_not_drawn() -> None:
    letter = Letter(kind=LetterKind.SPEECH, text="An old driver [1].", source_span_id="s1", speaker_id="a")
    assert gl.letter_display_text(letter) == "An old driver."
    assert letter.text == "An old driver [1]."


def _speeches(*texts):
    style, layer = StyleTable(width=800), LayerStyle()
    return style, layer, [gl.measure(i, Letter(kind=LetterKind.SPEECH, text=t, source_span_id=f"s{i}", speaker_id="a"),
                                     style, layer, panel_w=388, panel_h=600) for i, t in enumerate(texts)]


def test_a_later_balloon_is_never_above_or_left_of_the_one_before_even_to_spare_a_face():
    style, layer, measured = _speeches("Come down from there at once.", "We have waited long enough.", "Answer me now.")
    placed, over = gl.place_panel("p", (0, 0, 388, 600), measured, style=style, layer=layer, weight=None,
                                  faces={"a": (90, 250, 300, 560)}, obstacles=[], centroid=None)
    for (_, one, _), (_, two, _) in pairwise(placed):
        assert two[1] >= one[3] or (two[1] >= one[1] and two[0] >= one[2])
    # What found no room is the tail of the reading order, not a hole in it.
    gone = [o.idx for o in over if o.reason == "carry_next_panel"]
    assert [m.idx for m, _, _ in placed] + gone == [0, 1, 2]


def test_words_go_below_the_picture_before_they_cover_a_large_face_but_may_cover_a_tiny_one():
    style, layer, measured = _speeches("Come down from there at once.")
    big, over = gl.place_panel("p", (0, 0, 388, 600), measured, style=style, layer=layer, weight=None,
                               faces={"a": (10, 10, 380, 590)}, obstacles=[], centroid=None)
    assert not big and [o.reason for o in over] == ["carry_next_panel"]
    crowd = [(x, y, x + 30, y + 40) for x in range(0, 388, 40) for y in range(0, 600, 50)]
    small, over = gl.place_panel("p", (0, 0, 388, 600), measured, style=style, layer=layer, weight=None,
                                 faces={}, avoid_faces=crowd, obstacles=[], centroid=None)
    assert len(small) == 1 and not over


def test_the_one_person_drawn_large_speaks_though_onlookers_have_faces_too():
    large, tiny = (100, 100, 300, 350), (10, 10, 30, 40)
    cast = [CastMember(entity_id="a", name="A", persona_id="", look_id="", invented=False, look="x", look_source="")]
    assert gl.map_speakers_to_boxes(cast, [tiny, large]) == {"a": large}
    assert gl.map_speakers_to_boxes(cast, [large, (320, 100, 380, 340)]) == {}
