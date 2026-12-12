import csv
import json

from echotales.core.enums import OBSERVER_READER, TargetKind
from echotales.core.interval import FuzzyInterval
from echotales.core.models import Attribute, DiscoursePosition

from scripts.eval.q3_label_sheet import label_sheet


def test_label_sheet(tmp_path):
    fact = Attribute(
        target_kind=TargetKind.PERSONA,
        target_id="p",
        key="age_band",
        value="child",
        observer_id=OBSERVER_READER,
        interval=FuzzyInterval.open_ended(1),
        learned_at_pos=DiscoursePosition(chapter=1),
    )
    facts = tmp_path / "facts.json"
    facts.write_text(json.dumps({"Mira": [fact.model_dump(mode="json")]}))
    plan = tmp_path / "plan.jsonl"
    plan.write_text(
        "\n".join(
            json.dumps({"panel_id": str(i), "chapter": 1, "prompt": p})
            for i, p in enumerate(["Mira child", "Mira adult", "Mira smiles"])
        )
    )
    output, summary = tmp_path / "out.csv", tmp_path / "summary.json"
    label_sheet(plan, facts, output, summary)
    with output.open() as f:
        assert [r["match"] for r in csv.DictReader(f)] == ["yes", "no", "unknown"]
    assert json.loads(summary.read_text()) == {"matches": 1, "mismatches": 1, "unknowns": 1}
