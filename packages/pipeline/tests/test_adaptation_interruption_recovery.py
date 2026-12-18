from __future__ import annotations

import io
import json
from pathlib import Path

import pytest
from echotales.pipeline import adaptation
from echotales.pipeline.storyboard.schema import (
    CastMember,
    Layer,
    Letter,
    LetterKind,
    Panel,
    Purpose,
    Segment,
    Shape,
    Storyboard,
)
from PIL import Image


def _board() -> Storyboard:
    return Storyboard(
        novel_id="synthetic-recovery",
        chapter=1,
        segments=[
            Segment(
                segment_id="s1",
                chapter=1,
                block_from=0,
                block_to=2,
                layer=Layer.PRESENT,
                place="Courtyard",
                palette="muted slate",
            )
        ],
        panels=[
            Panel(
                panel_id="p0",
                segment_id="s1",
                layer=Layer.PRESENT,
                purpose=Purpose.ESTABLISHING,
                shape=Shape.WIDE,
                visual="Rain falls over a stone courtyard.",
                source_blocks=[0],
                letters=[Letter(kind=LetterKind.NARRATION, text="Rain fell.", source_span_id="sp0")],
            ),
            Panel(
                panel_id="p1",
                segment_id="s1",
                layer=Layer.PRESENT,
                purpose=Purpose.BEAT,
                visual="Lin steps onto the wet tiles.",
                source_blocks=[1],
                cast=[CastMember(entity_id="lin", name="Lin")],
                letters=[Letter(kind=LetterKind.SPEECH, text="Wait.", speaker_id="lin", source_span_id="sp1")],
            ),
            Panel(
                panel_id="p2",
                segment_id="s1",
                layer=Layer.PRESENT,
                purpose=Purpose.REACTION,
                visual="Lin looks down at the seal.",
                source_blocks=[2],
                cast=[CastMember(entity_id="lin", name="Lin")],
                letters=[Letter(kind=LetterKind.THOUGHT, text="Too quiet.", speaker_id="lin", source_span_id="sp2")],
            ),
        ],
    )


def _write_png(path: Path, color: tuple[int, int, int]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    buf = io.BytesIO()
    Image.new("RGB", (64, 64), color).save(buf, format="PNG")
    path.write_bytes(buf.getvalue())


def test_interruption_recovery_across_render_export_and_corrupt_disk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from echotales.pipeline.render import engine as render_engine

    board = _board()
    dispatches: list[str] = []
    real_render_batch = render_engine.render_batch

    def _recording_render(requests, **kwargs):
        dispatches.extend(r["panel_id"] for r in requests)
        return real_render_batch(requests, **kwargs)

    # 1. Fail during export stage after all 3 panels render; resume must dispatch 0 panels.
    monkeypatch.setattr(render_engine, "render_batch", _recording_render)
    monkeypatch.setattr(
        "echotales.pipeline.pages.adapt_export.export_adaptation",
        lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("export crash")),
    )
    with pytest.raises(RuntimeError, match="export crash"):
        adaptation.adapt_board(
            board,
            data_root=tmp_path,
            quality="preview",
            backend="stub",
            fmt="both",
        )
    assert dispatches == ["p0", "p1", "p2"]

    monkeypatch.undo()
    dispatches.clear()
    monkeypatch.setattr(render_engine, "render_batch", _recording_render)
    resumed = adaptation.adapt_board(
        board,
        data_root=tmp_path,
        quality="preview",
        backend="stub",
        fmt="both",
        resume=True,
    )
    assert dispatches == []
    assert resumed["status"] == "complete"
    run_dir = Path(resumed["out_dir"])
    assert (run_dir / "visual_timeline.json").is_file()

    # 2. Corrupt one rendered image on disk; resume must regenerate ONLY that panel.
    manifest = json.loads(Path(resumed["manifest"]).read_text(encoding="utf-8"))
    p1_path = Path(manifest["panels"]["p1"]["receipt"]["output_path"])
    _write_png(p1_path, (255, 0, 0))
    dispatches.clear()
    repaired = adaptation.adapt_board(
        board,
        data_root=tmp_path,
        quality="preview",
        backend="stub",
        fmt="both",
        resume=True,
    )
    assert dispatches == ["p1"]
    assert repaired["status"] == "complete"


def test_sequence_stage_interruption_recovers_cleanly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    board = _board()
    monkeypatch.setattr(
        adaptation,
        "plan_sequence",
        lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("sequence crash")),
    )
    with pytest.raises(RuntimeError, match="sequence crash"):
        adaptation.adapt_board(board, data_root=tmp_path, quality="preview", backend="stub", fmt="comic")

    monkeypatch.undo()
    res = adaptation.adapt_board(board, data_root=tmp_path, quality="preview", backend="stub", fmt="comic", resume=True)
    assert res["status"] == "complete"


@pytest.mark.parametrize('filename', [
    'design.json', 'storyboard.json', 'sequence.json', 'manifest.json',
    'spatial.json', 'lettering_receipts.json', 'visual_timeline.json',
])
def test_stage_publication_failure_resumes_without_missing_artifacts(tmp_path, monkeypatch, filename):
    original = adaptation._write
    fired = False

    def interrupted(path, value):
        nonlocal fired
        if Path(path).name == filename and not fired:
            fired = True
            raise OSError('simulated interrupted publication')
        return original(path, value)

    monkeypatch.setattr(adaptation, '_write', interrupted)
    with pytest.raises(OSError, match='interrupted publication'):
        adaptation.adapt_board(_board(), data_root=tmp_path, quality='preview', backend='stub', fmt='both')
    assert fired
    monkeypatch.setattr(adaptation, '_write', original)
    result = adaptation.adapt_board(_board(), data_root=tmp_path, quality='preview', backend='stub', fmt='both', resume=True)
    manifest = json.loads(Path(result['manifest']).read_text())
    assert manifest['status'] == 'complete'
    assert set(manifest['exports']['formats']) == {'comic', 'webtoon'}
    assert set(manifest['panels']) == {'p0', 'p1', 'p2'}
