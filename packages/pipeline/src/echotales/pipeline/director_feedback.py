"""Phase 7 Director UI Feedback Loop ("10-Second Panel Fix Improves Next Chapter").

Persists every Webview/CLI review action (`recast`, `repose`, `redraw`, `edit_speaker`, `approve_style_ref`)
into `director_feedback.jsonl` plus SQLite `derived_artifact`, and computes concrete downstream priors:
- accepted panel shot exemplars (`shot_preference_exemplars`)
- speaker attribution & gender priors (`speaker_priors`)
- incremental character/series-style LoRA refresh queues (`lora_refresh_queue`)
"""

from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal

from echotales.core.store import Store
from echotales.pipeline.paths import DATA_ROOT, novel_root

FeedbackAction = Literal["recast", "repose", "redraw", "edit_speaker", "approve_style_ref"]


@dataclass(slots=True)
class DirectorFeedbackEvent:
    novel_id: str
    chapter: float
    panel_id: str
    action: FeedbackAction
    payload: dict[str, Any] = field(default_factory=dict)
    created_at: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def feedback_log_path(novel_id: str, *, data_root: Path | str = DATA_ROOT) -> Path:
    return novel_root(novel_id, data_root=data_root) / "director_feedback.jsonl"


def record_director_feedback(
    event: DirectorFeedbackEvent,
    *,
    store: Store | None = None,
    data_root: Path | str = DATA_ROOT,
) -> Path:
    """Append one UI feedback action to `director_feedback.jsonl` and optionally persist summary into SQLite."""
    p = feedback_log_path(event.novel_id, data_root=data_root)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(event.to_dict(), ensure_ascii=False) + "\n")

    if store is not None:
        events = load_director_feedback(event.novel_id, data_root=data_root)
        summary = compile_feedback_priors(events)
        store.record_artifact(
            f"director_feedback_priors:{event.novel_id}",
            "DIRECTOR_FEEDBACK",
            [p.name],
            str(len(events)),
            json.dumps(summary, ensure_ascii=False),
        )
        store.conn.commit()
    return p


def load_director_feedback(novel_id: str, *, data_root: Path | str = DATA_ROOT) -> list[DirectorFeedbackEvent]:
    p = feedback_log_path(novel_id, data_root=data_root)
    if not p.exists():
        return []
    out: list[DirectorFeedbackEvent] = []
    for line in p.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        d = json.loads(line)
        out.append(DirectorFeedbackEvent(
            novel_id=d["novel_id"],
            chapter=float(d["chapter"]),
            panel_id=d["panel_id"],
            action=d["action"],
            payload=dict(d.get("payload", {})),
            created_at=float(d.get("created_at", 0.0)),
        ))
    return out


def compile_feedback_priors(events: list[DirectorFeedbackEvent]) -> dict[str, Any]:
    """Turn accepted UI edits into actionable priors for the next chapter's director, speaker, and LoRA runs."""
    shot_exemplars: list[dict[str, Any]] = []
    speaker_priors: dict[str, dict[str, Any]] = {}
    char_refresh_counts: dict[str, int] = {}
    approved_style_refs: list[str] = []

    for ev in events:
        if ev.action == "repose" and ev.payload.get("chosen_shot"):
            shot_exemplars.append({
                "panel_id": ev.panel_id,
                "shot": ev.payload["chosen_shot"],
                "purpose": ev.payload.get("purpose", ""),
                "note": ev.payload.get("note", ""),
            })
        elif ev.action == "edit_speaker":
            key = ev.payload.get("span_id") or ev.panel_id
            speaker_priors[key] = {
                "speaker_id": ev.payload.get("speaker_id", ""),
                "speaker_name": ev.payload.get("speaker_name", ""),
                "gender": ev.payload.get("gender", ""),
            }
        elif ev.action in ("recast", "redraw"):
            eid = str(ev.payload.get("entity_id") or "")
            if eid:
                char_refresh_counts[eid] = char_refresh_counts.get(eid, 0) + 1
        elif ev.action == "approve_style_ref":
            img = ev.payload.get("image_path")
            if img and img not in approved_style_refs:
                approved_style_refs.append(str(img))

    lora_queue = [
        {"entity_id": eid, "redraw_count": cnt, "priority": "high" if cnt >= 2 else "normal"}
        for eid, cnt in sorted(char_refresh_counts.items(), key=lambda kv: -kv[1])
    ]
    return {
        "total_events": len(events),
        "shot_preference_exemplars": shot_exemplars[-20:],
        "speaker_priors": speaker_priors,
        "lora_refresh_queue": lora_queue,
        "approved_style_refs": approved_style_refs[-40:],
    }
