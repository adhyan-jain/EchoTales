"""Tests for scripts/eval/reexport_run.py (re-export finished runs without redrawing panels)."""

from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path

import pytest
from echotales.core.enums import BlockType
from echotales.core.models import Block, Chapter, DiscoursePosition, Self
from echotales.core.store import Store
from echotales.pipeline import adaptation
from echotales.pipeline.llm.base import LLMResult
from echotales.pipeline.storyboard.captions import CaptionAnswers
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


def _load_reexport():
    path = Path(__file__).resolve().parents[3] / "scripts" / "eval" / "reexport_run.py"
    spec = importlib.util.spec_from_file_location("reexport_run_test", path)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def _synthetic_board() -> Storyboard:
    return Storyboard(
        novel_id="synthetic-06b",
        chapter=1,
        segments=[
            Segment(
                segment_id="s1",
                chapter=1,
                block_from=0,
                block_to=2,
                layer=Layer.PRESENT,
                place="Courtyard",
            )
        ],
        panels=[
            Panel(
                panel_id="p0",
                segment_id="s1",
                layer=Layer.PRESENT,
                purpose=Purpose.ESTABLISHING,
                visual="A stone courtyard in cold morning mist.",
                source_blocks=[0],
                cast=[CastMember(entity_id="e1", name="Lin Fan")],
                letters=[
                    Letter(
                        kind=LetterKind.NARRATION,
                        text="The old gate stood open while Lin Fan walked slowly through the cold morning mist.",
                        source_span_id="sp0",
                    ),
                    Letter(
                        kind=LetterKind.SPEECH,
                        text="Wait.",
                        speaker_id="e1",
                        source_span_id="sp1",
                    ),
                ],
            ),
            Panel(
                panel_id="p1",
                segment_id="s1",
                layer=Layer.PRESENT,
                purpose=Purpose.BEAT,
                visual="Rain falls on dark rooftops.",
                source_blocks=[1],
                letters=[
                    Letter(
                        kind=LetterKind.NARRATION,
                        text="Rain fell on the grey rooftops.",
                        source_span_id="sp2",
                    )
                ],
            ),
            Panel(
                panel_id="p2",
                segment_id="s1",
                layer=Layer.PRESENT,
                purpose=Purpose.NAME_CARD,
                shape=Shape.TEXT_ONLY,
                source_blocks=[2],
                letters=[
                    Letter(
                        kind=LetterKind.NARRATION,
                        text="Chapter One",
                        source_span_id="sp3",
                    )
                ],
            ),
        ],
    )


