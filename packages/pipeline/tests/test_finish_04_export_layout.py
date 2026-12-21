"""Fixtures for Spec 04: in-art lettering, 3-tier rows, font scaling, PDF & webtoon export."""
from __future__ import annotations

from pathlib import Path

import numpy as np
from echotales.pipeline.pages.adapt_export import export_adaptation
from echotales.pipeline.pages.composer import RowItem, layout_page_rows
from echotales.pipeline.storyboard.schema import (
    Layer,
    Letter,
    LetterKind,
    Panel,
    Purpose,
    Storyboard,
)
from PIL import Image


def _solid(path: Path, size: tuple[int, int], color: tuple[int, int, int]) -> Path:
    Image.new("RGB", size, color).save(path)
    return path


def test_finish_04_letters_drawn_on_art_no_white_footer(tmp_path: Path) -> None:
    panel = Panel(
        panel_id="p0",
        segment_id="s",
        layer=Layer.PRESENT,
        purpose=Purpose.BEAT,
        letters=[Letter(kind=LetterKind.SPEECH, text="Hello there")],
    )
    board = Storyboard(novel_id="test", chapter=1, panels=[panel])
    art = _solid(tmp_path / "p0.png", (400, 300), (255, 0, 0))
    result = export_adaptation(board, {"pages": [[0]]}, {"p0": art}, tmp_path / "out", "comic")
    rect = result["formats"]["comic"]["layout"][0]["rect"]
    art_h = round(800 * 300 / 400)
    assert rect[3] - rect[1] == art_h
    with Image.open(result["formats"]["comic"]["paths"][0]) as page:
        crop = np.asarray(page.crop(tuple(rect)))
    non_red = np.any(crop != np.array([255, 0, 0], dtype=np.uint8), axis=2)
    assert int(non_red.sum()) > 500


