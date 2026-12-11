"""Every letter of the storyboard lands on exactly one harness panel; cards keep their slot; unmatched panels still get drawn."""

from __future__ import annotations

from scripts.ceiling.chapter_pages import assign_blocks, build_derived_storyboard


def _sb_panel(pid: str, blocks: list[int], texts: list[str], shape: str = "standard") -> dict:
    return {
        "panel_id": pid, "segment_id": "s", "layer": "present", "purpose": "beat", "shape": shape, "shot": "medium",
        "cast": [], "visual": "", "source_blocks": blocks, "duration_s": 1.0,
        "letters": [{"kind": "narration", "text": t, "speaker_id": None, "source_span_id": None} for t in texts],
    }


def test_letters_mapped_once_and_cards_kept() -> None:
    sb = {"novel_id": "n", "chapter": 1, "panels": [
        _sb_panel("c0", [0], ["Night"], shape="text_only"),
        _sb_panel("a", [1], ["one"]),
        _sb_panel("b", [2], ["two"]),
        _sb_panel("c", [3], ["three"]),
        _sb_panel("d", [12], ["twelve"]),
    ]}
    bds = {"w01": {"beats": [{"beat_index": 1, "block_from": 0, "block_to": 5}]},
           "w02": {"beats": [{"beat_index": 1, "block_from": 6, "block_to": 11}]}}
    harness = [
        {"scene_id": "w01", "beat_index": 1, "path": "x1.png", "caption_summary": "A"},
        {"scene_id": "w01", "beat_index": 1, "path": "x2.png", "caption_summary": "B"},
        {"scene_id": "w02", "beat_index": 1, "path": "x3.png", "caption_summary": "C"},
    ]
    out, images = build_derived_storyboard(sb, harness, bds, id_prefix="n:1")
    texts = [lt["text"] for p in out["panels"] for lt in p["letters"]]
    assert sorted(texts) == sorted(["Night", "one", "two", "three", "twelve"])
    assert out["panels"][0]["panel_id"] == "c0"  # the card keeps its slot before the art
    assert set(images) == {"n:1:h001", "n:1:h002", "n:1:h003"}
    h3 = next(p for p in out["panels"] if p["panel_id"] == "n:1:h003")
    assert h3["letters"][0]["text"] == "twelve"  # block 12 is past every range; nearest (w02) takes it
    assert h3["visual"] == "C"
    sizes = [len(p["letters"]) for p in out["panels"] if p["panel_id"].startswith("n:1:h")]
    assert sizes[0] >= 1 and sizes[1] >= 1  # three letters split over the two panels sharing a beat


def test_assign_blocks_covers_every_block_once() -> None:
    out = assign_blocks(14, [(0, 5), (0, 5), (6, 11)])
    flat = sorted(b for x in out for b in x)
    assert flat == list(range(14))  # blocks 12-13 past every range still land somewhere
    assert out[0] and out[1] and 6 in out[2]
