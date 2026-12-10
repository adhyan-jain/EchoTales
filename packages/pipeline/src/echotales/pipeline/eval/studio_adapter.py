"""Read-only adapter from the RI Annotation Studio workspace to evaluation inputs.

Why it exists (HANDOFF coref-recovery audit of the Studio export): the Studio exports a
`GoldMention` JSONL in which category, unresolved, possessor, speaker and vocative flags are
squashed into the free-text `note`, the sidecar files (events, cannot_link, claims, probes,
characters) have no consumer, and an unresolved mention exports an empty identity that is
indistinguishable from "not annotated". The workspace JSON (`<novel>-workspace.json`) keeps the
structure, so this module reads that and treats the exported JSONL only as a fallback.

Contract:
  - Never writes into the Studio output directory and never edits, fills in or infers a label.
    Everything derived goes to an explicit `--out` directory (default `data/scratch/`).
  - Unknown identities get stable ids that depend only on the annotator's own label, never on
    row order, so ids survive re-saves and added annotations:
      * speaker label "Unknown2"      -> `unk:<novel>:unknown2`
      * `provisional_*` tag in `note`  -> `unk:<novel>:<tag>`
      * unresolved with neither        -> `unk:<novel>:m:<studio mention id>` (a singleton: no
        coreference between two unlabelled unknowns is ever claimed)
  - A retrospective reveal (events of type IDENTITY_REVEAL / NAME_CHANGE / FALSE_IDENTITY_EXPOSED
    whose `persona` names an unknown id or provisional tag and whose `self_identity` names a real
    identity) resolves that unknown from `learned_chapter` onward. Two views are produced:
    `as_of` (reader knowledge: revealed only once learned) and `final` (retrospective).
  - Backward compatible: missing schema_version is read as 1 with a warning; unknown future
    versions are an error; the legacy JSONL-only layout is parsed from its note tags.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from echotales.core.enums import AliasType, Attitude, DesignationType, FrameType

from .annotation_records import (
    MACHINE_STATUSES,
    STATUS_INDEPENDENT,
    migrate_workspace,
    require_human,
    workspace_v1_path,
    workspace_v2_path,
)

SUPPORTED_SCHEMA = {1, 2}
CATEGORIES = {"proper", "title", "relational", "vocative", "pronoun", "nominal", ""}
KINDS = {"character", "location", "organization", "item", "not_an_entity"}
REVEAL_EVENTS = {"IDENTITY_REVEAL", "NAME_CHANGE", "FALSE_IDENTITY_EXPOSED"}
PROBE_TYPES_REQUIRED = ("probe_type", "query_chapter", "observer", "question", "gold_answer")
#: Same recommended split the Studio shows the annotator (`annotation_studio/server.py`), so the
#: dev/test partition is the owner's stated one, fixed up front and independent of annotation order.
RI_SPLIT = {
    "dev": [1, 6, 9, 12, 25],
    "test": [15, 35, 55, 78, 93, 115, 140, 162, 180, 197],
}

#: Phase N (R056): six OPTIONAL challenge layers. Each key is absent in every workspace written before
#: they existed, which reads as zero gold for that layer, never an error and never an inferred label. The
#: schema_version stays 1 because the change is purely additive. `required` fields must be non-empty on every row;
#: `enums` constrain a field to the repo's own vocabularies so annotations map onto stored rows without translation.
CHALLENGE_LAYERS: dict[str, dict[str, Any]] = {
    "challenge_frames": {
        "required": ("id", "chapter", "offset", "frame_type"),
        "enums": {"frame_type": {f.value for f in FrameType}},
    },
    "challenge_participants": {
        "required": ("id", "chapter", "event_id", "participants"),
        "enums": {},
    },
    "challenge_designations": {
        "required": ("id", "chapter", "offset", "surface", "designation_type"),
        "enums": {"designation_type": {d.value for d in DesignationType}},
    },
    "challenge_claim_sources": {
        "required": ("id", "chapter", "claim_id", "source", "frame_type"),
        "enums": {"frame_type": {f.value for f in FrameType}},
    },
    "challenge_observer_knowledge": {
        "required": ("id", "chapter", "observer", "proposition", "attitude"),
        "enums": {"attitude": {a.value for a in Attitude}},
    },
    "challenge_temporal_state": {
        "required": ("id", "subject", "key", "value", "valid_from_chapter"),
        "enums": {},
    },
}
_TAG = re.compile(r"\[(cat|unresolved|possessor|speaker|vocative):([^\]]*)\]")
_PROVISIONAL = re.compile(r"\b(provisional_[a-z0-9_]+)\b", re.I)


def slug(label: str) -> str:
    return re.sub(r"[^a-z0-9_]+", "", label.casefold().replace(" ", ""))


def unknown_id(novel_id: str, label: str) -> str:
    return f"unk:{novel_id}:{slug(label)}"


def split_of(chapter: float) -> str:
    """`dev` / `test` from the owner's fixed list; any other chapter is `unassigned`, never test."""
    ch = int(chapter)
    for name, chapters in RI_SPLIT.items():
        if ch in chapters:
            return name
    return "unassigned"


