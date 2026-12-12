"""Machine-checkable lettering metrics for synthetic or local JSON exports."""

from __future__ import annotations

from statistics import median
from typing import Any


def _text_rows(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, dict) and isinstance(payload.get("pages"), list):
        return [row for page in payload["pages"] for row in _text_rows(page)]
    rows: list[dict[str, Any]] = []
    if isinstance(payload, dict) and "letters" in payload:
        panels = [payload]
    else:
        panels = payload.get("panels", []) if isinstance(payload, dict) else payload
    for panel in panels or []:
        letters = panel.get("letters", []) if isinstance(panel, dict) else []
        for letter in letters:
            if isinstance(letter, dict) and str(letter.get("text", "")).strip():
                rows.append(letter)
    if not rows and isinstance(payload, dict):
        rows = [r for r in payload.get("balloons", []) if isinstance(r, dict) and str(r.get("text", "")).strip()]
    return rows


def _block_set(panels: list[Any], letter_key: str) -> set[int]:
    """Blocks with text in this stage, not merely panels that happen to exist."""
    return {
        int(block)
        for panel in panels
        if isinstance(panel, dict) and any(str(row.get("text", "")).strip() for row in panel.get(letter_key, []))
        for block in panel.get("source_blocks", [])
    }


def lettering_metrics(pages: Any) -> dict[str, Any]:
    """Return stable Q1 metrics from a storyboard/pages-shaped object."""
    if isinstance(pages, dict) and isinstance(pages.get("lettering_metrics"), dict):
        # A rendered pages manifest carries the post-layout empty-page result;
        # recomputing from its compact ledger cannot recover image slice sizes.
        return dict(pages["lettering_metrics"])
    if isinstance(pages, dict) and isinstance(pages.get("lettering"), dict):
        pages = pages["lettering"]
    rows = _text_rows(pages)
    counts = [len(str(row.get("text", "")).split()) for row in rows]
    clipped = sum(bool(row.get("clipped", False) or row.get("overflow_kind") == "truncated") for row in rows)
    if isinstance(pages, dict):
        clipped += sum(1 for row in pages.get("overflow", []) if row.get("kind") == "truncated")
        page_rows = pages.get("pages", [])
    else:
        page_rows = pages
    page_rows = page_rows if isinstance(page_rows, list) else []
    last = page_rows[-1] if page_rows else {}
    last_text = _text_rows(last) if isinstance(last, (dict, list)) else []
    empty_last = bool(page_rows) and not last_text
    before = set(pages.get("source_blocks_before", [])) if isinstance(pages, dict) else set()
    after = set(pages.get("source_blocks_after", [])) if isinstance(pages, dict) else set()
    panels = pages.get("panels", []) if isinstance(pages, dict) else []
    if not before:
        before = _block_set(panels, "letters_before") or _block_set(panels, "letters")
    if not after:
        after = _block_set(panels, "letters")
    return {
        "median_words_per_balloon": median(counts) if counts else 0,
        "clipped_balloon_count": clipped,
        "empty_last_page": empty_last,
        "beat_coverage": before <= after,
        "source_blocks_before": sorted(before),
        "source_blocks_after": sorted(after),
    }

