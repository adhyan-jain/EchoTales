"""Create a conservative age-band label sheet from a panel plan and JSON facts.

Facts JSON maps prompt character names to lists of serialized Attribute objects.
Only prompts mentioning one mapped character can be attributed automatically.
"""

import argparse
import csv
import json
import re
from collections import Counter
from pathlib import Path

from echotales.core.epoch_traits import epoch_traits
from echotales.core.models import Attribute, DiscoursePosition

BANDS = ("child", "teenager", "teen", "adolescent", "adult", "elderly", "elder")
COLUMNS = ("panel", "character", "story epoch", "expected age band", "prompt age band", "match")


def label_sheet(plan: Path, facts_path: Path, output: Path, summary: Path) -> None:
    raw = json.loads(facts_path.read_text(encoding="utf-8"))
    facts = {name: [Attribute.model_validate(f) for f in values] for name, values in raw.items()}
    counts = Counter({"matches": 0, "mismatches": 0, "unknowns": 0})
    with (
        plan.open(encoding="utf-8") as source,
        output.open("w", encoding="utf-8", newline="") as dest,
    ):
        writer = csv.DictWriter(dest, fieldnames=COLUMNS)
        writer.writeheader()
        for line in source:
            if not line.strip():
                continue
            panel = json.loads(line)
            prompt = panel.get("prompt", "")
            names = [
                name
                for name in facts
                if re.search(r"(?<!\w)" + re.escape(name) + r"(?!\w)", prompt, re.I)
            ]
            bands = {band for band in BANDS if re.search(r"\b" + band + r"\b", prompt, re.I)}
            for name in names:
                chapter = panel["chapter"]
                targets = {fact.target_id for fact in facts[name]}
                if len(targets) > 1:
                    raise ValueError(f"multiple target IDs for {name}")
                expected = epoch_traits(
                    facts[name],
                    next(iter(targets), ""),
                    chapter,
                    knowledge_pos=DiscoursePosition(chapter=int(chapter)),
                )["age_band"]
                stated = next(iter(bands)) if len(names) == 1 and len(bands) == 1 else None
                result = (
                    "unknown"
                    if not expected or not stated
                    else ("yes" if expected.casefold() == stated else "no")
                )
                counts[{"yes": "matches", "no": "mismatches", "unknown": "unknowns"}[result]] += 1
                writer.writerow(
                    dict(
                        zip(
                            COLUMNS,
                            (
                                panel["panel_id"],
                                name,
                                chapter,
                                expected or "",
                                stated or "",
                                result,
                            ),
                            strict=True,
                        )
                    )
                )
    summary.write_text(json.dumps(dict(counts), indent=2) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--panel-plan", type=Path, required=True)
    parser.add_argument("--facts", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--summary", type=Path, required=True)
    args = parser.parse_args()
    label_sheet(args.panel_plan, args.facts, args.output, args.summary)


if __name__ == "__main__":
    main()
