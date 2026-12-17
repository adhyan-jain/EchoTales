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


def test_both_orders(tmp_path, monkeypatch):
    a, b, ids = setup_pair(tmp_path)
    seen = set()
    for seed in range(200):
        monkeypatch.setattr(bp.secrets, 'randbelow', random.Random(seed).randrange)
        out = tmp_path / str(seed)
        bp.build(a, b, ids, out, 'A', 'B', both_orders=True)
        left = json.loads((out / 'key_SEALED.json').read_text())['left']['p0']
        seen.add(left)
        with (out / 'blind_manifest.csv').open(newline='') as f:
            assert list(csv.DictReader(f)) == [
                {'id': 'p0', 'order': 'o1', 'sheet': 'pairs/p0__o1.png'},
                {'id': 'p0', 'order': 'o2', 'sheet': 'pairs/p0__o2.png'},
            ]
        with Image.open(out / 'pairs/p0__o1.png') as first, Image.open(out / 'pairs/p0__o2.png') as second:
            assert first.crop((0, 30, 20, 50)).tobytes() == second.crop((20, 30, 40, 50)).tobytes()
            assert first.crop((20, 30, 40, 50)).tobytes() == second.crop((0, 30, 20, 50)).tobytes()
            assert first.getpixel((1, 31)) == ((255, 0, 0) if left == 'A' else (0, 0, 255))
            assert second.getpixel((1, 31)) == ((0, 0, 255) if left == 'A' else (255, 0, 0))
    assert seen == {'A', 'B'}


def test_flag_off_matches_default(tmp_path, monkeypatch):
    a, b, ids = setup_pair(tmp_path)
    for name, kwargs in [('default', {}), ('off', {'both_orders': False})]:
        monkeypatch.setattr(bp.secrets, 'randbelow', random.Random(42).randrange)
        bp.build(a, b, ids, tmp_path / name, 'A', 'B', **kwargs)
    for path in ('pairs/p0.png', 'blind_manifest.csv', 'key_SEALED.json', 'key_commitment.txt'):
        assert (tmp_path / 'default' / path).read_bytes() == (tmp_path / 'off' / path).read_bytes()


def test_score_both_orders(tmp_path):
    a, b, ids = setup_pair(tmp_path, 4)
    out = tmp_path / 'out'
    bp.build(a, b, ids, out, 'A', 'B', both_orders=True)
    key = out / 'key_SEALED.json'
    mapping = json.loads(key.read_text())['left']
    judgments = tmp_path / 'judgments.csv'
    with judgments.open('w', newline='') as f:
        writer = csv.writer(f)
        writer.writerow(['id', 'order', 'judge', 'axis', 'winner', 'reason'])
        for n, (ident, left) in enumerate(mapping.items()):
            for order in ('o1', 'o2'):
                order_left = left if order == 'o1' else ('B' if left == 'A' else 'A')
                for judge in ('first', 'second', 'biased'):
                    target = 'tie' if n == 3 else ('B' if judge == 'second' and n == 2 else 'A')
                    winner = 'left' if judge == 'biased' else 'tie' if target == 'tie' else 'left' if target == order_left else 'right'
                    writer.writerow([ident, order, judge, 'design', winner, ''])
    manifest = out / 'blind_manifest.csv'
    with pytest.raises(ValueError, match='Pooled verdict refused'):
        bp.score(manifest, judgments, key)
    result = bp.score(manifest, judgments, key, True)['axes']['design']
    assert result['status'] == 'exploratory, underpowered'
    assert result['judges']['first']['wins'] == {'A': 3, 'B': 0}
    assert result['judges']['first']['ties'] == 1
    assert result['judges']['first']['sign_test_p'] == pytest.approx(0.25)
    assert result['judges']['biased']['inconsistent'] == 4
    assert len(result['order_inconsistent']['biased']) == 4
    assert result['pooled']['non_ties'] == 6
    assert result['inter_judge_agreement'] == pytest.approx(2 / 3)
    assert result['agreement_comparisons'] == 3


