"""Run the pinned local director against source-pinned editorial constraints (RI by default, --novel for others)."""
import argparse
import json
from pathlib import Path

from echotales.core.store import Store
from echotales.pipeline.storyboard.production import generate_board
from echotales.pipeline.storyboard.story_contract import enforce_story_contract

ROOT = Path('data/scratch/full_chapter_acceptance_2026-12-18/reviewed_planning')

#: Code -> (work folder, novel id). The folder holds `<novel id>-ch1.db`, `story_contracts/` and every output.
#: RI is absent: its folder is `ROOT`, which the other RI diagnostics import too.
OTHER_NOVELS = {
    'LOTM': (Path('data/scratch/lotm_n5'), 'lord-of-the-mysteries'),
    'ORV': (Path('data/scratch/orv_n6'), 'omniscient-readers-viewpoint'),
}
NOVELS = ('RI', *OTHER_NOVELS)


def chapter_paths(code: str, ri_root: Path = ROOT, *, root: Path | None = None) -> tuple[Path, str, Path]:
    """Work folder, novel id and database of one novel: the whole-novel one when the folder has it.

    A one-chapter database hides everything later chapters say about the cast, so clan heads were drawn from ch1 alone.
    """
    default_root, novel_id = OTHER_NOVELS.get(code, (ri_root, 'reverend-insanity'))
    root = root or default_root
    whole = root/f'{novel_id}.db'
    return root, novel_id, whole if whole.exists() else root/f'{novel_id}-ch1.db'


def board_paths(root: Path, chapter: int) -> tuple[Path, Path]:
    """Storyboard and metadata files of one chapter; chapter 1 keeps the names its finished runs use."""
    stem = 'storyboard' if chapter == 1 else f'storyboard-ch{chapter}'
    return root/f'{stem}.json', root/f'{stem}.meta.json'


def main(argv: list[str] | None = None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--novel', choices=NOVELS, default='RI')
    parser.add_argument('--chapter', type=int, default=1)
    parser.add_argument('--root', type=Path, default=None, help='Work folder instead of the default one of this novel.')
    args = parser.parse_args(argv)
    root, novel_id, db = chapter_paths(args.novel, root=args.root)
    board_path, meta_path = board_paths(root, args.chapter)
    with Store(db) as store:
        board, meta = generate_board(store, novel_id, args.chapter)
    board_path.write_text(board.model_dump_json(indent=2))
    meta_path.write_text(json.dumps(meta, indent=2))
    report = enforce_story_contract(board, root)
    (root/'acceptance.json').write_text(json.dumps(report, indent=2))
    print(json.dumps(report), flush=True)


if __name__ == '__main__':
    main()
