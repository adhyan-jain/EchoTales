"""Score detector JSON against gold by entity, attribute and new-fact time."""
import argparse
import json
from collections import Counter
from pathlib import Path


def score(detected: list[dict], gold: list[dict]) -> dict:
    def key(row: dict) -> tuple:
        time = row['time']
        if isinstance(time, dict):
            time = (time['chapter'], time.get('offset', 0))
        elif isinstance(time, (int, float)):
            time = (time, 0)
        else:
            time = tuple(time)
        return row['entity'], row['attribute'], time

    matches = sum((Counter(map(key, detected)) & Counter(map(key, gold))).values())
    precision = matches / len(detected) if detected else 0.0
    recall = matches / len(gold) if gold else 0.0
    return {'true_positives': matches, 'detected': len(detected), 'gold': len(gold),
            'precision': precision, 'recall': recall,
            'f1': 2 * precision * recall / (precision + recall) if precision + recall else 0.0}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('detector_json')
    parser.add_argument('gold_json')
    args = parser.parse_args()
    print(json.dumps(score(json.loads(Path(args.detector_json).read_text()),
                           json.loads(Path(args.gold_json).read_text())), indent=2))


if __name__ == '__main__':
    main()
