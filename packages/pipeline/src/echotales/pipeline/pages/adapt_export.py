"""Export a sequence plan as comic pages and/or a vertical webtoon."""
from __future__ import annotations

from pathlib import Path

from echotales.pipeline.pages import grammar_lettering as gl
from echotales.pipeline.pages.export import export_pages
from echotales.pipeline.pages.infographics import (
    extract_structured_graphic,
    render_infographic_card,
)
from echotales.pipeline.pages.storyboard_render import grade_imagined
from echotales.pipeline.pages.storyboard_style import StyleTable
from echotales.pipeline.storyboard.schema import Layer, LetterKind, Purpose, Shape, Storyboard
from PIL import Image, ImageDraw, ImageOps

_WIDTH = 800
_PAD = 24


def _tile(panel, image: Path | None, tile_width: int, *, modalities: tuple[str, ...] = ()) -> tuple[Image.Image, list[dict], list[dict]]:
    style = StyleTable(width=tile_width, font_px=64, min_font_px=56)
    layer = style.layer(panel.layer.value)
    width = tile_width - 2 * _PAD
    chunks: list[Image.Image] = []
    letters: list[dict] = []
    overflow: list[dict] = []
    if panel.shape != Shape.TEXT_ONLY:
        if image is None or not Path(image).is_file():
            raise FileNotFoundError(f"Missing artwork for panel {panel.panel_id!r}: {image}")
        with Image.open(image) as source:
            natural_height = max(1, round(width * source.height / source.width))
            # Bound pathological aspect ratios without cutting any part of the image.
            art_h = min(natural_height, width * 3)
            art = ImageOps.contain(source.convert("RGB"), (width, art_h), Image.Resampling.LANCZOS)
            if natural_height > art_h:
                overflow.append({"panel_id": panel.panel_id, "reason": "art height capped; image contained without cropping"})
        if panel.layer == Layer.IMAGINED:
            art = grade_imagined(art)
        frame = Image.new("RGB", (width, art_h), (35, 38, 46) if panel.layer == Layer.IMAGINED else (245, 245, 245))
        frame.paste(art, ((width - art.width) // 2, (art_h - art.height) // 2))
        if panel.layer == Layer.IMAGINED:
            ImageDraw.Draw(frame).rectangle((2, 2, width - 3, art_h - 3), outline=(85, 127, 180), width=5)
        chunks.append(frame)
    for idx, letter in enumerate(panel.letters):
        structured = (
            bool(set(modalities) & {"diagram", "abstract_mechanics"})
            and extract_structured_graphic(letter.text, modalities=modalities) is not None
        )
        if letter.kind == LetterKind.SCREEN or structured:
            chunk = render_infographic_card(letter.text, width, modalities=modalities)
        else:
            m = gl.measure(idx, letter, style, layer, panel_w=width, panel_h=2000, carry_overflow=True)
            if m.kind == LetterKind.SFX:
                chunk = Image.new("RGB", (max(width, m.size[0] + 40), m.size[1] + 40), "white")
                gl.draw_sfx(chunk, m, (20, 20))
            else:
                chunk = Image.new("RGB", (max(width, m.size[0] + 80), m.size[1] + 80), "white")
                x = (chunk.width - m.size[0]) // 2
                gl.draw_letter(chunk, m, (x, 40, x + m.size[0], 40 + m.size[1]), None,
                               style=style, layer=layer, on_dark=False, emotion=panel.emotion)
            if chunk.width > width:
                overflow.append({"panel_id": panel.panel_id, "letter_index": idx, "reason": "letter scaled to fit width", "text": letter.text})
                chunk = ImageOps.contain(chunk, (width, chunk.height), Image.Resampling.LANCZOS)
        chunks.append(chunk)
        letters.append({"panel_id": panel.panel_id, "index": idx, "kind": letter.kind.value, "text": letter.text})
    if not chunks:
        chunks.append(Image.new("RGB", (width, 50), "white"))
    height = sum(c.height for c in chunks) + 12 * (len(chunks) - 1)
    tile = Image.new("RGB", (tile_width, height + 2 * _PAD), "white")
    y = _PAD
    for chunk in chunks:
        tile.paste(chunk, ((tile_width - chunk.width) // 2, y))
        y += chunk.height + 12
    return tile, letters, overflow


def export_adaptation(board: Storyboard, plan: dict, images: dict[str, Path], out_dir: Path, fmt: str) -> dict:
    """Export planned pages. Returned paths, layout and overflow are JSON-compatible.

    Missing art and malformed plans fail explicitly; lettering is carried in full.
    """
    if fmt not in {"comic", "webtoon", "both"}:
        raise ValueError(f"Unknown format: {fmt!r}")
    pages = plan.get("pages")
    if not isinstance(pages, list) or not pages or any(not isinstance(p, list) or not p for p in pages):
        raise ValueError("plan must contain nonempty pages")
    indices = [i for page in pages for i in page]
    if any(type(i) is not int for i in indices) or indices != list(range(len(board.panels))):
        raise ValueError("plan pages must contain every storyboard panel exactly once, in order")
    if len({p.panel_id for p in board.panels}) != len(board.panels):
        raise ValueError("panel IDs must be unique")
    panel_modalities = {
        row.get("panel_id"): tuple(row.get("modalities", ()))
        for row in plan.get("panels", [])
        if isinstance(row, dict)
    }
    out = {"formats": {}, "overflow": [], "letters": []}
    for kind in (["comic", "webtoon"] if fmt == "both" else [fmt]):
        rendered = []
        target = Path(out_dir) / kind
        target.mkdir(parents=True, exist_ok=True)
        layout = []
        format_overflow = []
        format_letters = []
        for number, page in enumerate(pages, 1):
            rows = []
            if kind == "comic":
                pending = []
                pending_ratio = None
                for i in page:
                    panel = board.panels[i]
                    ratio = None
                    path = images.get(panel.panel_id)
                    if panel.shape != Shape.TEXT_ONLY and path is not None and Path(path).is_file():
                        with Image.open(path) as source:
                            ratio = source.width / source.height
                    wide = (ratio is not None and ratio >= 1.5) or panel.is_hero_beat or panel.purpose in {Purpose.HERO, Purpose.ESTABLISHING} or panel.shape in {Shape.WIDE, Shape.BLEED, Shape.TEXT_ONLY}
                    if wide:
                        if pending:
                            rows.append(pending)
                            pending = []
                        rows.append([i])
                    else:
                        if pending and ratio is not None and pending_ratio is not None and max(ratio, pending_ratio) > 2 * min(ratio, pending_ratio):
                            rows.append(pending)
                            pending = []
                        pending.append(i)
                        pending_ratio = ratio
                        if len(pending) == 2:
                            rows.append(pending)
                            pending = []
                if pending:
                    rows.append(pending)
            else:
                rows = [[i] for i in page]
            row_tiles = []
            for row in rows:
                tile_width = (_WIDTH - 24 * (len(row) - 1)) // len(row)
                items = []
                for i in row:
                    panel = board.panels[i]
                    tile, letters, warnings = _tile(
                        panel,
                        images.get(panel.panel_id),
                        tile_width,
                        modalities=panel_modalities.get(panel.panel_id, ()),
                    )
                    items.append((i, tile))
                    format_letters.extend(letters)
                    format_overflow.extend(warnings)
                row_tiles.append(items)
            gaps = []
            for j, row in enumerate(rows):
                if kind == "comic" or j == 0:
                    gaps.append(24)
                else:
                    current = board.panels[row[0]]
                    previous = board.panels[rows[j - 1][0]]
                    gaps.append(130 if current.segment_id != previous.segment_id else
                                90 if current.is_hero_beat or current.purpose == Purpose.HERO else 48)
            height = sum(max(tile.height for _, tile in row) for row in row_tiles) + sum(gaps) + 24
            canvas = Image.new("RGB", (_WIDTH, height), "white")
            y = 0
            for gap, row in zip(gaps, row_tiles, strict=True):
                y += gap
                x = 0
                row_height = max(tile.height for _, tile in row)
                for i, tile in row:
                    canvas.paste(tile, (x, y))
                    layout.append({"panel_id": board.panels[i].panel_id, "page": number,
                                   "rect": [x, y, x + tile.width, y + tile.height]})
                    x += tile.width + 24
                y += row_height
            path = target / f"{number:04d}.png"
            canvas.save(path)
            rendered.append(path)
            del canvas, row_tiles
        paths = rendered + export_pages(rendered, target, kind, ["cbz"], title=kind, series=board.novel_id, number=str(board.chapter), manga=False)
        out["formats"][kind] = {"paths": [str(p) for p in paths], "layout": layout, "overflow": format_overflow}
        if not out["letters"]:
            out["letters"] = format_letters
        out["overflow"].extend({**warning, "format": kind} for warning in format_overflow)
    return out