def test_score_both_orders_accepts_separate_fidelity_axis(tmp_path):
    a, b, ids = setup_pair(tmp_path)
    out = tmp_path / 'out'
    bp.build(a, b, ids, out, 'baseline', 'candidate', both_orders=True)
    key = out / 'key_SEALED.json'
    mapping = json.loads(key.read_text())['left']
    judgments = tmp_path / 'judgments.csv'
    with judgments.open('w', newline='') as f:
        writer = csv.writer(f)
        writer.writerow(['id', 'order', 'judge', 'axis', 'winner'])
        for ident, first_left in mapping.items():
            for order in ('o1', 'o2'):
                left = first_left if order == 'o1' else ('candidate' if first_left == 'baseline' else 'baseline')
                winner = 'left' if left == 'candidate' else 'right'
                for judge in ('reviewer1', 'reviewer2'):
                    writer.writerow([ident, order, judge, 'fidelity', winner])
    result = bp.score(out / 'blind_manifest.csv', judgments, key, allow_small=True)
    fidelity = result['axes']['fidelity']
    assert fidelity['judges']['reviewer1']['wins'] == {'baseline': 0, 'candidate': 1}
    assert fidelity['order_inconsistent'] == {'reviewer1': [], 'reviewer2': []}


def test_calibration(tmp_path, monkeypatch):
    a, b, ids = setup_pair(tmp_path, 20)
    sides = iter([0, 1] * 10)
    monkeypatch.setattr(bp.secrets, 'randbelow', lambda _: next(sides))
    out = tmp_path / 'out'
    bp.build(a, b, ids, out, 'A', 'B')
    key = out / 'key_SEALED.json'
    mapping = json.loads(key.read_text())['left']
    answers = tmp_path / 'answers.csv'
    bp.make_known_answers(a, b, answers, 'A')
    judgments = tmp_path / 'judgments.csv'
    with judgments.open('w', newline='') as f:
        writer = csv.writer(f)
        writer.writerow(('id', 'judge', 'winner'))
        for n, (ident, left) in enumerate(mapping.items()):
            correct = 'left' if left == 'A' else 'right'
            writer.writerow((ident, 'right', correct))
            writer.writerow((ident, 'biased', 'left'))
            writer.writerow((ident, 'ties', 'tie' if n < 4 else correct))
    result = bp.calibrate(answers, judgments, key)['judges']
    assert result['right'] == {'correct': 20, 'wrong': 0, 'tie': 0, 'total': 20,
                               'correct_fraction': 1.0, 'passed': True}
    assert result['biased']['correct'] == 10
    assert not result['biased']['passed']
    assert result['ties']['tie'] == 4
    assert result['ties']['correct_fraction'] == 0.8
    assert not result['ties']['passed']
    assert bp.calibrate(answers, judgments, key, 0.8)['judges']['ties']['passed']
    key.write_bytes(key.read_bytes() + b' ')
    with pytest.raises(ValueError, match='commitment mismatch'):
        bp.calibrate(answers, judgments, key)


@pytest.mark.parametrize("allow_small", [False, True])
def test_swapped_ballots_require_complete_judge_coverage(tmp_path, allow_small):
    a, b, ids = setup_pair(tmp_path, 30)
    out = tmp_path / 'out'
    bp.build(a, b, ids, out, 'A', 'B', both_orders=True)
    key = out / 'key_SEALED.json'
    mapping = json.loads(key.read_text())['left']
    judgments = tmp_path / 'judgments.csv'
    with judgments.open('w', newline='') as f:
        writer = csv.writer(f)
        writer.writerow(['id', 'order', 'judge', 'axis', 'winner'])
        for n, (ident, left) in enumerate(mapping.items()):
            judge = 'first' if n < 15 else 'second'
            for order in ('o1', 'o2'):
                order_left = left if order == 'o1' else ('B' if left == 'A' else 'A')
                writer.writerow([ident, order, judge, 'design', 'left' if order_left == 'A' else 'right'])
    with pytest.raises(ValueError, match='every manifest ID'):
        bp.score(out / 'blind_manifest.csv', judgments, key, allow_small=allow_small)
