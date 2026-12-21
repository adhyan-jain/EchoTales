"""Record status, provenance and the v1 -> v2 workspace migration for the annotation Studio.

Why this exists: a machine draft that is merely displayed next to human labels is one
save-click away from being scored as gold (the 2026-08-12 bulk approval, see gold.py).
Every record therefore carries an explicit `status`, and the machine side lives in a
separate candidates file so the human workspace can only ever contain human records.
"""

from __future__ import annotations

import copy
import json
import time
from pathlib import Path
from typing import Any

STATUS_MACHINE = "machine_candidate"
STATUS_REJECTED = "rejected_machine"
STATUS_VERIFIED = "human_verified"
STATUS_INDEPENDENT = "human_independent"
#: Owner flagged "not sure"; still a machine record (never gold) and still reviewable later.
STATUS_UNCERTAIN = "uncertain_machine"

HUMAN_STATUSES = frozenset({STATUS_VERIFIED, STATUS_INDEPENDENT})
MACHINE_STATUSES = frozenset({STATUS_MACHINE, STATUS_REJECTED, STATUS_UNCERTAIN})
#: Machine records still waiting for a final owner decision.
PENDING_STATUSES = frozenset({STATUS_MACHINE, STATUS_UNCERTAIN})

#: Workspace layers that hold annotation records (the Studio's `characters` etc.).
#: `speakers` rows are {chapter, evidence_start/end/quote (the quote span), speaker ("" = unnamed), span_type,
#: note}. They are a layer of their own because the first reader-silver import filed a whole quoted sentence as
#: a `mentions` row (kind=character), and approving one would have exported a confirmed GoldMention over a
#: full sentence, corrupting the mention/coref gold. The adapter never reads this layer, so it cannot do that.
LAYERS = ("characters", "mentions", "cannot_link", "offices", "events", "claims", "probes", "speakers")

SCHEMA_VERSION = 2

#: Keys the review layer owns; stripped before diffing so provenance never shows as an "edit".
_META_KEYS = frozenset(
    {"status", "machine_provenance", "review", "cand_id", "evidence_ok", "layer", "from_candidate"}
)


class MachineRecordError(ValueError):
    """Raised by `require_human` when a machine record reaches a gold-building path."""


def machine_provenance(model_id: str, prompt_hash: str = "", run_id: str = "", **extra: str) -> dict[str, str]:
    return {"model_id": model_id, "prompt_hash": prompt_hash, "run_id": run_id, **extra}


def review_provenance(
    reviewer: str, edit_diff: dict[str, Any] | None = None, seconds_on_item: float = 0.0,
    reviewed_at: float | None = None,
) -> dict[str, Any]:
    return {
        "reviewer": reviewer,
        "reviewed_at": time.time() if reviewed_at is None else reviewed_at,
        "edit_diff": edit_diff or {},
        "seconds_on_item": round(float(seconds_on_item), 2),
    }


def edit_diff(old: dict[str, Any], new: dict[str, Any]) -> dict[str, list[Any]]:
    """Field-wise `{field: [machine_value, human_value]}`; empty means approved unchanged."""
    keys = (set(old) | set(new)) - _META_KEYS - {"id"}
    return {k: [old.get(k), new.get(k)] for k in sorted(keys) if old.get(k) != new.get(k)}


def is_human(rec: dict[str, Any]) -> bool:
    return rec.get("status") in HUMAN_STATUSES