@dataclass(slots=True)
class StudioMention:
    id: str
    chapter: float
    offset: int
    surface: str
    category: str = ""
    kind: str = "character"
    alias_type: str = "RIGID_NAME"
    is_address: bool = False
    is_unresolved: bool = False
    identity: str = ""
    possessor: str = ""
    speaker: str = ""
    note: str = ""
    #: human_independent (typed from scratch) or human_verified (machine draft a person adjudicated).
    status: str = STATUS_INDEPENDENT

    @property
    def key(self) -> tuple[float, int]:
        return (self.chapter, self.offset)


@dataclass(slots=True)
class Workspace:
    novel_id: str
    schema_version: int
    annotator: str
    mentions: list[StudioMention]
    characters: list[dict[str, Any]]
    cannot_link: list[dict[str, Any]]
    offices: list[dict[str, Any]]
    events: list[dict[str, Any]]
    claims: list[dict[str, Any]]
    probes: list[dict[str, Any]]
    source: str = "workspace"
    warnings: list[str] = field(default_factory=list)
    #: layer name -> rows; empty for any workspace that predates Phase N (backward compatible default).
    challenge: dict[str, list[dict[str, Any]]] = field(default_factory=dict)


def parse_note_tags(note: str) -> dict[str, str]:
    """Legacy export: recover the flags the old exporter squashed into `note`."""
    tags = {k: v for k, v in _TAG.findall(note or "")}
    return {
        "category": tags.get("cat", ""),
        "is_unresolved": tags.get("unresolved", "") == "true",
        "possessor": tags.get("possessor", ""),
        "speaker": tags.get("speaker", ""),
        "is_address": tags.get("vocative", "") == "true",
        "note": _TAG.sub("", note or "").strip(),
    }


def _mention(row: dict[str, Any], idx: int) -> StudioMention:
    return StudioMention(
        id=str(row.get("id") or f"legacy_{idx}"),
        chapter=float(row["chapter"]),
        offset=int(row["offset"]),
        surface=str(row.get("surface", "")),
        category=str(row.get("mention_category", row.get("category", ""))),
        kind=str(row.get("kind", "character")),
        alias_type=str(row.get("alias_type", "RIGID_NAME")),
        is_address=bool(row.get("is_address", False)),
        is_unresolved=bool(row.get("is_unresolved", False)),
        identity=str(row.get("identity", "")).strip(),
        possessor=str(row.get("possessor", "")).strip(),
        speaker=str(row.get("speaker", "")).strip(),
        note=str(row.get("note", "")),
        status=str(row.get("status", STATUS_INDEPENDENT)),
    )


