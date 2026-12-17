"""Build and score sealed, blind pairwise image comparisons.

Keep key_SEALED.json away from judges until their judgments are frozen. Publish
key_commitment.txt before judging; verification alone cannot prove when it was published.
"""
import argparse
import csv
import hashlib
import itertools
import json
import math
import os
import secrets
from collections import Counter, defaultdict
from pathlib import Path

from PIL import Image, ImageDraw

CAPTIONS = ('Left', 'Right')


def build(a_dir, b_dir, ids_file, out, label_a, label_b, both_orders=False):
    if not label_a.strip() or not label_b.strip() or label_a == label_b or 'tie' in (label_a, label_b):
        raise ValueError('Engine labels must be distinct and nonempty')
    ids = Path(ids_file).read_text().splitlines()
    if not ids or len(set(ids)) != len(ids) or any(
        not i or i in ('.', '..') or Path(i).name != i or '\\' in i for i in ids
    ):
        raise ValueError('IDs must be unique, nonempty, and safe file names')
    sources = [(Path(a_dir) / f'{i}.png', Path(b_dir) / f'{i}.png') for i in ids]
    for pair in sources:
        for path in pair:
            if not path.is_file():
                raise FileNotFoundError(f'Missing image: {path}')
    out = Path(out)
    # Refuse replacement: a rerun must not invalidate a published commitment.
    out.mkdir(parents=True, exist_ok=False)
    (out / 'pairs').mkdir()
    mapping = {}
    for ident, pair in zip(ids, sources, strict=True):
        left_a = secrets.randbelow(2) == 0
        mapping[ident] = label_a if left_a else label_b
        paths = pair if left_a else pair[::-1]
        with Image.open(paths[0]) as first, Image.open(paths[1]) as second:
            images = [first.convert('RGB'), second.convert('RGB')]
        orders = (('o1', images), ('o2', images[::-1])) if both_orders else (('', images),)
        for order, ordered_images in orders:
            canvas = Image.new('RGB', (sum(i.width for i in ordered_images), max(i.height for i in ordered_images) + 30), 'white')
            draw = ImageDraw.Draw(canvas)
            x = 0
            for image, caption in zip(ordered_images, CAPTIONS, strict=True):
                draw.text((x + 5, 5), caption, fill='black')
                canvas.paste(image, (x, 30))
                x += image.width
            suffix = f'__{order}' if order else ''
            canvas.save(out / 'pairs' / f'{ident}{suffix}.png')
    # Labels are committed along with assignments, including when all left sides match.
    key = {'labels': [label_a, label_b], 'left': mapping}
    raw = (json.dumps(key, sort_keys=True, indent=2) + '\n').encode()
    fd = os.open(out / 'key_SEALED.json', os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'wb') as f:
        f.write(raw)
    (out / 'key_commitment.txt').write_text(hashlib.sha256(raw).hexdigest() + '\n')
    with (out / 'blind_manifest.csv').open('w', newline='') as f:
        writer = csv.writer(f)
        if both_orders:
            writer.writerow(('id', 'order', 'sheet'))
            writer.writerows((i, order, f'pairs/{i}__{order}.png') for i in ids for order in ('o1', 'o2'))
        else:
            writer.writerow(('id', 'sheet path'))
            writer.writerows((i, f'pairs/{i}.png') for i in ids)


def stats(rows, labels):
    counts = Counter(rows)
    a, b = (counts[label] for label in labels)
    n = a + b
    p = min(1.0, 2 * sum(math.comb(n, k) for k in range(min(a, b) + 1)) / 2**n) if n else 1.0
    return {'wins': {label: counts[label] for label in labels}, 'ties': counts['tie'],
            'n': len(rows), 'non_ties': n,
            'win_rate_excluding_ties': {labels[0]: a / n if n else None, labels[1]: b / n if n else None},
            'sign_test_p': p}


