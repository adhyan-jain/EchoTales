"""Reproduce the reviewed RI narrative acceptance result without GPU work."""
import hashlib
import json
from pathlib import Path

from echotales.pipeline.storyboard.story_contract import check
from ri_book import script
from ri_chapter_run import OUT, PLAN


def main():
    contract = json.loads(Path('data/gold/story_contracts/ri_ch1.json').read_text())
    panels = []
    for page in script():
        for row in page:
            panels.append(dict(panel_id=f'edited:{len(panels)}', source_blocks=row['blocks'],
                               withheld=row['blocks'] == [79], cast=[],
                               voice=row['voice'], visual_asset=row['art']))
    projected = dict(novel_id=contract['novel_id'], chapter=1, panels=panels,
                     provenance='manual editorial projection, not autonomous reasoning')
    structural = {k: v for k, v in contract.items() if k != "source_lines"}
    report = check(projected, structural)
    baseline = check(json.loads((PLAN/'storyboard.json').read_text()), contract)
    ledger = json.loads((OUT/'edited/map.json').read_text())
    art_checks = []
    for page in ledger['pages']:
        for row in page:
            path = Path(row['path'])
            actual = hashlib.sha256(path.read_bytes()).hexdigest()
            art_checks.append(actual == row['sha256'])
    report.update(baseline=baseline, editorial_art_hashes_match=all(art_checks),
                  editorial_placements=len(art_checks),
                  independent_review='pending', visual_consistency='unverified',
                  speaker_semantics='manual script only; automatic attribution remains unverified',
                  autonomous_quality_goal='not achieved')
    (OUT/'edited/storyboard_projection.json').write_text(json.dumps(projected, indent=2))
    (OUT/'acceptance.json').write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))
    if report['status'] != 'passed' or not all(art_checks):
        raise SystemExit(1)


if __name__ == '__main__':
    main()
