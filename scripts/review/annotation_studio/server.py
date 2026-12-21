"""Local HTTP server for the EchoTales Human Annotation Studio (Reverend Insanity / any Store DB).

Provides a blind, high-freedom annotation workspace over chapter prose stored in
SQLite (`data/db/<novel>.db`) and persists human-authored annotations as
EchoTales-compatible JSONL gold artifacts (`provenance="human"`,
`review_depth="per_record"`, `confirmed=True`) with offsets and short snippets
only (never committing full copyrighted chapter text).

Usage:
    python3 scripts/review/annotation_studio/server.py \
        --db data/db/reverend-insanity.db --novel reverend-insanity --port 8791
"""

from __future__ import annotations

import argparse
import json
import logging
import mimetypes
import re
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import BoundedSemaphore
from typing import Any
from urllib.parse import parse_qs, urlparse

from echotales.core.enums import AliasType
from echotales.core.store import Store
from echotales.pipeline.eval.annotation_records import (
    LAYERS,
    PENDING_STATUSES,
    SCHEMA_VERSION,
    STATUS_INDEPENDENT,
    STATUS_REJECTED,
    STATUS_UNCERTAIN,
    STATUS_VERIFIED,
    candidate_chapter,
    edit_diff,
    load_workspace_data,
    read_candidates,
    review_provenance,
    split_human,
    workspace_v2_path,
    write_candidates,
)
from echotales.pipeline.eval.entity_registry import EntityRegistry
from echotales.pipeline.eval.gold import (
    GoldMention,
    GoldSet,
    MentionKind,
    Provenance,
    ReviewDepth,
    write_gold,
)
from echotales.worker_budget import worker_count

try:
    from scripts.review.annotation_studio.validate_workspace import summary_text, validate_workspace
except ImportError:  # launched as `python server.py`: the Studio directory is sys.path[0]
    from validate_workspace import summary_text, validate_workspace

log = logging.getLogger(__name__)

#: One lock for every read-modify-write of the workspace and candidate files. The server is threaded: two quick
#: approvals (or an approval during an autosave) each loaded the same workspace, appended their own record and
#: saved, so the later save silently dropped the earlier human edit. Re-entrant because `apply_review` saves.
_STORE_LOCK = threading.RLock()

STATIC_DIR = Path(__file__).resolve().parent
DEFAULT_OUT_DIR = Path("data/gold/ri_studio")

#: Recommended stratified RI Vol 1 split (dev vs held-out test) shown in the UI
#: guide; the annotator remains completely free to annotate any chapter 1..199.
RECOMMENDED_SPLIT = {
    "dev": [1, 6, 9, 12, 25],
    "test": [15, 35, 55, 78, 93, 115, 140, 162, 180, 197],
}

_KIND_MAP = {
    "character": MentionKind.CHARACTER,
    "location": MentionKind.LOCATION,
    "organization": MentionKind.ORGANIZATION,
    "item": MentionKind.ITEM,
    "not_an_entity": MentionKind.NOT_AN_ENTITY,
}

_ALIAS_TYPE_MAP = {a.value: a for a in AliasType}


def _snippet(story_text: str, offset: int, length: int, pad: int = 32) -> str:
    lo = max(0, offset - pad)
    hi = min(len(story_text), offset + length + pad)
    return story_text[lo:hi].replace("\n", " ")


def build_chapter_payload(store: Store, novel_id: str, chapter_num: float) -> dict[str, Any] | None:
    """Return raw story blocks with exact `story_text` start/end offsets (blind: no system predictions)."""
    ch = store.get_chapter(novel_id, chapter_num)
    if ch is None:
        return None
    blocks_out: list[dict[str, Any]] = []
    pos = 0
    first = True
    for block in ch.blocks:
        if not block.block_type.is_story_content:
            continue
        if not first:
            pos += 2  # "\n\n" separator in Chapter.story_text
        start = pos
        end = start + len(block.text)
        blocks_out.append(
            {
                "block_index": block.index,
                "block_type": block.block_type.value,
                "start": start,
                "end": end,
                "text": block.text,
            }
        )
        pos = end
        first = False
    return {
        "novel_id": novel_id,
        "chapter": ch.number,
        "title": ch.title,
        "story_length": pos,
        "blocks": blocks_out,
    }


