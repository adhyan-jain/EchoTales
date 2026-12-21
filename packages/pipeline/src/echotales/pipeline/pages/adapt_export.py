"""Export a sequence plan as comic pages (PNG/CBZ/PDF) and/or a vertical webtoon."""
from __future__ import annotations

from pathlib import Path

import numpy as np
from echotales.pipeline.pages import grammar_lettering as gl
from echotales.pipeline.pages.composer import RowItem, layout_page_rows
from echotales.pipeline.pages.export import export_pages
from echotales.pipeline.pages.infographics import (
    extract_structured_graphic,
    render_infographic_card,
)
from echotales.pipeline.pages.placement import estimate_subject
from echotales.pipeline.pages.storyboard_render import grade_imagined
from echotales.pipeline.pages.storyboard_style import StyleTable
from echotales.pipeline.render import anchor
from echotales.pipeline.storyboard.schema import Layer, LetterKind, Purpose, Shape, Storyboard
from PIL import Image, ImageDraw, ImageOps

_WIDTH = 800
_GUTTER = 24
_BAND_PAD = 32
_BAND_GAP = 8


def _is_card_letter(letter, modalities: tuple[str, ...]) -> bool:
    if getattr(letter, "display_omit", False):
        return False
    display = gl.letter_display_text(letter)
    return letter.kind == LetterKind.SCREEN or (
        bool(set(modalities) & {"diagram", "abstract_mechanics"})
        and extract_structured_graphic(display, modalities=modalities) is not None
    )


