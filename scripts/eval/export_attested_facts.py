"""Export chapter-prefix inventory: DB NOVEL_ID CHAPTER OUTPUT.

Uses learned positions, excluding retractions at or before the chapter. Rank
terms come from rank/title/role attributes; kinship terms from relation types.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from echotales.core.enums import TargetKind, TruthStatus
from echotales.pipeline.knowledge.breakdown.context_pack import open_readonly_store

from scripts.eval.invented_facts import KIN, RANK


def inventory_at(store, novel_id, chapter):
    def attested(fact):
        retracted = fact.retracted_at
        return (fact.learned_at_pos.chapter <= chapter
                and (retracted is None or retracted.chapter > chapter)
                and (fact.truth_status == TruthStatus.TRUE
                     or (fact.truth_status == TruthStatus.FALSE and retracted is not None
                         and retracted.chapter > chapter)))

    entities = {entity.id: entity for entity in store.all_selves(novel_id)
                if entity.first_attested_pos.chapter <= chapter}
    result = {"entities": [], "kinship": [], "ranks": []}
    for entity in sorted(entities.values(), key=lambda e: (e.canonical_label, e.id)):
        aliases = sorted({a.alias for a in store.get_aliases_for(entity.kind, entity.id)
                          if attested(a) and a.status.value not in {"rejected", "provisional", "observed"}})
        result["entities"].append({"name": entity.canonical_label, "aliases": aliases})
        for relation in store.get_relations(entity.id):
            if relation.dst_self in entities and attested(relation):
                for match in KIN.finditer(relation.type.replace("_", " ")):
                    result["kinship"].append({"term": match.group().lower(), "subject": entity.canonical_label,
                                              "object": entities[relation.dst_self].canonical_label})
        for attribute in store.get_attributes(TargetKind.SELF, entity.id):
            if attribute.key.casefold() in {"rank", "title", "role"} and attested(attribute):
                for match in RANK.finditer(attribute.value):
                    result["ranks"].append({"term": match.group().lower(), "subject": entity.canonical_label})
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("db", type=Path)
    parser.add_argument("novel_id")
    parser.add_argument("chapter", type=int)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    store = open_readonly_store(args.db)
    try:
        inventory = inventory_at(store, args.novel_id, args.chapter)
    finally:
        store.close()
    args.output.write_text(json.dumps(inventory, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