def _default_workspace(novel_id: str) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "novel_id": novel_id,
        "annotator": "",
        "updated_at": 0.0,
        "characters": [],
        "mentions": [],
        "cannot_link": [],
        "offices": [],
        "events": [],
        "claims": [],
        "probes": [],
        "speakers": [],
    }


def load_workspace(out_dir: Path, novel_id: str) -> dict[str, Any]:
    data = load_workspace_data(out_dir, novel_id)
    if data is None:
        return _default_workspace(novel_id)
    base = _default_workspace(novel_id)
    base.update(data)
    return base


def _short_quote(raw: str, max_len: int = 80) -> str:
    clean = re.sub(r"\s+", " ", raw.strip())
    return clean[:max_len]


def save_workspace_and_export(
    out_dir: Path,
    store: Store,
    novel_id: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    """Persist workspace JSON and export EchoTales-compatible human gold JSONLs."""
    with _STORE_LOCK:
        return _save_workspace_and_export(out_dir, store, novel_id, payload)


def _save_workspace_and_export(
    out_dir: Path,
    store: Store,
    novel_id: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    annotator = str(payload.get("annotator", "")).strip() or "owner"
    ws = _default_workspace(novel_id)
    ws.update(payload)
    ws["novel_id"] = novel_id
    ws["annotator"] = annotator
    ws["updated_at"] = time.time()
    ws["schema_version"] = SCHEMA_VERSION
    # Machine records never live in the human workspace (they sit in the candidates file); a client that
    # posts one anyway is counted, not persisted, so it cannot reach the gold exports.
    excluded_machine = 0
    for layer in LAYERS:
        ws[layer], dropped = split_human(list(ws.get(layer) or []))
        excluded_machine += dropped
        for rec in ws[layer]:
            if "status" not in rec:
                rec["status"] = STATUS_INDEPENDENT
                rec["review"] = review_provenance(annotator, reviewed_at=ws["updated_at"])

    # Always the v2 file: an existing v1 workspace is the owner's hand-made record and is never rewritten.
    ws_path = workspace_v2_path(out_dir, novel_id)
    tmp_path = out_dir / f".{novel_id}-workspace.v2.json.tmp"
    tmp_path.write_text(json.dumps(ws, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp_path.replace(ws_path)

    # Export GoldMention JSONL compatible with echotales.pipeline.eval.gold.read_gold
    chapter_cache: dict[float, str] = {}
    gold_mentions: list[GoldMention] = []
    for row in ws.get("mentions", []):
        ch_num = float(row["chapter"])
        if ch_num not in chapter_cache:
            ch_obj = store.get_chapter(novel_id, ch_num)
            chapter_cache[ch_num] = ch_obj.story_text if ch_obj else ""
        story = chapter_cache[ch_num]
        offset = int(row["offset"])
        surface = str(row["surface"])
        kind = _KIND_MAP.get(str(row.get("kind", "character")), MentionKind.CHARACTER)
        alias_type = _ALIAS_TYPE_MAP.get(str(row.get("alias_type", "RIGID_NAME")), AliasType.RIGID_NAME)
        is_unresolved = bool(row.get("is_unresolved", False))
        identity = "" if (kind is MentionKind.NOT_AN_ENTITY or is_unresolved) else str(row.get("identity", "")).strip()

        meta_parts: list[str] = []
        if cat := str(row.get("mention_category", "")).strip():
            meta_parts.append(f"[cat:{cat}]")
        if is_unresolved:
            meta_parts.append("[unresolved:true]")
        if possessor := str(row.get("possessor", "")).strip():
            meta_parts.append(f"[possessor:{possessor}]")
        if speaker := str(row.get("speaker", "")).strip():
            meta_parts.append(f"[speaker:{speaker}]")
        if row.get("is_address"):
            meta_parts.append("[vocative:true]")
        if raw_note := str(row.get("note", "")).strip():
            meta_parts.append(raw_note)

        ctx = _snippet(story, offset, len(surface)) if story else _short_quote(str(row.get("context", "")), 80)
        gold_mentions.append(
            GoldMention(
                novel_id=novel_id,
                chapter=ch_num,
                offset=offset,
                surface=surface,
                identity=identity,
                kind=kind,
                alias_type=alias_type,
                context=ctx,
                provenance=Provenance.HUMAN,
                drafted_by="ri-annotation-studio",
                confirmed=True,
                confirmed_by=annotator,
                review_depth=ReviewDepth.PER_RECORD,
                note=" ".join(meta_parts),
                annotation_status=str(row.get("status", STATUS_INDEPENDENT)),
            )
        )

    mentions_out = out_dir / f"{novel_id}-mentions.jsonl"
    write_gold(GoldSet(novel_id, gold_mentions), mentions_out)

    # Export sidecar JSONLs with snippet-only quotes (never full chapter prose)
    sidecars = {
        "cannot_link": f"{novel_id}-cannot-link.jsonl",
        "offices": f"{novel_id}-offices.jsonl",
        "events": f"{novel_id}-events.jsonl",
        "claims": f"{novel_id}-claims.jsonl",
        "probes": f"{novel_id}-probes.jsonl",
        "characters": f"{novel_id}-characters.jsonl",
        # Reader-silver speaker lines: evidence-only rows, deliberately not GoldMentions (see LAYERS).
        "speakers": f"{novel_id}-speakers.jsonl",
    }
    exported: dict[str, str] = {"mentions": str(mentions_out)}
    for key, fname in sidecars.items():
        p = out_dir / fname
        lines: list[str] = []
        for item in ws.get(key, []):
            clean_item = dict(item)
            if "evidence_quote" in clean_item:
                clean_item["evidence_quote"] = _short_quote(str(clean_item["evidence_quote"]), 120)
            clean_item["novel_id"] = novel_id
            clean_item["provenance"] = "human"
            clean_item["confirmed_by"] = annotator
            clean_item.setdefault("status", STATUS_INDEPENDENT)
            lines.append(json.dumps(clean_item, ensure_ascii=False))
        p.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
        exported[key] = str(p)

    return {
        "saved": True,
        "workspace": str(ws_path),
        "exported": exported,
        "counts": _counts(ws),
        "excluded_machine": excluded_machine,
    }


def _counts(ws: dict[str, Any]) -> dict[str, Any]:
    by_cat: dict[str, int] = {}
    by_ch: dict[str, int] = {}
    unresolved = 0
    for m in ws.get("mentions", []):
        cat = str(m.get("mention_category") or "proper")
        by_cat[cat] = by_cat.get(cat, 0) + 1
        ch_k = str(m.get("chapter"))
        by_ch[ch_k] = by_ch.get(ch_k, 0) + 1
        if m.get("is_unresolved"):
            unresolved += 1
    return {
        "characters": len(ws.get("characters", [])),
        "mentions": len(ws.get("mentions", [])),
        "mentions_unresolved": unresolved,
        "cannot_link": len(ws.get("cannot_link", [])),
        "offices": len(ws.get("offices", [])),
        "events": len(ws.get("events", [])),
        "claims": len(ws.get("claims", [])),
        "probes": len(ws.get("probes", [])),
        "speakers": len(ws.get("speakers", [])),
        "by_category": by_cat,
        "by_chapter": by_ch,
    }


#: Candidate-only bookkeeping that must not leak into a human workspace row as if the reviewer typed it.
_CANDIDATE_ONLY = ("cand_id", "evidence_ok", "layer")


class ReviewError(ValueError):
    """Bad review request (unknown candidate, already reviewed, unknown action)."""


def apply_review(out_dir: Path, store: Store, novel_id: str, body: dict[str, Any]) -> dict[str, Any]:
    """Locked wrapper: the whole load-modify-save of one review is a single critical section."""
    with _STORE_LOCK:
        return _apply_review(out_dir, store, novel_id, body)


def _apply_review(out_dir: Path, store: Store, novel_id: str, body: dict[str, Any]) -> dict[str, Any]:
    """Approve / reject / correct one machine candidate.

    Approve and correct copy the record into the human workspace as `human_verified` with reviewer,
    timestamp, edit diff and time-on-item; reject keeps the record in the candidates file as
    `rejected_machine` so accuracy stats can count it. The candidates file is rewritten in place
    (it is machine-side, ours to update); the human workspace v1 file is never touched.
    """
    action = str(body.get("action", ""))
    if action not in ("approve", "reject", "correct", "uncertain"):
        raise ReviewError(f"unknown action {action!r}")
    reviewer = str(body.get("reviewer", "")).strip() or "owner"
    cands = read_candidates(out_dir, novel_id)
    cand = next((c for c in cands if c.get("cand_id") == body.get("cand_id")), None)
    if cand is None:
        raise ReviewError("unknown cand_id")
    # An "uncertain" record is still open: the owner can come back and approve or reject it.
    if cand.get("status") not in PENDING_STATUSES:
        raise ReviewError(f"candidate already {cand.get('status')}")
    seconds = float(body.get("seconds_on_item", 0) or 0)

    if action == "uncertain":
        cand["status"] = STATUS_UNCERTAIN
        cand["review"] = review_provenance(reviewer, {}, seconds)
        write_candidates(out_dir, novel_id, cands)
        return {"candidate": cand, "workspace": load_workspace(out_dir, novel_id)}

    if action == "reject":
        cand["status"] = STATUS_REJECTED
        cand["review"] = review_provenance(reviewer, {}, seconds)
        write_candidates(out_dir, novel_id, cands)
        return {"candidate": cand, "workspace": load_workspace(out_dir, novel_id)}

    merged = {**cand, **(body.get("edited") or {})} if action == "correct" else dict(cand)
    diff = edit_diff(cand, merged)
    layer = str(cand["layer"])
    if layer == "mentions":
        # Two human mentions at one (chapter, offset) trip the adapter's duplicate_key error, so a flagged
        # duplicate can only be approved if its twin was not (reject one, or correct the offset).
        key = (float(merged["chapter"]), int(merged["offset"]))
        twin = next((m for m in load_workspace(out_dir, novel_id).get("mentions", [])
                     if (float(m["chapter"]), int(m["offset"])) == key), None)
        if twin is not None:
            raise ReviewError(f"duplicate: a human mention already exists at chapter {key[0]:g} offset {key[1]}; reject this one or correct its offset")
    rec = {k: v for k, v in merged.items() if k not in _CANDIDATE_ONLY}
    rec["id"] = f"v_{cand['cand_id']}"
    rec["from_candidate"] = cand["cand_id"]
    rec["status"] = STATUS_VERIFIED
    rec["review"] = review_provenance(reviewer, diff, seconds)
    ws = load_workspace(out_dir, novel_id)
    ws["annotator"] = ws.get("annotator") or reviewer
    ws[layer] = [*ws.get(layer, []), rec]
    cand["status"] = STATUS_VERIFIED
    cand["review"] = {**rec["review"], "action": action}
    cand["verified_id"] = rec["id"]
    save_workspace_and_export(out_dir, store, novel_id, ws)
    write_candidates(out_dir, novel_id, cands)
    return {"candidate": cand, "workspace": load_workspace(out_dir, novel_id)}


def review_progress(out_dir: Path, novel_id: str) -> dict[str, Any]:
    """Per-chapter, per-layer `{reviewed, uncertain, total}` over the candidate files.

    reviewed = approved/corrected/rejected; uncertain counts as still open. Derived from the candidates
    file alone (every candidate keeps its record after review), so it cannot drift from what was saved.
    """
    by_ch: dict[str, dict[str, dict[str, int]]] = {}
    total: dict[str, dict[str, int]] = {}
    for c in read_candidates(out_dir, novel_id):
        ch = candidate_chapter(c)
        slot = by_ch.setdefault("" if ch is None else f"{ch:g}", {}).setdefault(
            c["layer"], {"reviewed": 0, "uncertain": 0, "total": 0})
        tot = total.setdefault(c["layer"], {"reviewed": 0, "uncertain": 0, "total": 0})
        for d in (slot, tot):
            d["total"] += 1
            if c.get("status") == STATUS_UNCERTAIN:
                d["uncertain"] += 1
            elif c.get("status") not in PENDING_STATUSES:
                d["reviewed"] += 1
    return {"by_chapter": by_ch, "total": total}


def candidate_counts(records: list[dict[str, Any]]) -> dict[str, dict[str, int]]:
    counts: dict[str, dict[str, int]] = {}
    for rec in records:
        slot = counts.setdefault(rec.get("candidate_set") or "base", dict.fromkeys(
            ("total", "pending", "approved", "corrected", "rejected"), 0))
        slot["total"] += 1
        status = rec.get("status")
        review = rec.get("review") or {}
        if status in PENDING_STATUSES:
            slot["pending"] += 1
        elif status == STATUS_REJECTED:
            slot["rejected"] += 1
        elif status == STATUS_VERIFIED:
            # Older reviews lack an action; their diff is the only available distinction.
            action = review.get("action") or ("correct" if review.get("edit_diff") else "approve")
            slot["corrected" if action == "correct" else "approved"] += 1
    return counts


def candidate_queue(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    def key(rec: dict[str, Any]) -> tuple[float, ...]:
        ch = candidate_chapter(rec)
        chapter = ch if ch is not None else float("inf")
        early = 1 <= chapter <= 3
        priority = 3
        if rec.get("layer") == "claims" and rec.get("category") == "appearance_canon":
            priority = 0
        elif rec.get("layer") == "characters":
            priority = 1
        elif rec.get("layer") == "speakers" or (rec.get("layer") == "mentions" and (
                rec.get("speaker") or re.search(r"\[speaker:[^\]]+\]", str(rec.get("note") or "")))):
            priority = 2
        offset = rec.get("evidence_start")
        if offset is None:
            offset = rec.get("offset", 0)
        return (0 if early else 1, priority if early else 0, chapter, float(offset or 0))

    return sorted(records, key=key)


class AnnotationStudioState:
    def __init__(self, db_path: Path, novel_id: str, out_dir: Path) -> None:
        self.db_path = db_path
        self.novel_id = novel_id
        self.out_dir = out_dir
        self.store = Store(db_path)

    def close(self) -> None:
        self.store.close()

    def chapter_list(self) -> list[dict[str, Any]]:
        ws = load_workspace(self.out_dir, self.novel_id)
        counts = _counts(ws)["by_chapter"]
        # The recommended split was drawn for RI only; labelling another novel's chapters dev/test would be wrong.
        is_ri = self.novel_id == "reverend-insanity"
        dev_set = set(RECOMMENDED_SPLIT["dev"]) if is_ri else set()
        test_set = set(RECOMMENDED_SPLIT["test"]) if is_ri else set()
        out: list[dict[str, Any]] = []
        for ch in self.store.iter_chapters(self.novel_id):
            split = "dev" if int(ch.number) in dev_set else ("test" if int(ch.number) in test_set else "")
            out.append(
                {
                    "number": ch.number,
                    "title": ch.title,
                    "split": split,
                    "mention_count": counts.get(str(ch.number), 0),
                }
            )
        return out


def discover_states(db_path: Path, novel_id: str, out_dir: Path, db_dir: Path = Path("data/db")) -> dict[str, AnnotationStudioState]:
    """The primary novel plus every other novel with candidate files in `out_dir` and a Store DB in `db_dir`.

    The primary novel is first so it stays the default; a novel whose DB is missing is skipped rather than
    served with no chapters, because evidence offsets could not be checked against it.
    """
    states = {novel_id: AnnotationStudioState(db_path, novel_id, out_dir)}
    for f in sorted(out_dir.glob("*-candidates*.jsonl")):
        other = f.name.split("-candidates", 1)[0]
        # A DB in <out_dir>/db/ is a longer ingest made for this Studio (shared DBs can stop at chapter 40).
        db = next((d for d in (out_dir / "db" / f"{other}.db", db_dir / f"{other}.db") if d.is_file()), db_dir / f"{other}.db")
        if other not in states and db.is_file():
            states[other] = AnnotationStudioState(db, other, out_dir)
    return states


def make_handler(states: dict[str, AnnotationStudioState] | AnnotationStudioState):
    if isinstance(states, AnnotationStudioState):
        states = {states.novel_id: states}
    default = next(iter(states.values()))

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            log.debug(format, *args)

        def _send_json(self, data: Any, status: int = HTTPStatus.OK) -> None:
            raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def _send_file(self, path: Path) -> None:
            if not path.is_file():
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            ctype, _ = mimetypes.guess_type(str(path))
            raw = path.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", f"{ctype or 'application/octet-stream'}; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _state(self, parsed: Any) -> AnnotationStudioState | None:
            """`?novel=<id>` on every request; absent means the primary novel, unknown is a 404."""
            want = parse_qs(parsed.query).get("novel", [""])[0]
            if not want:
                return default
            st = states.get(want)
            if st is None:
                self._send_json({"error": f"unknown novel {want!r}"}, HTTPStatus.NOT_FOUND)
            return st

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path == "/" or parsed.path == "/index.html":
                self._send_file(STATIC_DIR / "index.html")
                return
            if parsed.path in ("/style.css", "/app.js"):
                self._send_file(STATIC_DIR / parsed.path.lstrip("/"))
                return
            if parsed.path.startswith("/api/"):
                state = self._state(parsed)
                if state is None:
                    return
            if parsed.path == "/api/meta":
                ws = load_workspace(state.out_dir, state.novel_id)
                self._send_json(
                    {
                        "novel_id": state.novel_id,
                        "novels": list(states),
                        "db_path": str(state.db_path),
                        "out_dir": str(state.out_dir),
                        "recommended_split": RECOMMENDED_SPLIT,
                        "chapters": state.chapter_list(),
                        "counts": _counts(ws),
                        "pending_candidates": sum(
                            1 for r in read_candidates(state.out_dir, state.novel_id)
                            if r.get("status") in PENDING_STATUSES
                        ),
                    }
                )
                return
            if parsed.path == "/api/chapter":
                qs = parse_qs(parsed.query)
                try:
                    num = float(qs["number"][0])
                except (KeyError, ValueError):
                    self._send_json({"error": "missing or invalid ?number="}, HTTPStatus.BAD_REQUEST)
                    return
                payload = build_chapter_payload(state.store, state.novel_id, num)
                if payload is None:
                    self._send_json({"error": f"chapter {num} not found"}, HTTPStatus.NOT_FOUND)
                    return
                self._send_json(payload)
                return
            if parsed.path == "/api/annotations":
                self._send_json(load_workspace(state.out_dir, state.novel_id))
                return
            if parsed.path == "/api/validate":
                def story(ch: float) -> str | None:
                    c = state.store.get_chapter(state.novel_id, ch)
                    return c.story_text if c else None

                rep = validate_workspace(state.out_dir, state.novel_id, story)
                rep["summary"] = summary_text(rep)
                self._send_json(rep)
                return
            if parsed.path == "/api/entities":
                self._send_json(EntityRegistry.load(state.out_dir, state.novel_id).entities)
                return
            if parsed.path == "/api/review_progress":
                self._send_json(review_progress(state.out_dir, state.novel_id))
                return
            if parsed.path in ("/api/candidates", "/api/queue"):
                recs = read_candidates(state.out_dir, state.novel_id)
                counts = candidate_counts(recs)
                q = parse_qs(parsed.query)
                if parsed.path == "/api/queue":
                    # The whole candidate file is ~30 MB for one novel, so ship only the head of the queue.
                    pending = [r for r in recs if r.get("status") in PENDING_STATUSES]
                    try:
                        limit = max(0, int(q.get("limit", ["300"])[0]))
                    except ValueError:
                        limit = 300
                    self._send_json({"candidates": candidate_queue(pending)[:limit], "counts": counts,
                                     "pending_total": len(pending)})
                    return
                if "chapter" in q:
                    want = float(q["chapter"][0])
                    recs = [r for r in recs if candidate_chapter(r) == want]
                if "all" not in q:
                    recs = [r for r in recs if r.get("status") in PENDING_STATUSES]
                self._send_json({"candidates": recs, "counts": counts})
                return
            self.send_error(HTTPStatus.NOT_FOUND)

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path not in ("/api/annotations", "/api/review"):
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            state = self._state(parsed)
            if state is None:
                return
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length)
            try:
                body = json.loads(raw.decode("utf-8"))
            except json.JSONDecodeError as exc:
                self._send_json({"error": f"invalid json: {exc}"}, HTTPStatus.BAD_REQUEST)
                return
            if parsed.path == "/api/review":
                try:
                    self._send_json(apply_review(state.out_dir, state.store, state.novel_id, body))
                except ReviewError as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.CONFLICT)
                return
            res = save_workspace_and_export(state.out_dir, state.store, state.novel_id, body)
            self._send_json(res)

    return Handler


class _BoundedServer(ThreadingHTTPServer):
    def __init__(self, *args, **kwargs):
        self._permits = BoundedSemaphore(worker_count())
        super().__init__(*args, **kwargs)

    def process_request(self, request, client_address):
        self._permits.acquire()
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._permits.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._permits.release()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--db", default="data/db/reverend-insanity.db")
    ap.add_argument("--novel", default="reverend-insanity")
    ap.add_argument("--out-dir", default=str(DEFAULT_OUT_DIR))
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8791)
    args = ap.parse_args(argv)

    states = discover_states(Path(args.db), args.novel, Path(args.out_dir))
    server = _BoundedServer((args.host, args.port), make_handler(states))
    print(f"EchoTales Annotation Studio running at http://{args.host}:{args.port}/ (novels={", ".join(states)})")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        for st in states.values():
            st.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
