"""Scorecard for an autonomous-suite report, so a step can be compared with the previous run on fixed numbers.

Why: the plan's regression gate (every step must improve both LotM ch1 and RI ch1) needs the same counts each time:
QA failures, baked text, multi-face solo panels and near-duplicate captions. Prompts are not in the report, so prop
counts use the caption each panel carries.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any


def _tok(s: str) -> set[str]:
    return set(re.findall(r"[a-z]{4,}", s.lower()))


def score(job: dict[str, Any], heads: tuple[str, ...] = ()) -> dict[str, Any]:
    panels = job["panels"]
    caps = [_tok(p.get("caption_summary", "")) for p in panels]
    dupes = sum(
        1 for i in range(len(caps)) for j in range(i) if caps[i] and caps[j] and len(caps[i] & caps[j]) / len(caps[i] | caps[j]) >= 0.6
    )
    qa = [p.get("qa", {}) for p in panels]
    return {
        "name": job["name"],
        "panels": len(panels),
        "qa_fail": sum(any(q.get(k) == "FAIL" for k in ("prop_error", "setting_error", "collage_error", "scale_error")) for q in qa),
        "baked_text": sum(bool(q.get("baked_text")) for q in qa),
        "multi_face": sum(p.get("faces", 0) >= 2 for p in panels),
        "near_duplicate_caption_pairs": dupes,
        **{f"caption_mentions_{h}": sum(h in p.get("caption_summary", "").lower() for p in panels) for h in heads},
    }


def main() -> None:
    report = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    heads = tuple(sys.argv[2:])
    for job in report:
        print(json.dumps(score(job, heads)))


if __name__ == "__main__":
    main()