def _render_chunks_band(
    chunks: list[gl.Measured],
    panel_w: int,
    *,
    style: StyleTable,
    layer,
    on_dark: bool,
    emotion: str,
    bg: tuple[int, int, int],
    overflow: list[dict],
    panel_id: str,
) -> Image.Image:
    """Render measured chunks stacked on a clean band so carried words are never dropped or ellipsised."""
    rendered: list[Image.Image] = []
    for chunk in chunks:
        pad = max(_BAND_PAD, style.s(70)) if chunk.kind == LetterKind.POEM else _BAND_PAD
        band_w = max(panel_w, chunk.size[0] + 2 * pad)
        band = Image.new("RGB", (band_w, chunk.size[1] + 2 * pad), bg)
        x = (band_w - chunk.size[0]) // 2
        if chunk.kind == LetterKind.SFX:
            gl.draw_sfx(band, chunk, (x, pad))
        else:
            gl.draw_letter(
                band,
                chunk,
                (x, pad, x + chunk.size[0], pad + chunk.size[1]),
                None,
                style=style,
                layer=layer,
                on_dark=on_dark,
                emotion=emotion,
            )
        if band.width > panel_w:
            overflow.append({
                "panel_id": panel_id,
                "letter_index": chunk.idx,
                "reason": "letter scaled to fit width",
                "text": chunk.letter.text,
            })
            scaled = ImageOps.contain(band, (panel_w, band.height), Image.Resampling.LANCZOS)
            band = Image.new("RGB", (panel_w, scaled.height), bg)
            band.paste(scaled, ((panel_w - scaled.width) // 2, 0))
        rendered.append(band)
    if not rendered:
        return Image.new("RGB", (panel_w, 50), bg)
    total_h = sum(b.height for b in rendered) + _BAND_GAP * (len(rendered) - 1)
    out = Image.new("RGB", (panel_w, total_h), bg)
    y = 0
    for band in rendered:
        out.paste(band, ((panel_w - band.width) // 2, y))
        y += band.height + _BAND_GAP
    return out


def _render_panel(
    panel,
    image: Path | None,
    panel_w: int,
    *,
    page_w: int,
    modalities: tuple[str, ...] = (),
    spatial_blocking: dict | None = None,
) -> tuple[Image.Image, list[dict], list[dict], list[dict]]:
    """Render one panel edge-to-edge with in-art lettering and separate card panels.

    Replaces the legacy white-footer stacked-card path: font scaling uses `page_w` so narrow
    two-column tiles stay legible (>= 16 px at `page_w=800`), speech/narration/SFX sit directly
    on the artwork, and overflow splits or continues into a white band without dropping words.
    """
    style = StyleTable(width=page_w, font_px=38, min_font_px=32)
    layer = style.layer(panel.layer.value)
    imagined = panel.layer == Layer.IMAGINED
    neutral_bg = (35, 38, 46) if imagined else (245, 245, 245)
    receipts: dict[int, dict] = {}
    overflow: list[dict] = []
    cards: list[dict] = []
    in_art: list[tuple[int, object]] = []

    for idx, letter in enumerate(panel.letters):
        display = gl.letter_display_text(letter)
        if getattr(letter, "display_omit", False):
            receipts[idx] = {
                "panel_id": panel.panel_id,
                "index": idx,
                "kind": letter.kind.value,
                "text": letter.text,
                "display_text": display,
                "omitted": True,
            }
            continue
        if _is_card_letter(letter, modalities):
            structured = (
                bool(set(modalities) & {"diagram", "abstract_mechanics"})
                and extract_structured_graphic(display, modalities=modalities) is not None
            )
            card_img = render_infographic_card(display, panel_w, modalities=modalities)
            cards.append({"kind": letter.kind.value, "index": idx, "image": card_img})
            receipts[idx] = {
                "panel_id": panel.panel_id,
                "index": idx,
                "kind": letter.kind.value,
                "text": letter.text,
                "display_text": display,
                "font_px": 21 if structured else 23,
            }
        else:
            in_art.append((idx, letter))

    if panel.shape == Shape.TEXT_ONLY:
        if in_art:
            chunks: list[gl.Measured] = []
            text_h = max(panel_w * 2, 1200)
            for idx, letter in in_art:
                display = gl.letter_display_text(letter)
                m = gl.measure(
                    idx,
                    letter,
                    style,
                    layer,
                    panel_w=panel_w,
                    panel_h=text_h,
                    carry_overflow=True,
                    page_w=page_w,
                )
                split = (
                    [m]
                    if m.kind == LetterKind.SFX
                    else gl.split_measured(m, style, layer, panel_w=panel_w, panel_h=text_h, page_w=page_w)
                )
                chunks.extend(split)
                receipts[idx] = {
                    "panel_id": panel.panel_id,
                    "index": idx,
                    "kind": letter.kind.value,
                    "text": letter.text,
                    "display_text": display,
                    "font_px": split[0].font_px,
                }
            frame = _render_chunks_band(
                chunks,
                panel_w,
                style=style,
                layer=layer,
                on_dark=imagined,
                emotion=panel.emotion,
                bg=neutral_bg,
                overflow=overflow,
                panel_id=panel.panel_id,
            )
        elif cards:
            frame = cards.pop(0)["image"]
        else:
            frame = Image.new("RGB", (panel_w, 50), neutral_bg)
        ordered = [receipts[i] for i in range(len(panel.letters))]
        return frame, cards, ordered, overflow

    if image is None or not Path(image).is_file():
        raise FileNotFoundError(f"Missing artwork for panel {panel.panel_id!r}: {image}")
    with Image.open(image) as source:
        natural_height = max(1, round(panel_w * source.height / source.width))
        # Bound pathological aspect ratios without cutting any part of the image.
        art_h = min(natural_height, panel_w * 3)
        art = ImageOps.contain(source.convert("RGB"), (panel_w, art_h), Image.Resampling.LANCZOS)
        if natural_height > art_h:
            overflow.append({
                "panel_id": panel.panel_id,
                "reason": "art height capped; image contained without cropping",
            })
    if imagined:
        art = grade_imagined(art)
    frame = Image.new("RGB", (panel_w, art_h), neutral_bg)
    frame.paste(art, ((panel_w - art.width) // 2, (art_h - art.height) // 2))
    if imagined:
        ImageDraw.Draw(frame).rectangle((2, 2, panel_w - 3, art_h - 3), outline=(85, 127, 180), width=5)

    carry_chunks: list[gl.Measured] = []
    if in_art:
        on_dark = bool(np.asarray(frame.convert("L")).mean() < 110)
        smap = estimate_subject(frame)
        boxes = anchor.detect_panel_boxes(frame)
        speaker_boxes = gl.map_speakers_to_boxes(
            panel.cast,
            boxes["faces"],
            boxes["persons"],
            spatial_blocking=spatial_blocking,
        )
        measured = [
            gl.measure(
                idx,
                letter,
                style,
                layer,
                panel_w=panel_w,
                panel_h=art_h,
                carry_overflow=True,
                page_w=page_w,
            )
            for idx, letter in in_art
        ]
        placed, over = gl.place_panel(
            panel.panel_id,
            (0, 0, panel_w, art_h),
            measured,
            style=style,
            layer=layer,
            weight=smap.weight,
            faces=speaker_boxes,
            obstacles=[],
            centroid=None,
            allow_split=True,
            carry_next_panel=True,
        )
        font_px_by_idx: dict[int, int] = {}
        for cur, box, tip in placed:
            font_px_by_idx.setdefault(cur.idx, cur.font_px)
            if cur.kind == LetterKind.SFX:
                gl.draw_sfx(frame, cur, (box[0], box[1]))
            else:
                gl.draw_letter(
                    frame,
                    cur,
                    box,
                    tip,
                    style=style,
                    layer=layer,
                    on_dark=on_dark,
                    emotion=panel.emotion,
                )
        letter_by_idx = dict(in_art)
        carry_h = max(panel_w, 1200)
        for item in over:
            if item.reason == "continued":
                continue
            overflow.append({
                "panel_id": panel.panel_id,
                "letter_index": item.idx,
                "reason": item.reason,
                "text": item.lost_text,
            })
            if item.reason == "carry_next_panel":
                orig = letter_by_idx[item.idx]
                cont = orig.model_copy(update={"display_text": item.lost_text})
                cm = gl.measure(
                    item.idx,
                    cont,
                    style,
                    layer,
                    panel_w=panel_w,
                    panel_h=carry_h,
                    carry_overflow=True,
                    page_w=page_w,
                )
                split = (
                    [cm]
                    if cm.kind == LetterKind.SFX
                    else gl.split_measured(cm, style, layer, panel_w=panel_w, panel_h=carry_h, page_w=page_w)
                )
                font_px_by_idx.setdefault(item.idx, split[0].font_px)
                carry_chunks.extend(split)
        for idx, letter in in_art:
            display = gl.letter_display_text(letter)
            receipts[idx] = {
                "panel_id": panel.panel_id,
                "index": idx,
                "kind": letter.kind.value,
                "text": letter.text,
                "display_text": display,
                "font_px": font_px_by_idx.get(idx, style.s(style.min_font_px)),
            }

    if carry_chunks:
        band = _render_chunks_band(
            carry_chunks,
            panel_w,
            style=style,
            layer=layer,
            on_dark=False,
            emotion=panel.emotion,
            bg=(255, 255, 255),
            overflow=overflow,
            panel_id=panel.panel_id,
        )
        extended = Image.new("RGB", (panel_w, frame.height + band.height), (255, 255, 255))
        extended.paste(frame, (0, 0))
        extended.paste(band, (0, frame.height))
        frame = extended

    ordered = [receipts[i] for i in range(len(panel.letters))]
    return frame, cards, ordered, overflow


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
    panel_blocking = {
        row.get("panel_id"): row.get("spatial_blocking")
        for row in plan.get("panels", [])
        if isinstance(row, dict) and isinstance(row.get("spatial_blocking"), dict)
    }
    panel_cache: dict[tuple[str, int], tuple[Image.Image, list[dict], list[dict], list[dict]]] = {}

    def get_rendered(panel, width: int) -> tuple[Image.Image, list[dict], list[dict], list[dict]]:
        # Reuse already-lettered panels across comic and webtoon whenever widths match (e.g. full-width rows).
        key = (panel.panel_id, width)
        if key not in panel_cache:
            panel_cache[key] = _render_panel(
                panel,
                images.get(panel.panel_id),
                width,
                page_w=_WIDTH,
                modalities=panel_modalities.get(panel.panel_id, ()),
                spatial_blocking=panel_blocking.get(panel.panel_id),
            )
        return panel_cache[key]

    out = {"formats": {}, "overflow": [], "letters": []}
    for kind in (["comic", "webtoon"] if fmt == "both" else [fmt]):
        rendered = []
        target = Path(out_dir) / kind
        target.mkdir(parents=True, exist_ok=True)
        layout = []
        format_overflow = []
        format_letters = []
        for number, page in enumerate(pages, 1):
            if kind == "comic":
                row_items: list[RowItem] = []
                for i in page:
                    panel = board.panels[i]
                    modalities = panel_modalities.get(panel.panel_id, ())
                    ratio = None
                    path = images.get(panel.panel_id)
                    if panel.shape != Shape.TEXT_ONLY and path is not None and Path(path).is_file():
                        with Image.open(path) as source:
                            ratio = source.width / source.height
                    has_card = any(_is_card_letter(letter, modalities) for letter in panel.letters)
                    wide = (
                        (ratio is not None and ratio >= 1.5)
                        or panel.is_hero_beat
                        or panel.purpose in {Purpose.HERO, Purpose.ESTABLISHING}
                        or panel.shape in {Shape.WIDE, Shape.BLEED, Shape.TEXT_ONLY}
                        or has_card
                    )
                    row_items.append(RowItem(i, wide, ratio))
                rows = layout_page_rows(row_items, _WIDTH, gutter=_GUTTER)
            else:
                rows = [[i] for i in page]
            row_tiles = []
            for row in rows:
                tile_width = (_WIDTH - _GUTTER * (len(row) - 1)) // len(row)
                items = []
                for i in row:
                    panel = board.panels[i]
                    frame, cards, letters, warnings = get_rendered(panel, tile_width)
                    items.append((i, frame, cards))
                    format_letters.extend(letters)
                    format_overflow.extend(warnings)
                row_tiles.append(items)
            gaps = []
            for j, row in enumerate(rows):
                if kind == "comic" or j == 0:
                    gaps.append(_GUTTER)
                else:
                    current = board.panels[row[0]]
                    previous = board.panels[rows[j - 1][0]]
                    gaps.append(
                        130
                        if current.segment_id != previous.segment_id
                        else 90
                        if current.is_hero_beat or current.purpose == Purpose.HERO
                        else 48
                    )

            def _slot_height(frame: Image.Image, cards: list[dict]) -> int:
                return frame.height + sum(_GUTTER + card["image"].height for card in cards)

            height = sum(max(_slot_height(frame, cards) for _, frame, cards in row) for row in row_tiles) + sum(gaps) + _GUTTER
            canvas = Image.new("RGB", (_WIDTH, height), "white")
            y = 0
            for gap, row in zip(gaps, row_tiles, strict=True):
                y += gap
                x = 0
                row_height = max(_slot_height(frame, cards) for _, frame, cards in row)
                for i, frame, cards in row:
                    canvas.paste(frame, (x, y))
                    entry: dict = {
                        "panel_id": board.panels[i].panel_id,
                        "page": number,
                        "rect": [x, y, x + frame.width, y + frame.height],
                    }
                    if cards:
                        card_rects = []
                        cy = y + frame.height
                        for card in cards:
                            cy += _GUTTER
                            cimg = card["image"]
                            canvas.paste(cimg, (x, cy))
                            card_rects.append({
                                "kind": card["kind"],
                                "index": card["index"],
                                "rect": [x, cy, x + cimg.width, cy + cimg.height],
                            })
                            cy += cimg.height
                        entry["cards"] = card_rects
                    layout.append(entry)
                    x += frame.width + _GUTTER
                y += row_height
            path = target / f"{number:04d}.png"
            canvas.save(path)
            rendered.append(path)
            del canvas, row_tiles
        export_fmts = ["cbz", "pdf"] if kind == "comic" else ["cbz"]
        paths = rendered + export_pages(
            rendered,
            target,
            kind,
            export_fmts,
            title=kind,
            series=board.novel_id,
            number=str(board.chapter),
            manga=False,
        )
        out["formats"][kind] = {
            "paths": [str(p) for p in paths],
            "layout": layout,
            "overflow": format_overflow,
            "letters": format_letters,
        }
        if not out["letters"]:
            out["letters"] = format_letters
        out["overflow"].extend({**warning, "format": kind} for warning in format_overflow)
    return out
