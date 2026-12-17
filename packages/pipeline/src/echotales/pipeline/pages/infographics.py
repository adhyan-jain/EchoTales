"""Deterministic screen cards and evidence-bound information graphics."""
from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

from echotales.pipeline.pages.grammar_lettering import font
from PIL import Image, ImageDraw

_ARROW_RE = re.compile(r"^\s*(.+?)\s*(?:->|=>|→)\s*(.+?)(?:\s*\(([^)]+)\))?\s*$")
_KV_RE = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9 _/\-]{1,36}?)\s*:\s*(.+?)\s*$")
_RATIO_RE = re.compile(r"\b(\d+(?:\.\d+)?)\s*/\s*(\d+(?:\.\d+)?)\b")
_PCT_RE = re.compile(r"\b(\d+(?:\.\d+)?)\s*%")
_TIMELINE_RE = re.compile(r"^\s*(?:(\d+)[.)]|((?:Year|Day|Phase|Step|Era|Epoch)\s+[A-Za-z0-9.\-]+))\s*[:\-–]?\s+(.+?)\s*$", re.IGNORECASE)

_STRUCTURED_MODALITIES = frozenset({"diagram", "abstract_mechanics", "strategy", "history", "reported"})


def _wrap_text(text: str, f: Any, max_width: int) -> list[str]:
    lines: list[str] = []
    for paragraph in text.split("\n"):
        line = ""
        for char in paragraph:
            if line and f.getlength(line + char) > max_width:
                lines.append(line)
                line = ""
            line += char
        lines.append(line)
    return lines


def extract_structured_graphic(text: str, *, modalities: Sequence[str] = ()) -> dict[str, Any] | None:
    """Deterministically parse attested structured text into a graphic spec.

    Returns ``None`` when the text is ordinary prose so non-structured narration
    is never coerced into a fabricated diagram.
    """
    raw_lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    if not raw_lines:
        return None

    edges: list[dict[str, str]] = []
    for line in raw_lines:
        m = _ARROW_RE.match(line)
        if m:
            edges.append({"source": m.group(1).strip(), "target": m.group(2).strip(), "label": (m.group(3) or "").strip()})
    if edges and len(edges) == len(raw_lines):
        nodes = list(dict.fromkeys([e["source"] for e in edges] + [e["target"] for e in edges]))
        return {"kind": "relation_graph", "schematic": True, "nodes": nodes, "edges": edges}

    steps: list[dict[str, str]] = []
    for line in raw_lines:
        m = _TIMELINE_RE.match(line)
        if m:
            marker = (m.group(1) or m.group(2) or "").strip()
            steps.append({"marker": marker, "label": m.group(3).strip()})
    if len(steps) >= 2 and len(steps) == len(raw_lines):
        return {"kind": "timeline", "schematic": False, "steps": steps}

    rows: list[dict[str, Any]] = []
    for line in raw_lines:
        m = _KV_RE.match(line)
        if m:
            key, val = m.group(1).strip(), m.group(2).strip()
            ratio = None
            rm = _RATIO_RE.fullmatch(val)
            if rm:
                num, den = float(rm.group(1)), float(rm.group(2))
                if den > 0 and 0 <= num <= den:
                    ratio = num / den
            else:
                pm = _PCT_RE.fullmatch(val)
                if pm:
                    pct = float(pm.group(1))
                    if 0 <= pct <= 100:
                        ratio = pct / 100.0
            rows.append({"key": key, "value": val, "ratio": ratio})
    if len(rows) == len(raw_lines) and (len(rows) >= 2 or (rows and bool(set(modalities) & _STRUCTURED_MODALITIES))):
        return {"kind": "stat_table", "schematic": False, "rows": rows}

    return None


def screen_card(text: str, width: int) -> Image.Image:
    """Render all of *text*, including explicit line breaks, in a system window."""
    f = font("reg", 23)
    lines = _wrap_text(text, f, width - 64)
    line_height = 31
    card = Image.new("RGB", (width, 60 + line_height * len(lines)), (222, 237, 249))
    d = ImageDraw.Draw(card)
    d.rectangle((2, 2, width - 3, card.height - 3), outline=(48, 96, 143), width=3)
    d.rectangle((3, 3, width - 4, 14), fill=(48, 96, 143))
    for i, line in enumerate(lines):
        d.text((32, 25 + i * line_height), line, font=f, fill=(20, 40, 62))
    return card


