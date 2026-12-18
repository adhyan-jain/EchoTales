"""Matched three-shot test of persistent source-reviewed appearance clauses."""
import argparse
import json
from pathlib import Path

from echotales.pipeline.adaptation import _render
from echotales.pipeline.render.facts import plan_render_facts
from echotales.pipeline.runtime.render_pool import render_stage
from echotales.pipeline.storyboard.schema import Storyboard
from ri_reviewed_plan import ROOT


def main():
    base=ROOT/'novels/RI/adaptations/ch1/v1'
    manifest=json.loads((base/'manifest.json').read_text())
    if manifest['status']!='complete':
        raise ValueError('Finish the baseline before comparison')
    board=Storyboard.model_validate_json((base/'storyboard.json').read_text())
    parser=argparse.ArgumentParser()
    parser.add_argument('--facts', type=Path, default=ROOT/'render_facts_draft.json')
    parser.add_argument('--out', type=Path, default=ROOT/'render_facts_probe')
    args=parser.parse_args()
    facts=plan_render_facts(board,args.facts,manifest['source_key'])
    attempts={a['request']['panel_id']:a for a in map(json.loads,(base/'attempts.jsonl').read_text().splitlines())}
    out=args.out
    out.mkdir(exist_ok=False)
    selected=[]
    for name,block in [('Fang Yuan',17),('clan head',37),('clan elders',39),('Fang Yuan',80)]:
        panel=next(p for p in board.panels if p.source_blocks and min(p.source_blocks)>=block
                   and any(m.name==name for m in p.cast) and p.panel_id in attempts
                   and facts['panels'][p.panel_id])
        selected.append(attempts[panel.panel_id])
    requests=[]
    for entry in selected:
        request=entry['request'].copy()
        clauses=facts['panels'][request['panel_id']]
        request['protected']=dict(request['protected'],**clauses)
        request['prompt'] += '. '+'. '.join(clauses.values())
        request['output_path']=str(out/Path(request['output_path']).name)
        requests.append(request)
    with render_stage(tuple(r['prompt'] for r in requests)):
        receipts,gpu=_render(requests,'klein')
    (out/'experiment.json').write_text(json.dumps(dict(
        intervention='persistent source-reviewed render clauses',baseline=selected,
        requests=requests,receipts=receipts,gpu=gpu,facts_sha256=facts['sha256'],
        unchanged=['seed','resolution','reference paths','renderer'],
        preference='unjudged',limitation='Four selected shots, one chapter, no independent ballots.'),indent=2))


if __name__=='__main__':
    main()
