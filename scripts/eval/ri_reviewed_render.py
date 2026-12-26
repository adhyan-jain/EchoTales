"""Render a full chapter (RI by default, --novel for others) only from an accepted constrained local director board."""
import argparse
import json
from pathlib import Path

from echotales.core.store import Store
from echotales.pipeline.adaptation import adapt_board, verify_source
from echotales.pipeline.pages.export import export_pages
from echotales.pipeline.storyboard.schema import Storyboard
from echotales.pipeline.storyboard.story_contract import enforce_story_contract
from echotales.worker_budget import admit
from ri_reviewed_plan import NOVELS, ROOT, board_paths, chapter_paths


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Render a full chapter from an accepted constrained local director board."
    )
    parser.add_argument("--novel", choices=NOVELS, default="RI")
    parser.add_argument("--chapter", type=int, default=1)
    parser.add_argument("--root", type=Path, default=None, help="Work folder instead of the default one of this novel.")
    parser.add_argument("--backend", choices=("zimage", "klein"), default="zimage")
    parser.add_argument("--quality", choices=("preview", "high"), default="high")
    parser.add_argument(
        "--out-suffix",
        default="",
        help="Optional suffix appended to the adaptation run version name (vN_<suffix>).",
    )
    parser.add_argument(
        "--no-captions",
        dest="captions",
        action="store_false",
        # Opt-in left every render of 2026-12-22 with whole source sentences as narration, so nobody saw the pass.
        help="Keep the source narration instead of running the local grounded caption pass before rendering.",
    )
    parser.add_argument("--style-file", type=Path, default=None,
                        help="Style lead for this run only; the owner-approved lead in the store is left as it is.")
    return parser


def main(argv: list[str] | None = None):
    args = build_parser().parse_args(argv)
    out_suffix = args.out_suffix.strip() or None
    root, _, db = chapter_paths(args.novel, ROOT, root=args.root)
    board_path, meta_path = board_paths(root, args.chapter)
    admit()
    board = Storyboard.model_validate_json(board_path.read_text())
    meta = json.loads(meta_path.read_text())
    enforce_story_contract(board, root)
    with Store(db) as store:
        verify_source(board, store, root, meta)
        result = adapt_board(
            board,
            data_root=root,
            store=store,
            source_metadata=meta,
            backend=args.backend,
            quality=args.quality,
            fmt='comic',
            resume=True,
            automatic=True,
            out_suffix=out_suffix,
            captions=args.captions,
            staging=True,
            run_style=args.style_file.read_text(encoding="utf-8").strip() if args.style_file else None,
        )
    images = [Path(p) for p in result['exports']['formats']['comic']['paths'] if p.endswith('.png')]
    pdf_name = f"{args.novel}_CH{args.chapter}_CONSTRAINED" + (f"_{out_suffix}" if out_suffix else "")
    result_name = "_".join(["render_result", *([f"ch{args.chapter}"] if args.chapter != 1 else []),
                            *([out_suffix] if out_suffix else [])]) + ".json"
    export_pages(images, root, pdf_name, ['pdf'], title=f'{args.novel} Chapter {args.chapter}',
                 series=board.novel_id, number=str(args.chapter), manga=False)
    (root/result_name).write_text(json.dumps(result, indent=2))
    print(root/f'{pdf_name}.pdf', flush=True)


if __name__ == '__main__':
    main()