def load_workspace(directory: Path | str, novel_id: str) -> Workspace:
    d = Path(directory)
    # The v2 file (saved beside an untouched v1 file) wins; v1 is migrated in memory only.
    ws_path = workspace_v2_path(d, novel_id)
    if not ws_path.exists():
        ws_path = workspace_v1_path(d, novel_id)
    warnings: list[str] = []
    if ws_path.exists():
        data = json.loads(ws_path.read_text(encoding="utf-8"))
        version = data.get("schema_version")
        data = {**migrate_workspace(data), "schema_version": version}
        if version is None:
            warnings.append("workspace has no schema_version; read as 1")
            version = 1
        return Workspace(
            novel_id=str(data.get("novel_id", novel_id)),
            schema_version=int(version),
            annotator=str(data.get("annotator", "")),
            mentions=[_mention(r, i) for i, r in enumerate(data.get("mentions", []))],
            characters=list(data.get("characters", [])),
            cannot_link=list(data.get("cannot_link", [])),
            offices=list(data.get("offices", [])),
            events=list(data.get("events", [])),
            claims=list(data.get("claims", [])),
            probes=list(data.get("probes", [])),
            warnings=warnings,
            challenge={k: list(data.get(k) or []) for k in CHALLENGE_LAYERS if data.get(k)},
        )
    # Legacy layout: only the exported JSONLs exist.
    def jl(name: str) -> list[dict[str, Any]]:
        p = d / f"{novel_id}-{name}.jsonl"
        if not p.exists():
            return []
        return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]

    rows = []
    for i, r in enumerate(jl("mentions")):
        tags = parse_note_tags(str(r.get("note", "")))
        rows.append(
            _mention(
                {
                    "id": f"legacy_{i}",
                    "chapter": r["chapter"],
                    "offset": r["offset"],
                    "surface": r.get("surface", ""),
                    "kind": r.get("kind", "character"),
                    "alias_type": r.get("alias_type", "RIGID_NAME"),
                    "identity": r.get("identity", ""),
                    **tags,
                },
                i,
            )
        )
    warnings.append("no workspace JSON; parsed legacy JSONL note tags")
    return Workspace(
        novel_id=novel_id,
        schema_version=1,
        annotator=str((jl("characters") or [{}])[0].get("confirmed_by", "")),
        mentions=rows,
        characters=jl("characters"),
        cannot_link=jl("cannot-link"),
        offices=jl("offices"),
        events=jl("events"),
        claims=jl("claims"),
        probes=jl("probes"),
        source="legacy_jsonl",
        warnings=warnings,
    )


# ---- identity resolution ---------------------------------------------------------------------


def mention_unknown_id(ws: Workspace, m: StudioMention) -> str | None:
    """Stable id of the unknown entity this mention denotes, or None when it is a known identity."""
    if m.identity and not m.is_unresolved:
        return None
    prov = _PROVISIONAL.search(m.note)
    if prov:
        return unknown_id(ws.novel_id, prov.group(1))
    if m.is_unresolved:
        return f"unk:{ws.novel_id}:m:{slug(m.id)}"
    return None


def reveal_map(ws: Workspace) -> dict[str, tuple[str, float]]:
    """unknown id -> (real identity, learned_chapter), from reveal events only."""
    out: dict[str, tuple[str, float]] = {}
    for ev in ws.events:
        if str(ev.get("event_type")) not in REVEAL_EVENTS:
            continue
        persona = str(ev.get("persona", "")).strip()
        real = str(ev.get("self_identity", "")).strip()
        if not persona or not real:
            continue
        uid_ = persona if persona.startswith("unk:") else unknown_id(ws.novel_id, persona)
        learned = float(ev.get("learned_chapter", ev.get("story_chapter", 0)))
        prior = out.get(uid_)
        if prior is None or learned < prior[1]:
            out[uid_] = (real, learned)
    return out