def split_human(records: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    """Keep human records, count the rest. Unstamped records are legacy v1 = human_independent."""
    kept = [r for r in records if r.get("status") is None or is_human(r)]
    return kept, len(records) - len(kept)


def require_human(records: list[dict[str, Any]], what: str = "records") -> None:
    bad = [r.get("id", "?") for r in records if r.get("status") in MACHINE_STATUSES]
    if bad:
        raise MachineRecordError(
            f"{len(bad)} {what} are machine records ({sorted(set(map(str, bad)))[:5]}...); "
            "approve or correct them in the Studio before they can count as gold."
        )


def migrate_workspace(data: dict[str, Any]) -> dict[str, Any]:
    """Return a v2 copy of a workspace dict; the input (and the file it came from) is untouched.

    Every v1 record was typed in by hand, so it becomes human_independent. Records that already
    carry a status are left alone so re-migrating a v2 workspace is a no-op.
    """
    out = copy.deepcopy(data)
    annotator = str(out.get("annotator", ""))
    for layer in LAYERS:
        for rec in out.get(layer) or []:
            if "status" not in rec:
                rec["status"] = STATUS_INDEPENDENT
                rec.setdefault("review", review_provenance(annotator, reviewed_at=out.get("updated_at") or 0.0))
    if int(out.get("schema_version", 1)) < SCHEMA_VERSION:
        out["migrated_from"] = int(out.get("schema_version", 1))
    out["schema_version"] = SCHEMA_VERSION
    return out


# ---- file layout: v1 file is never rewritten; v2 saves go beside it ----------------------------


def workspace_v1_path(directory: Path, novel_id: str) -> Path:
    return Path(directory) / f"{novel_id}-workspace.json"


def workspace_v2_path(directory: Path, novel_id: str) -> Path:
    return Path(directory) / f"{novel_id}-workspace.v2.json"


def candidates_path(directory: Path, novel_id: str) -> Path:
    return Path(directory) / f"{novel_id}-candidates.jsonl"


def load_workspace_data(directory: Path, novel_id: str) -> dict[str, Any] | None:
    """Prefer the v2 file; fall back to the v1 file migrated in memory; None when neither exists."""
    for path in (workspace_v2_path(directory, novel_id), workspace_v1_path(directory, novel_id)):
        if path.exists():
            return migrate_workspace(json.loads(path.read_text(encoding="utf-8")))
    return None


def candidate_chapter(rec: dict[str, Any]) -> float | None:
    """Layers name their chapter differently (events: story_chapter, probes: query_chapter)."""
    for k in ("chapter", "story_chapter", "query_chapter", "evidence_chapter"):
        if rec.get(k) not in (None, "", "None"):
            return float(rec[k])
    return None


def supersedes_path(directory: Path, novel_id: str) -> Path:
    return Path(directory) / f"{novel_id}-candidates.supersedes.json"


def _superseded_ranges(directory: Path, novel_id: str) -> list[tuple[float, float]]:
    """Chapter ranges in which the base candidates file is replaced by a candidate-set file.

    The base file (`<novel>-candidates.jsonl`) is never rewritten to retire old drafts; a sidecar manifest
    hides them from the Studio instead, so the older drafts stay on disk as the audit trail.
    """
    p = supersedes_path(directory, novel_id)
    if not p.exists():
        return []
    return [(float(r["chapter_min"]), float(r["chapter_max"])) for r in json.loads(p.read_text(encoding="utf-8"))]


def _is_superseded(rec: dict[str, Any], ranges: list[tuple[float, float]]) -> bool:
    ch = candidate_chapter(rec)
    return ch is not None and any(lo <= ch <= hi for lo, hi in ranges)


def _read_jsonl(p: Path) -> list[dict[str, Any]]:
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]


def candidate_set_path(directory: Path, novel_id: str, set_name: str) -> Path:
    return Path(directory) / f"{novel_id}-candidates.{set_name}.jsonl"


def _set_files(directory: Path, novel_id: str) -> list[Path]:
    return sorted(Path(directory).glob(f"{novel_id}-candidates.*.jsonl"))


def read_candidates(directory: Path, novel_id: str) -> list[dict[str, Any]]:
    """Base candidates (minus superseded chapters) plus every `<novel>-candidates.<set>.jsonl` set file."""
    p = candidates_path(directory, novel_id)
    ranges = _superseded_ranges(directory, novel_id)
    out = [r for r in (_read_jsonl(p) if p.exists() else []) if not _is_superseded(r, ranges)]
    for sp in _set_files(directory, novel_id):
        out.extend(_read_jsonl(sp))
    return out


def _atomic_write(p: Path, records: list[dict[str, Any]]) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f".{p.name}.tmp")
    tmp.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records), encoding="utf-8")
    tmp.replace(p)


def write_candidates(directory: Path, novel_id: str, records: list[dict[str, Any]]) -> Path:
    """Route records back to where `read_candidates` found them.

    Records carrying `candidate_set` go to their set file. The base file is rewritten only when a base
    record actually changed, and superseded (hidden) base records are always carried through untouched.
    """
    p = candidates_path(directory, novel_id)
    by_set: dict[str, list[dict[str, Any]]] = {}
    base: list[dict[str, Any]] = []
    for r in records:
        (by_set.setdefault(r["candidate_set"], []) if r.get("candidate_set") else base).append(r)
    for name, recs in by_set.items():
        _atomic_write(candidate_set_path(directory, novel_id, name), recs)
    raw = _read_jsonl(p) if p.exists() else []
    ranges = _superseded_ranges(directory, novel_id)
    visible = [r for r in raw if not _is_superseded(r, ranges)]
    if base != visible:
        _atomic_write(p, base + [r for r in raw if _is_superseded(r, ranges)])
    return p
