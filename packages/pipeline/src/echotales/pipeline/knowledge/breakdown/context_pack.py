"""Context pack builder for `SceneBreakdown`: full scene + prior summary + dossiers + canon constraints."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from echotales.core.store import Store
from echotales.pipeline.knowledge.dossier import dossier_at
from echotales.pipeline.reader.quotes import QUOTE


def open_readonly_store(db_path: Path | str) -> Store:
    """Open an existing `Store` SQLite DB strictly read-only (`mode=ro`) without touching `data/db/*`."""
    resolved = Path(db_path).resolve()
    store = Store.__new__(Store)
    store.path = str(resolved)
    store.conn = sqlite3.connect(f"file:{resolved}?mode=ro", uri=True, check_same_thread=False)
    store.conn.row_factory = sqlite3.Row
    return store


@dataclass(slots=True)
class SceneContextPack:
    novel_id: str
    chapter: float
    scene_id: str
    block_from: int
    block_to: int
    blocks_by_index: dict[int, str]
    tagged_scene_text: str
    extracted_quotes: list[dict[str, Any]]
    previous_scene_summary: str = ""
    candidate_dossiers: list[str] = field(default_factory=list)
    reader_knowledge: list[str] = field(default_factory=list)
    author_canon_constraints: list[str] = field(default_factory=list)
    rolling_census_summary: list[str] = field(default_factory=list)
    scene_hash: str = ""

    def to_dict(self) -> dict[str, Any]:
        """Serialize context pack cleanly to JSON-compatible dict (preserving int block keys)."""
        d = asdict(self)
        d["blocks_by_index"] = {str(k): v for k, v in self.blocks_by_index.items()}
        return d

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SceneContextPack:
        """Restore `SceneContextPack` from cached JSON dict."""
        raw_blocks = data.get("blocks_by_index", {})
        blocks = {int(k): str(v) for k, v in raw_blocks.items()}
        return cls(
            novel_id=str(data["novel_id"]),
            chapter=float(data["chapter"]),
            scene_id=str(data["scene_id"]),
            block_from=int(data["block_from"]),
            block_to=int(data["block_to"]),
            blocks_by_index=blocks,
            tagged_scene_text=str(data["tagged_scene_text"]),
            extracted_quotes=list(data.get("extracted_quotes", [])),
            previous_scene_summary=str(data.get("previous_scene_summary", "")),
            candidate_dossiers=list(data.get("candidate_dossiers", [])),
            reader_knowledge=list(data.get("reader_knowledge", [])),
            author_canon_constraints=list(data.get("author_canon_constraints", [])),
            rolling_census_summary=list(data.get("rolling_census_summary", [])),
            scene_hash=str(data.get("scene_hash", "")),
        )

    def render_prompt_context(self) -> str:
        sections = [
            f"Novel: {self.novel_id} | Chapter: {self.chapter:g} | Scene: {self.scene_id} (blocks {self.block_from}..{self.block_to})",
        ]
        if self.previous_scene_summary:
            sections.append(f"Previous Scene Summary:\n{self.previous_scene_summary}")
        if self.rolling_census_summary:
            sections.append("Rolling Prior Volume Census (Maintain consistent entity_ids and traits):\n" + "\n".join(f"- {r}" for r in self.rolling_census_summary))
        if self.candidate_dossiers:
            sections.append("Candidate Dossiers (Reader Knowledge at this Chapter; verify aliases vs scene text):\n" + "\n".join(f"- {d}" for d in self.candidate_dossiers))
        if self.reader_knowledge:
            sections.append("Additional Reader Knowledge:\n" + "\n".join(f"- {r}" for r in self.reader_knowledge))
        if self.author_canon_constraints:
            sections.append("Author-View Canon Constraints:\n" + "\n".join(f"- {c}" for c in self.author_canon_constraints))
        if self.extracted_quotes:
            q_lines = [f"- [{q['line_id']}] (block {q['block_index']}): {q['quote']}" for q in self.extracted_quotes]
            sections.append("Pre-Extracted Quoted Spans (MUST assign speaker & addressee for each unless purely non-spoken scare quotes):\n" + "\n".join(q_lines))
        sections.append(f"Indexed Scene Blocks:\n{self.tagged_scene_text}")
        return "\n\n".join(sections)


def extract_scene_quotes(blocks: list[tuple[int, str]]) -> list[dict[str, Any]]:
    """Extract every quote span `[block_index.q_index]` deterministically via `reader.quotes.QUOTE`."""
    out: list[dict[str, Any]] = []
    for bidx, text in blocks:
        for qi, m in enumerate(QUOTE.finditer(text)):
            out.append({
                "line_id": f"{bidx}.{qi}",
                "block_index": bidx,
                "q_index": qi,
                "quote": m.group(0),
            })
    return out


def compute_scene_hash(
    novel_id: str,
    chapter: float,
    scene_id: str,
    blocks: Sequence[tuple[int, str]],
    *,
    previous_scene_summary: str = "",
    reader_knowledge: Sequence[str] = (),
    author_canon_constraints: Sequence[str] = (),
    rolling_census_summary: Sequence[str] = (),
) -> str:
    """Compute a deterministic 16-char SHA-256 digest over scene text + prompt context inputs."""
    payload = json.dumps(
        {
            "novel_id": novel_id,
            "chapter": chapter,
            "scene_id": scene_id,
            "blocks": [[int(i), t] for i, t in blocks],
            "previous_scene_summary": previous_scene_summary,
            "reader_knowledge": list(reader_knowledge),
            "author_canon_constraints": list(author_canon_constraints),
            "rolling_census_summary": list(rolling_census_summary),
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def build_context_pack(
    store: Store,
    novel_id: str,
    chapter: float,
    scene_id: str,
    block_from: int,
    block_to: int,
    *,
    previous_scene_summary: str = "",
    reader_knowledge: list[str] | None = None,
    author_canon_constraints: list[str] | None = None,
    rolling_census_summary: list[str] | None = None,
    cache_dir: Path | None = None,
) -> SceneContextPack:
    """Assemble zero-leakage context from `Store` read-only for `[block_from, block_to]`, cached by scene hash."""
    ch = store.get_chapter(novel_id, chapter)
    if ch is None:
        raise ValueError(f"Chapter {chapter} not found in store for {novel_id}")

    selected = [(b.index, b.text) for b in ch.blocks if block_from <= b.index <= block_to]
    scene_hash = compute_scene_hash(
        novel_id,
        chapter,
        scene_id,
        selected,
        previous_scene_summary=previous_scene_summary,
        reader_knowledge=reader_knowledge or (),
        author_canon_constraints=author_canon_constraints or (),
        rolling_census_summary=rolling_census_summary or (),
    )
    if cache_dir is not None:
        cache_path = cache_dir / f"{scene_id}_{scene_hash}.json"
        if cache_path.exists():
            return SceneContextPack.from_dict(json.loads(cache_path.read_text(encoding="utf-8")))

    blocks_by_index = {idx: txt for idx, txt in selected}
    tagged_lines = [f"[{idx:02d}] {txt}" for idx, txt in selected]

    # Collect mentions scoped strictly to this scene or earlier in this chapter
    mentions = [
        m for m in store.get_mentions(novel_id, chapter)
        if m.target_id and (block_from <= m.block_index <= block_to or m.block_index < block_from)
    ]
    seen_targets: dict[str, int] = {}
    for m in mentions:
        seen_targets[m.target_id] = seen_targets.get(m.target_id, 0) + (
            1 if block_from <= m.block_index <= block_to else 0
        )

    # Order targets actually mentioned inside the scene first
    ordered_tids = sorted(seen_targets.keys(), key=lambda tid: (-seen_targets[tid], tid))[:18]
    dossier_lines: list[str] = []
    for tid in ordered_tids:
        ent = store.get_self(tid)
        if ent is None or not ent.kind.is_person:
            continue
        dos = dossier_at(store, novel_id, tid, chapter)
        aliases = ", ".join(list(dict.fromkeys(a.alias for a in store.get_aliases_for(ent.kind, tid)))[:6])
        roles = "; ".join(f.value for f in dos.roles[:3])
        flat_looks = [f.value for facts in dos.appearance.values() for f in facts][:4]
        looks = "; ".join(flat_looks)
        slug = re.sub(r"[^a-z0-9]+", "_", ent.canonical_label.lower()).strip("_") or tid
        bits = [f"{slug} ({ent.canonical_label})"]
        if aliases:
            bits.append(f"aliases=[{aliases}]")
        if roles:
            bits.append(f"roles=[{roles}]")
        if looks:
            bits.append(f"look=[{looks}]")
        dossier_lines.append(" | ".join(bits))

    pack = SceneContextPack(
        novel_id=novel_id,
        chapter=chapter,
        scene_id=scene_id,
        block_from=block_from,
        block_to=block_to,
        blocks_by_index=blocks_by_index,
        tagged_scene_text="\n".join(tagged_lines),
        extracted_quotes=extract_scene_quotes(selected),
        previous_scene_summary=previous_scene_summary,
        candidate_dossiers=dossier_lines,
        reader_knowledge=list(reader_knowledge or []),
        author_canon_constraints=list(author_canon_constraints or []),
        rolling_census_summary=list(rolling_census_summary or []),
        scene_hash=scene_hash,
    )
    if cache_dir is not None:
        cache_dir.mkdir(parents=True, exist_ok=True)
        (cache_dir / f"{scene_id}_{scene_hash}.json").write_text(
            json.dumps(pack.to_dict(), indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
    return pack
