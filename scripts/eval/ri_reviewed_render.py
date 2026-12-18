"""Render the full RI chapter only from an accepted constrained local director board."""
import json
from pathlib import Path

from echotales.core.store import Store
from echotales.pipeline.adaptation import adapt_board, verify_source
from echotales.pipeline.pages.export import export_pages
from echotales.pipeline.storyboard.schema import Storyboard
from echotales.pipeline.storyboard.story_contract import enforce_story_contract
from echotales.worker_budget import admit
from ri_reviewed_plan import ROOT


def main():
    admit()
    board = Storyboard.model_validate_json((ROOT/'storyboard.json').read_text())
    meta = json.loads((ROOT/'storyboard.meta.json').read_text())
    enforce_story_contract(board, ROOT)
    with Store(ROOT/'reverend-insanity-ch1.db') as store:
        verify_source(board, store, ROOT, meta)
        result = adapt_board(board, data_root=ROOT, store=store, source_metadata=meta,
                             backend='klein', quality='preview', fmt='comic', resume=True, automatic=True)
    images = [Path(p) for p in result['exports']['formats']['comic']['paths'] if p.endswith('.png')]
    export_pages(images, ROOT, 'RI_CH1_CONSTRAINED', ['pdf'], title='RI Chapter 1 - reviewed planning constraints',
                 series=board.novel_id, number='1', manga=False)
    (ROOT/'render_result.json').write_text(json.dumps(result, indent=2))
    print(ROOT/'RI_CH1_CONSTRAINED.pdf', flush=True)


if __name__ == '__main__':
    main()