def identity_view(ws: Workspace, view: str = "final", as_of: float | None = None) -> list[dict]:
    """Per-mention identity assignment. `view`: final (retrospective) or as_of (reader at `as_of`)."""
    reveals = reveal_map(ws)
    rows = []
    for m in ws.mentions:
        unk = mention_unknown_id(ws, m)
        status, identity = "known", m.identity
        if m.kind == "not_an_entity":
            status, identity = "not_an_entity", ""
        elif unk is not None:
            identity, status = unk, "unknown"
            rev = reveals.get(unk)
            if rev and (view == "final" or (as_of is not None and rev[1] <= as_of)):
                identity, status = rev[0], "revealed"
        elif not m.identity:
            status = "unlabelled"
        rows.append(
            {
                "id": m.id,
                "chapter": m.chapter,
                "offset": m.offset,
                "surface": m.surface,
                "category": m.category,
                "identity": identity,
                "status": status,
                "unknown_id": unk,
                "possessor": m.possessor,
                "speaker": m.speaker,
                "is_address": m.is_address,
                "split": split_of(m.chapter),
            }
        )
    return rows


# ---- validation ------------------------------------------------------------------------------


@dataclass(slots=True)
class Issue:
    severity: str  # error | warning | info
    check: str
    detail: str


def validate(ws: Workspace, story_text: dict[float, str] | None = None) -> list[Issue]:
    out: list[Issue] = []

    def add(sev: str, check: str, detail: str) -> None:
        out.append(Issue(sev, check, detail))

    for w in ws.warnings:
        add("warning", "schema", w)
    if ws.schema_version not in SUPPORTED_SCHEMA:
        add("error", "schema", f"unsupported schema_version {ws.schema_version}")
    names = {str(c.get("name", "")).casefold() for c in ws.characters}
    for c in ws.characters:
        names |= {str(a).casefold() for a in c.get("aliases", [])}
    keys: Counter[tuple[float, int]] = Counter(m.key for m in ws.mentions)
    for k, n in keys.items():
        if n > 1:
            add("error", "duplicate_key", f"{n} mentions at chapter {k[0]} offset {k[1]}")
    valid_alias = {a.value for a in AliasType}
    for m in ws.mentions:
        where = f"{m.id} (ch{m.chapter:g}@{m.offset})"
        if m.category not in CATEGORIES:
            add("error", "category", f"{where}: unknown category {m.category!r}")
        if m.kind not in KINDS:
            add("error", "kind", f"{where}: unknown kind {m.kind!r}")
        if m.alias_type not in valid_alias:
            add("error", "alias_type", f"{where}: unknown alias_type {m.alias_type!r}")
        if m.is_unresolved and m.identity:
            add("error", "unresolved_with_identity", f"{where}: unresolved yet identity={m.identity!r}")
        if m.kind == "character" and not m.is_unresolved and not m.identity and m.category != "pronoun":
            add("warning", "no_identity", f"{where}: character mention without identity")
        if m.identity and names and m.identity.casefold() not in names:
            add("warning", "identity_not_in_characters", f"{where}: {m.identity!r}")
        if m.category == "relational" and not m.possessor:
            add("warning", "relational_no_possessor", where)
        if story_text is not None and m.chapter in story_text:
            t = story_text[m.chapter]
            if t[m.offset : m.offset + len(m.surface)] != m.surface:
                add("error", "offset_surface", f"{where}: text at offset is not {m.surface!r}")
    for r in (*ws.cannot_link,):
        for side in ("entity_a", "entity_b"):
            if not str(r.get(side, "")).strip():
                add("error", "cannot_link", f"{r.get('id')}: empty {side}")
    for ev in ws.events:
        if not ev.get("self_identity"):
            add("error", "event", f"{ev.get('id')}: missing self_identity")
        if float(ev.get("learned_chapter", 0)) < float(ev.get("story_chapter", 0)) and str(
            ev.get("event_type")
        ) in REVEAL_EVENTS:
            add("info", "event", f"{ev.get('id')}: reader learns before story chapter (flash-forward?)")
    for p in ws.probes:
        miss = [k for k in PROBE_TYPES_REQUIRED if p.get(k) in (None, "")]
        if miss:
            add("error", "probe", f"{p.get('id')}: missing {miss}")
    for c in ws.claims:
        if not c.get("subject") or not c.get("key"):
            add("error", "claim", f"{c.get('id')}: missing subject/key")
    for layer, spec in CHALLENGE_LAYERS.items():
        seen: Counter[str] = Counter()
        for r in ws.challenge.get(layer, []):
            rid = str(r.get("id", ""))
            seen[rid] += 1
            miss = [k for k in spec["required"] if r.get(k) in (None, "", [])]
            if miss:
                add("error", layer, f"{rid or '?'}: missing {miss}")
            for fld, allowed in spec["enums"].items():
                if r.get(fld) not in (None, "") and r.get(fld) not in allowed:
                    add("error", layer, f"{rid}: {fld}={r.get(fld)!r} not in the repo vocabulary")
            if "participants" in spec["required"] and not isinstance(r.get("participants", []), list):
                add("error", layer, f"{rid}: participants must be a list")
        for rid, n in seen.items():
            if n > 1:
                add("error", layer, f"duplicate id {rid!r} x{n}")
    reveals = reveal_map(ws)
    used = {mention_unknown_id(ws, m) for m in ws.mentions} - {None}
    for uid_ in reveals:
        if uid_ not in used:
            add("warning", "reveal_target", f"reveal names {uid_} but no mention uses it")
    return out


