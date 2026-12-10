"""Generic frame segmenter (replan Phase D, R039): tiling, nesting, setting gate, synthetic precision gate."""

from __future__ import annotations

import importlib.util
from pathlib import Path

from echotales.core.enums import BlockType, FrameType
from echotales.core.models import Block, Chapter
from echotales.core.store import Store
from echotales.pipeline.config import Settings
from echotales.pipeline.segment import segment_novel
from echotales.pipeline.segment.detect import segment_chapter
from echotales.pipeline.segment.frames import apply_frames

_SCRIPT = Path(__file__).resolve().parents[3] / "scripts/eval/frame_suite.py"
_spec = importlib.util.spec_from_file_location("frame_suite", _SCRIPT)
suite = importlib.util.module_from_spec(_spec)  # type: ignore[arg-type]
_spec.loader.exec_module(suite)  # type: ignore[union-attr]


def _chapter(texts: list[str], novel: str = "fr") -> Chapter:
    blocks = [Block(index=i, block_type=BlockType.PROSE, text=t) for i, t in enumerate(texts)]
    return Chapter(novel_id=novel, number=1, title="t", source_href="x", blocks=blocks)


NESTED = [
    "Tessaly walked along the quay.",
    "His vision blurred, and the quay folded away like paper.",
    "Dear Mirelle,",
    "The house is quiet and the ash has stopped falling.",
    "Yours faithfully,",
    "A voice read it aloud and the child nodded.",
    "He awoke with the taste of smoke in his mouth.",
    "Orrin said nothing.",
]


def test_frames_keep_block_tiling_and_nest() -> None:
    ch = _chapter(NESTED)
    segs = apply_frames(ch, segment_chapter(ch))
    cursor = 0
    for s in segs:  # check_segment_tiling invariant: contiguous, no overlap
        assert s.offset_from == cursor
        cursor = s.offset_to + 1
    assert cursor == len(NESTED)
    by_type = {s.frame_type for s in segs}
    assert {FrameType.PRIMARY, FrameType.DREAM, FrameType.LETTER} <= by_type
    letter = next(s for s in segs if s.frame_type is FrameType.LETTER)
    dream_first = next(s for s in segs if s.frame_type is FrameType.DREAM)
    assert letter.parent_segment_id == dream_first.id
    assert letter.frame_reliability and letter.frame_reliability >= 0.9
    assert len({s.id for s in segs}) == len(segs)


def test_negative_chapter_stays_single_primary_segment() -> None:
    ch = _chapter(["“Dear me,” said Orrin.", "She wrote slowly, and the ink pooled.", "Monday was always the worst day."])
    segs = apply_frames(ch, segment_chapter(ch))
    assert len(segs) == 1 and segs[0].frame_type is FrameType.PRIMARY and segs[0].parent_segment_id is None


def test_setting_is_off_by_default_and_gates_segment_novel() -> None:
    assert Settings().frame_segmentation is False
    store = Store(":memory:")
    store.add_novel("gate", "G", "x.epub", "generic")
    store.add_chapter(_chapter(NESTED, novel="gate"))
    segment_novel("gate", store, frames=False)
    assert {s.frame_type for s in store.get_segments("gate")} == {FrameType.PRIMARY}
    store2 = Store(":memory:")
    store2.add_novel("gate", "G", "x.epub", "generic")
    store2.add_chapter(_chapter(NESTED, novel="gate"))
    report = segment_novel("gate", store2, frames=True)
    assert report.frames.get("LETTER") == 1
    assert FrameType.LETTER in {s.frame_type for s in store2.get_segments("gate")}


def test_synthetic_suite_meets_precision_gate_and_size() -> None:
    dev, hold = suite.score(suite.DEV), suite.score(suite.HOLDOUT)
    assert dev["cases"] + hold["cases"] >= 60
    assert dev["negatives"] + hold["negatives"] >= 20
    assert dev["micro_precision"] >= 0.9
    assert hold["micro_precision"] >= 0.9


def test_non_story_blocks_are_never_framed() -> None:
    ch = Chapter(
        novel_id="fr", number=1, title="t", source_href="x",
        blocks=[
            Block(index=0, block_type=BlockType.PROSE, text="Tessaly walked along the quay."),
            Block(index=1, block_type=BlockType.NON_DIEGETIC, text="[Copyright notice for this edition]"),
            Block(index=2, block_type=BlockType.AUTHOR_NOTE, text="[Author note: thanks for reading everyone]"),
        ],
    )
    assert apply_frames(ch, segment_chapter(ch))[0].frame_type is FrameType.PRIMARY
