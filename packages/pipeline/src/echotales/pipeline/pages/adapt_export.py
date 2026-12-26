"""Export a sequence plan as comic pages (PNG/CBZ/PDF) and/or a vertical webtoon."""
from __future__ import annotations

import json
from bisect import bisect_right
from collections import defaultdict
from pathlib import Path
from unicodedata import category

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
from echotales.pipeline.storyboard.schema import (
    Layer,
    Letter,
    LetterKind,
    Panel,
    Purpose,
    Shape,
    Storyboard,
)
from PIL import Image, ImageDraw, ImageOps

_WIDTH = 800
_GUTTER = 24
_BAND_PAD = 32
_BAND_GAP = 8
_WORDY = 26  # words that covered the person in a half-width picture (chapter 1, 2026-12-24)
_CAPTION_KINDS = {LetterKind.NARRATION, LetterKind.TIME_PLACE, LetterKind.NAME_CARD, LetterKind.POEM}


def _display_omitted(letter: Letter) -> bool:
    return letter.kind == LetterKind.NARRATION and (
        letter.display_omit or all(c.isspace() or category(c).startswith("P") for c in gl.letter_display_text(letter))
    )


def _letter_receipt(panel_id: str, index: int, letter: Letter) -> dict:
    receipt = {
        "panel_id": panel_id,
        "index": index,
        "kind": letter.kind.value,
        "text": letter.text,
        "source_span_id": letter.source_span_id,
        "display_text": gl.letter_display_text(letter),
    }
    if _display_omitted(letter):
        receipt.update(display_omit=True, omitted=True)
    return receipt


def _is_card_letter(letter: Letter, modalities: tuple[str, ...]) -> bool:
    if _display_omitted(letter):
        return False
    display = gl.letter_display_text(letter)
    return letter.kind == LetterKind.SCREEN or (
        bool(set(modalities) & {"diagram", "abstract_mechanics"})
        and extract_structured_graphic(display, modalities=modalities) is not None
    )


