"""Generate 20 objective geometric calibration cases without source material.

Run: .venv/bin/python scripts/eval/calibration_packet.py --out /tmp/calibration
The sealed answers must remain private until reviewers submit their votes.
These checks calibrate objective instruction-following only, not artistic
preferences, subjective quality, or release eligibility.
"""
from __future__ import annotations

import argparse
import csv
import json
import shutil
from pathlib import Path

import blind_pairs
from PIL import Image, ImageDraw


def _spec(kind, variant):
    labels = [('A', 'B'), ('C', 'D'), ('E', 'F'), ('G', 'H')]
    colors = [('red', 'blue'), ('green', 'purple'), ('blue', 'red'), ('purple', 'green')]
    first, second = labels[variant]
    c1, c2 = colors[variant]
    if kind == 'missing_actor':
        return f'Both {c1} {first} and {c2} {second} are present.'
    if kind == 'swapped_identities':
        return f'{c1} {first} is on the left; {c2} {second} is on the right.'
    if kind == 'wrong_blocking':
        return f'{c1} {first} is left of the gray wall and {c2} {second} is right of it.'
    if kind == 'lighting':
        return f"The {'left' if variant % 2 == 0 else 'right'} half of the {['circle', 'square', 'diamond', 'triangle'][variant]} is yellow and the other half is gray."
    seq = [('1', '2', '3'), ('3', '2', '1'), ('A', 'B', 'C'), ('C', 'A', 'B')][variant]
    return 'Read left to right: ' + ', then '.join(seq) + '.'


def _panel(kind, variant, good):
    im = Image.new('RGB', (360, 220), 'white')
    d = ImageDraw.Draw(im)
    labels = [('A', 'B'), ('C', 'D'), ('E', 'F'), ('G', 'H')][variant]
    colors = [('red', 'blue'), ('green', 'purple'), ('blue', 'red'), ('purple', 'green')][variant]
    y = 75 + variant * 10
    def actor(x, color, label):
        d.ellipse((x, y, x + 40, y + 40), fill=color, outline='black')
        d.text((x + 12, y + 12), label, fill='white')
    if kind == 'missing_actor':
        actor(90, colors[0], labels[0])
        if good:
            actor(220, colors[1], labels[1])
    elif kind in ('swapped_identities', 'wrong_blocking'):
        actor(65, colors[0] if good else colors[1], labels[0] if good else labels[1])
        actor(250, colors[1] if good else colors[0], labels[1] if good else labels[0])
        if kind == 'wrong_blocking':
            x = 145 + variant * 12
            d.rectangle((x, 45, x + 20, 185), fill='gray')
    elif kind == 'lighting':
        mask = Image.new('L', im.size, 0)
        m = ImageDraw.Draw(mask)
        shapes = [lambda: m.ellipse((120, 45, 240, 165), fill=255), lambda: m.rectangle((120, 45, 240, 165), fill=255), lambda: m.polygon([(180, 45), (240, 105), (180, 165), (120, 105)], fill=255), lambda: m.polygon([(180, 45), (240, 165), (120, 165)], fill=255)]
        shapes[variant]()
        light = Image.new('RGB', im.size, 'gray')
        ld = ImageDraw.Draw(light)
        left = (variant % 2 == 0) == good
        ld.rectangle((0 if left else 180, 0, 179 if left else 359, 219), fill='yellow')
        im.paste(light, mask=mask)
    else:
        seq = [('1', '2', '3'), ('3', '2', '1'), ('A', 'B', 'C'), ('C', 'A', 'B')][variant]
        values = seq if good else (seq[1], seq[0], seq[2])
        for i, value in enumerate(values):
            x = 20 + i * 110
            d.rectangle((x, 50, x + 95, 160), outline='black', width=3)
            d.text((x + 42, 95), value, fill='black')
    return im