def test_finish_04_narration_and_sfx_on_art(tmp_path: Path) -> None:
    panel = Panel(
        panel_id="p0",
        segment_id="s",
        layer=Layer.PRESENT,
        purpose=Purpose.BEAT,
        letters=[
            Letter(kind=LetterKind.NARRATION, text="Rain fell."),
            Letter(kind=LetterKind.SFX, text="CRASH"),
        ],
    )
    board = Storyboard(novel_id="test", chapter=1, panels=[panel])
    art = _solid(tmp_path / "p0.png", (400, 300), (30, 90, 180))
    result = export_adaptation(board, {"pages": [[0]]}, {"p0": art}, tmp_path / "out", "comic")
    rect = result["formats"]["comic"]["layout"][0]["rect"]
    art_h = round(800 * 300 / 400)
    assert rect[3] - rect[1] == art_h
    with Image.open(result["formats"]["comic"]["paths"][0]) as page:
        crop = np.asarray(page.crop(tuple(rect)))
    bg = np.array([30, 90, 180], dtype=np.uint8)
    # Narration box sits in the upper corner inside art.
    top_corner = crop[: art_h // 3, :400]
    assert int(np.any(top_corner != bg, axis=2).sum()) > 300
    # SFX composites elsewhere over art pixels.
    rest = crop[:, 400:]
    bottom = crop[art_h // 3 :, :400]
    assert int(np.any(rest != bg, axis=2).sum()) + int(np.any(bottom != bg, axis=2).sum()) > 300


def test_finish_04_screen_card_is_own_panel(tmp_path: Path) -> None:
    panel = Panel(
        panel_id="p0",
        segment_id="s",
        layer=Layer.PRESENT,
        purpose=Purpose.INSERT,
        letters=[Letter(kind=LetterKind.SCREEN, text="Score: 42\nRank: A")],
    )
    board = Storyboard(novel_id="test", chapter=1, panels=[panel])
    art = _solid(tmp_path / "p0.png", (200, 200), (255, 0, 0))
    result = export_adaptation(board, {"pages": [[0]]}, {"p0": art}, tmp_path / "out", "comic")
    entry = result["formats"]["comic"]["layout"][0]
    art_rect = entry["rect"]
    assert art_rect[3] - art_rect[1] == 800
    assert len(entry["cards"]) == 1
    card_rect = entry["cards"][0]["rect"]
    assert card_rect[1] > art_rect[3]
    with Image.open(result["formats"]["comic"]["paths"][0]) as page:
        assert page.getpixel((400, art_rect[1] + 400)) == (255, 0, 0)
        assert page.getpixel((400, (art_rect[3] + card_rect[1]) // 2)) == (255, 255, 255)
        card_crop = np.asarray(page.crop(tuple(card_rect)))
        assert not np.all(card_crop == np.array([255, 0, 0], dtype=np.uint8))


def test_finish_04_three_tier_rows_preserve_order() -> None:
    items = [
        RowItem(0, True, 1.8),
        RowItem(1, False, 0.75),
        RowItem(2, False, 0.75),
        RowItem(3, False, 0.8),
        RowItem(4, False, 0.8),
        RowItem(5, False, 0.8),
    ]
    rows = layout_page_rows(items, 800, gutter=24)
    assert len(rows) <= 3
    assert [idx for row in rows for idx in row] == [0, 1, 2, 3, 4, 5]
    assert rows[0] == [0]


def test_finish_04_pdf_written_and_webtoon_reuses_lettered_panels(tmp_path: Path) -> None:
    panels = [
        Panel(
            panel_id="a",
            segment_id="s",
            layer=Layer.PRESENT,
            purpose=Purpose.HERO,
            letters=[Letter(kind=LetterKind.SPEECH, text="Evidence A", display_text="Shown A")],
        ),
        Panel(
            panel_id="b",
            segment_id="s",
            layer=Layer.PRESENT,
            purpose=Purpose.BEAT,
            letters=[Letter(kind=LetterKind.NARRATION, text="Evidence B", display_omit=True)],
        ),
    ]
    board = Storyboard(novel_id="test", chapter=1, panels=panels)
    images = {
        "a": _solid(tmp_path / "a.png", (100, 100), (200, 40, 40)),
        "b": _solid(tmp_path / "b.png", (100, 100), (40, 200, 40)),
    }
    result = export_adaptation(board, {"pages": [[0, 1]]}, images, tmp_path / "out", "both")
    comic = result["formats"]["comic"]
    webtoon = result["formats"]["webtoon"]
    pdfs = [Path(p) for p in comic["paths"] if Path(p).suffix == ".pdf"]
    assert len(pdfs) == 1 and pdfs[0].is_file() and pdfs[0].stat().st_size > 0
    assert not any(Path(p).suffix == ".pdf" for p in webtoon["paths"])

    def key(item: dict) -> tuple:
        return (
            item["panel_id"],
            item["index"],
            item["kind"],
            item["text"],
            item["display_text"],
            item.get("omitted", False),
        )

    assert [key(item) for item in comic["letters"]] == [key(item) for item in webtoon["letters"]]
    assert comic["letters"][0]["text"] == "Evidence A"
    assert comic["letters"][0]["display_text"] == "Shown A"
    assert comic["letters"][1]["omitted"] is True

    # Omitted narration is not drawn onto panel b's art.
    b_rect = webtoon["layout"][1]["rect"]
    with Image.open(webtoon["paths"][0]) as page:
        b_crop = np.asarray(page.crop(tuple(b_rect)))
    assert np.all(b_crop == np.array([40, 200, 40], dtype=np.uint8))


def test_finish_04_two_column_font_legible(tmp_path: Path) -> None:
    panels = [
        Panel(
            panel_id=f"p{i}",
            segment_id="s",
            layer=Layer.PRESENT,
            purpose=Purpose.BEAT,
            letters=[Letter(kind=LetterKind.SPEECH, text="Two column legible line")],
        )
        for i in range(2)
    ]
    board = Storyboard(novel_id="test", chapter=1, panels=panels)
    images = {p.panel_id: _solid(tmp_path / f"{p.panel_id}.png", (100, 150), (180, 180, 180)) for p in panels}
    result = export_adaptation(board, {"pages": [[0, 1]]}, images, tmp_path / "out", "comic")
    layout = result["formats"]["comic"]["layout"]
    assert layout[0]["rect"][1] == layout[1]["rect"][1]
    assert layout[1]["rect"][0] > layout[0]["rect"][0]
    assert len(result["letters"]) == 2
    assert all(item["font_px"] >= 16 for item in result["letters"])


def test_finish_04_overflow_carries_without_dropping_words(tmp_path: Path) -> None:
    words = [f"Word{i}" for i in range(180)]
    text = " ".join(words)
    panel = Panel(
        panel_id="p0",
        segment_id="s",
        layer=Layer.PRESENT,
        purpose=Purpose.BEAT,
        letters=[Letter(kind=LetterKind.SPEECH, text=text)],
    )
    board = Storyboard(novel_id="test", chapter=1, panels=[panel])
    art = _solid(tmp_path / "p0.png", (400, 160), (220, 60, 60))
    result = export_adaptation(board, {"pages": [[0]]}, {"p0": art}, tmp_path / "out", "comic")
    art_h = round(800 * 160 / 400)
    rect = result["formats"]["comic"]["layout"][0]["rect"]
    assert rect[3] - rect[1] > art_h
    warnings = [w for w in result["formats"]["comic"]["overflow"] if w.get("reason") == "carry_next_panel"]
    assert warnings
    assert all("..." not in w.get("text", "") for w in warnings)
    assert result["letters"][0]["text"] == text
