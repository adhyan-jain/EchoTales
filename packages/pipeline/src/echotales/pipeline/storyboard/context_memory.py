"""Bounded source-backed memory for disclosure-safe storyboard windows."""
from __future__ import annotations

import json
import re

from echotales.core.enums import OBSERVER_READER, TargetKind
from echotales.core.interval import Certainty
from echotales.core.models import DiscoursePosition
from echotales.core.state import StateResolver, current_bindings
from echotales.pipeline.resolve.appearance_extract import APPEARANCE_KEYS
from echotales.pipeline.storyboard.schema import Layer


def retrieve_context(store, inp, b0: int, b1: int, scene=None) -> tuple[str, list[dict]]:
    """Retrieve prior source blocks only; no dossier, beliefs, or future material.

    Each record describes its scope, question and source pointer. The optional
    context consists of a few verbatim prior blocks, not inferred story facts.
    """
    question = "What disclosed source context precedes this passage?"
    records: list[dict] = []
    rows: list[str] = []
    numbers = [n for n in store.chapter_numbers(inp.novel_id) if n < inp.chapter]
    # The most recent prior chapter is local continuity; an older chapter is
    # a bounded arc anchor. No chapter title or model-produced summary is used.
    selected = [(numbers[-1], "prior_chapter")] if numbers else []
    if len(numbers) > 1:
        selected.append((numbers[max(0, len(numbers) - 4)], "arc"))
    for number, scope in selected:
        chapter = store.get_chapter(inp.novel_id, number)
        blocks = [b for b in chapter.blocks if b.text.strip()] if chapter else []
        if not blocks:
            records.append({"scope": scope, "question": question, "source": None, "abstention": "no source blocks"})
            continue
        for block in blocks[-2 if scope == "prior_chapter" else -1:]:
            pointer = f"{inp.novel_id}:{number:g}:b{block.index}"
            rows.append(f"[{pointer}] {' '.join(block.text.split()[:60])}")
            records.append({"scope": scope, "question": question, "source": pointer, "abstention": ""})
    if not selected:
        records.append({"scope": "prior_chapter", "question": question, "source": None, "abstention": "no earlier chapter"})
    previous = [b for b in inp.block_ids if b < b0][-2:]
    for block in previous:
        pointer = f"{inp.novel_id}:{inp.chapter:g}:b{block}"
        rows.append(f"[{pointer}] {' '.join(inp.blocks[block].split()[:60])}")
        records.append({"scope": "current_prefix", "question": question, "source": pointer, "abstention": ""})
    evidence, evidence_records = _supporting_evidence(store, inp, b0, b1, scene)
    rows.extend(evidence)
    records.extend(evidence_records)
    header = "DISCLOSURE CONTROL: Do not reveal identities or events not established in the passage or prior source."
    return header + ("\nPRIOR SOURCE CONTEXT (optional):\n" + "\n".join(rows) if rows else ""), records


def _supporting_evidence(store, inp, b0, b1, scene):
    """Resolve only named, present bodies at the earliest passage disclosure."""
    question = "What reader-disclosed physical state is established for this present body?"
    base = {"scope": "supporting_evidence", "question": question, "source": None}
    def abstain(reason, **detail):
        return {**base, **detail, "abstention": reason}

    if scene is None or scene.layer != Layer.PRESENT:
        return [], [abstain("scene is absent or not present time")]
    if int(inp.chapter) != inp.chapter:
        return [], [abstain("ambiguous fractional chapter cutoff")]
    chapter = store.get_chapter(inp.novel_id, inp.chapter)
    if not chapter or not chapter.blocks or b0 not in {b.index for b in chapter.blocks}:
        return [], [abstain("missing or invalid source position")]
    active = " ".join(inp.blocks[b] for b in inp.block_ids if b0 <= b <= b1)
    if re.search(r"\b(?:masked|hooded|concealed|unidentified|unrecognizable|unrecognisable)\b", active, re.IGNORECASE):
        return [], [abstain("passage may withhold identity or appearance")]
    names = {}
    for entry in inp.roster:
        if entry.name.strip():
            names.setdefault(entry.name.casefold().strip(), []).append(entry)
    named = []
    records = []
    for name, entries in names.items():
        if not re.search(r"(?<!\w)" + re.escape(name) + r"(?!\w)", active, re.IGNORECASE):
            continue
        if len(entries) != 1:
            records.append(abstain("ambiguous name", name=name))
        elif entries[0].entity_id in scene.present_ids and entries[0].entity_id not in scene.referenced_ids:
            named.append(entries[0])
        else:
            records.append(abstain("not unambiguously present", name=name))
    if not named:
        return [], records or [abstain("no explicitly named present person")]
    position = inp.chapter + b0 / len(chapter.blocks)
    cutoff = DiscoursePosition(chapter=int(inp.chapter), offset=b0)
    resolver = StateResolver(store, inp.novel_id)
    candidates = []
    for entry in named[:2]:
        query = {"self_id": entry.entity_id, "observer_id": OBSERVER_READER,
                 "story_position": position, "disclosure_cutoff": cutoff.model_dump()}
        try:
            state = resolver.state_of(entry.entity_id, target_kind=TargetKind.SELF, position=position,
                                      knowledge_pos=cutoff, observer_id=OBSERVER_READER, include_plausible=False)
            personas = set(state.persona_ids)
            if len(personas) != 1:
                records.append(abstain("ambiguous or absent active persona", query=query))
                continue
            pid = next(iter(personas))
            bindings = [b for b in current_bindings(store.get_self_persona_bindings(self_id=entry.entity_id))
                        if b.persona_id == pid and str(b.observer_id).upper() == OBSERVER_READER and b.learned_at_pos <= cutoff
                        and b.interval.contains(position) is Certainty.CERTAIN]
            if len(bindings) != 1:
                records.append(abstain("body binding not uniquely certain and disclosed", query=query))
                continue
            candidates.append((entry, pid, query))
        except (AttributeError, KeyError, ValueError, TypeError):
            records.append(abstain("resolver or binding unavailable", query=query))
    rows = []
    for _entry, pid, query in candidates:
        if sum(other_pid == pid for _, other_pid, _ in candidates) != 1:
            records.append(abstain("body shared by multiple present identities", query=query))
            continue
        query = {**query, "persona_id": pid, "target_kind": "persona", "include_plausible": False}
        try:
            attrs = resolver.resolve_admissible_attributes(pid, target_kind=TargetKind.PERSONA, position=position,
                      knowledge_pos=cutoff, observer_id=OBSERVER_READER, include_plausible=False)
        except (AttributeError, KeyError, ValueError, TypeError):
            records.append(abstain("attribute resolution unavailable", query=query))
            continue
        eligible = [a for a in attrs if a.key in APPEARANCE_KEYS and a.value and a.source_row_id is not None
                    and str(a.observer_id).upper() == OBSERVER_READER
                    and a.learned_at_pos <= cutoff and a.interval.contains(position) is Certainty.CERTAIN]
        if not eligible:
            records.append(abstain("no reader-disclosed source-linked physical state", query=query))
        for attr in eligible[:4]:
            record = {**base, "query": query, "source": str(attr.source_row_id), "attribute": attr.key,
                      "value": attr.value, "abstention": ""}
            records.append(record)
            rows.append("[GUARDED EVIDENCE " + json.dumps(record, ensure_ascii=False, sort_keys=True) + "]")
    return rows, records