def build(out):
    root = Path(out)
    root.mkdir(parents=True, exist_ok=False)
    staging = root / '_input'
    for name in ('good', 'bad'):
        (staging / name).mkdir(parents=True)
    targets = {'missing_actor': 'Both red A and blue B are present.', 'swapped_identities': 'Red A is on the left; blue B is on the right.', 'wrong_blocking': 'Red A is left of the gray wall and blue B is right of it.', 'lighting': 'The left half of the circle is yellow and the right half is gray.', 'sequence': 'Read left to right: 1, then 2, then 3.'}
    ids, prompts = [], {}
    for kind in targets:
        for i in range(4):
            ident = f'{kind}_{i + 1}'
            ids.append(ident)
            prompts[ident] = _spec(kind, i)
            for name, good in (('good', True), ('bad', False)):
                _panel(kind, i, good).save(staging / name / f'{ident}.png')
    import random
    random.SystemRandom().shuffle(ids)
    ids_file = staging / 'ids.txt'
    ids_file.write_text('\n'.join(ids) + '\n')
    reviewer = root / 'reviewer'
    blind_pairs.build(staging / 'good', staging / 'bad', ids_file, reviewer, 'good', 'bad')
    sealed = root / 'sealed'
    sealed.mkdir(mode=0o700)
    shutil.move(reviewer / 'key_SEALED.json', sealed / 'key_SEALED.json')
    shutil.copyfile(reviewer / 'key_commitment.txt', sealed / 'key_commitment.txt')
    blind_pairs.make_known_answers(staging / 'good', staging / 'bad', sealed / 'known_answers.csv', 'good')
    shutil.rmtree(staging)
    with (reviewer / 'blank.csv').open('w', newline='') as f:
        writer = csv.writer(f)
        writer.writerow(('id', 'judge', 'winner'))
        writer.writerows((ident, '', '') for ident in ids)
    payload = json.dumps([{'id': i, 'target': prompts[i], 'sheet': f'pairs/{i}.png'} for i in ids]).replace('<', '\\u003c')
    html = '''<!doctype html><html><head><meta charset="utf-8"><title>Objective calibration</title><style>body{font:18px system-ui,sans-serif;line-height:1.5;max-width:1100px;margin:auto;padding:1rem;color:#111;background:#fff}button,select,input{font:inherit;padding:.5rem;margin:.25rem;border:2px solid #222;border-radius:.3rem}button:focus-visible,input:focus-visible,select:focus-visible{outline:4px solid #1266c4}img{display:block;max-width:100%;height:auto;border:2px solid #333}label{display:inline-block}p{margin:.7rem 0}@media(max-width:600px){body{font-size:16px}button{min-height:44px}}</style></head><body><h1>Objective calibration</h1><p>Select the image matching the target. This measures objective instruction-following only; it does not calibrate subjective preferences or confer release eligibility.</p><label>Judge ID <input id="judge"></label><p id="target"></p><img id="sheet" style="max-width:100%" alt="Blind pair"><p><button onclick="vote('left')">Left</button> <button onclick="vote('right')">Right</button> <button onclick="vote('tie')">Tie</button></p><p><button onclick="move(-1)">Previous</button> <button onclick="move(1)">Next</button> <button onclick="download()">Download CSV</button></p><script>
const rows=DATA, votes={}; let index=0; function show(){document.getElementById('target').textContent=(index+1)+' / '+rows.length+' — '+rows[index].target+'; selected: '+(votes[index]||'none');document.getElementById('sheet').src=rows[index].sheet} function vote(v){votes[index]=v;show()} function move(n){index=Math.max(0,Math.min(rows.length-1,index+n));show()} function download(){const judge=document.getElementById('judge').value;if(!/^[A-Za-z0-9_-]+$/.test(judge)){alert('Enter an alphanumeric judge ID.');return} if(Object.keys(votes).length!==rows.length){alert('Complete all cases.');return} const lines=['id,judge,winner',...rows.map((r,i)=>[r.id,judge,votes[i]].join(','))];const a=document.createElement('a');a.href=URL.createObjectURL(new Blob([lines.join('\\n')+'\\n'],{type:'text/csv'}));a.download=judge+'.csv';a.click();URL.revokeObjectURL(a.href)}show();</script></body></html>'''.replace('DATA', payload)
    (reviewer / 'index.html').write_text(html, encoding='utf-8')
    (reviewer / 'README.txt').write_text('Open index.html locally. Use reviewer1 or reviewer2 as your judge ID. Choose the panel matching each objective target and download your CSV. A score of at least 17/20 is required. Keep answers independent. Objective calibration only; this does not establish subjective preferences or release eligibility.\n')
    return {'cases': len(ids), 'status': 'objective_calibration_only'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', required=True)
    args = parser.parse_args()
    print(json.dumps(build(args.out), indent=2))


if __name__ == '__main__':
    main()
