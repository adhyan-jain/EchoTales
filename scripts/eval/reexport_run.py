"""Re-export a finished adaptation run directory without redrawing panel art.

``adaptation._render_dependency_digest`` hashes ``adaptation.py`` into every
panel cache key, so orchestration edits would otherwise force a full chapter
redraw (~2 GPU hours). Lettering-only passes (such as the grounded caption
pass) only need the verified panel PNGs from an existing finished run.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path

from echotales.core.store import Store
from echotales.pipeline.adaptation import _known_names
from echotales.pipeline.pages.adapt_export import export_adaptation
from echotales.pipeline.pages.export import export_pages
from echotales.pipeline.storyboard.schema import Storyboard


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _validate_suffix(suffix: str) -> str:
    cleaned = suffix.strip()
    if not cleaned or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", cleaned) or ".." in cleaned:
        raise ValueError(f"unsafe suffix: {suffix!r}")
    return cleaned


def _load_verified_images(
    board: Storyboard, manifest: dict, run_dir: Path
) -> tuple[dict[str, Path | None], list[dict[str, str]]]:
    """Load per-panel image paths from manifest.json and verify every sha256."""
    panels_meta = manifest.get("panels")
    if not isinstance(panels_meta, dict):
        raise ValueError("manifest.json is missing a 'panels' mapping")

    images: dict[str, Path | None] = {}
    image_hashes: list[dict[str, str]] = []
    for panel in board.panels:
        pid = panel.panel_id
        entry = panels_meta.get(pid)
        if not isinstance(entry, dict):
            raise ValueError(f"manifest.json is missing entry for panel {pid!r}")
        if panel.shape.value == "text_only" or entry.get("status") == "composed_only":
            images[pid] = None
            continue
        receipt = entry.get("receipt") or {}
        executed = entry.get("executed_request") or {}
        raw_path = receipt.get("output_path") or executed.get("output_path")
        if not isinstance(raw_path, str) or not raw_path:
            raise ValueError(f"manifest.json is missing output_path for panel {pid!r}")
        img_path = Path(raw_path)
        if not img_path.is_absolute():
            # Real runs (ri_reviewed_render.py, 2026-12-21) record output_path relative to the
            # working directory, not the run dir; the hash check below still guards the bytes.
            in_run = run_dir / img_path
            img_path = in_run if in_run.is_file() or not img_path.is_file() else img_path
        if not img_path.is_file():
            raise FileNotFoundError(f"missing panel image for {pid!r}: {img_path}")
        expected = entry.get("sha256")
        if not isinstance(expected, str) or not expected:
            raise ValueError(f"manifest.json is missing sha256 for panel {pid!r}")
        actual = _sha256_file(img_path)
        if actual != expected:
            raise ValueError(
                f"sha256 mismatch for panel {pid!r}: expected {expected}, got {actual}"
            )
        images[pid] = img_path
        image_hashes.append({"panel_id": pid, "path": str(img_path), "sha256": actual})
    return images, image_hashes


def reexport_run(
    run_dir: Path | str,
    *,
    suffix: str,
    fmt: str = "comic",
    captions: bool = False,
    pdf: bool = False,
    db_path: Path | str | None = None,
    title: str | None = None,
) -> dict:
    """Re-export an existing finished run into a new sibling directory."""
    if fmt not in ("both", "comic", "webtoon"):
        raise ValueError(f"invalid format: {fmt!r}")
    if pdf and fmt == "webtoon":
        raise ValueError("--pdf requires fmt 'comic' or 'both'")
    safe_suffix = _validate_suffix(suffix)

    src = Path(run_dir).resolve()
    if not src.is_dir():
        raise FileNotFoundError(f"source run directory not found: {src}")

    manifest_path = src / "manifest.json"
    board_path = src / "storyboard.json"
    plan_path = src / "sequence.json"
    for required in (manifest_path, board_path, plan_path):
        if not required.is_file():
            raise FileNotFoundError(f"missing required run artifact: {required}")

    manifest_bytes = manifest_path.read_bytes()
    manifest_digest = hashlib.sha256(manifest_bytes).hexdigest()
    manifest = json.loads(manifest_bytes.decode("utf-8"))
    if manifest.get("status") != "complete":
        raise ValueError(f"source run is not complete (status={manifest.get('status')!r})")

    board = Storyboard.model_validate_json(board_path.read_text(encoding="utf-8"))
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    images, image_hashes = _load_verified_images(board, manifest, src)

    out_dir = src.parent / f"{src.name}_reexport-{safe_suffix}"
    if out_dir.exists():
        raise FileExistsError(f"refusing to overwrite existing output directory: {out_dir}")

    caption_receipts = None
    if captions:
        from echotales.pipeline.llm.client import ModelClient
        from echotales.pipeline.storyboard.captions import write_captions

        def _run_captions(store):
            llm = ModelClient(store=store)
            try:
                return write_captions(board, llm, known_names=_known_names(board, store))
            finally:
                unload = getattr(llm, "unload", None)
                if callable(unload):
                    unload()

        if db_path is not None:
            with Store(Path(db_path)) as store:
                board, caption_receipts = _run_captions(store)
        else:
            board, caption_receipts = _run_captions(None)

    out_dir.mkdir(parents=True, exist_ok=False)
    exports = export_adaptation(board, plan, images, out_dir, fmt)

    if caption_receipts is not None:
        (out_dir / "captions.json").write_text(
            json.dumps(caption_receipts, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

    pdf_path: str | None = None
    if pdf:
        comic_paths = exports["formats"]["comic"]["paths"]
        page_images = [Path(p) for p in comic_paths if p.endswith(".png")]
        pdf_stem = out_dir.name
        written = export_pages(
            page_images,
            out_dir,
            pdf_stem,
            ["pdf"],
            title=title or f"{board.novel_id} Chapter {board.chapter:g}",
            series=board.novel_id,
            number=f"{board.chapter:g}",
            manga=False,
        )
        pdf_path = str(written[0]) if written else str(out_dir / f"{pdf_stem}.pdf")

    receipt = {
        "source_run": str(src),
        "source_manifest_digest": manifest_digest,
        "source_adaptation_digest": manifest.get("digest"),
        "fmt": fmt,
        "captions": bool(captions),
        "images": image_hashes,
        "letters": exports.get("letters", []),
        "pdf": pdf_path,
    }
    (out_dir / "reexport.json").write_text(
        json.dumps(receipt, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    return {
        "out_dir": str(out_dir),
        "reexport": str(out_dir / "reexport.json"),
        "captions": str(out_dir / "captions.json") if caption_receipts is not None else None,
        "pdf": pdf_path,
        "exports": exports,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Re-export an existing finished adaptation run without redrawing panel art."
    )
    parser.add_argument("run_dir", type=Path, help="Finished adaptation run directory.")
    parser.add_argument(
        "--suffix",
        required=True,
        help="Required suffix for the new sibling output directory (<run_dir>_reexport-<suffix>).",
    )
    parser.add_argument(
        "--fmt",
        choices=("both", "comic", "webtoon"),
        default="comic",
        help="Export format (default: comic).",
    )
    parser.add_argument(
        "--captions",
        action="store_true",
        help="Run the grounded caption pass on narration letters before re-exporting.",
    )
    parser.add_argument(
        "--pdf",
        action="store_true",
        help="Write a PDF alongside the exported comic pages.",
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=None,
        help="Optional novel database path to supply known character names for caption grounding.",
    )
    parser.add_argument(
        "--title",
        default=None,
        help="Optional PDF title (only used with --pdf).",
    )
    return parser


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    result = reexport_run(
        args.run_dir,
        suffix=args.suffix,
        fmt=args.fmt,
        captions=args.captions,
        pdf=args.pdf,
        db_path=args.db,
        title=args.title,
    )
    print(result["out_dir"], flush=True)


if __name__ == "__main__":
    main()
