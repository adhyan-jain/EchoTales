"""Invented prefix-causal store inventory."""
import json
import subprocess
import sys

from echotales.core.enums import OBSERVER_READER, AliasType, TargetKind
from echotales.core.interval import FuzzyInterval
from echotales.core.models import AliasBinding, Attribute, DiscoursePosition, Relation, Self
from echotales.core.store import Store


def test_export_prefix_and_read_only(tmp_path):
    db = tmp_path / "invented.db"
    store = Store(str(db))
    store.add_novel("book", "Invented", "x", "generic")
    pos = lambda n: DiscoursePosition(chapter=n)  # noqa: E731
    for sid, name, chapter in [("a", "Mira", 1), ("b", "Sol", 1), ("c", "Vela", 3)]:
        store.add_self(Self(id=sid, novel_id="book", canonical_label=name, first_attested_pos=pos(chapter)))
    common = {"interval": FuzzyInterval.open_ended(1), "observer_id": OBSERVER_READER}
    store.add_alias_binding("book", AliasBinding(alias="Mi", alias_type=AliasType.RIGID_NAME, target_kind=TargetKind.SELF,
                                                  target_id="a", learned_at_pos=pos(2), **common))
    store.add_relation("book", Relation(src_self="a", dst_self="b", type="sister", learned_at_pos=pos(2), **common))
    store.add_attribute("book", Attribute(target_kind=TargetKind.SELF, target_id="a", key="rank", value="captain",
                                            learned_at_pos=pos(3), **common))
    store.conn.commit()
    store.close()
    output = tmp_path / "inventory.json"
    subprocess.run([sys.executable, "-m", "scripts.eval.export_attested_facts", str(db), "book", "2", str(output)], check=True)
    inventory = json.loads(output.read_text())
    assert inventory == {"entities": [{"name": "Mira", "aliases": ["Mi"]}, {"name": "Sol", "aliases": []}],
                         "kinship": [{"term": "sister", "subject": "Mira", "object": "Sol"}], "ranks": []}
    subprocess.run([sys.executable, "-m", "scripts.eval.export_attested_facts", str(db), "book", "3", str(output)], check=True)
    assert json.loads(output.read_text())["ranks"] == [{"term": "captain", "subject": "Mira"}]
