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

HUMAN_STATUSES = frozenset({STATUS_VERIFIED, STATUS_INDEPENDENT})
MACHINE_STATUSES = frozenset({STATUS_MACHINE, STATUS_REJECTED})

#: Workspace layers that hold annotation records (the Studio's `characters` etc.).
LAYERS = ("characters", "mentions", "cannot_link", "offices", "events", "claims", "probes")

SCHEMA_VERSION = 2

#: Keys the review layer owns; stripped before diffing so provenance never shows as an "edit".
_META_KEYS = frozenset(
    {"status", "machine_provenance", "review", "cand_id", "evidence_ok", "layer", "from_candidate"}
)


class MachineRecordError(ValueError):
    """Raised by `require_human` when a machine record reaches a gold-building path."""


def machine_provenance(model_id: str, prompt_hash: str = "", run_id: str = "") -> dict[str, str]:
    return {"model_id": model_id, "prompt_hash": prompt_hash, "run_id": run_id}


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


def read_candidates(directory: Path, novel_id: str) -> list[dict[str, Any]]:
    p = candidates_path(directory, novel_id)
    if not p.exists():
        return []
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]


def write_candidates(directory: Path, novel_id: str, records: list[dict[str, Any]]) -> Path:
    p = candidates_path(directory, novel_id)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f".{p.name}.tmp")
    tmp.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records), encoding="utf-8")
    tmp.replace(p)
    return p
