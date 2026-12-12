#!/usr/bin/env python3
"""Print deterministic Q1 lettering metrics for a local JSON export."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from echotales.pipeline.pages.metrics import lettering_metrics


def main() -> int:
    parser = argparse.ArgumentParser(description="Measure balloons/captions in a storyboard/pages JSON file")
    parser.add_argument("path", type=Path)
    args = parser.parse_args()
    print(json.dumps(lettering_metrics(json.loads(args.path.read_text(encoding="utf-8"))), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