def render_infographic_card(
    text: str,
    width: int,
    *,
    title: str = "",
    modalities: Sequence[str] = (),
) -> Image.Image:
    """Render deterministic information graphics when *text* is structured, else `screen_card`."""
    spec = extract_structured_graphic(text, modalities=modalities)
    if spec is None:
        return screen_card(text, width)

    f_title = font("bold", 20)
    f_body = font("reg", 21)
    pad = 24
    header_text = title or (
        "SCHEMATIC RELATIONSHIP MAP" if spec["kind"] == "relation_graph"
        else "TIMELINE" if spec["kind"] == "timeline"
        else "SYSTEM / STATUS"
    )
    header_h = 44

    # Preserve the source verbatim when this compact layout cannot hold it.
    if f_title.getlength(header_text) > width - 2 * pad:
        return screen_card(text, width)
    if spec["kind"] == "stat_table":
        if any(f_title.getlength(row["key"]) + f_body.getlength(row["value"]) + 24 > width - 2 * pad
               for row in spec["rows"]):
            return screen_card(text, width)
    elif spec["kind"] == "timeline":
        if any(f_body.getlength(f"{step['marker']}: {step['label']}") > width - 2 * pad - 40
               for step in spec["steps"]):
            return screen_card(text, width)
    else:
        node_width = (width - 2 * pad - 110) // 2
        if node_width < 120 or any(
            f_body.getlength(edge[key]) > node_width - 20
            for edge in spec["edges"] for key in ("source", "target")
        ) or any(f_title.getlength(edge["label"]) > 82 for edge in spec["edges"]):
            return screen_card(text, width)

    if spec["kind"] == "stat_table":
        rows = spec["rows"]
        row_h = 44
        height = header_h + pad + len(rows) * row_h + pad
        img = Image.new("RGB", (width, height), (234, 242, 250))
        d = ImageDraw.Draw(img)
        d.rectangle((2, 2, width - 3, height - 3), outline=(44, 88, 132), width=3)
        d.rectangle((3, 3, width - 4, header_h), fill=(44, 88, 132))
        d.text((pad, 10), header_text, font=f_title, fill=(245, 250, 255))
        y = header_h + pad // 2
        for row in rows:
            d.text((pad, y + 8), row["key"], font=f_title, fill=(24, 48, 76))
            val_w = f_body.getlength(row["value"])
            val_x = max(pad + 180, width - pad - int(val_w))
            d.text((val_x, y + 8), row["value"], font=f_body, fill=(20, 40, 62))
            if row["ratio"] is not None:
                bar_x0, bar_x1 = pad, width - pad
                bar_y0, bar_y1 = y + 34, y + 40
                d.rectangle((bar_x0, bar_y0, bar_x1, bar_y1), fill=(205, 222, 238))
                fill_x1 = bar_x0 + int((bar_x1 - bar_x0) * row["ratio"])
                d.rectangle((bar_x0, bar_y0, fill_x1, bar_y1), fill=(52, 114, 176))
            d.line((pad, y + row_h - 1, width - pad, y + row_h - 1), fill=(195, 214, 232), width=1)
            y += row_h
        return img

    if spec["kind"] == "timeline":
        steps = spec["steps"]
        step_h = 46
        height = header_h + pad + len(steps) * step_h + pad
        img = Image.new("RGB", (width, height), (242, 245, 249))
        d = ImageDraw.Draw(img)
        d.rectangle((2, 2, width - 3, height - 3), outline=(54, 82, 118), width=3)
        d.rectangle((3, 3, width - 4, header_h), fill=(54, 82, 118))
        d.text((pad, 10), header_text, font=f_title, fill=(245, 250, 255))
        axis_x = pad + 18
        y0 = header_h + pad
        if len(steps) > 1:
            d.line((axis_x, y0 + 12, axis_x, y0 + (len(steps) - 1) * step_h + 12), fill=(88, 128, 176), width=3)
        for idx, step in enumerate(steps):
            cy = y0 + idx * step_h + 12
            d.ellipse((axis_x - 8, cy - 8, axis_x + 8, cy + 8), fill=(54, 82, 118), outline=(255, 255, 255), width=2)
            label = f"{step['marker']}: {step['label']}" if step["marker"] else step["label"]
            d.text((axis_x + 22, cy - 11), label, font=f_body, fill=(24, 42, 66))
        return img

    # relation_graph: schematic node-edge layout (never fabricates geographic coordinates)
    edges = spec["edges"]
    edge_h = 54
    height = header_h + pad + len(edges) * edge_h + pad
    img = Image.new("RGB", (width, height), (244, 247, 251))
    d = ImageDraw.Draw(img)
    d.rectangle((2, 2, width - 3, height - 3), outline=(58, 92, 128), width=3)
    d.rectangle((3, 3, width - 4, header_h), fill=(58, 92, 128))
    d.text((pad, 10), header_text, font=f_title, fill=(245, 250, 255))
    box_w = max(120, (width - 2 * pad - 110) // 2)
    y = header_h + pad // 2
    for edge in edges:
        lx0, lx1 = pad, pad + box_w
        rx0, rx1 = width - pad - box_w, width - pad
        d.rounded_rectangle((lx0, y + 6, lx1, y + 42), radius=6, fill=(224, 236, 248), outline=(58, 92, 128), width=2)
        d.rounded_rectangle((rx0, y + 6, rx1, y + 42), radius=6, fill=(224, 236, 248), outline=(58, 92, 128), width=2)
        d.text((lx0 + 10, y + 13), edge["source"], font=f_body, fill=(20, 40, 62))
        d.text((rx0 + 10, y + 13), edge["target"], font=f_body, fill=(20, 40, 62))
        mid_y = y + 24
        d.line((lx1 + 6, mid_y, rx0 - 10, mid_y), fill=(58, 92, 128), width=3)
        d.polygon([(rx0 - 4, mid_y), (rx0 - 14, mid_y - 6), (rx0 - 14, mid_y + 6)], fill=(58, 92, 128))
        if edge["label"]:
            d.text((lx1 + 14, y + 2), edge["label"], font=f_title, fill=(48, 80, 114))
        y += edge_h
    return img


__all__ = ["extract_structured_graphic", "render_infographic_card", "screen_card"]
