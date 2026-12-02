"""Volume-level cast census aggregated strictly from validated `SceneBreakdown` outputs."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from typing import Literal

from echotales.pipeline.knowledge.breakdown.schema import (
    EvidenceSpan,
    SceneBreakdown,
)
from pydantic import BaseModel, Field

_TIER_ORDER = {"A": 0, "B": 1, "C": 2, "crowd": 3}

_ROLE_BUCKET_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("elder", ("elder",)),
    ("accuser", ("accuser", "prosecutor", "denouncer")),
    ("warlord", ("warlord", "warrior", "commander", "enforcer", "guard")),
    ("student", ("student", "disciple", "youth")),
    ("writer", ("writer", "author", "scribe")),
    ("bystander", ("spectator", "bystander", "commentator", "witness", "debater", "observer", "crowd", "whisperer")),
    ("official", ("warden", "head", "master", "leader", "mentor")),
)


class EpochSnapshot(BaseModel):
    """Appearance and scene footprint for one body/age epoch of a named character."""

    epoch: str
    scene_ids: list[str] = Field(default_factory=list)
    chapters: list[float] = Field(default_factory=list)
    physical_scene_ids: list[str] = Field(default_factory=list)
    appearance_cues: list[str] = Field(default_factory=list)
    sample_evidence: list[EvidenceSpan] = Field(default_factory=list)


class CastRosterEntry(BaseModel):
    """Volume-level summary for one canonical named character."""

    entity_id: str
    canonical_label: str
    aliases_or_labels: list[str] = Field(default_factory=list)
    tier: Literal["A", "B", "C", "crowd"]
    epochs: list[EpochSnapshot] = Field(default_factory=list)
    scene_ids: list[str] = Field(default_factory=list)
    physical_scene_ids: list[str] = Field(default_factory=list)
    chapters: list[float] = Field(default_factory=list)
    scene_count: int = 0
    utterance_count: int = 0
    genders_observed: dict[str, int] = Field(default_factory=dict)
    roles_in_scenes: list[str] = Field(default_factory=list)
    appearance_cues: list[str] = Field(default_factory=list)
    canon_constraints: list[str] = Field(default_factory=list)


class GroupRosterEntry(BaseModel):
    """Volume-level aggregation for a recurring collective group or faction."""

    group_id: str
    canonical_label: str
    scene_ids: list[str] = Field(default_factory=list)
    chapters: list[float] = Field(default_factory=list)
    size_bounds_observed: list[str] = Field(default_factory=list)
    factions: list[str] = Field(default_factory=list)
    moods: list[str] = Field(default_factory=list)
    attire_cues: list[str] = Field(default_factory=list)
    tier: Literal["crowd"] = "crowd"


class UnnamedSlotCluster(BaseModel):
    """Recurring unnamed speaker archetype grouped by `(member_of, gender, role)`."""

    cluster_id: str
    member_of: str | None = None
    gender: Literal["male", "female", "unknown"] = "unknown"
    role_key: str
    tier: Literal["B", "C", "crowd"] = "crowd"
    slot_count: int = 0
    scene_ids: list[str] = Field(default_factory=list)
    utterance_count: int = 0
    sample_cues: list[str] = Field(default_factory=list)
    sample_slot_ids: list[str] = Field(default_factory=list)


class VolumeCensus(BaseModel):
    """Aggregated read-only cast and constraint roster across a sequence of `SceneBreakdown`s."""

    novel_id: str
    scene_count: int
    chapters: list[float] = Field(default_factory=list)
    scene_ids: list[str] = Field(default_factory=list)
    total_utterances: int = 0
    named_cast: list[CastRosterEntry] = Field(default_factory=list)
    groups: list[GroupRosterEntry] = Field(default_factory=list)
    unnamed_clusters: list[UnnamedSlotCluster] = Field(default_factory=list)
    object_constraints: list[str] = Field(default_factory=list)
    review_flag_count: int = 0

    def get_character(self, entity_id: str) -> CastRosterEntry | None:
        """Look up a canonical named cast entry by entity_id."""
        for entry in self.named_cast:
            if entry.entity_id == entity_id:
                return entry
        return None

    def tier_counts(self) -> dict[str, int]:
        """Count named cast + unnamed clusters per casting tier (`A`, `B`, `C`, `crowd`)."""
        counts = Counter(entry.tier for entry in self.named_cast)
        for cluster in self.unnamed_clusters:
            counts[cluster.tier] += 1
        counts["crowd"] += len(self.groups)
        return {tier: counts[tier] for tier in ("A", "B", "C", "crowd")}

    def to_markdown(self) -> str:
        """Render a concise human-readable markdown census summary."""
        lines = [
            f"# Volume Cast Census (`{self.novel_id}`)",
            "",
            f"- **Scenes**: {self.scene_count} across chapters {self.chapters}",
            f"- **Total Utterances**: {self.total_utterances}",
            f"- **Tier Breakdown**: {self.tier_counts()}",
            f"- **Open Review Flags**: {self.review_flag_count}",
            "",
            "## Named Cast",
            "",
            "| Tier | Entity ID | Label | Scenes (Physical) | Utterances | Epochs | Cues |",
            "|---|---|---|---:|---:|---|---|",
        ]
        for c in self.named_cast:
            epochs_str = ", ".join(ep.epoch for ep in c.epochs) or "default"
            cues_str = "; ".join(c.appearance_cues[:4]) or "-"
            lines.append(
                f"| {c.tier} | `{c.entity_id}` | {c.canonical_label} | "
                f"{c.scene_count} ({len(c.physical_scene_ids)}) | {c.utterance_count} | "
                f"{epochs_str} | {cues_str} |"
            )
        if self.unnamed_clusters:
            lines.extend([
                "",
                "## Unnamed Speaker Clusters",
                "",
                "| Tier | Cluster ID | Member Of | Gender | Scenes | Slots | Utterances | Sample Cues |",
                "|---|---|---|---|---:|---:|---:|---|",
            ])
            for cl in self.unnamed_clusters:
                lines.append(
                    f"| {cl.tier} | `{cl.cluster_id}` | `{cl.member_of or '-'}` | "
                    f"{cl.gender} | {len(cl.scene_ids)} | {cl.slot_count} | "
                    f"{cl.utterance_count} | {'; '.join(cl.sample_cues[:3]) or '-'} |"
                )
        return "\n".join(lines) + "\n"


def _append_unique(target: list[str], value: str) -> None:
    cleaned = value.strip()
    if cleaned and cleaned not in target:
        target.append(cleaned)


def _append_unique_float(target: list[float], value: float) -> None:
    if value not in target:
        target.append(value)


def _norm_key(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", text.lower()))


def _classify_role_bucket(label: str, slot_id: str) -> str:
    hay = f"{label} {slot_id}".lower()
    for bucket, keywords in _ROLE_BUCKET_KEYWORDS:
        if any(kw in hay for kw in keywords):
            return bucket
    cleaned = re.sub(r"\b(?:slot|speaker|member|block|of|the|in|at|with|\d+)\b", " ", _norm_key(label))
    tokens = [tok for tok in cleaned.split() if len(tok) >= 3]
    return tokens[0] if tokens else "speaker"


def _assign_named_tier(
    *,
    total_scenes: int,
    physical_scene_count: int,
    utterance_count: int,
    cue_count: int,
) -> Literal["A", "B", "C", "crowd"]:
    if total_scenes >= 3:
        lead_scene_thresh = max(3, round(0.4 * total_scenes))
        if (physical_scene_count >= lead_scene_thresh and utterance_count >= 5) or utterance_count >= 20:
            return "A"
        if physical_scene_count >= 2 or utterance_count >= 4 or (physical_scene_count >= 1 and cue_count >= 2):
            return "B"
        return "C"
    if utterance_count >= 8 and physical_scene_count >= 1:
        return "A"
    if utterance_count >= 2 or (physical_scene_count >= 1 and cue_count >= 2):
        return "B"
    return "C"


def load_breakdowns_from_dir(directory: Path) -> list[SceneBreakdown]:
    """Load all serialized `SceneBreakdown` JSON files from a directory in deterministic order."""
    items: list[SceneBreakdown] = []
    for path in sorted(directory.glob("*.json")):
        if path.name.startswith("bakeoff_"):
            continue
        items.append(SceneBreakdown.model_validate_json(path.read_text(encoding="utf-8")))
    return items


def build_volume_census(
    breakdowns: Sequence[SceneBreakdown],
    *,
    novel_id: str | None = None,
) -> VolumeCensus:
    """Aggregate a sequence of `SceneBreakdown` objects into a read-only `VolumeCensus`."""
    selected = [bd for bd in breakdowns if novel_id is None or bd.novel_id == novel_id]
    ordered = sorted(selected, key=lambda b: (b.novel_id, b.chapter, b.block_from, b.scene_id))
    if not ordered:
        return VolumeCensus(novel_id=novel_id or "unknown", scene_count=0)

    resolved_novel = novel_id or (
        ordered[0].novel_id if len({b.novel_id for b in ordered}) == 1 else "mixed"
    )

    chapters: list[float] = []
    scene_ids: list[str] = []
    total_utterances = 0
    review_flag_count = 0
    object_constraints: list[str] = []

    named_acc: dict[str, dict] = {}
    label_to_entity: dict[str, str] = {}
    group_acc: dict[str, dict] = {}
    slot_acc: dict[str, dict] = {}

    for bd in ordered:
        _append_unique_float(chapters, bd.chapter)
        _append_unique(scene_ids, bd.scene_id)
        review_flag_count += len(bd.review_flags)

        # Build scene-local alias lookup from declared named participants
        scene_id_map: dict[str, str] = {}
        for p in bd.participants.named:
            norm_lbl = _norm_key(p.label)
            canon_id = label_to_entity.get(norm_lbl, p.entity_id)
            if canon_id not in named_acc and p.entity_id in named_acc:
                canon_id = p.entity_id
            scene_id_map[p.entity_id] = canon_id
            if norm_lbl:
                label_to_entity.setdefault(norm_lbl, canon_id)

            bucket = named_acc.setdefault(canon_id, {
                "entity_id": canon_id,
                "labels": Counter(),
                "all_labels": [],
                "scene_ids": [],
                "physical_scene_ids": [],
                "chapters": [],
                "utterance_count": 0,
                "genders": Counter(),
                "roles": [],
                "cues": [],
                "present_cues": [],
                "canon_constraints": [],
                "epochs": {},
            })
            bucket["labels"][p.label] += 1
            _append_unique(bucket["all_labels"], p.label)
            _append_unique(bucket["scene_ids"], bd.scene_id)
            _append_unique_float(bucket["chapters"], bd.chapter)
            if not p.referenced_only:
                _append_unique(bucket["physical_scene_ids"], bd.scene_id)
            _append_unique(bucket["roles"], p.role_in_scene)
            ep_key = p.epoch.strip() or "default"
            is_past_layer = bd.narrative_layer in ("past", "memory", "dream") or any(
                tok in ep_key.lower() for tok in ("past", "flashback", "memory", "500", "reborn", "body1")
            )
            for cue in p.appearance_cues:
                _append_unique(bucket["cues"], cue)
                if not is_past_layer:
                    _append_unique(bucket["present_cues"], cue)
            ep = bucket["epochs"].setdefault(ep_key, {
                "scene_ids": [],
                "chapters": [],
                "physical_scene_ids": [],
                "appearance_cues": [],
                "sample_evidence": [],
            })
            _append_unique(ep["scene_ids"], bd.scene_id)
            _append_unique_float(ep["chapters"], bd.chapter)
            if not p.referenced_only:
                _append_unique(ep["physical_scene_ids"], bd.scene_id)
            for cue in p.appearance_cues:
                _append_unique(ep["appearance_cues"], cue)
            if len(ep["sample_evidence"]) < 3:
                ep["sample_evidence"].append(p.evidence)

        # Aggregate collective groups in scene
        scene_group_canonical: dict[str, str] = {}
        for g in bd.participants.groups:
            g_canon = _norm_key(g.group_id).replace(" ", "_") or g.group_id
            scene_group_canonical[g.group_id] = g_canon
            gb = group_acc.setdefault(g_canon, {
                "group_id": g_canon,
                "labels": Counter(),
                "scene_ids": [],
                "chapters": [],
                "sizes": [],
                "factions": [],
                "moods": [],
                "attire": [],
            })
            gb["labels"][g.label] += 1
            _append_unique(gb["scene_ids"], bd.scene_id)
            _append_unique_float(gb["chapters"], bd.chapter)
            if g.size_text and g.size_text != "unspecified":
                _append_unique(gb["sizes"], g.size_text)
            elif g.size_min is not None:
                bound = f"{g.size_min}-{g.size_max}" if g.size_max else f">={g.size_min}"
                _append_unique(gb["sizes"], bound)
            for f_item in g.factions:
                _append_unique(gb["factions"], f_item)
            for mood in g.moods:
                _append_unique(gb["moods"], mood)
            for att in g.attire_cues:
                _append_unique(gb["attire"], att)

        # Utterance tallies for named cast and unnamed speaker slots
        slot_utt_counts: Counter[str] = Counter()
        for u in bd.utterances:
            total_utterances += 1
            canon_spk = scene_id_map.get(u.speaker_ref, u.speaker_ref)
            if canon_spk in named_acc:
                named_acc[canon_spk]["utterance_count"] += 1
                if u.gender != "unknown":
                    named_acc[canon_spk]["genders"][u.gender] += 1
            else:
                slot_utt_counts[u.speaker_ref] += 1

        # Aggregate unnamed speaker slots by (member_of, gender, role_bucket)
        for sl in bd.participants.speaker_slots:
            role_key = _classify_role_bucket(sl.label, sl.slot_id)
            norm_member = scene_group_canonical.get(sl.member_of, sl.member_of) if sl.member_of else None
            c_id = f"{norm_member or 'unaffiliated'}__{sl.gender}__{role_key}"
            sb = slot_acc.setdefault(c_id, {
                "cluster_id": c_id,
                "member_of": norm_member,
                "gender": sl.gender,
                "role_key": role_key,
                "slot_keys": set(),
                "scene_ids": [],
                "utterance_count": 0,
                "sample_cues": [],
                "sample_slot_ids": [],
            })
            sb["slot_keys"].add((bd.scene_id, sl.slot_id))
            _append_unique(sb["scene_ids"], bd.scene_id)
            sb["utterance_count"] += slot_utt_counts[sl.slot_id]
            if sl.distinguishing_cue:
                _append_unique(sb["sample_cues"], sl.distinguishing_cue)
            elif sl.label:
                _append_unique(sb["sample_cues"], sl.label)
            if len(sb["sample_slot_ids"]) < 5:
                _append_unique(sb["sample_slot_ids"], f"{bd.scene_id}:{sl.slot_id}")

        # Collect later-canon constraints per object + attach to holding named participant when clear
        for obj in bd.object_states:
            for constraint in obj.later_canon_constraints:
                _append_unique(object_constraints, constraint)
                holder_key = scene_id_map.get(obj.holder_or_location, obj.holder_or_location)
                if holder_key in named_acc:
                    _append_unique(named_acc[holder_key]["canon_constraints"], constraint)

    total_scenes = len(scene_ids)
    named_cast: list[CastRosterEntry] = []
    for canon_id, b in named_acc.items():
        canonical_label = b["labels"].most_common(1)[0][0]
        tier = _assign_named_tier(
            total_scenes=total_scenes,
            physical_scene_count=len(b["physical_scene_ids"]),
            utterance_count=b["utterance_count"],
            cue_count=len(b["cues"]),
        )
        epochs = [
            EpochSnapshot(
                epoch=ep_name,
                scene_ids=ep_data["scene_ids"],
                chapters=ep_data["chapters"],
                physical_scene_ids=ep_data["physical_scene_ids"],
                appearance_cues=ep_data["appearance_cues"],
                sample_evidence=ep_data["sample_evidence"],
            )
            for ep_name, ep_data in b["epochs"].items()
        ]
        named_cast.append(CastRosterEntry(
            entity_id=canon_id,
            canonical_label=canonical_label,
            aliases_or_labels=b["all_labels"],
            tier=tier,
            epochs=epochs,
            scene_ids=b["scene_ids"],
            physical_scene_ids=b["physical_scene_ids"],
            chapters=b["chapters"],
            scene_count=len(b["scene_ids"]),
            utterance_count=b["utterance_count"],
            genders_observed=dict(b["genders"]),
            roles_in_scenes=b["roles"],
            appearance_cues=b["present_cues"] or b["cues"],
            canon_constraints=b["canon_constraints"],
        ))
    named_cast.sort(key=lambda c: (_TIER_ORDER[c.tier], -c.scene_count, -c.utterance_count, c.entity_id))

    groups_out: list[GroupRosterEntry] = []
    for gid, gb in group_acc.items():
        groups_out.append(GroupRosterEntry(
            group_id=gid,
            canonical_label=gb["labels"].most_common(1)[0][0],
            scene_ids=gb["scene_ids"],
            chapters=gb["chapters"],
            size_bounds_observed=gb["sizes"],
            factions=gb["factions"],
            moods=gb["moods"],
            attire_cues=gb["attire"],
        ))
    groups_out.sort(key=lambda g: (-len(g.scene_ids), g.group_id))

    clusters_out: list[UnnamedSlotCluster] = []
    for cid, sb in slot_acc.items():
        sc = len(sb["scene_ids"])
        uc = sb["utterance_count"]
        cl_tier: Literal["B", "C", "crowd"] = "B" if sc >= 3 else ("C" if sc >= 2 or uc >= 3 else "crowd")
        clusters_out.append(UnnamedSlotCluster(
            cluster_id=cid,
            member_of=sb["member_of"],
            gender=sb["gender"],
            role_key=sb["role_key"],
            tier=cl_tier,
            slot_count=len(sb["slot_keys"]),
            scene_ids=sb["scene_ids"],
            utterance_count=uc,
            sample_cues=sb["sample_cues"],
            sample_slot_ids=sb["sample_slot_ids"],
        ))
    clusters_out.sort(key=lambda cl: (_TIER_ORDER[cl.tier], -cl.utterance_count, -len(cl.scene_ids), cl.cluster_id))

    return VolumeCensus(
        novel_id=resolved_novel,
        scene_count=total_scenes,
        chapters=chapters,
        scene_ids=scene_ids,
        total_utterances=total_utterances,
        named_cast=named_cast,
        groups=groups_out,
        unnamed_clusters=clusters_out,
        object_constraints=object_constraints,
        review_flag_count=review_flag_count,
    )
