"""Persistent source-reviewed render clauses scoped to actors and source position."""
import hashlib
import re
from pathlib import Path
from typing import Literal

from echotales.pipeline.bible.world_style import classify_setting_scope
from pydantic import BaseModel, ConfigDict, Field


class Rule(BaseModel):
    model_config = ConfigDict(extra='forbid')
    name: str = Field(min_length=1)
    clause: str = Field(min_length=1)
    entity_id: str | None = None
    # Optional setting-scope tag prevents global outdoor rules from leaking onto indoor panels (Spec 12).
    kind: str = "fact"
    setting_scope: Literal["indoor", "outdoor"] | None = None
    first_block: int = Field(ge=0)
    last_block: int = Field(ge=0)
    disclosed_from: int = Field(ge=0)
    evidence_blocks: list[int] = Field(min_length=1)


class Contract(BaseModel):
    model_config = ConfigDict(extra='forbid')
    source_key: str = Field(min_length=1)
    reviewer: str = Field(min_length=1)
    single_frame: bool = False
    rules: list[Rule]


def plan_render_facts(board, path: Path, source_key, visible_cast=None):
    if not path.exists():
        return dict(sha256=None, panels={p.panel_id: {} for p in board.panels})
    raw = path.read_bytes()
    contract = Contract.model_validate_json(raw)
    if contract.source_key != source_key:
        raise ValueError('Render facts do not match verified source key')
    blocks = {b for panel in board.panels for b in panel.source_blocks}
    names = [r.name for r in contract.rules]
    if len(set(names)) != len(names):
        raise ValueError('Duplicate render fact name')
    for rule in contract.rules:
        if (rule.first_block > rule.last_block or max(rule.evidence_blocks) > rule.disclosed_from
                or not set(rule.evidence_blocks) <= blocks):
            raise ValueError(f'Invalid evidence scope for render fact {rule.name}')
    segments = {s.segment_id: s for s in board.segments}
    scene_blocks: dict[str, set[int]] = {}
    for panel in board.panels:
        scene_blocks.setdefault(panel.segment_id, set()).update(panel.source_blocks)
    panels = {}
    metadata = {}
    for panel in board.panels:
        seg = segments.get(panel.segment_id)
        panel_scope = classify_setting_scope(seg.place if seg else "", panel.visual)
        clauses = {}
        metadata[panel.panel_id] = {}
        if contract.single_frame and panel.shape.value != 'text_only' and not re.search(
            r'\b(montage|split.screen|diptych|triptych|multiple (?:panels|frames))\b', panel.visual.lower()
        ):
            clauses['single_frame'] = (
                'One continuous camera shot in a single unbroken rectangular image. '
                'No panel divisions, no insets, no montage, no split screen, no captions or speech balloons.'
            )
        if panel.source_blocks:
            lo, hi = min(panel.source_blocks), max(panel.source_blocks)
            actors = {m.entity_id for m in panel.cast if not m.invented}
            visible = (visible_cast or {}).get(panel.panel_id)
            if visible is not None:
                actors &= set(visible)
            for rule in contract.rules:
                if panel.withheld and rule.kind in {"setting", "wardrobe"}:
                    continue
                if (
                    rule.kind == "setting"
                    and rule.setting_scope is not None
                    and panel_scope in ("indoor", "outdoor")
                    and rule.setting_scope != panel_scope
                ):
                    continue
                # What a scene states later was already true when it opened: RI ch1 p000 dressed Fang Yuan in clean
                # cream because block 5 names the torn green robes he wears from block 0. Look ahead only inside the
                # scene that discloses the fact; a reveal is kept back by its first_block or a withheld panel.
                known = lo >= rule.disclosed_from or rule.disclosed_from in scene_blocks[panel.segment_id]
                if (known and lo >= rule.first_block and hi <= rule.last_block
                        and (rule.entity_id is None or (rule.entity_id in actors and not panel.withheld))):
                    key = 'reviewed_'+rule.name
                    clauses[key] = rule.clause
                    metadata[panel.panel_id][key] = rule.model_dump(include={'clause', 'kind', 'setting_scope', 'entity_id'})
        panels[panel.panel_id] = clauses
    return dict(sha256=hashlib.sha256(raw).hexdigest(), reviewer=contract.reviewer, panels=panels, metadata=metadata)
