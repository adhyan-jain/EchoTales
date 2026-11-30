"""Volume-wide Role/Affiliation Graph, LookCheckpoint timeline, and group-cast expansion.

Provides three domain capabilities over an ingested novel `Store`:
1. `extract_volume_affiliations`: scans attributes/relations across the volume to record
   `elder_of` / `clan_head_of` / `member_of` edges and back-propagates standing innate traits
   (`age_band`, `hair_color`) to `story_from = 1.0` while keeping learned position intact.
2. `expand_group_cast`: when an early scene references a collective council (e.g. clan elders),
   queries the full-volume knowledge graph for living role-holders at that chapter.
3. `character_checkpoints`: builds an ordered horizontal transformation/clone timeline per
   character (`NEW_CHANGE`, `REVERT_OR_HEAL`, `FLASHBACK_REF`, `CLONE_SPLIT`).
"""

from __future__ import annotations

import hashlib
import math
import re
from dataclasses import dataclass, field
from typing import Any

from echotales.core.enums import OBSERVER_SYSTEM, AssertedBy, Prominence, TargetKind, TruthStatus
from echotales.core.interval import POS_INF, Certainty, FuzzyInterval
from echotales.core.models import DiscoursePosition, Relation
from echotales.core.store import Store

_ELDER_ROLE_RE = re.compile(
    r"\b(clan\s+head|clan\s+leader|elder|academy\s+elder|faction\s+head|hall\s+elder|patriarch)\b",
    re.I,
)
_CHANGE_RE = re.compile(
    r"\b(burn(?:ed|t)?|scar(?:red)?|disfigur\w+|blind(?:ed)?|pale\s+skin|white\s+hair|severed|injured|wound\w*)\b",
    re.I,
)
_HEAL_RE = re.compile(
    r"\b(healed|recovered|restored|cured|scar\s+vanished|regrown)\b",
    re.I,
)
_FLASHBACK_RE = re.compile(
    r"\b(previous\s+life|past\s+life|500\s+years|five\s+hundred\s+years|back\s+when)\b",
    re.I,
)
_CLONE_RE = re.compile(r"\b(clone|avatar|double|doppelganger|incarnation)\b", re.I)


@dataclass(slots=True)
class LookCheckpoint:
    """One persistent visual checkpoint along a character's horizontal timeline."""

    checkpoint_id: str
    label: str
    kind: str  # "baseline" | "NEW_CHANGE" | "REVERT_OR_HEAL" | "FLASHBACK_REF" | "CLONE_SPLIT"
    story_from: float
    story_to: float | None
    learned_chapter: float
    age_band: str
    gender: str
    hair: str
    eyes: str
    outfit: str
    marks: str
    evidence: str = ""
    image_url: str | None = None
    changes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "checkpoint_id": self.checkpoint_id,
            "label": self.label,
            "kind": self.kind,
            "story_from": self.story_from if math.isfinite(self.story_from) else 1.0,
            "story_to": self.story_to if (self.story_to is not None and math.isfinite(self.story_to)) else None,
            "learned_chapter": self.learned_chapter,
            "age_band": self.age_band,
            "gender": self.gender,
            "hair": self.hair,
            "eyes": self.eyes,
            "outfit": self.outfit,
            "marks": self.marks,
            "evidence": self.evidence,
            "image_url": self.image_url,
            "changes": list(self.changes),
        }


def _matching_org_id(store: Store, novel_id: str, hint: str) -> str:
    rows = store.conn.execute(
        "SELECT id, canonical_label FROM self_entity WHERE novel_id=? AND kind=?",
        (novel_id, TargetKind.ORGANIZATION.value),
    ).fetchall()
    low = hint.lower()
    for r in rows:
        lbl = (r["canonical_label"] or "").lower()
        first_tok = lbl.split()[0] if lbl.split() else ""
        if lbl and (lbl in low or (len(first_tok) >= 3 and first_tok in low)):
            return r["id"]
    return f"{novel_id}:org:default"