def score_both_orders(manifest, manifest_rows, rows, key_path, allow_small):
    pairs = [(r.get('id', ''), r.get('order', '')) for r in manifest_rows]
    ids = {ident for ident, _ in pairs}
    if (not ids or '' in ids or len(pairs) != len(set(pairs))
            or set(pairs) != set(itertools.product(ids, ('o1', 'o2')))):
        raise ValueError('Manifest must contain both orders exactly once for each ID')
    raw = Path(key_path).read_bytes()
    commitment = (Path(manifest).parent / 'key_commitment.txt').read_text().strip()
    if not secrets.compare_digest(hashlib.sha256(raw).hexdigest(), commitment):
        raise ValueError('Key commitment mismatch')
    key = json.loads(raw)
    labels, mapping = key['labels'], key['left']
    if len(labels) != 2 or labels[0] == labels[1] or 'tie' in labels or set(mapping) != ids or any(v not in labels for v in mapping.values()):
        raise ValueError('Invalid key or key IDs do not match manifest')
    votes = defaultdict(dict)
    for row in rows:
        ident, order, judge, axis, winner = (row.get(k, '').strip() for k in ('id', 'order', 'judge', 'axis', 'winner'))
        group = (judge, axis, ident)
        if (ident not in ids or order not in ('o1', 'o2') or not judge
                or axis not in ('fidelity', 'design', 'direction', 'flow', 'overall')
                or winner not in ('left', 'right', 'tie') or order in votes[group]):
            raise ValueError('Invalid or duplicate judgment')
        left = mapping[ident] if order == 'o1' else next(x for x in labels if x != mapping[ident])
        votes[group][order] = left if winner == 'left' else next(x for x in labels if x != left) if winner == 'right' else 'tie'
    if not votes or any(set(v) != {'o1', 'o2'} for v in votes.values()):
        raise ValueError('Each judgment must have both orders')
    axes = {}
    for axis in sorted({group[1] for group in votes}):
        resolved = defaultdict(dict)
        for (judge, vote_axis, ident), orders in votes.items():
            if vote_axis == axis:
                resolved[judge][ident] = orders['o1'] if orders['o1'] == orders['o2'] else 'order-inconsistent'
        if any(set(values) != ids for values in resolved.values()):
            raise ValueError('Each judge must score every manifest ID on each submitted axis')
        consistent = [v for judge in resolved.values() for v in judge.values() if v != 'order-inconsistent']
        non_tie_ids = {ident for judge in resolved.values() for ident, v in judge.items() if v not in ('tie', 'order-inconsistent')}
        underpowered = len(resolved) < 2 or len(non_tie_ids) < 30
        if underpowered and not allow_small:
            raise ValueError(f'Pooled verdict refused for {axis}: need at least 2 judges and 30 consistent non-tie IDs; use --allow-small')
        comparisons = [(a[i], b[i]) for a, b in itertools.combinations(resolved.values(), 2)
                       for i in a.keys() & b.keys() if a[i] not in ('tie', 'order-inconsistent') and b[i] not in ('tie', 'order-inconsistent')]
        pooled = stats(consistent, labels)
        pooled['inconsistent'] = sum(v == 'order-inconsistent' for judge in resolved.values() for v in judge.values())
        axes[axis] = {'status': 'exploratory, underpowered' if underpowered else 'eligible',
                      'judges': {judge: {**stats([v for v in values.values() if v != 'order-inconsistent'], labels),
                                         'inconsistent': sum(v == 'order-inconsistent' for v in values.values())}
                                 for judge, values in resolved.items()},
                      'pooled': pooled, 'order_inconsistent': {judge: sorted(i for i, v in values.items() if v == 'order-inconsistent')
                                                               for judge, values in resolved.items()},
                      'distinct_non_tie_ids': len(non_tie_ids),
                      'inter_judge_agreement': sum(a == b for a, b in comparisons) / len(comparisons) if comparisons else None,
                      'agreement_comparisons': len(comparisons)}
    return {'axes': axes, 'note': 'Pooled votes include repeated judgments of the same pair; sign-test independence is not guaranteed.'}


def score(manifest, judgements, key_path, allow_small=False):
    with Path(manifest).open(newline='') as f:
        manifest_rows = list(csv.DictReader(f))
    with Path(judgements).open(newline='') as f:
        reader = csv.DictReader(f)
        rows = list(reader)
        if {'order', 'axis'} <= set(reader.fieldnames or []):
            return score_both_orders(manifest, manifest_rows, rows, key_path, allow_small)
    ids = [r.get('id', '') for r in manifest_rows]
    if not ids or any(not i for i in ids) or len(ids) != len(set(ids)):
        raise ValueError('Manifest IDs must be unique and nonempty')
    by_judge = defaultdict(dict)
    for row in rows:
        ident, judge, winner = (row.get(k, '').strip() for k in ('id', 'judge', 'winner'))
        if ident not in ids or not judge or winner not in ('left', 'right', 'tie') or ident in by_judge[judge]:
            raise ValueError('Invalid or duplicate judgment')
        by_judge[judge][ident] = winner
    if not by_judge or any(set(v) != set(ids) for v in by_judge.values()):
        raise ValueError('Each judge must score every manifest ID exactly once')
    non_tie_pairs = sum(any(v[i] != 'tie' for v in by_judge.values()) for i in ids)
    underpowered = len(by_judge) < 2 or non_tie_pairs < 30
    if underpowered and not allow_small:
        raise ValueError('Pooled verdict refused: need at least 2 judges and 30 non-tie pairs; use --allow-small')
    key_path = Path(key_path)
    raw = key_path.read_bytes()
    commitment = (Path(manifest).parent / 'key_commitment.txt').read_text().strip()
    if not secrets.compare_digest(hashlib.sha256(raw).hexdigest(), commitment):
        raise ValueError('Key commitment mismatch')
    key = json.loads(raw)
    labels, mapping = key['labels'], key['left']
    if len(labels) != 2 or labels[0] == labels[1] or 'tie' in labels or set(mapping) != set(ids) or any(v not in labels for v in mapping.values()):
        raise ValueError('Invalid key or key IDs do not match manifest')
    results = {}
    pooled = []
    for judge, votes in by_judge.items():
        resolved = [mapping[i] if w == 'left' else next(x for x in labels if x != mapping[i]) if w == 'right' else 'tie' for i, w in votes.items()]
        results[judge] = stats(resolved, labels)
        pooled.extend(resolved)
    comparisons = [(a[i], b[i]) for a, b in itertools.combinations(by_judge.values(), 2) for i in ids]
    agreement = sum(a == b for a, b in comparisons) / len(comparisons) if comparisons else None
    return {'status': 'exploratory, underpowered' if underpowered else 'eligible', 'judges': results,
            'pooled': stats(pooled, labels), 'distinct_non_tie_pairs': non_tie_pairs,
            'inter_judge_agreement': agreement, 'agreement_comparisons': len(comparisons),
            'note': 'Pooled votes include repeated judgments of the same pair; sign-test independence is not guaranteed.'}


