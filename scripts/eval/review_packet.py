"""Create a local exploratory review packet from JSON [{id,a,b}, ...].

Run: .venv/bin/python scripts/eval/review_packet.py --pairs /tmp/pairs.json --out /tmp/review-packet
Keep sealed/ private. Give reviewers only reviewer/, locally. This pilot does not
establish release quality or authorize distribution.
"""
from __future__ import annotations

import argparse
import csv
import json
import random
import re
import shutil
from pathlib import Path

import blind_pairs
from PIL import Image


def build(pairs, out):
    if not isinstance(pairs, list) or len(pairs) < 3:
        raise ValueError('at least three pairs are required to separate swapped presentations')
    ids, source_pairs = set(), set()
    for pair in pairs:
        ident = pair['id']
        context = pair.get('context', '')
        if not isinstance(context, str) or len(context) > 4000:
            raise ValueError('context must be text of at most 4000 characters')
        if not isinstance(ident, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,80}', ident) or ident in ids:
            raise ValueError('IDs must be unique and safe')
        ids.add(ident)
        paths = [Path(pair[k]).resolve(strict=True) for k in ('a', 'b')]
        if paths[0] == paths[1] or tuple(sorted(paths)) in source_pairs:
            raise ValueError('pairs must be distinct and unique')
        source_pairs.add(tuple(sorted(paths)))
        for path in paths:
            with Image.open(path) as img:
                if img.format != 'PNG':
                    raise ValueError('inputs must be PNG images')
                img.verify()
    root = Path(out)
    root.mkdir(parents=True, exist_ok=False)
    staging = root / '_input'
    for label in ('a', 'b'):
        (staging / label).mkdir(parents=True)
    for pair in pairs:
        for label in ('a', 'b'):
            shutil.copyfile(pair[label], staging / label / (pair['id'] + '.png'))
    ids_file = staging / 'ids.txt'
    ids_file.write_text('\n'.join(p['id'] for p in pairs) + '\n')
    reviewer = root / 'reviewer'
    blind_pairs.build(staging / 'a', staging / 'b', ids_file, reviewer, 'a', 'b', both_orders=True)
    sealed = root / 'sealed'
    sealed.mkdir(mode=0o700)
    shutil.move(reviewer / 'key_SEALED.json', sealed / 'key_SEALED.json')
    shutil.copyfile(reviewer / 'key_commitment.txt', sealed / 'key_commitment.txt')
    shutil.rmtree(staging)
    rng = random.SystemRandom()
    block1 = list(ids)
    rng.shuffle(block1)
    block2 = block1[2:] + block1[:2]
    rows = []
    for first, second in zip(block1, block2, strict=True):
        rows.extend({'id': ident, 'order': order, 'sheet': f'pairs/{ident}__{order}.png'} for ident, order in ((first, 'o1'), (second, 'o2')))
    with (reviewer / 'blind_manifest.csv').open('w', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=['id', 'order', 'sheet'])
        writer.writeheader()
        writer.writerows(rows)
    for judge in ('reviewer1', 'reviewer2'):
        with (reviewer / f'{judge}_blank.csv').open('w', newline='') as f:
            writer = csv.writer(f)
            writer.writerow(['id', 'order', 'judge', 'axis', 'winner'])
            writer.writerows((row['id'], row['order'], judge, axis, '') for row in rows for axis in ('fidelity', 'design', 'direction', 'overall'))
    contexts = {pair['id']: pair.get('context', '') for pair in pairs}
    data = json.dumps({'rows': rows, 'contexts': contexts}).replace('<', '\\u003c')
    html = '''<!doctype html><html><head><meta charset="utf-8"><title>Local blind review</title><style>body{font:18px system-ui,sans-serif;line-height:1.5;max-width:1100px;margin:auto;padding:1rem;color:#111;background:#fff}button,select,input{font:inherit;padding:.5rem;margin:.25rem;border:2px solid #222;border-radius:.3rem}button:focus-visible,input:focus-visible,select:focus-visible{outline:4px solid #1266c4}img{display:block;max-width:100%;height:auto;border:2px solid #333}label{display:inline-block}p{margin:.7rem 0}@media(max-width:600px){body{font-size:16px}button{min-height:44px}}</style></head><body>
<h1>Local exploratory review</h1><p>Choose a reviewer, judge each pair independently, and download the completed CSV. Keep this window open until download. This pilot is not a release decision.</p><p>Fidelity: which better preserves source events, character knowledge, chronology, and required information? Design: which has more memorable, coherent character/world design? Direction: which communicates the scene more effectively through staging, acting, composition, and pacing? Overall: which is the stronger adaptation?</p>
<label>Reviewer <select id="judge"><option>reviewer1</option><option>reviewer2</option></select></label>
<p id="position"></p><section aria-labelledby="context-heading"><h2 id="context-heading">Shared scene context</h2><p id="context"></p></section><img id="sheet" style="max-width:100%" alt="Blind pair"><div id="axes"></div><p><button onclick="move(-1)">Previous</button> <button onclick="move(1)">Next</button> <button onclick="download()">Download CSV</button></p>
<script>
const packet=DATA, rows=packet.rows, axes=['fidelity','design','direction','overall']; let index=0; const votes={};
function key(axis){return document.getElementById('judge').value+'|'+index+'|'+axis}
function show(){document.getElementById('position').textContent=(index+1)+' / '+rows.length; document.getElementById('context').textContent=packet.contexts[rows[index].id]||'(No scene context supplied)'; document.getElementById('sheet').src=rows[index].sheet; const box=document.getElementById('axes'); box.replaceChildren(); axes.forEach(axis=>{const p=document.createElement('p'); p.append(axis+': '); ['left','right','tie'].forEach(choice=>{const label=document.createElement('label'), input=document.createElement('input'); input.type='radio'; input.name=axis; input.checked=votes[key(axis)]===choice; input.onchange=()=>votes[key(axis)]=choice; label.append(input,choice+' '); p.append(label)}); box.append(p)})}
function move(delta){index=Math.max(0,Math.min(rows.length-1,index+delta));show()}
document.getElementById('judge').onchange=show;
function download(){const judge=document.getElementById('judge').value, lines=['id,order,judge,axis,winner']; for(let i=0;i<rows.length;i++){for(const axis of axes){const v=votes[judge+'|'+i+'|'+axis];if(!v){alert('Complete every judgment before downloading.');return} lines.push([rows[i].id,rows[i].order,judge,axis,v].join(','))}} const a=document.createElement('a');a.href=URL.createObjectURL(new Blob([lines.join('\\n')+'\\n'],{type:'text/csv'}));a.download=judge+'.csv';a.click();URL.revokeObjectURL(a.href)} show();
</script></body></html>'''.replace('DATA', data)
    (reviewer / 'index.html').write_text(html, encoding='utf-8')
    (reviewer / 'README.txt').write_text('Open index.html offline. Each reviewer independently completes four axes and downloads their CSV. Do not exchange answers. Blank CSVs are alternatives. This is an exploratory pilot, not a release promotion. Keep all materials local; do not distribute externally. The sealed key is retained separately until judgments are frozen.\n')
    return {'status': 'exploratory', 'pairs': len(pairs), 'commitment': (reviewer / 'key_commitment.txt').read_text().strip()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--pairs', required=True)
    parser.add_argument('--out', required=True)
    args = parser.parse_args()
    print(json.dumps(build(json.loads(Path(args.pairs).read_text()), args.out), indent=2))


if __name__ == '__main__':
    main()
