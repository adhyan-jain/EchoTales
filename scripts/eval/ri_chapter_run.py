"""Private RI diagnostic. Run under the project's zero-swap GPU scope."""
import json
import sqlite3
from pathlib import Path

from echotales.core.store import Store
from echotales.pipeline.adaptation import adapt_board, verify_source
from echotales.pipeline.pages.export import export_pages
from echotales.pipeline.review_gate import lock_bible
from echotales.pipeline.storyboard.schema import Storyboard
from echotales.worker_budget import admit

ROOT = Path('data/scratch/full_chapter_acceptance_2026-12-18')
PLAN = ROOT / 'current_output/novels/RI/adaptations/ch1/v1'
OUT = ROOT / 'private_readthrough'


def main():
    admit()
    OUT.mkdir(exist_ok=True)
    board = Storyboard.model_validate_json((PLAN / 'storyboard.json').read_text())
    meta = json.loads((PLAN / 'storyboard.meta.json').read_text())
    db = OUT / 'reverend-insanity-ch1.db'
    if not db.exists():
        with sqlite3.connect(f'file:{ROOT}/current_build/{db.name}?mode=ro', uri=True) as src, sqlite3.connect(db) as dest:
            src.backup(dest)
    with Store(db) as store:
        verify_source(board, store, OUT, meta)
        if not store.list_bible_locks(board.novel_id):
            lock_bible(store, board.novel_id, 'Machine-reviewed private diagnostic only. No human signoff. Known wrong prayer and elder attribution, missing scene split at 79. Preserve for comparison.')
        result = adapt_board(board, data_root=OUT, store=store, source_metadata=meta,
                             backend='klein', quality='preview', fmt='comic', resume=True, automatic=True)
    paths = result['exports']['formats']['comic']['paths']
    pages = [Path(p) for p in paths if p.endswith('.png')]
    export_pages(pages, OUT, 'RI_CH1_AUTOMATIC', ['pdf'], title='RI Chapter 1 - automatic draft',
                 series=board.novel_id, number='1', manga=False)
    print(result['manifest'], len(pages))


if __name__ == '__main__':
    main()