def make_known_answers(good_dir, damaged_dir, out, good_engine):
    if not good_engine.strip() or good_engine == 'tie':
        raise ValueError('Good engine label must be nonempty and not tie')
    good = {p.name for p in Path(good_dir).glob('*.png') if p.is_file()}
    damaged = {p.name for p in Path(damaged_dir).glob('*.png') if p.is_file()}
    if not good or good != damaged:
        raise ValueError('Directories must contain matching nonempty PNG sets')
    with Path(out).open('w', newline='') as f:
        writer = csv.writer(f)
        writer.writerow(('id', 'correct_engine'))
        writer.writerows((Path(name).stem, good_engine) for name in sorted(good))


def calibrate(known_answers, judgements, key_path, min_correct_fraction=0.85):
    if not 0 <= min_correct_fraction <= 1:
        raise ValueError('Minimum correct fraction must be between 0 and 1')
    key_path = Path(key_path)
    raw = key_path.read_bytes()
    commitment = (key_path.parent / 'key_commitment.txt').read_text().strip()
    if not secrets.compare_digest(hashlib.sha256(raw).hexdigest(), commitment):
        raise ValueError('Key commitment mismatch')
    key = json.loads(raw)
    labels, mapping = key['labels'], key['left']
    with Path(known_answers).open(newline='') as f:
        rows = list(csv.DictReader(f))
    answers = {}
    for row in rows:
        ident, engine = (row.get(k, '').strip() for k in ('id', 'correct_engine'))
        if not ident or ident in answers or engine not in labels:
            raise ValueError('Invalid or duplicate known answer')
        answers[ident] = engine
    if (len(labels) != 2 or labels[0] == labels[1] or 'tie' in labels
            or not answers or set(mapping) != set(answers)
            or any(v not in labels for v in mapping.values())):
        raise ValueError('Invalid key or key IDs do not match known answers')
    votes = defaultdict(dict)
    with Path(judgements).open(newline='') as f:
        for row in csv.DictReader(f):
            ident, judge, winner = (row.get(k, '').strip() for k in ('id', 'judge', 'winner'))
            if ident not in answers or not judge or winner not in ('left', 'right', 'tie') or ident in votes[judge]:
                raise ValueError('Invalid or duplicate judgment')
            votes[judge][ident] = winner
    if not votes or any(set(v) != set(answers) for v in votes.values()):
        raise ValueError('Each judge must score every known answer exactly once')
    results = {}
    for judge, entries in votes.items():
        ties = sum(w == 'tie' for w in entries.values())
        correct = sum(w != 'tie' and ((w == 'left') == (mapping[i] == answers[i]))
                      for i, w in entries.items())
        total = len(entries)
        fraction = correct / total
        results[judge] = {'correct': correct, 'wrong': total - correct - ties, 'tie': ties,
                          'total': total, 'correct_fraction': fraction,
                          'passed': fraction >= min_correct_fraction}
    return {'judges': results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest='command', required=True)
    b = subs.add_parser('build')
    for arg in ('a-dir', 'b-dir', 'ids', 'out', 'label-a', 'label-b'):
        b.add_argument('--' + arg, required=True)
    b.add_argument('--both-orders', action='store_true')
    s = subs.add_parser('score')
    for arg in ('manifest', 'judgements', 'key'):
        s.add_argument('--' + arg, required=True)
    s.add_argument('--allow-small', action='store_true')
    c = subs.add_parser('calibrate')
    for arg in ('known-answers', 'judgements', 'key'):
        c.add_argument('--' + arg, required=True)
    c.add_argument('--min-correct-fraction', type=float, default=0.85)
    m = subs.add_parser('make-known-answers')
    for arg in ('good-dir', 'damaged-dir', 'out', 'good-engine'):
        m.add_argument('--' + arg, required=True)
    args = parser.parse_args()
    if args.command == 'build':
        build(args.a_dir, args.b_dir, args.ids, args.out, args.label_a, args.label_b, args.both_orders)
    elif args.command == 'score':
        print(json.dumps(score(args.manifest, args.judgements, args.key, args.allow_small), indent=2))
    elif args.command == 'calibrate':
        print(json.dumps(calibrate(args.known_answers, args.judgements, args.key, args.min_correct_fraction), indent=2))
    else:
        make_known_answers(args.good_dir, args.damaged_dir, args.out, args.good_engine)


if __name__ == '__main__':
    main()