def _page_pass(
    panels: list[Panel], modalities: dict[str, tuple[str, ...]],
) -> tuple[dict[int, int], set[int]]:
    hosts: dict[tuple[str, Layer], list[int]] = defaultdict(list)
    for i, panel in enumerate(panels):
        if panel.shape != Shape.TEXT_ONLY:
            hosts[panel.segment_id, panel.layer].append(i)

    folded = {}
    dropped = set()
    for i, panel in enumerate(panels):
        if panel.shape != Shape.TEXT_ONLY:
            continue
        visible = [letter for letter in panel.letters if not _display_omitted(letter)]
        if not visible:
            dropped.add(i)
            continue
        if any(
            letter.kind not in _CAPTION_KINDS or _is_card_letter(letter, modalities.get(panel.panel_id, ()))
            for letter in visible
        ):
            continue
        # A layer change carries its own visual treatment, even within the same segment.
        candidates = hosts.get((panel.segment_id, panel.layer))
        if candidates:
            following = bisect_right(candidates, i)
            folded[i] = candidates[following] if following < len(candidates) else candidates[-1]
    return folded, dropped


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
    panel: Panel,
    image: Path | None,
    panel_w: int,
    *,
    page_w: int,
    letter_panels: list[Panel],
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
    receipts: list[dict] = []
    overflow: list[dict] = []
    cards: list[dict] = []
    in_art: list[tuple[int, Letter]] = []
    top_captions: set[int] = set()

    for source in letter_panels:
        for index, letter in enumerate(source.letters):
            idx = len(receipts)
            receipt = _letter_receipt(source.panel_id, index, letter)
            receipts.append(receipt)
            folded = source is not panel
            if folded:
                receipt["host_panel_id"] = panel.panel_id
            if receipt.get("display_omit"):
                continue
            if folded:
                # A folded beat reads as a caption even if its source letter named a speaker.
                top_captions.add(idx)
                caption = letter.model_copy(update={"kind": LetterKind.NARRATION, "speaker_id": None})
                in_art.append((idx, caption))
            elif _is_card_letter(letter, modalities):
                display = receipt["display_text"]
                structured = (
                    bool(set(modalities) & {"diagram", "abstract_mechanics"})
                    and extract_structured_graphic(display, modalities=modalities) is not None
                )
                card_img = render_infographic_card(display, panel_w, modalities=modalities)
                cards.append({"kind": letter.kind.value, "index": index, "image": card_img})
                receipt["font_px"] = 21 if structured else 23
            else:
                in_art.append((idx, letter))

    if panel.shape == Shape.TEXT_ONLY:
        # The measured export had 9/73 grey narration cards. Keep that band for narration only
        # when its segment has no drawn host in the same layer. Mixed panels retain their lettering.
        if in_art:
            chunks: list[gl.Measured] = []
            text_h = max(panel_w * 2, 1200)
            for idx, letter in in_art:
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
                receipts[idx]["font_px"] = split[0].font_px
                if letter.kind in {LetterKind.SPEECH, LetterKind.THOUGHT}:
                    receipts[idx]["fragments"] = [gl.letter_display_text(chunk.letter) for chunk in split]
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
        else:
            frame = cards.pop(0)["image"]
        return frame, cards, receipts, overflow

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
        boxes = anchor.detect_panel_boxes(frame) or {}
        detected_faces = boxes.get("faces") or []
        speaker_boxes = gl.map_speakers_to_boxes(
            panel.cast,
            detected_faces,
            boxes.get("persons"),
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
        measured = [
            chunk
            for m in measured
            for chunk in gl.split_oversized_balloon(m, style, layer, art_w=art.width, art_h=art.height)
        ]
        placed, over = gl.place_panel(
            panel.panel_id,
            (0, 0, panel_w, art_h),
            measured,
            style=style,
            layer=layer,
            weight=smap.weight,
            faces=speaker_boxes,
            avoid_faces=detected_faces,
            top_captions=top_captions,
            obstacles=[],
            centroid=None,
            allow_split=True,
            carry_next_panel=True,
        )
        font_px_by_idx: dict[int, int] = {}
        fragments: dict[int, list[str]] = defaultdict(list)
        for cur, box, tip in placed:
            font_px_by_idx.setdefault(cur.idx, cur.font_px)
            fragments[cur.idx].append(gl.letter_display_text(cur.letter))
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
                "panel_id": receipts[item.idx]["panel_id"],
                "letter_index": receipts[item.idx]["index"],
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
                fragments[item.idx].extend(gl.letter_display_text(chunk.letter) for chunk in split)
        for idx, letter in in_art:
            receipts[idx]["font_px"] = font_px_by_idx.get(idx, style.s(style.min_font_px))
            if letter.kind in {LetterKind.SPEECH, LetterKind.THOUGHT}:
                receipts[idx]["fragments"] = fragments[idx]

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

    return frame, cards, receipts, overflow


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
    folded, dropped = _page_pass(board.panels, panel_modalities)
    kept = [i for i in indices if i not in folded and i not in dropped]
    new_indices = {original: i for i, original in enumerate(kept)}
    panels = [board.panels[i] for i in kept]
    pages = [
        rewritten
        for page in pages
        if (rewritten := [new_indices[i] for i in page if i in new_indices])
    ]
    # Keep original storyboard IDs for the evidence audit and use dense indices for the export plan.
    page_plan = {
        "pages": pages,
        "panel_ids": [panel.panel_id for panel in panels],
        "folded_into": {board.panels[i].panel_id: board.panels[host].panel_id for i, host in folded.items()},
        "dropped_panels": [board.panels[i].panel_id for i in sorted(dropped)],
    }
    folded_sources: dict[str, list[int]] = defaultdict(list)
    for i, host in folded.items():
        folded_sources[board.panels[host].panel_id].append(i)
    panel_positions = {panel.panel_id: i for i, panel in enumerate(board.panels)}
    dropped_receipts = [
        _letter_receipt(board.panels[i].panel_id, index, letter)
        for i in sorted(dropped)
        for index, letter in enumerate(board.panels[i].letters)
    ]
    panel_cache: dict[tuple[str, int], tuple[Image.Image, list[dict], list[dict], list[dict]]] = {}

    def get_rendered(panel: Panel, width: int) -> tuple[Image.Image, list[dict], list[dict], list[dict]]:
        # Reuse already-lettered panels across comic and webtoon whenever widths match (e.g. full-width rows).
        key = (panel.panel_id, width)
        if key not in panel_cache:
            sources = sorted([panel_positions[panel.panel_id], *folded_sources.get(panel.panel_id, ())])
            panel_cache[key] = _render_panel(
                panel,
                images.get(panel.panel_id),
                width,
                page_w=_WIDTH,
                letter_panels=[board.panels[i] for i in sources],
                modalities=panel_modalities.get(panel.panel_id, ()),
                spatial_blocking=panel_blocking.get(panel.panel_id),
            )
        return panel_cache[key]

    out = {"formats": {}, "overflow": [], "letters": [], "plan": page_plan}
    for kind in (["comic", "webtoon"] if fmt == "both" else [fmt]):
        rendered = []
        target = Path(out_dir) / kind
        target.mkdir(parents=True, exist_ok=True)
        layout = []
        format_overflow = []
        format_letters = list(dropped_receipts)
        for number, page in enumerate(pages, 1):
            if kind == "comic":
                row_items: list[RowItem] = []
                for i in page:
                    panel = panels[i]
                    modalities = panel_modalities.get(panel.panel_id, ())
                    ratio = None
                    path = images.get(panel.panel_id)
                    if panel.shape != Shape.TEXT_ONLY and path is not None and Path(path).is_file():
                        with Image.open(path) as source:
                            ratio = source.width / source.height
                    wordy = sum(len(gl.letter_display_text(letter).split()) for source in (panel, *(
                        board.panels[j] for j in folded_sources.get(panel.panel_id, ())))
                        for letter in source.letters if not _display_omitted(letter)) > _WORDY
                    has_card = any(_is_card_letter(letter, modalities) for letter in panel.letters)
                    wide = (
                        (ratio is not None and ratio >= 1.5)
                        or panel.is_hero_beat
                        or panel.purpose in {Purpose.HERO, Purpose.ESTABLISHING}
                        or panel.shape in {Shape.WIDE, Shape.BLEED, Shape.TEXT_ONLY}
                        or has_card
                        or wordy
                    )
                    row_items.append(RowItem(i, wide, ratio))
                rows = layout_page_rows(row_items, _WIDTH, gutter=_GUTTER)
            else:
                rows = [[i] for i in page]
            def _slot_height(frame: Image.Image, cards: list[dict]) -> int:
                return frame.height + sum(_GUTTER + card["image"].height for card in cards)

            # Captions that will not fit over a half-width face go under it, which left a blank hole beside them.
            for row in [r for r in rows if len(r) > 1]:
                half = (_WIDTH - _GUTTER * (len(row) - 1)) // len(row)
                heights = [_slot_height(*get_rendered(panels[i], half)[:2]) for i in row]
                if min(heights) < 0.85 * max(heights):
                    at = rows.index(row)
                    rows[at:at + 1] = [[i] for i in row]
            row_tiles = []
            for row in rows:
                tile_width = (_WIDTH - _GUTTER * (len(row) - 1)) // len(row)
                items = []
                for i in row:
                    panel = panels[i]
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
                    current = panels[row[0]]
                    previous = panels[rows[j - 1][0]]
                    gaps.append(
                        130
                        if current.segment_id != previous.segment_id
                        else 90
                        if current.is_hero_beat or current.purpose == Purpose.HERO
                        else 48
                    )

            height = sum(max(_slot_height(frame, cards) for _, frame, cards in row) for row in row_tiles) + sum(gaps) + _GUTTER
            canvas = Image.new("RGB", (_WIDTH, height), "white")
            y = 0
            for gap, row in zip(gaps, row_tiles, strict=True):
                y += gap
                x = 0
                row_height = max(_slot_height(frame, cards) for _, frame, cards in row)
                for i, frame, cards in row:
                    canvas.paste(frame, (x, y))
                    panel_id = panels[i].panel_id
                    entry: dict = {
                        "panel_id": panel_id,
                        "page": number,
                        "rect": [x, y, x + frame.width, y + frame.height],
                    }
                    if sources := folded_sources.get(panel_id):
                        entry["folded_from"] = [board.panels[i].panel_id for i in sources]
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
        paths = rendered + (
            export_pages(
                rendered,
                target,
                kind,
                export_fmts,
                title=kind,
                series=board.novel_id,
                number=str(board.chapter),
                manga=False,
            )
            if rendered else []
        )
        format_letters.sort(key=lambda item: (panel_positions[item["panel_id"]], item["index"]))
        out["formats"][kind] = {
            "paths": [str(p) for p in paths],
            "layout": layout,
            "overflow": format_overflow,
            "letters": format_letters,
        }
        if not out["letters"]:
            out["letters"] = format_letters
        out["overflow"].extend({**warning, "format": kind} for warning in format_overflow)
    (Path(out_dir) / "export_layout.json").write_text(json.dumps({
        "plan": page_plan,
        "formats": {kind: data["layout"] for kind, data in out["formats"].items()},
    }, indent=2), encoding="utf-8")
    return out