def layer_counts(ws: Workspace) -> dict[str, int]:
    """Gold rows per challenge layer (0 for an absent layer), the number the eval entrypoint gates on."""
    return {
        k: sum(1 for r in ws.challenge.get(k, []) if r.get("status") not in MACHINE_STATUSES)
        for k in CHALLENGE_LAYERS
    }


#: Below this a per-layer score is noise, so the eval entrypoint refuses rather than reports a number
#: (R056 caps the sheet at 250-400 items across six layers; ~25 per layer is the floor for a rate with a usable CI).
MIN_GOLD_PER_LAYER = 25


class InsufficientGold(RuntimeError):
    """Raised by `require_gold`; carries the layers that fell short."""


def require_gold(
    ws: Workspace, layers: list[str] | None = None, minimum: int = MIN_GOLD_PER_LAYER
) -> dict[str, int]:
    counts = layer_counts(ws)
    want = layers or list(CHALLENGE_LAYERS)
    unknown = [k for k in want if k not in CHALLENGE_LAYERS]
    if unknown:
        raise ValueError(f"unknown challenge layers {unknown}")
    short = {k: counts[k] for k in want if counts[k] < minimum}
    if short:
        raise InsufficientGold(f"refusing to score: gold below {minimum} per layer: {short}")
    return {k: counts[k] for k in want}


def version_of(ws: Workspace) -> dict[str, Any]:
    """Content version: stable under re-saves (excludes `updated_at`), changes with any label."""
    payload = json.dumps(
        {
            "m": [(m.id, m.chapter, m.offset, m.surface, m.identity, m.is_unresolved, m.possessor,
                   m.speaker, m.category, m.kind) for m in sorted(ws.mentions, key=lambda x: x.id)],
            "e": ws.events, "c": ws.cannot_link, "k": ws.claims, "p": ws.probes,
        },
        sort_keys=True,
        ensure_ascii=False,
    )
    return {
        "content_sha256": hashlib.sha256(payload.encode()).hexdigest()[:16],
        "mentions": len(ws.mentions),
        "chapters": sorted({m.chapter for m in ws.mentions}),
        "by_split": dict(Counter(split_of(m.chapter) for m in ws.mentions)),
    }


