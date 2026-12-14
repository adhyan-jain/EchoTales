"""Procedural calibration and scorer integration."""
import csv
import importlib.util
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
spec = importlib.util.spec_from_file_location('calibration_packet', Path(__file__).with_name('calibration_packet.py'))
packet = importlib.util.module_from_spec(spec)
spec.loader.exec_module(packet)


def test_calibration_scores_known_answers(tmp_path):
    out = tmp_path / 'packet'
    assert packet.build(out)['cases'] == 20
    sealed = out / 'sealed'
    key = json.loads((sealed / 'key_SEALED.json').read_text())
    with (sealed / 'known_answers.csv').open() as f:
        answers = list(csv.DictReader(f))
    assert len(answers) == 20
    votes = tmp_path / 'votes.csv'
    with votes.open('w', newline='') as f:
        writer = csv.writer(f)
        writer.writerow(('id', 'judge', 'winner'))
        for row in answers:
            winner = 'left' if key['left'][row['id']] == row['correct_engine'] else 'right'
            writer.writerow((row['id'], 'judge1', winner))
    result = packet.blind_pairs.calibrate(sealed / 'known_answers.csv', votes, sealed / 'key_SEALED.json')
    assert result['judges']['judge1']['correct'] == 20
    assert result['judges']['judge1']['passed']
    assert not (out / 'reviewer/key_SEALED.json').exists()
    assert not (out / 'reviewer/known_answers.csv').exists()
    assert 'known_answers' not in (out / 'reviewer/index.html').read_text()


def test_each_procedural_pair_is_visually_unique():
    import hashlib
    import io

    for good in (True, False):
        hashes = set()
        for kind in ('missing_actor', 'swapped_identities', 'wrong_blocking', 'lighting', 'sequence'):
            for variant in range(4):
                data = io.BytesIO()
                packet._panel(kind, variant, good).save(data, format='PNG')
                hashes.add(hashlib.sha256(data.getvalue()).hexdigest())
        assert len(hashes) == 20
