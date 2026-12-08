"""E4 Fair LLM-Only Baseline: incremental chapter-by-chapter running roster + chapter-bounded BM25.

Replaces the one-shot mention-dump design (`baseline_a.py`) with a fair comparison against E3:
reads the same chapters sequentially using the same local model (`qwen3:8b`), maintaining a plain
JSON entity/relation/event roster per chapter with zero bitemporal intervals, retractions, or
observer scoping.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from echotales.core.store import Store
from echotales.pipeline.knowledge.claims import (
    StateProbeAnswerOut,
    _complete_with_client,
    _windows_for_chapter,
)
from echotales.pipeline.knowledge.common import (
    artifact_id,
    get_artifact,
    model_id_of,
    put_artifact,
)
from echotales.pipeline.llm.tasks import Task
from pydantic import BaseModel, Field


class E4RosterUpdateOut(BaseModel):
    entities: dict[str, str] = Field(default_factory=dict)
    relations: list[str] = Field(default_factory=list)
    events_or_beliefs: list[str] = Field(default_factory=list)


@dataclass(slots=True)
class RunningRosterE4:
    novel_id: str
    last_chapter: float = 0.0
    entities: dict[str, str] = field(default_factory=dict)
    relations: list[str] = field(default_factory=list)
    events: list[str] = field(default_factory=list)

    def to_compact_text(self, *, max_items: int = 35) -> str:
        ents = [f"- {k}: {v}" for k, v in list(self.entities.items())[-max_items:]]
        rels = [f"- {r}" for r in self.relations[-max_items:]]
        evts = [f"- {e}" for e in self.events[-max_items:]]
        return (
            f"Running Roster through Chapter {self.last_chapter:g}:\n"
            + "Entities:\n"
            + ("\n".join(ents) if ents else "(none)")
            + "\nRelations:\n"
            + ("\n".join(rels) if rels else "(none)")
            + "\nRecent Events/Beliefs:\n"
            + ("\n".join(evts) if evts else "(none)")
        )


def build_running_roster_e4(
    store: Store,
    client: Any,
    novel_id: str,
    *,
    max_chapter: float | None = None,
    force: bool = False,
) -> RunningRosterE4:
    """Update a plain JSON entity/relation/event roster chapter by chapter up to `max_chapter`."""
    model = model_id_of(client)
    roster = RunningRosterE4(novel_id=novel_id)
    chapters = [
        ch for ch in store.iter_chapters(novel_id)
        if max_chapter is None or ch.number <= max_chapter
    ]
    for ch in chapters:
        art = artifact_id("e4_roster", novel_id, model, f"{ch.number:g}")
        cached = None if force else get_artifact(store, art)
        if cached is not None:
            roster = RunningRosterE4(
                novel_id=novel_id,
                last_chapter=float(cached["last_chapter"]),
                entities=dict(cached["entities"]),
                relations=list(cached["relations"]),
                events=list(cached["events"]),
            )
            continue

        windows = _windows_for_chapter(ch.blocks)
        for _tagged, plain, _idx in windows:
            prompt = (
                f"{roster.to_compact_text(max_items=25)}\n\n"
                f"New text from Chapter {ch.number:g}:\n{plain}\n\n"
                "Return concise JSON updating ONLY new or changed entity roles/states (`entities`: name->3-6 word role/location/state), "
                "`relations` (`A -> relation -> B`, max 5), and `events_or_beliefs` (max 5 concise one-line notes including "
                "who learned or believed what)."
            )
            upd: E4RosterUpdateOut = _complete_with_client(
                client,
                Task.READER,
                prompt,
                E4RosterUpdateOut,
                novel_id=novel_id,
                chapter=ch.number,
                max_tokens=700,
            )
            roster.entities.update({k: v for k, v in upd.entities.items() if k and v})
            for rel in upd.relations:
                if rel and rel not in roster.relations:
                    roster.relations.append(rel)
            for evt in upd.events_or_beliefs:
                if evt and evt not in roster.events:
                    roster.events.append(evt)
        roster.last_chapter = ch.number
        put_artifact(
            store,
            art,
            {
                "last_chapter": roster.last_chapter,
                "entities": roster.entities,
                "relations": roster.relations[-80:],
                "events": roster.events[-80:],
            },
        )
    return roster


def _tokenize(text: str) -> Counter[str]:
    return Counter(re.findall(r"[a-z0-9]+", text.casefold()))


def _top_chapter_snippets(
    store: Store,
    novel_id: str,
    query: str,
    *,
    max_chapter: float,
    k: int = 4,
) -> list[str]:
    q_terms = _tokenize(query)
    scored: list[tuple[float, float, str]] = []
    for ch in store.iter_chapters(novel_id):
        if ch.number > max_chapter:
            continue
        for b in ch.blocks:
            if not b.block_type.is_story_content or not b.text.strip():
                continue
            b_terms = _tokenize(b.text)
            if not b_terms:
                continue
            overlap = sum(min(q_terms[t], b_terms[t]) for t in q_terms if t in b_terms)
            if overlap > 0:
                score = overlap / (1.0 + len(b_terms) ** 0.5)
                scored.append((score, ch.number, f"[ch{ch.number:g}] {b.text[:450]}"))
    scored.sort(reverse=True)
    return [txt for _s, _c, txt in scored[:k]]


def answer_probe_e4(
    store: Store,
    client: Any,
    novel_id: str,
    *,
    question: str,
    query_chapter: float,
    roster: RunningRosterE4 | None = None,
) -> StateProbeAnswerOut:
    """Answer `question` at `query_chapter` from the chapter-bounded E4 roster and BM25 snippets."""
    active_roster = roster or build_running_roster_e4(store, client, novel_id, max_chapter=query_chapter)
    snippets = _top_chapter_snippets(store, novel_id, question, max_chapter=query_chapter, k=4)
    prompt = (
        f"{active_roster.to_compact_text(max_items=30)}\n\n"
        f"Retrieved Excerpts (chapters <= {query_chapter:g}):\n"
        + ("\n".join(snippets) if snippets else "(none)")
        + f"\n\nQuestion (as of chapter {query_chapter:g}): {question}\n"
        "Answer concisely and directly based only on the information up to the queried chapter."
    )
    return _complete_with_client(
        client,
        Task.READER,
        prompt,
        StateProbeAnswerOut,
        novel_id=novel_id,
        chapter=query_chapter,
        max_tokens=300,
    )
