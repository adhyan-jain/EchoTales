"""Matched local experiment for diffusion's unwanted comic subpanels."""
import json
from pathlib import Path

from echotales.pipeline.adaptation import _render
from echotales.pipeline.runtime.render_pool import render_stage
from echotales.worker_budget import admit
from ri_reviewed_plan import ROOT

FRAME = 'One continuous camera shot in a single unbroken rectangular image. No panel divisions, no insets, no montage, no split screen, no captions or speech balloons.'


def main():
    base = ROOT/'novels/RI/adaptations/ch1/v1'
    manifest = json.loads((base/'manifest.json').read_text())
    if manifest['status'] != 'complete':
        raise ValueError('Finish the baseline before comparison')
    rows = [json.loads(line) for line in (base/'attempts.jsonl').read_text().splitlines()]
    targets = [0, 1, 2, 6, 7]
    selected = [row for row in rows if int(Path(row['request']['output_path']).stem) in targets]
    out = ROOT/'single_frame_probe'
    out.mkdir(exist_ok=False)
    requests = []
    baseline = []
    for row in selected:
        request = row['request'].copy()
        request['prompt'] += '. '+FRAME
        request['protected'] = dict(request['protected'], frame=FRAME)
        request['output_path'] = str(out/Path(row['request']['output_path']).name)
        requests.append(request)
        baseline.append(row)
    with render_stage(tuple(r['prompt'] for r in requests)):
        for start in range(0, len(requests), 3):
            admit()
            receipts, gpu = _render(requests[start:start+3], 'klein')
            for request, receipt in zip(requests[start:start+3], receipts, strict=True):
                (out/(Path(request['output_path']).stem+'.json')).write_text(
                    json.dumps(dict(request=request, receipt=receipt, gpu=gpu), indent=2))
    (out/'experiment.json').write_text(json.dumps(dict(
        intervention='explicit single-frame instruction only', unchanged=['seed','resolution','reference paths','renderer'],
        baseline=baseline, status='rendered', preference='unjudged',
        limitation='Five selected shots from one chapter. No independent ballots.'),indent=2))


if __name__ == '__main__':
    main()
