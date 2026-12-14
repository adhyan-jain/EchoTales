"""Synthetic local blind packet tests."""
import csv
import importlib.util
import itertools
import sys
from pathlib import Path

import pytest
from PIL import Image

sys.path.insert(0, str(Path(__file__).parent))
spec = importlib.util.spec_from_file_location('review_packet', Path(__file__).with_name('review_packet.py'))
packet = importlib.util.module_from_spec(spec)
spec.loader.exec_module(packet)


def test_packet(tmp_path):
    pairs = []
    for i in range(3):
        paths = []
        for side in 'ab':
            path = tmp_path / f'{i}{side}.png'
            Image.new('RGB', (5, 5), (i, 0, 0)).save(path)
            paths.append(str(path))
        pairs.append({'id': f'c{i}', 'a': paths[0], 'b': paths[1], 'context': f'<scene>{i}</scene>'})
    out = tmp_path / 'out'
    assert packet.build(pairs, out)['status'] == 'exploratory'
    with (out / 'reviewer/blind_manifest.csv').open() as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 6
    assert all(a['id'] != b['id'] for a, b in itertools.pairwise(rows))
    assert (out / 'sealed/key_SEALED.json').exists()
    assert not (out / 'reviewer/key_SEALED.json').exists()
    page = (out / 'reviewer/index.html').read_text()
    assert 'key_SEALED' not in page
    assert 'fidelity' in page
    assert '\\u003cscene>0\\u003c/scene>' in page
    assert '<scene>0</scene>' not in page
    assert (out / 'reviewer/reviewer1_blank.csv').exists()
    assert (out / 'reviewer/reviewer2_blank.csv').exists()
    with (out / 'reviewer/reviewer1_blank.csv').open() as f:
        ballot = list(csv.DictReader(f))
    assert {row['axis'] for row in ballot} == {'fidelity', 'design', 'direction', 'overall'}
    with pytest.raises(FileExistsError):
        packet.build(pairs, out)
    pairs[1]['id'] = pairs[0]['id']
    with pytest.raises(ValueError):
        packet.build(pairs, tmp_path / 'bad')


def test_rejects_unbounded_context(tmp_path):
    pair = {'id': 'x', 'a': 'a.png', 'b': 'b.png', 'context': 'x' * 4001}
    with pytest.raises(ValueError, match='context'):
        packet.build([pair] * 3, tmp_path / 'bad')
