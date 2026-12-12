from __future__ import annotations

from echotales.pipeline.pages.metrics import lettering_metrics


def test_metrics_report_coverage_and_no_empty_last_page() -> None:
    payload = {
        "panels": [
            {"source_blocks": [2], "letters": [{"text": "A short beat", "clipped": False}]},
            {"source_blocks": [3], "letters": [{"text": "Another beat", "clipped": False}]},
        ]
    }
    result = lettering_metrics(payload)
    assert result["median_words_per_balloon"] == 2.5
    assert result["clipped_balloon_count"] == 0
    assert result["empty_last_page"] is False
    assert result["beat_coverage"] is True


def test_metrics_catches_dropped_quoted_balloon() -> None:
    payload = {
        "source_blocks_before": [7],
        "source_blocks_after": [],
        "balloons": [],
    }
    assert lettering_metrics(payload)["beat_coverage"] is False


def test_metrics_compares_before_and_after_blocks() -> None:
    payload = {
        "panels": [
            {"source_blocks": [1], "letters_before": [{"text": '"Do not drop this line."'}], "letters": []},
            {"source_blocks": [2], "letters_before": [{"text": "Keep this beat."}], "letters": [{"text": "Keep this beat."}]},
        ]
    }
    result = lettering_metrics(payload)
    assert result["source_blocks_before"] == [1, 2]
    assert result["source_blocks_after"] == [2]
    assert result["beat_coverage"] is False

