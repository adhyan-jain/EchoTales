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


def chapter_paths(code: str, ri_root: Path = ROOT) -> tuple[Path, str, Path]:
    """Work folder, novel id and chapter 1 database of one novel."""
    root, novel_id = OTHER_NOVELS.get(code, (ri_root, 'reverend-insanity'))
    return root, novel_id, root/f'{novel_id}-ch1.db'


def main(argv: list[str] | None = None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--novel', choices=NOVELS, default='RI')
    root, novel_id, db = chapter_paths(parser.parse_args(argv).novel)
    with Store(db) as store:
        board, meta = generate_board(store, novel_id, 1)
    (root/'storyboard.json').write_text(board.model_dump_json(indent=2))
    (root/'storyboard.meta.json').write_text(json.dumps(meta, indent=2))
    report = enforce_story_contract(board, root)
    (root/'acceptance.json').write_text(json.dumps(report, indent=2))
    print(json.dumps(report), flush=True)


if __name__ == '__main__':
    main()