def _snapshot_tree(root: Path) -> dict[str, str]:
    return {
        str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


def _make_stub_run(tmp_path: Path) -> tuple[Path, dict]:
    board = _synthetic_board()
    result = adaptation.adapt_board(
        board,
        data_root=tmp_path,
        backend="stub",
        quality="preview",
        fmt="comic",
    )
    return Path(result["out_dir"]), result


def test_reexport_without_captions_reproduces_images_and_leaves_source_unchanged(tmp_path: Path):
    run_dir, _ = _make_stub_run(tmp_path)
    before = _snapshot_tree(run_dir)
    reexport = _load_reexport()

    result = reexport.reexport_run(run_dir, suffix="plain", fmt="comic", captions=False, pdf=False)
    out_dir = Path(result["out_dir"])

    assert out_dir == run_dir.parent / f"{run_dir.name}_reexport-plain"
    assert out_dir.is_dir()
    assert _snapshot_tree(run_dir) == before

    # Re-exported comic page PNGs should match the source run byte-for-byte.
    src_pages = sorted((run_dir / "comic").glob("*.png"))
    dst_pages = sorted((out_dir / "comic").glob("*.png"))
    assert len(dst_pages) == len(src_pages) and len(dst_pages) > 0
    for src, dst in zip(src_pages, dst_pages, strict=True):
        assert dst.read_bytes() == src.read_bytes()

    assert not (out_dir / "captions.json").exists()
    meta = json.loads((out_dir / "reexport.json").read_text(encoding="utf-8"))
    assert meta["source_run"] == str(run_dir)
    assert meta["captions"] is False
    manifest_sha = hashlib.sha256((run_dir / "manifest.json").read_bytes()).hexdigest()
    assert meta["source_manifest_digest"] == manifest_sha
    assert len(meta["images"]) == 2
    assert {row["panel_id"] for row in meta["images"]} == {"p0", "p1"}


def test_reexport_with_captions_runs_known_names_unloads_and_writes_receipts(tmp_path: Path, monkeypatch):
    run_dir, _ = _make_stub_run(tmp_path)
    before = _snapshot_tree(run_dir)
    reexport = _load_reexport()

    db_path = tmp_path / "t06b.db"
    store = Store(db_path)
    store.add_novel("synthetic-06b", "Synthetic 06b", "", "generic")
    store.add_chapter(
        Chapter(
            novel_id="synthetic-06b",
            number=1,
            title="One",
            source_href="1",
            blocks=[Block(index=i, block_type=BlockType.PROSE, text=f"Line {i}.") for i in range(3)],
        )
    )
    pos = DiscoursePosition(chapter=1, offset=0)
    store.add_self(Self(id="e1", novel_id="synthetic-06b", canonical_label="Lin Fan", first_attested_pos=pos))
    store.add_self(Self(id="e2", novel_id="synthetic-06b", canonical_label="Zhao Wei", first_attested_pos=pos))
    store.conn.commit()
    store.close()

    events: list[str] = []
    seen_known: list[set[str]] = []

    class SpyClient:
        def __init__(self, store=None, **kw):
            self.store = store

        def complete(self, task, prompt, schema, **kw):
            events.append("complete")
            payload = CaptionAnswers.model_validate(
                {
                    "items": [
                        {
                            "panel_id": "p0",
                            "letter_index": 0,
                            "action": "caption",
                            "display_text": "Lin Fan and Zhao Wei see the open gate.",
                        },
                        {
                            "panel_id": "p1",
                            "letter_index": 0,
                            "action": "omit",
                            "display_text": "",
                        },
                    ]
                }
            )
            return LLMResult(value=payload, model="stub", tier="stub")

        def unload(self):
            events.append("unload")

    from echotales.pipeline.storyboard import captions as captions_mod

    orig_write = captions_mod.write_captions

    def spy_write(board, llm, *, known_names):
        seen_known.append(set(known_names))
        return orig_write(board, llm, known_names=known_names)

    monkeypatch.setattr("echotales.pipeline.llm.client.ModelClient", SpyClient)
    monkeypatch.setattr(captions_mod, "write_captions", spy_write)

    result = reexport.reexport_run(
        run_dir,
        suffix="cap",
        fmt="comic",
        captions=True,
        pdf=False,
        db_path=db_path,
    )
    out_dir = Path(result["out_dir"])

    assert events == ["complete", "unload"]
    assert {"Lin Fan", "Zhao Wei"} <= seen_known[0]
    assert _snapshot_tree(run_dir) == before

    receipts = json.loads((out_dir / "captions.json").read_text(encoding="utf-8"))
    by_key = {(r["panel_id"], r["letter_index"]): r for r in receipts}
    assert by_key[("p0", 0)]["action"] == "caption"
    assert by_key[("p0", 0)]["words_after"] == 9
    assert by_key[("p1", 0)]["action"] == "omit"

    meta = json.loads((out_dir / "reexport.json").read_text(encoding="utf-8"))
    assert meta["captions"] is True
    letters = {(row["panel_id"], row["index"]): row for row in meta["letters"]}
    assert letters[("p0", 0)]["display_text"] == "Lin Fan and Zhao Wei see the open gate."
    assert letters[("p1", 0)]["omitted"] is True


def test_reexport_with_stub_llm_env_works_and_writes_pdf(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("ECHOTALES_LLM_MODE", "stub")
    run_dir, _ = _make_stub_run(tmp_path)
    reexport = _load_reexport()

    result = reexport.reexport_run(run_dir, suffix="stubpdf", fmt="comic", captions=True, pdf=True)
    out_dir = Path(result["out_dir"])
    assert (out_dir / "captions.json").is_file()
    pdfs = list(out_dir.glob("*.pdf"))
    assert len(pdfs) == 1 and pdfs[0].stat().st_size > 0
    meta = json.loads((out_dir / "reexport.json").read_text(encoding="utf-8"))
    assert meta["pdf"] == str(pdfs[0])


def test_reexport_fails_on_tampered_image(tmp_path: Path):
    run_dir, _ = _make_stub_run(tmp_path)
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    p0_path = Path(manifest["panels"]["p0"]["receipt"]["output_path"])
    p0_path.write_bytes(p0_path.read_bytes() + b"tamper")

    reexport = _load_reexport()
    with pytest.raises(ValueError, match="sha256 mismatch"):
        reexport.reexport_run(run_dir, suffix="bad", fmt="comic")
    assert not (run_dir.parent / f"{run_dir.name}_reexport-bad").exists()


def test_reexport_fails_on_missing_image(tmp_path: Path):
    run_dir, _ = _make_stub_run(tmp_path)
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    p0_path = Path(manifest["panels"]["p0"]["receipt"]["output_path"])
    p0_path.unlink()

    reexport = _load_reexport()
    with pytest.raises(FileNotFoundError, match="p0"):
        reexport.reexport_run(run_dir, suffix="missing", fmt="comic")


def test_reexport_refuses_to_overwrite_existing_sibling(tmp_path: Path):
    run_dir, _ = _make_stub_run(tmp_path)
    reexport = _load_reexport()
    reexport.reexport_run(run_dir, suffix="dup", fmt="comic")
    with pytest.raises(FileExistsError):
        reexport.reexport_run(run_dir, suffix="dup", fmt="comic")


def test_reexport_cli_requires_suffix(tmp_path: Path):
    reexport = _load_reexport()
    parser = reexport.build_parser()
    with pytest.raises(SystemExit):
        parser.parse_args([str(tmp_path)])
    args = parser.parse_args([str(tmp_path), "--suffix", "v1", "--captions", "--pdf"])
    assert args.suffix == "v1"
    assert args.captions is True
    assert args.pdf is True
