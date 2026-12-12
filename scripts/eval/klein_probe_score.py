"""Apply the preregistered D3 conjunction and 4/8 class gates."""
import argparse
import csv
import hashlib
import json
from pathlib import Path

FIELDS = ('identity', 'attire', 'must_not_show', 'shot_type_achieved')


def score(row, establishing):
    values = {k: row[k].strip().upper() for k in FIELDS}
    # Only establishing identity is inapplicable; uncertainty always fails.
    allowed = {'PASS', 'FAIL', 'UNCERTAIN'}
    for k, v in values.items():
        if v not in allowed and not (k == 'identity' and establishing and v in {'N/A', 'NA'}):
            raise ValueError(f'Invalid {k}: {v!r}')
    if establishing and values['identity'] not in {'N/A', 'NA'}:
        raise ValueError('Establishing identity must be N/A')
    d3 = all(values[k] == 'PASS' for k in ('attire', 'must_not_show')) and (
        establishing or values['identity'] == 'PASS'
    )
    return d3, d3 and values['shot_type_achieved'] == 'PASS'


def evaluate(csv_path, key_path, manifest_path, resource_pass):
    with Path(csv_path).open(newline='') as f:
        rows = list(csv.DictReader(f))
    # Do not open the key until every blind checklist cell has an answer.
    if len(rows) != 32 or any(not row.get(k, '').strip() for row in rows for k in ('pair_id', 'side', *FIELDS)):
        raise ValueError('All 32 blind scores must be present before opening the key')
    public = json.loads(Path(manifest_path).read_text())
    expected = {(pair, side) for pair in public['pairs'] for side in ('left', 'right')}
    if len(expected) != 32 or {(r['pair_id'], r['side']) for r in rows} != expected:
        raise ValueError('Scores must contain each public pair and side exactly once')
    key = json.loads(Path(key_path).read_text())
    digest = hashlib.sha256(json.dumps(key, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    if digest != public['commitment'] or set(key) != set(public['pairs']):
        raise ValueError('Key does not match the published commitment')
    results = []
    for row in rows:
        entry = key[row['pair_id']]
        d3, success = score(row, entry['prompt_id'].startswith('E'))
        results.append({**row, 'engine': entry[row['side']], 'prompt_id': entry['prompt_id'],
                        'd3_pass': d3, 'class_success': success})
    counts = {engine: {kind: sum(r['class_success'] for r in results if r['engine'] == engine and r['prompt_id'].startswith(kind))
                       for kind in ('T', 'E')} for engine in ('klein', 'zimage')}
    return {'probe_id': 'Q2b', 'resource_pass': resource_pass, 'counts': counts,
            'comparison_unlocked': resource_pass and counts['klein']['T'] >= 4,
            'establishing_pass': resource_pass and counts['klein']['E'] >= 4,
            'results': results,
            'capabilities': {'zimage': {'CU': '8/8', 'MS': '7/8', 'OTS': '7/8', 'two-shot': '0/8',
                                       'crowd': '1/8', 'establishing': '0/8'},
                             'klein': {'two-shot': f"{counts['klein']['T']}/8", 'establishing': f"{counts['klein']['E']}/8",
                                       'other': 'unavailable'}}}


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--scores', required=True)
    p.add_argument('--key', required=True)
    p.add_argument('--manifest', required=True)
    p.add_argument('--resource-pass', action='store_true')
    p.add_argument('--out', required=True)
    a = p.parse_args()
    result = evaluate(a.scores, a.key, a.manifest, a.resource_pass)
    Path(a.out).write_text(json.dumps(result, indent=2) + '\n')


if __name__ == '__main__':
    main()
