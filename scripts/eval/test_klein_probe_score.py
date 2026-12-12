import csv
import json
import stat

import pytest
from PIL import Image

from scripts.ceiling.klein_probe_sheet import create
from scripts.eval.klein_probe_score import evaluate, score


def test_score():
    row = dict.fromkeys(('identity', 'attire', 'must_not_show', 'shot_type_achieved'), 'PASS')
    assert score(row, False) == (True, True)
    row['identity'] = 'UNCERTAIN'
    assert score(row, False) == (False, False)
    row['identity'] = 'N/A'
    assert score(row, True) == (True, True)


def test_blind_gate(tmp_path):
    render = tmp_path / 'render'
    for engine in ('klein', 'zimage'):
        (render / engine).mkdir(parents=True)
        for kind in ('T', 'E'):
            for n in range(1, 9):
                Image.new('RGB', (10, 10)).save(render / engine / f'{kind}{n:02}.png')
    out, key = tmp_path / 'sheet', tmp_path / 'key.json'
    create(render, out, key)
    assert stat.S_IMODE(key.stat().st_mode) == 0o600
    with pytest.raises(FileExistsError):
        create(render, out, key)
    scores = out / 'scores.csv'
    with pytest.raises(ValueError, match='before opening'):
        evaluate(scores, tmp_path / 'absent', out / 'manifest.json', True)
    mapping = json.loads(key.read_text())
    with scores.open(newline='') as f:
        rows = list(csv.DictReader(f))
    for row in rows:
        entry = mapping[row['pair_id']]
        row.update(identity='N/A' if entry['prompt_id'].startswith('E') else 'PASS', attire='PASS',
                   must_not_show='PASS', shot_type_achieved='PASS' if int(entry['prompt_id'][1:]) <= 4 else 'FAIL')
    with scores.open('w', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)
    result = evaluate(scores, key, out / 'manifest.json', True)
    assert result['comparison_unlocked'] and result['establishing_pass']
    assert not evaluate(scores, key, out / 'manifest.json', False)['comparison_unlocked']
    for row in rows:
        if mapping[row['pair_id']]['prompt_id'] == 'T04':
            row['shot_type_achieved'] = 'FAIL'
    with scores.open('w', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)
    assert not evaluate(scores, key, out / 'manifest.json', True)['comparison_unlocked']
