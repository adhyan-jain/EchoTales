import json
from pathlib import Path

import pytest
from echotales.pipeline.pages.adapt_export import export_adaptation
from echotales.pipeline.storyboard.schema import (
    Layer,
    Letter,
    LetterKind,
    Panel,
    Purpose,
    Shape,
    Storyboard,
)
from echotales.pipeline.storyboard.sequence import plan_sequence
from PIL import Image


def solid_art(path: Path, size: tuple[int, int] = (90, 150)) -> Path:
    Image.new("RGB", size, (180, 40, 80)).save(path)
    return path


def test_export_both_preserves_plan_and_letters(tmp_path: Path):
    panels = [
        Panel(panel_id="a", segment_id="s", layer=Layer.PRESENT, purpose=Purpose.HERO,
              letters=[Letter(kind=LetterKind.SPEECH, text="Hello there")]),
        Panel(panel_id="b", segment_id="s", layer=Layer.IMAGINED, purpose=Purpose.INSERT,
              letters=[Letter(kind=LetterKind.SCREEN, text="Score: 42\nRank: A")]),
        Panel(panel_id="c", segment_id="s", layer=Layer.PRESENT, purpose=Purpose.NAME_CARD,
              shape=Shape.TEXT_ONLY, letters=[Letter(kind=LetterKind.NARRATION, text="A long story " * 100)]),
    ]
    board = Storyboard(novel_id="test", chapter=1, panels=panels)
    images = {panel.panel_id: solid_art(tmp_path / f"{panel.panel_id}.png") for panel in panels[:2]}
    plan = plan_sequence(board)
    result = export_adaptation(board, plan, images, tmp_path / "out", "both")
    json.dumps(result)
    assert [item["text"] for item in result["letters"]] == [p.letters[0].text for p in panels]
    for fmt in ("comic", "webtoon"):
        data = result["formats"][fmt]
        # The former grey narration band is folded into the preceding present-layer art.
        assert [p["panel_id"] for p in data["layout"]] == ["a", "b"]
        assert data["layout"][0]["folded_from"] == ["c"]
        assert all(Path(path).is_file() for path in data["paths"])
        assert [p["page"] for p in data["layout"]] == [
            j + 1 for j, page in enumerate(result["plan"]["pages"]) for _ in page
        ]
        with Image.open(data["paths"][0]) as page:
            assert page.width == 800
    assert any(Path(path).suffix == ".pdf" for path in result["formats"]["comic"]["paths"])
    panel_c = next(item for item in result["letters"] if item["panel_id"] == "c")
    assert panel_c["text"] == panels[2].letters[0].text
    assert "..." not in panel_c["text"]
    assert not any("..." in item.get("text", "") for item in result["overflow"] if item.get("panel_id") == "c")


def test_rejects_invalid_plan_and_missing_art(tmp_path: Path):
    board = Storyboard(novel_id="test", chapter=1, panels=[Panel(panel_id="a", segment_id="s", layer=Layer.PRESENT, purpose=Purpose.BEAT)])
    with pytest.raises(ValueError):
        export_adaptation(board, {"pages": [[0, 0]]}, {}, tmp_path, "comic")
    with pytest.raises(FileNotFoundError):
        export_adaptation(board, {"pages": [[0]]}, {}, tmp_path, "comic")


def test_comic_pairs_panels_and_webtoon_stacks_them(tmp_path: Path):
    panels = [Panel(panel_id=str(i), segment_id="s", layer=Layer.PRESENT,
                    purpose=Purpose.HERO if i == 2 else Purpose.BEAT,
                    letters=[Letter(kind=LetterKind.SPEECH, text=f"Line {i}")]) for i in range(3)]
    board = Storyboard(novel_id="test", chapter=1, panels=panels)
    images = {}
    for panel in panels:
        path = tmp_path / f"{panel.panel_id}.png"
        Image.new("RGB", (100, 200), "red").save(path)
        images[panel.panel_id] = path
    result = export_adaptation(board, {"pages": [[0, 1, 2]]}, images, tmp_path / "out", "both")
    comic = result["formats"]["comic"]["layout"]
    scroll = result["formats"]["webtoon"]["layout"]
    assert comic[0]["rect"][1] == comic[1]["rect"][1]
    assert comic[1]["rect"][0] > comic[0]["rect"][0]
    assert comic[2]["rect"][0] == 0 and comic[2]["rect"][2] == 800
    assert scroll[1]["rect"][1] > scroll[0]["rect"][3]
    assert all(item["rect"][0] == 0 and item["rect"][2] == 800 for item in scroll)
    assert [item["text"] for item in result["letters"]] == ["Line 0", "Line 1", "Line 2"]


def test_art_follows_aspect_and_comic_respects_wide_art(tmp_path: Path):
    panels = [Panel(panel_id=str(i), segment_id="s", layer=Layer.PRESENT, purpose=Purpose.BEAT)
              for i in range(2)]
    board = Storyboard(novel_id="test", chapter=1, panels=panels)
    images = {}
    for panel, size in zip(panels, [(100, 200), (200, 100)], strict=True):
        path = tmp_path / f"{panel.panel_id}.png"
        Image.new("RGB", size, "red").save(path)
        images[panel.panel_id] = path
    result = export_adaptation(board, {"pages": [[0, 1]]}, images, tmp_path / "out", "both")
    scroll = result["formats"]["webtoon"]["layout"]
    portrait_height = scroll[0]["rect"][3] - scroll[0]["rect"][1]
    assert portrait_height == 2 * 800
    comic = result["formats"]["comic"]["layout"]
    assert comic[1]["rect"][1] >= comic[0]["rect"][3]
    with Image.open(result["formats"]["webtoon"]["paths"][0]) as page:
        assert page.getpixel((100, scroll[0]["rect"][1] + 50)) == (255, 0, 0)


def test_extreme_art_ratio_is_reported(tmp_path: Path):
    panel = Panel(panel_id="a", segment_id="s", layer=Layer.PRESENT, purpose=Purpose.BEAT)
    board = Storyboard(novel_id="test", chapter=1, panels=[panel])
    path = tmp_path / "art.png"
    Image.new("RGB", (20, 200), "red").save(path)
    result = export_adaptation(board, {"pages": [[0]]}, {"a": path}, tmp_path / "out", "webtoon")
    assert any("art height capped" in item["reason"] for item in result["overflow"])


def test_neighbours_of_very_different_height_get_a_row_each(tmp_path: Path):
    panels = [Panel(panel_id=str(i), segment_id="s", layer=Layer.PRESENT, purpose=Purpose.BEAT) for i in range(2)]
    images = {str(i): solid_art(tmp_path / f"{i}.png", size) for i, size in enumerate([(90, 180), (90, 100)])}
    result = export_adaptation(Storyboard(novel_id="test", chapter=1, panels=panels), {"pages": [[0, 1]]}, images,
                               tmp_path / "out", "comic")
    first, second = (item["rect"] for item in result["formats"]["comic"]["layout"])
    assert second[0] == 0 and second[1] >= first[3]  # beside each other they left a hole under the short one