def to_goldset(
    ws: Workspace,
    *,
    split: str | None = None,
    view: str = "final",
    as_of: float | None = None,
    unknown_policy: str = "exclude",
):
    """Annotator-confirmed `GoldSet` for the evaluators, carrying the structure the exporter squashed.

    `unknown_policy`: `exclude` (an unknown/unresolved mention has no gold identity: it stays in the set as
    `is_unresolved_gold=True` with an empty identity) or `cluster` (mentions sharing a provisional tag keep their
    stable `unk:` id as the identity, so recurring unnamed characters can be scored as clusters).
    Nothing is invented: an unlabelled mention keeps an empty identity.
    """
    from .gold import GoldMention, GoldSet, MentionKind, Provenance, ReviewDepth

    rows = {r["id"]: r for r in identity_view(ws, view, as_of)}
    out = []
    excluded_machine = 0
    for m in ws.mentions:
        # A machine draft is not annotation: it is counted and left out, never scored as gold.
        if m.status in MACHINE_STATUSES:
            excluded_machine += 1
            continue
        r = rows[m.id]
        if split is not None and r["split"] != split:
            continue
        unknown = r["status"] == "unknown"
        identity = r["identity"] if (not unknown or unknown_policy == "cluster") else ""
        if r["status"] in ("not_an_entity", "unlabelled"):
            identity = ""
        out.append(
            GoldMention(
                novel_id=ws.novel_id,
                chapter=m.chapter,
                offset=m.offset,
                surface=m.surface,
                identity=identity,
                kind=MentionKind(m.kind),
                alias_type=AliasType(m.alias_type),
                provenance=Provenance.HUMAN,
                confirmed=True,
                confirmed_by=ws.annotator or "owner",
                review_depth=ReviewDepth.PER_RECORD,
                note=m.note,
                mention_category=m.category,
                is_unresolved_gold=unknown or m.is_unresolved,
                annotation_status=m.status,
            )
        )
    return GoldSet(novel_id=ws.novel_id, mentions=out, excluded_machine=excluded_machine)


def require_human_workspace(ws: Workspace) -> None:
    """Assert the workspace holds no machine record in any layer (raises MachineRecordError)."""
    require_human([{"id": m.id, "status": m.status} for m in ws.mentions], "mentions")
    for layer in ("characters", "cannot_link", "offices", "events", "claims", "probes"):
        require_human(getattr(ws, layer), layer)


def derive(ws: Workspace, out_dir: Path) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    final = identity_view(ws, "final")
    (out_dir / f"{ws.novel_id}-identity-final.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in final) + "\n", encoding="utf-8"
    )
    status = Counter(r["status"] for r in final)
    manifest = {
        "novel_id": ws.novel_id,
        "source": ws.source,
        "version": version_of(ws),
        "status_counts": dict(status),
        "unknown_entities": sorted({r["unknown_id"] for r in final if r["unknown_id"]}),
        "reveals": {k: {"identity": v[0], "learned_chapter": v[1]} for k, v in reveal_map(ws).items()},
        "note": "derived read-only from the Studio workspace; no label was created or changed",
    }
    (out_dir / f"{ws.novel_id}-manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return manifest


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("command", choices=["validate", "derive", "challenge-eval"])
    ap.add_argument("--dir", default="data/gold/ri_studio")
    ap.add_argument("--novel", default="reverend-insanity")
    ap.add_argument("--out", default="data/scratch/ri_gold_derived")
    ap.add_argument("--min-gold", type=int, default=MIN_GOLD_PER_LAYER)
    ap.add_argument("--db", help="optional store, enables offset/surface checks against chapter text")
    a = ap.parse_args(argv)
    ws = load_workspace(a.dir, a.novel)
    text = None
    if a.db:
        from echotales.core.store import Store

        st = Store(a.db)
        text = {}
        for ch in {m.chapter for m in ws.mentions}:
            c = st.get_chapter(a.novel, ch)
            if c:
                text[ch] = c.story_text
    if a.command == "challenge-eval":
        # Entrypoint for scoring the challenge layers; scoring itself is added per layer once gold exists. It
        # only ever reads the workspace and refuses (exit 2) rather than reporting a rate on too little gold.
        try:
            print(json.dumps({"gold_per_layer": require_gold(ws, minimum=a.min_gold)}, indent=2))
        except InsufficientGold as e:
            print(str(e), file=sys.stderr)
            return 2
        return 0
    issues = validate(ws, text)
    for i in issues:
        print(f"[{i.severity}] {i.check}: {i.detail}")
    errs = sum(i.severity == "error" for i in issues)
    print(f"{len(ws.mentions)} mentions, {errs} errors, {len(issues) - errs} other")
    if a.command == "derive":
        print(json.dumps(derive(ws, Path(a.out)), indent=2, ensure_ascii=False))
    return 1 if errs else 0


if __name__ == "__main__":
    sys.exit(main())
