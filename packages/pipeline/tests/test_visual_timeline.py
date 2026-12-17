from __future__ import annotations

from echotales.pipeline.storyboard.visual_timeline import (
    build_arc_visual_memory,
    retrieve_visual_history,
)


def _timeline(chapter: float, panels: list[dict]) -> dict:
    return {
        "version": 1,
        "novel_id": "synthetic",
        "chapter": chapter,
        "generation_digest": f"digest-{chapter}",
        "panels": panels,
    }


def test_arc_visual_memory_filters_future_chapters_and_blocks() -> None:
    tl1 = _timeline(
        1.0,
        [
            {
                "panel_id": "ch1-p0",
                "segment_id": "s1",
                "disclosure_position": {"chapter": 1.0, "source_blocks": [0, 1]},
                "image": {"path": "a.png", "sha256": "h1"},
                "measurements": {"observed": {"mean_rgb": [10, 20, 30]}},
                "lettered_span_ids": ["sp1"],
                "intended_only": {"shot": "wide"},
            }
        ],
    )
    tl2 = _timeline(
        2.0,
        [
            {
                "panel_id": "ch2-p0",
                "segment_id": "s2",
                "disclosure_position": {"chapter": 2.0, "source_blocks": [0, 2]},
                "image": {"path": "b.png", "sha256": "h2"},
                "measurements": {},
                "lettered_span_ids": [],
                "intended_only": {"shot": "close"},
            },
            {
                "panel_id": "ch2-p1",
                "segment_id": "s2",
                "disclosure_position": {"chapter": 2.0, "source_blocks": [5, 6]},
                "image": {"path": "c.png", "sha256": "h3"},
                "measurements": {},
                "lettered_span_ids": [],
                "intended_only": {"shot": "medium"},
            },
        ],
    )
    tl3 = _timeline(
        3.0,
        [
            {
                "panel_id": "ch3-p0",
                "segment_id": "s3",
                "disclosure_position": {"chapter": 3.0, "source_blocks": [0]},
                "image": {"path": "d.png", "sha256": "h4"},
                "measurements": {},
                "lettered_span_ids": [],
                "intended_only": {"shot": "wide"},
            }
        ],
    )

    arc = build_arc_visual_memory([tl3, tl1, tl2], up_to_chapter=2.0, up_to_block=3)
    assert arc["chapters"] == [1.0, 2.0]
    assert [r["panel_id"] for r in arc["records"]] == ["ch1-p0", "ch2-p0"]
    assert all(r["semantic_visual_information"]["status"] == "unverified" for r in arc["records"])

    # Strict retrieval at chapter 2, block 5 excludes ch2-p1 (starts at block 5) and ch3.
    hist_at_ch2_b5 = retrieve_visual_history(arc, chapter=2.0, block=5)
    assert [r["panel_id"] for r in hist_at_ch2_b5] == ["ch1-p0", "ch2-p0"]
    # Strict retrieval at chapter 2 with no block excludes all chapter 2 panels.
    hist_before_ch2 = retrieve_visual_history(arc, chapter=2.0)
    assert [r["panel_id"] for r in hist_before_ch2] == ["ch1-p0"]


def test_zero_history_limit_returns_no_records() -> None:
    assert retrieve_visual_history({"records": [{"panel_id": "p"}]}, limit=0) == []


def test_disclosure_cutoff_rejects_unknown_positions() -> None:
    panels = [
        {"panel_id": "unknown-chapter", "disclosure_position": {}},
        {"panel_id": "unknown-block", "disclosure_position": {"chapter": 2}},
        {"panel_id": "partial-blocks", "disclosure_position": {
            "chapter": 2, "source_blocks": [0, "future"]}},
    ]
    arc = build_arc_visual_memory([_timeline(2, panels)], up_to_chapter=2, up_to_block=3)
    assert arc["records"] == []
    assert retrieve_visual_history({"records": panels}, chapter=2, block=3) == []


def test_arc_rejects_mixed_novels() -> None:
    import pytest

    first = _timeline(1, [])
    second = {**_timeline(2, []), "novel_id": "another"}
    with pytest.raises(ValueError, match="different novels"):
        build_arc_visual_memory([first, second])


def test_nonfinite_disclosure_chapter_is_not_prior_history() -> None:
    for chapter in (float("nan"), float("inf"), "unknown", None):
        record = {"disclosure_position": {"chapter": chapter, "source_blocks": [0]}}
        assert retrieve_visual_history({"records": [record]}, chapter=2, block=3) == []
