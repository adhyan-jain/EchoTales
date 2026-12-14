"""Pre-registered, scene-clustered blinded adaptation comparisons.

Inputs are JSON objects. A freeze contains baseline_files (paths), splits mapping
split names to [{novel_id, scene_id, input_id}], exposed_novel_ids,
original_holdout_input_ids, and thresholds for fidelity, creative, calibration,
minimum_scenes, minimum_raters, minimum_raters_per_scene and
minimum_calibration_per_rater. Run `freeze` before collecting ballots and
retain the resulting lock; `score` checks its hash and baseline bytes again.
Ballots identify scene_id, rater_id, presentation_id, left, right, fidelity and
creative (left/right/tie/abstain). Each rater must judge both swapped orders.
Calibration uses the same fields plus expected_fidelity/expected_creative.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
from pathlib import Path


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()).hexdigest()


def file_hash(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def freeze(config):
    splits = config['splits']
    if not splits.get('holdout') or not config.get('baseline_files'):
        raise ValueError('holdout and baseline files are required')
    ids, novels, scene_novels = set(), {}, {}
    original = set(config.get('original_holdout_input_ids', []))
    for split, rows in splits.items():
        for row in rows:
            key = row['input_id']
            if not key or key in ids:
                raise ValueError('duplicate or empty input ID')
            ids.add(key)
            if not row['novel_id'] or not row['scene_id']:
                raise ValueError('empty novel or scene ID')
            if scene_novels.setdefault(row['scene_id'], row['novel_id']) != row['novel_id']:
                raise ValueError('scene ID reused across novels')
            if split != 'holdout' and key in original:
                raise ValueError('original holdout input exposed outside holdout')
            old = novels.setdefault(row['novel_id'], split)
            if old != split:
                raise ValueError('novel crosses split boundary')
    holdout_novels = {r['novel_id'] for r in splits['holdout']}
    if holdout_novels & set(config.get('exposed_novel_ids', [])):
        raise ValueError('holdout novel previously exposed')
    thresholds = config['thresholds']
    if any(k not in thresholds for k in ('fidelity', 'creative', 'calibration', 'minimum_scenes', 'minimum_raters', 'minimum_raters_per_scene', 'minimum_calibration_per_rater')):
        raise ValueError('thresholds must be preregistered')
    if any(not 0 <= thresholds[k] <= 1 for k in ('fidelity', 'creative', 'calibration')) or any(type(thresholds[k]) is not int or thresholds[k] < 2 for k in ('minimum_scenes', 'minimum_raters', 'minimum_raters_per_scene', 'minimum_calibration_per_rater')):
        raise ValueError('invalid thresholds')
    body = dict(config, baseline_hashes={p: file_hash(p) for p in config['baseline_files']})
    return {'freeze': body, 'sha256': digest(body)}


def _choice(ballot, axis):
    choice = ballot[axis]
    if choice in ('tie', 'abstain'):
        return choice
    if choice not in ('left', 'right'):
        raise ValueError('invalid ballot choice')
    return ballot[choice]


def score(lock, ballots, calibration, *, seed=0, iterations=2000):
    body = lock['freeze']
    flags = []
    if digest(body) != lock.get('sha256'):
        flags.append('freeze_hash_mismatch')
    for path, expected in body['baseline_hashes'].items():
        try:
            if file_hash(path) != expected:
                flags.append('baseline_hash_mismatch')
        except OSError:
            flags.append('baseline_missing')
    calibration_by_rater = {}
    for item in calibration:
        try:
            judge, case = item['rater_id'], item['case_id']
            if not judge or not case or {item['left'], item['right']} != {'baseline', 'candidate'}:
                raise ValueError
            per_judge = calibration_by_rater.setdefault(judge, {})
            if case in per_judge:
                raise ValueError
            per_judge[case] = {axis: _choice(item, axis) == item['expected_' + axis] for axis in ('fidelity', 'creative')}
            if any(item['expected_' + axis] not in ('baseline', 'candidate', 'tie') for axis in ('fidelity', 'creative')):
                raise ValueError
        except (KeyError, ValueError, TypeError):
            flags.append('calibration_invalid')
    if not calibration:
        flags.append('calibration_missing')
    scene_ids = {row['scene_id'] for row in body['splits']['holdout']}
    protocol = body.get('protocol', {})
    if not all(protocol.get(k) is True for k in ('blinded', 'independent_raters', 'known_answers_hidden')) or not protocol.get('provenance'):
        flags.append('blinding_or_independence_unverified')
    if iterations <= 0:
        flags.append('bootstrap_iterations_missing')
    grouped = {}
    presentations = set()
    for b in ballots:
        try:
            if b['scene_id'] not in scene_ids or {b['left'], b['right']} != {'baseline', 'candidate'}:
                raise ValueError
            pid = b['presentation_id']
            if not pid or pid in presentations:
                raise ValueError
            presentations.add(pid)
            key = (b['scene_id'], b['rater_id'])
            if not b['rater_id']:
                raise ValueError
            grouped.setdefault(key, []).append(b)
        except (KeyError, ValueError, TypeError):
            flags.append('invalid_ballot')
    judges = {key[1] for key in grouped}
    calibration_summary = {}
    for judge in judges:
        cases = calibration_by_rater.get(judge, {})
        calibration_summary[judge] = {'cases': len(cases), 'axes': {axis: sum(c[axis] for c in cases.values()) / len(cases) if cases else None for axis in ('fidelity', 'creative')}}
        if len(cases) < body['thresholds']['minimum_calibration_per_rater']:
            flags.append('insufficient_judge_calibration')
        if cases and any(calibration_summary[judge]['axes'][axis] < body['thresholds']['calibration'] for axis in ('fidelity', 'creative')):
            flags.append('judge_calibration_failed')
    axes = {a: {} for a in ('fidelity', 'creative')}
    abstentions = {a: 0 for a in axes}
    for (scene, _), pair in grouped.items():
        if len(pair) != 2 or pair[0]['left'] != pair[1]['right'] or pair[0]['right'] != pair[1]['left']:
            flags.append('missing_swap')
            continue
        for axis in axes:
            try:
                choices = [_choice(b, axis) for b in pair]
            except (KeyError, ValueError):
                flags.append('invalid_ballot')
                continue
            if 'abstain' in choices:
                abstentions[axis] += 1
            elif choices[0] != choices[1]:
                flags.append('swap_inconsistent')
            else:
                value = {'candidate': 1.0, 'baseline': 0.0, 'tie': 0.5}[choices[0]]
                axes[axis].setdefault(scene, []).append(value)
    if len({key[1] for key in grouped}) < body['thresholds']['minimum_raters']:
        flags.append('insufficient_raters')
    result = {}
    rng = random.Random(seed)
    for axis, scenes in axes.items():
        means = [sum(v) / len(v) for v in scenes.values()]
        if any(len(scenes.get(scene, [])) < body['thresholds']['minimum_raters_per_scene'] for scene in scene_ids):
            flags.append('insufficient_' + axis + '_raters_per_scene')
        if set(scenes) != scene_ids:
            flags.append('incomplete_' + axis + '_holdout')
        if len(means) < body['thresholds']['minimum_scenes']:
            flags.append('insufficient_' + axis + '_scenes')
        if means and iterations > 0:
            samples = sorted(sum(rng.choices(means, k=len(means))) / len(means) for _ in range(iterations))
            interval = [samples[int(0.025 * (iterations - 1))], samples[int(0.975 * (iterations - 1))]]
            mean = sum(means) / len(means)
        else:
            mean, interval = None, None
        result[axis] = {'mean': mean, 'interval_95_scene_bootstrap': interval, 'scenes': len(means), 'abstentions': abstentions[axis]}
        if interval and interval[0] < body['thresholds'][axis]:
            flags.append(axis + '_threshold_not_met')
    thresholds = body['thresholds']
    pilot = thresholds['minimum_calibration_per_rater'] < 20 or thresholds['calibration'] < 0.85
    if pilot:
        flags.append('pilot_below_promotion_calibration')
    return {'status': 'pilot' if pilot and set(flags) == {'pilot_below_promotion_calibration'} else 'unverified' if flags else 'eligible', 'flags': sorted(set(flags)), 'axes': result, 'freeze_sha256': lock.get('sha256'), 'ballots_sha256': digest(ballots), 'calibration_sha256': digest(calibration), 'bootstrap_seed': seed, 'bootstrap_iterations': iterations, 'calibration_by_rater': calibration_summary, 'raters': len(judges), 'thresholds': body['thresholds'], 'protocol': protocol}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    f = sub.add_parser('freeze')
    f.add_argument('config')
    s = sub.add_parser('score')
    s.add_argument('lock')
    s.add_argument('ballots')
    s.add_argument('calibration')
    args = parser.parse_args()
    read = lambda p: json.loads(Path(p).read_text(encoding='utf-8'))  # noqa: E731
    try:
        result = freeze(read(args.config)) if args.command == 'freeze' else score(read(args.lock), read(args.ballots), read(args.calibration))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        result = {'status': 'unverified', 'flags': ['missing_or_invalid_evidence'], 'detail': str(exc)}
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