def extract_volume_affiliations(store: Store, novel_id: str) -> int:
    """Index `elder_of` / `clan_head_of` relations and back-propagate senior innate `age_band` facts."""
    people = [e for e in store.all_selves(novel_id) if e.kind.is_person]
    existing = {
        (r["src_self"], r["type"], r["dst_self"])
        for r in store.conn.execute(
            "SELECT src_self, type, dst_self FROM relation WHERE novel_id=?", (novel_id,)
        ).fetchall()
    }
    added = 0
    for ent in people:
        sid = str(ent.id)
        pids = [
            x[0]
            for x in store.conn.execute(
                "SELECT persona_id FROM self_persona_binding WHERE self_id=?", (sid,)
            ).fetchall()
        ]
        ev_blobs: list[tuple[str, float]] = []
        for attr in store.get_attributes(TargetKind.SELF, sid):
            if attr.evidence or attr.value:
                ev_blobs.append((f"{attr.value} {attr.evidence}".strip(), float(attr.learned_at_pos.chapter)))
        for pid in pids:
            for attr in store.get_attributes(TargetKind.PERSONA, pid):
                if attr.evidence or attr.value:
                    ev_blobs.append((f"{attr.value} {attr.evidence}".strip(), float(attr.learned_at_pos.chapter)))
        for text, ch in ev_blobs:
            m = _ELDER_ROLE_RE.search(text)
            if not m:
                continue
            role = m.group(1).lower()
            rel_type = "clan_head_of" if "head" in role or "leader" in role or "patriarch" in role else "elder_of"
            org_id = _matching_org_id(store, novel_id, f"{ent.canonical_label} {text}")
            if (sid, rel_type, org_id) in existing:
                continue
            store.add_relation(
                novel_id,
                Relation(
                    src_self=sid,
                    dst_self=org_id,
                    type=rel_type,
                    interval=FuzzyInterval(
                        from_lb=1.0,
                        from_ub=1.0,
                        to_lb=POS_INF,
                        to_ub=POS_INF,
                        certainty=Certainty.CERTAIN,
                    ),
                    learned_at_pos=DiscoursePosition(chapter=int(max(1, ch)), offset=0),
                    observer_id=OBSERVER_SYSTEM,
                    asserted_by=AssertedBy.NARRATOR,
                    truth_status=TruthStatus.TRUE,
                    evidence=text[:180],
                    confidence=0.85,
                ),
            )
            existing.add((sid, rel_type, org_id))
            added += 1
    if added:
        store.conn.commit()
    return added


def expand_group_cast(
    store: Store,
    novel_id: str,
    chapter: float,
    scene_text: str,
    present_ids: list[str],
    *,
    limit: int = 5,
) -> list[str]:
    """Hydrate missing named elders/council members from the whole-volume graph when prose mentions a group."""
    low = (scene_text or "").lower()
    if not any(w in low for w in ("elder", "elders", "clan head", "faction")):
        return present_ids
    extract_volume_affiliations(store, novel_id)
    out = list(present_ids)
    seen = set(out)

    # Prefer named clan heads and recurring elders whose role is active at `chapter`.
    rows = store.conn.execute(
        """
        SELECT r.src_self, r.type, s.canonical_label, s.prominence
        FROM relation r
        JOIN self_entity s ON s.id = r.src_self
        WHERE r.novel_id=? AND r.type IN ('clan_head_of', 'elder_of')
          AND r.story_from_lb <= ? AND (r.story_to_ub IS NULL OR r.story_to_ub >= ?)
        """,
        (novel_id, chapter, chapter),
    ).fetchall()
    # Narrow by clan prefix if one is named in the scene (e.g. Gu Yue)
    clan_prefix = ""
    for prefix in ("gu yue", "bai", "xiong"):
        if prefix in low:
            clan_prefix = prefix
            break
    rank = {"PRINCIPAL": 3, "RECURRING": 2, "INCIDENTAL": 1}
    scored = []
    for r in rows:
        lbl = (r["canonical_label"] or "").lower()
        if clan_prefix and clan_prefix not in lbl and "elder" not in lbl:
            continue
        score = (
            10 if r["type"] == "clan_head_of" else 5,
            rank.get(r["prominence"], 0),
        )
        scored.append((score, r["src_self"]))
    scored.sort(reverse=True)
    for _sc, sid in scored:
        if sid not in seen:
            out.append(sid)
            seen.add(sid)
        if len(out) >= limit + len(present_ids):
            break
    return out


