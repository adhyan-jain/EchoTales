"""Run the pinned local director against source-pinned editorial constraints."""
import json
from pathlib import Path

from echotales.core.store import Store
from echotales.pipeline.storyboard.production import generate_board
from echotales.pipeline.storyboard.story_contract import enforce_story_contract

ROOT = Path('data/scratch/full_chapter_acceptance_2026-12-18/reviewed_planning')


def main():
    with Store(ROOT/'reverend-insanity-ch1.db') as store:
        board, meta = generate_board(store, 'reverend-insanity', 1)
    (ROOT/'storyboard.json').write_text(board.model_dump_json(indent=2))
    (ROOT/'storyboard.meta.json').write_text(json.dumps(meta, indent=2))
    report = enforce_story_contract(board, ROOT)
    (ROOT/'acceptance.json').write_text(json.dumps(report, indent=2))
    print(json.dumps(report), flush=True)


if __name__ == '__main__':
    main()
