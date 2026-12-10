"""Novel-wide stable entity ids for the annotation Studio (`<novel>-entities.json`).

Why a registry on top of the adapter's `unk:<novel>:<label>` ids: those ids are derived from a
provisional label, so renaming the label silently re-keys every mention that used it. Registry ids
are allocated from a monotonic counter and are never reused or renumbered; merging two entities
leaves a `merged_into` pointer instead of deleting, so old annotations keep resolving.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .studio_adapter import unknown_id

SCHEMA = 1


class RegistryError(ValueError):
    pass


class EntityRegistry:
    def __init__(self, novel_id: str, data: dict[str, Any] | None = None) -> None:
        self.novel_id = novel_id
        d = data or {}
        self.entities: dict[str, dict[str, Any]] = dict(d.get("entities", {}))
        self.next_entity = int(d.get("next_entity", 1))
        self.next_unresolved = int(d.get("next_unresolved", 1))

    # ---- persistence ----
    @staticmethod
    def path(directory: Path | str, novel_id: str) -> Path:
        return Path(directory) / f"{novel_id}-entities.json"

    @classmethod
    def load(cls, directory: Path | str, novel_id: str) -> EntityRegistry:
        p = cls.path(directory, novel_id)
        return cls(novel_id, json.loads(p.read_text(encoding="utf-8")) if p.exists() else None)

    def save(self, directory: Path | str) -> Path:
        p = self.path(directory, self.novel_id)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(f".{p.name}.tmp")
        body = {
            "schema_version": SCHEMA, "novel_id": self.novel_id, "next_entity": self.next_entity,
            "next_unresolved": self.next_unresolved, "entities": self.entities,
        }
        tmp.write_text(json.dumps(body, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        tmp.replace(p)
        return p

    # ---- ids ----
    def add(self, label: str, first_chapter: float, aliases: list[str] | None = None) -> str:
        eid = f"ent:{self.novel_id}:{self.next_entity}"
        self.next_entity += 1
        self.entities[eid] = {
            "label": label, "aliases": sorted(set(aliases or [])), "first_chapter": first_chapter, "merged_into": None,
        }
        return eid

    def new_unresolved(self, first_chapter: float, note: str = "") -> str:
        """Id for a reference whose referent is not yet known; never reused, even after it is revealed."""
        uid = f"unresolved:{self.next_unresolved}"
        self.next_unresolved += 1
        self.entities[uid] = {
            "label": "", "aliases": [], "first_chapter": first_chapter, "merged_into": None, "note": note,
        }
        return uid

    def add_alias(self, eid: str, alias: str) -> None:
        ent = self._get(eid)
        ent["aliases"] = sorted(set(ent["aliases"]) | {alias})

    def _get(self, eid: str) -> dict[str, Any]:
        if eid not in self.entities:
            raise RegistryError(f"unknown entity id {eid!r}")
        return self.entities[eid]

    def resolve(self, eid: str) -> str:
        """Follow merged_into pointers to the surviving id."""
        seen: set[str] = set()
        while self._get(eid)["merged_into"]:
            if eid in seen:
                raise RegistryError(f"merge cycle at {eid!r}")
            seen.add(eid)
            eid = self.entities[eid]["merged_into"]
        return eid

    def merge(self, from_id: str, into_id: str) -> None:
        src, dst = self.resolve(from_id), self.resolve(into_id)
        if src == dst:
            return
        s, d = self.entities[src], self.entities[dst]
        d["aliases"] = sorted(set(d["aliases"]) | set(s["aliases"]) | ({s["label"]} - {"", d["label"]}))
        d["first_chapter"] = min(d["first_chapter"], s["first_chapter"])
        s["merged_into"] = dst

    def find(self, surface: str) -> list[str]:
        """Live ids whose label or alias equals `surface` (case-insensitive); more than one = ambiguous."""
        key = surface.casefold()
        return sorted(
            e for e, v in self.entities.items()
            if not v["merged_into"] and (v["label"].casefold() == key or key in {a.casefold() for a in v["aliases"]})
        )

    # ---- uncertainty and reveals ----
    @staticmethod
    def mark_uncertain(record: dict[str, Any]) -> dict[str, Any]:
        record["identity_uncertain"] = True
        return record

    def reveal_link(self, from_id: str, to_id: str, revealed_at_chapter: float, evidence: str) -> dict[str, Any]:
        self._get(from_id)
        self._get(to_id)
        if not evidence.strip():
            raise RegistryError("a reveal link needs an evidence quote")
        return {
            "from_id": from_id, "to_id": to_id, "revealed_at_chapter": float(revealed_at_chapter), "evidence": evidence,
        }

    def to_reveal_event(self, link: dict[str, Any], event_id: str) -> dict[str, Any]:
        """The adapter's reveal-event shape (`studio_adapter.reveal_map`), so no second reveal mechanism exists."""
        frm = link["from_id"]
        # The adapter keys unknowns by provisional label, so a labelled entity reveals under that label.
        persona = frm if frm.startswith("unk:") else unknown_id(self.novel_id, self._get(frm)["label"] or frm)
        ch = float(link["revealed_at_chapter"])
        return {
            "id": event_id, "event_type": "IDENTITY_REVEAL", "story_chapter": ch, "learned_chapter": ch,
            "self_identity": self.entities[self.resolve(link["to_id"])]["label"], "persona": persona,
            "observers": ["READER"], "evidence_quote": link["evidence"],
        }
