"""Source-indexed acceptance checks for a storyboard and reviewed scene contract."""
import argparse
import json
from pathlib import Path

from echotales.pipeline.storyboard.story_contract import check


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('board', type=Path)
    parser.add_argument('contract', type=Path)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    report = check(json.loads(args.board.read_text()), json.loads(args.contract.read_text()))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2))
    print(json.dumps(report))
    return int(report['status'] != 'passed')


if __name__ == '__main__':
    raise SystemExit(main())
