"""Blind pair comparisons use synthetic images and frozen assignments."""
import csv
import importlib.util
import json
import random
from pathlib import Path

import pytest
from PIL import Image

spec = importlib.util.spec_from_file_location('blind_pairs', Path(__file__).resolve().parents[3] / 'scripts/eval/blind_pairs.py')
bp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bp)


def setup_pair(tmp_path, count=1):
    a, b = tmp_path / 'a', tmp_path / 'b'
    a.mkdir()
    b.mkdir()
    ids = [f'p{i}' for i in range(count)]
    for ident in ids:
        Image.new('RGB', (20, 20), 'red').save(a / f'{ident}.png')
        Image.new('RGB', (20, 20), 'blue').save(b / f'{ident}.png')
    ids_file = tmp_path / 'ids.txt'
    ids_file.write_text('\n'.join(ids))
    return a, b, ids_file


def test_random_sides_and_neutral_captions(tmp_path, monkeypatch):
    a, b, ids = setup_pair(tmp_path)
    seen = set()
    captions = []
    original = bp.ImageDraw.ImageDraw.text

    def record(self, xy, text, *args, **kwargs):
        captions.append(text)
        return original(self, xy, text, *args, **kwargs)

    monkeypatch.setattr(bp.ImageDraw.ImageDraw, 'text', record)
    for seed in range(200):
        rng = random.Random(seed)
        monkeypatch.setattr(bp.secrets, 'randbelow', rng.randrange)
        out = tmp_path / str(seed)
        bp.build(a, b, ids, out, 'engine A', 'engine B')
        key = json.loads((out / 'key_SEALED.json').read_text())
        left = key['left']['p0']
        seen.add(left)
        with Image.open(out / 'pairs/p0.png') as image:
            assert image.getpixel((1, 31)) == ((255, 0, 0) if left == 'engine A' else (0, 0, 255))
    assert seen == {'engine A', 'engine B'}
    assert captions == ['Left', 'Right'] * 200


def test_missing_image(tmp_path):
    a, b, ids = setup_pair(tmp_path)
    (b / 'p0.png').unlink()
    with pytest.raises(FileNotFoundError):
        bp.build(a, b, ids, tmp_path / 'out', 'A', 'B')
    assert not (tmp_path / 'out').exists()


def test_score_and_commitment(tmp_path):
    a, b, ids = setup_pair(tmp_path, 24)
    out = tmp_path / 'out'
    bp.build(a, b, ids, out, 'A', 'B')
    key_path = out / 'key_SEALED.json'
    mapping = json.loads(key_path.read_text())['left']
    judgments = tmp_path / 'judgments.csv'
    with judgments.open('w', newline='') as f:
        writer = csv.writer(f)
        writer.writerow(['id', 'judge', 'winner'])
        for n, (ident, left) in enumerate(mapping.items()):
            winner = 'A' if n < 20 else 'B'
            writer.writerow([ident, 'judge1', 'left' if winner == left else 'right'])
    manifest = out / 'blind_manifest.csv'
    with pytest.raises(ValueError, match='Pooled verdict refused'):
        bp.score(manifest, judgments, key_path)
    result = bp.score(manifest, judgments, key_path, True)
    assert result['status'] == 'exploratory, underpowered'
    assert result['pooled']['wins'] == {'A': 20, 'B': 4}
    assert result['pooled']['sign_test_p'] == pytest.approx(0.001543879508972168)
    key_path.write_bytes(key_path.read_bytes() + b' ')
    with pytest.raises(ValueError, match='commitment mismatch'):
        bp.score(manifest, judgments, key_path, True)