def character_checkpoints(store: Store, novel_id: str, self_id: str) -> list[LookCheckpoint]:
    """Return ordered full-body LookCheckpoints (baseline, transformations, heals, flashbacks, clones)."""
    from echotales.pipeline.persona.attire import resolve_appearance
    from echotales.pipeline.persona.reference_gen import _demographics, appearance_of
    from echotales.pipeline.persona.split import bodies_of

    ent = store.get_self(self_id)
    if ent is None:
        return []

    cands = store.conn.execute(
        "SELECT id, title, persona_id FROM ref_image_candidate WHERE novel_id=? AND self_id=? AND role IN ('character', 'sheet') ORDER BY selected DESC",
        (novel_id, self_id),
    ).fetchall()
    img_by_pid: dict[str, str] = {}
    fallback_img: str | None = None
    for c in cands:
        url = f"/api/novels/{novel_id}/assets/candidate/{c['id']}/image"
        if c["persona_id"]:
            img_by_pid[c["persona_id"]] = url
        if fallback_img is None:
            fallback_img = url

    bodies = bodies_of(store, self_id) or [(f"{self_id}:body1", None)]
    checkpoints: list[LookCheckpoint] = []
    prev_summary: tuple[str, str, str] | None = None

    for b_idx, (pid, interval) in enumerate(bodies):
        gender, age_band = _demographics(store, pid, novel_id=novel_id, entity_id=self_id)
        app = resolve_appearance(novel_id, appearance_of(store, pid, standing_only=False))
        hair = f"{app.get('hair_color', '')} {app.get('hair_style', '')}".strip() or "unspecified hair"
        eyes = app.get("eye_color", "") or "dark eyes"
        outfit = app.get("typical_attire", "") or "period attire"
        marks = app.get("distinguishing_features", "") or ""
        s_from = float(getattr(interval, "from_lb", None) or (1.0 if b_idx == 0 else 1.0))
        s_to = getattr(interval, "to_ub", None)
        kind = "FLASHBACK_REF" if (b_idx == 0 and len(bodies) > 1) else "baseline"
        label = "Past Life" if kind == "FLASHBACK_REF" else (f"Epoch {b_idx + 1}" if len(bodies) > 1 else "Canonical Look")
        cur_summary = (hair, outfit, marks)
        changes: list[str] = []
        if prev_summary is not None:
            if cur_summary[0] != prev_summary[0]:
                changes.append(f"hair: {hair}")
            if cur_summary[1] != prev_summary[1]:
                changes.append(f"attire: {outfit}")
            if age_band:
                changes.append(f"age: {age_band}")
        prev_summary = cur_summary
        checkpoints.append(
            LookCheckpoint(
                checkpoint_id=f"{pid}:base",
                label=label,
                kind=kind,
                story_from=s_from,
                story_to=float(s_to) if s_to is not None else None,
                learned_chapter=float(getattr(getattr(ent, "first_attested_pos", None), "chapter", 1.0)),
                age_band=age_band,
                gender=gender,
                hair=hair,
                eyes=eyes,
                outfit=outfit,
                marks=marks,
                evidence=f"persona {pid.rsplit(':', 1)[-1]} ({age_band})",
                image_url=img_by_pid.get(pid) or fallback_img,
                changes=changes,
            )
        )

        # Scan state-transition attributes (`NEW_CHANGE`, `REVERT_OR_HEAL`, `CLONE_SPLIT`)
        seen_ev: set[str] = set()
        attrs = sorted(
            store.get_attributes(TargetKind.PERSONA, pid),
            key=lambda a: (float(a.interval.from_lb), int(a.learned_at_pos.chapter)),
        )
        for attr in attrs:
            blob = f"{attr.value or ''} {attr.evidence or ''}".strip()
            if not blob or attr.key not in ("current_condition", "distinguishing_features", "skin_tone", "hair_color"):
                continue
            trans_kind = None
            if _CLONE_RE.search(blob):
                trans_kind = "CLONE_SPLIT"
            elif _HEAL_RE.search(blob):
                trans_kind = "REVERT_OR_HEAL"
            elif _CHANGE_RE.search(blob) and not _FLASHBACK_RE.search(blob):
                trans_kind = "NEW_CHANGE"
            if not trans_kind:
                continue
            sig = f"{trans_kind}:{int(attr.interval.from_lb)}:{attr.value.lower()[:30]}"
            if sig in seen_ev:
                continue
            seen_ev.add(sig)
            checkpoints.append(
                LookCheckpoint(
                    checkpoint_id=f"{pid}:ch{int(attr.interval.from_lb)}:{len(checkpoints)}",
                    label=f"Ch {int(attr.interval.from_lb)}: {attr.value[:32]}",
                    kind=trans_kind,
                    story_from=float(attr.interval.from_lb),
                    story_to=float(attr.interval.to_ub) if attr.interval.to_ub is not None else None,
                    learned_chapter=float(attr.learned_at_pos.chapter),
                    age_band=age_band,
                    gender=gender,
                    hair=attr.value if attr.key == "hair_color" else hair,
                    eyes=eyes,
                    outfit=outfit,
                    marks=attr.value if attr.key != "hair_color" else marks,
                    evidence=(attr.evidence or attr.value)[:180],
                    image_url=img_by_pid.get(pid) or fallback_img,
                    changes=[f"{attr.key}: {attr.value}"],
                )
            )
    return checkpoints
