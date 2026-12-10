"""Storage for the replan representation layer, mixed into `Store`.

Kept out of store.py so the 3,400-line file does not grow another seven
subsystems, and so the new DDL is one reviewable block. Tables are created by
`REPRESENTATION_SCHEMA` (all `IF NOT EXISTS`, so an old database gains them on
open) and the two column additions on existing tables live in
`Store._migrate`.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Callable, Sequence

from echotales.core.enums import (
    Attitude,
    ClaimTruth,
    ContinuityKind,
    EdgeStatus,
    EventType,
    FrameType,
    HypothesisStatus,
    Modality,
    ObservationKind,
    TargetKind,
)
from echotales.core.interval import Certainty, FuzzyInterval
from echotales.core.models import DiscoursePosition, ResolutionEvent
from echotales.core.representation import (
    HYPOTHESIS_TOP_K,
    ArgumentRef,
    ClaimObservation,
    ContinuityEdge,
    EpistemicState,
    EventObservation,
    Hypothesis,
    LedgerObservation,
    WorldRule,
)

REPRESENTATION_SCHEMA = """
-- Phase C. Immutable except `superseded_by`: an identity change must never need
-- to rewrite what an extractor read, so the triggers make rewriting impossible
-- rather than merely discouraged.
CREATE TABLE IF NOT EXISTS ledger_observation (
    id TEXT PRIMARY KEY,
    novel_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    chapter_from REAL NOT NULL,
    offset_from INTEGER NOT NULL,
    chapter_to REAL,
    offset_to INTEGER,
    disc_chapter INTEGER NOT NULL,
    disc_offset INTEGER NOT NULL,
    frame_id TEXT,
    predicate TEXT NOT NULL,
    modality TEXT NOT NULL,
    extractor TEXT NOT NULL,
    extractor_version TEXT NOT NULL,
    confidence REAL NOT NULL,
    evidence_hash TEXT NOT NULL,
    superseded_by TEXT
);
CREATE INDEX IF NOT EXISTS ix_ledger_obs_novel ON ledger_observation(novel_id, kind, chapter_from);
CREATE INDEX IF NOT EXISTS ix_ledger_obs_frame ON ledger_observation(frame_id);

CREATE TABLE IF NOT EXISTS ledger_argument (
    observation_id TEXT NOT NULL,
    role TEXT NOT NULL,
    ordinal INTEGER NOT NULL,
    mention_id TEXT,
    literal TEXT,
    PRIMARY KEY (observation_id, role, ordinal)
);
CREATE INDEX IF NOT EXISTS ix_ledger_arg_mention ON ledger_argument(mention_id);

CREATE TABLE IF NOT EXISTS ledger_claim (
    observation_id TEXT PRIMARY KEY,
    source_ref TEXT NOT NULL,
    applies_to TEXT NOT NULL,
    value TEXT NOT NULL,
    asserted_chapter INTEGER NOT NULL,
    asserted_offset INTEGER NOT NULL,
    observer_scope_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_ledger_claim_target ON ledger_claim(applies_to);

-- Phase E. No row here is an equality claim; `merged_into` stays the only identity merge.
CREATE TABLE IF NOT EXISTS continuity_edge (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    novel_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    src_kind TEXT NOT NULL,
    src_id TEXT NOT NULL,
    dst_kind TEXT NOT NULL,
    dst_id TEXT NOT NULL,
    timeline_id TEXT NOT NULL,
    story_from_lb REAL NOT NULL,
    story_from_ub REAL NOT NULL,
    story_to_lb REAL NOT NULL,
    story_to_ub REAL NOT NULL,
    learned_chapter INTEGER NOT NULL,
    learned_offset INTEGER NOT NULL,
    evidence TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL,
    confidence REAL NOT NULL DEFAULT 1.0
);
CREATE INDEX IF NOT EXISTS ix_continuity_src ON continuity_edge(novel_id, src_id);
CREATE INDEX IF NOT EXISTS ix_continuity_dst ON continuity_edge(novel_id, dst_id);

-- Phase I. Extraction proposes here; only a promotion gate writes canonical rows.
CREATE TABLE IF NOT EXISTS hypothesis (
    id TEXT PRIMARY KEY,
    novel_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    subject_id TEXT NOT NULL,
    candidate_id TEXT NOT NULL,
    score REAL NOT NULL,
    status TEXT NOT NULL,
    support_json TEXT NOT NULL DEFAULT '[]',
    contradict_json TEXT NOT NULL DEFAULT '[]',
    dependency_json TEXT NOT NULL DEFAULT '[]',
    created_chapter INTEGER NOT NULL,
    created_offset INTEGER NOT NULL,
    revised_chapter INTEGER,
    revised_offset INTEGER
);
CREATE INDEX IF NOT EXISTS ix_hypothesis_subject ON hypothesis(novel_id, kind, subject_id, status);

CREATE TABLE IF NOT EXISTS projection_support (
    canonical_ref TEXT NOT NULL,
    hypothesis_id TEXT NOT NULL,
    evidence_ref TEXT NOT NULL,
    PRIMARY KEY (canonical_ref, hypothesis_id, evidence_ref)
);

-- Phase K. What an agent holds, never what is true.
CREATE TABLE IF NOT EXISTS epistemic_state (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    novel_id TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    attitude TEXT NOT NULL,
    proposition_ref TEXT NOT NULL,
    learned_chapter INTEGER NOT NULL,
    learned_offset INTEGER NOT NULL,
    forgotten_chapter INTEGER,
    forgotten_offset INTEGER,
    story_from_lb REAL NOT NULL,
    story_from_ub REAL NOT NULL,
    story_to_lb REAL NOT NULL,
    story_to_ub REAL NOT NULL,
    communicated_to TEXT,
    evidence TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS ix_epistemic_agent ON epistemic_state(novel_id, agent_id);
CREATE INDEX IF NOT EXISTS ix_epistemic_prop ON epistemic_state(novel_id, proposition_ref);

-- Phase M. Rules are stored and queried, never executed into facts.
CREATE TABLE IF NOT EXISTS world_rule (
    id TEXT PRIMARY KEY,
    novel_id TEXT NOT NULL,
    antecedent TEXT NOT NULL,
    consequent TEXT NOT NULL,
    scope TEXT NOT NULL DEFAULT '',
    story_from_lb REAL NOT NULL,
    story_from_ub REAL NOT NULL,
    story_to_lb REAL NOT NULL,
    story_to_ub REAL NOT NULL,
    source_claim_id TEXT,
    exceptions_json TEXT NOT NULL DEFAULT '[]',
    certainty REAL NOT NULL DEFAULT 0.5
);
CREATE INDEX IF NOT EXISTS ix_world_rule_novel ON world_rule(novel_id, scope);

CREATE TRIGGER IF NOT EXISTS ledger_observation_immutable
BEFORE UPDATE ON ledger_observation
WHEN OLD.superseded_by IS NOT NULL
  OR NEW.id IS NOT OLD.id OR NEW.novel_id IS NOT OLD.novel_id OR NEW.kind IS NOT OLD.kind
  OR NEW.chapter_from IS NOT OLD.chapter_from OR NEW.offset_from IS NOT OLD.offset_from
  OR NEW.chapter_to IS NOT OLD.chapter_to OR NEW.offset_to IS NOT OLD.offset_to
  OR NEW.disc_chapter IS NOT OLD.disc_chapter OR NEW.disc_offset IS NOT OLD.disc_offset
  OR NEW.frame_id IS NOT OLD.frame_id OR NEW.predicate IS NOT OLD.predicate
  OR NEW.modality IS NOT OLD.modality OR NEW.extractor IS NOT OLD.extractor
  OR NEW.extractor_version IS NOT OLD.extractor_version OR NEW.confidence IS NOT OLD.confidence
  OR NEW.evidence_hash IS NOT OLD.evidence_hash
BEGIN SELECT RAISE(ABORT, 'ledger_observation is immutable except superseded_by'); END;
CREATE TRIGGER IF NOT EXISTS ledger_observation_no_delete
BEFORE DELETE ON ledger_observation
BEGIN SELECT RAISE(ABORT, 'ledger_observation rows are never deleted'); END;
CREATE TRIGGER IF NOT EXISTS ledger_argument_immutable
BEFORE UPDATE ON ledger_argument
BEGIN SELECT RAISE(ABORT, 'ledger_argument is immutable'); END;
CREATE TRIGGER IF NOT EXISTS ledger_argument_no_delete
BEFORE DELETE ON ledger_argument
BEGIN SELECT RAISE(ABORT, 'ledger_argument rows are never deleted'); END;
CREATE TRIGGER IF NOT EXISTS ledger_claim_immutable
BEFORE UPDATE ON ledger_claim
BEGIN SELECT RAISE(ABORT, 'ledger_claim is immutable; truth is derived from events'); END;
CREATE TRIGGER IF NOT EXISTS ledger_claim_no_delete
BEFORE DELETE ON ledger_claim
BEGIN SELECT RAISE(ABORT, 'ledger_claim rows are never deleted'); END;
"""


def _evidence_hash(obs: LedgerObservation) -> str:
    """Content hash of what was read, so a re-extraction can be recognised as identical."""
    payload = json.dumps(
        [
            obs.novel_id,
            obs.kind.value,
            obs.chapter_from,
            obs.offset_from,
            obs.chapter_to,
            obs.offset_to,
            obs.predicate,
            [(a.role, a.mention_id, a.literal) for a in obs.arguments],
        ],
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode()).hexdigest()[:16]


class RepresentationMixin:
    conn: sqlite3.Connection

    # Provided by Store; declared so the mixin type-checks on its own.
    def append_event(self, event: ResolutionEvent) -> None: ...
    def next_seq(self) -> int: ...
    def _has_table(self, table_name: str) -> bool: ...

    # ---- Phase C: observation ledger ----------------------------------

    def add_ledger_observation(self, obs: LedgerObservation) -> str:
        """Insert one ledger row and its arguments. Rows are never updated afterwards."""
        self.conn.execute(
            "INSERT INTO ledger_observation(id, novel_id, kind, chapter_from, offset_from, chapter_to,"
            " offset_to, disc_chapter, disc_offset, frame_id, predicate, modality, extractor,"
            " extractor_version, confidence, evidence_hash, superseded_by)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                obs.id,
                obs.novel_id,
                obs.kind.value,
                obs.chapter_from,
                obs.offset_from,
                obs.chapter_to,
                obs.offset_to,
                obs.discourse_pos.chapter,
                obs.discourse_pos.offset,
                obs.frame_id,
                obs.predicate,
                obs.modality.value,
                obs.extractor,
                obs.extractor_version,
                obs.confidence,
                obs.evidence_hash or _evidence_hash(obs),
                None,
            ),
        )
        ordinals: dict[str, int] = {}
        for arg in obs.arguments:
            n = ordinals.get(arg.role, 0)
            ordinals[arg.role] = n + 1
            self.conn.execute(
                "INSERT INTO ledger_argument(observation_id, role, ordinal, mention_id, literal)"
                " VALUES (?,?,?,?,?)",
                (obs.id, arg.role, n, arg.mention_id, arg.literal),
            )
        if isinstance(obs, ClaimObservation):
            asserted = obs.asserted_at or obs.discourse_pos
            self.conn.execute(
                "INSERT INTO ledger_claim(observation_id, source_ref, applies_to, value, asserted_chapter,"
                " asserted_offset, observer_scope_json) VALUES (?,?,?,?,?,?,?)",
                (
                    obs.id,
                    obs.source_ref,
                    obs.applies_to,
                    obs.value,
                    asserted.chapter,
                    asserted.offset,
                    json.dumps(obs.observer_scope),
                ),
            )
            self._claim_verdict_event(obs.id, EventType.CLAIM_ASSERT, ClaimTruth.UNRESOLVED, asserted, "")
        return obs.id

    def add_ledger_observations(self, observations: Sequence[LedgerObservation]) -> int:
        for o in observations:
            self.add_ledger_observation(o)
        return len(observations)

    def _ledger_from_row(self, r: sqlite3.Row) -> LedgerObservation:
        args = [
            ArgumentRef(role=a["role"], mention_id=a["mention_id"], literal=a["literal"])
            for a in self.conn.execute(
                "SELECT * FROM ledger_argument WHERE observation_id=? ORDER BY role, ordinal", (r["id"],)
            )
        ]
        common = dict(
            id=r["id"],
            novel_id=r["novel_id"],
            kind=ObservationKind(r["kind"]),
            chapter_from=r["chapter_from"],
            offset_from=r["offset_from"],
            chapter_to=r["chapter_to"],
            offset_to=r["offset_to"],
            discourse_pos=DiscoursePosition(chapter=r["disc_chapter"], offset=r["disc_offset"]),
            frame_id=r["frame_id"],
            predicate=r["predicate"],
            modality=Modality(r["modality"]),
            extractor=r["extractor"],
            extractor_version=r["extractor_version"],
            confidence=r["confidence"],
            evidence_hash=r["evidence_hash"],
            superseded_by=r["superseded_by"],
            arguments=args,
        )
        kind = ObservationKind(r["kind"])
        if kind is ObservationKind.CLAIM:
            c = self.conn.execute("SELECT * FROM ledger_claim WHERE observation_id=?", (r["id"],)).fetchone()
            if c is not None:
                common.pop("kind")
                return ClaimObservation(
                    **common,
                    source_ref=c["source_ref"],
                    applies_to=c["applies_to"],
                    value=c["value"],
                    asserted_at=DiscoursePosition(chapter=c["asserted_chapter"], offset=c["asserted_offset"]),
                    observer_scope=json.loads(c["observer_scope_json"]),
                )
        if kind is ObservationKind.EVENT:
            common.pop("kind")
            return EventObservation(**common)
        return LedgerObservation(**common)

    def get_ledger_observation(self, obs_id: str) -> LedgerObservation | None:
        r = self.conn.execute("SELECT * FROM ledger_observation WHERE id=?", (obs_id,)).fetchone()
        return self._ledger_from_row(r) if r else None

    def list_ledger_observations(
        self,
        novel_id: str,
        *,
        kind: ObservationKind | None = None,
        frame_id: str | None = None,
        include_superseded: bool = False,
    ) -> list[LedgerObservation]:
        sql = "SELECT * FROM ledger_observation WHERE novel_id=?"
        params: list[object] = [novel_id]
        if kind is not None:
            sql += " AND kind=?"
            params.append(kind.value)
        if frame_id is not None:
            sql += " AND frame_id=?"
            params.append(frame_id)
        if not include_superseded:
            sql += " AND superseded_by IS NULL"
        sql += " ORDER BY chapter_from, offset_from, id"
        return [self._ledger_from_row(r) for r in self.conn.execute(sql, params)]

    def supersede_ledger_observation(self, old_id: str, new_id: str) -> None:
        """Mark `old_id` replaced by a newer extractor version's row. The only permitted ledger update."""
        old = self.get_ledger_observation(old_id)
        new = self.get_ledger_observation(new_id)
        if old is None or new is None:
            raise KeyError("both the superseded and the superseding observation must exist")
        if old.novel_id != new.novel_id or old.kind != new.kind:
            raise ValueError("an observation can only be superseded by one of the same novel and kind")
        if old.superseded_by is not None:
            raise ValueError(f"{old_id} is already superseded by {old.superseded_by}")
        self.conn.execute("UPDATE ledger_observation SET superseded_by=? WHERE id=?", (new_id, old_id))

    def resolved_arguments(self, observation_id: str) -> list[tuple[str, str | None]]:
        """(role, entity id or None) for each argument, resolved through today's mention targets and merges.

        Resolution is a read-time join, which is the point: merging two
        entities changes this answer and leaves every ledger row untouched.
        """
        merged = self.merged_into(self._novel_of_observation(observation_id))  # type: ignore[attr-defined]
        out: list[tuple[str, str | None]] = []
        for a in self.conn.execute(
            "SELECT role, mention_id FROM ledger_argument WHERE observation_id=? ORDER BY role, ordinal",
            (observation_id,),
        ):
            target: str | None = None
            if a["mention_id"]:
                m = self.conn.execute("SELECT target_id FROM mention WHERE id=?", (a["mention_id"],)).fetchone()
                target = m["target_id"] if m else None
                target = merged.get(target, target) if target else None
            out.append((a["role"], target))
        return out

    def _novel_of_observation(self, observation_id: str) -> str:
        r = self.conn.execute("SELECT novel_id FROM ledger_observation WHERE id=?", (observation_id,)).fetchone()
        if r is None:
            raise KeyError(observation_id)
        return str(r["novel_id"])

    # ---- Phase C: claims ----------------------------------------------

    def _claim_verdict_event(
        self,
        claim_id: str,
        etype: EventType,
        verdict: ClaimTruth,
        at: DiscoursePosition,
        evidence: str,
    ) -> None:
        seq = self.next_seq()
        self.append_event(
            ResolutionEvent(
                id=f"claim:{claim_id}:{seq}",
                seq=seq,
                type=etype,
                payload={"claim_id": claim_id, "verdict": verdict.value, "evidence": evidence},
                cause_pos=at,
            )
        )

    def support_claim(self, claim_id: str, at: DiscoursePosition, evidence: str = "") -> None:
        self._claim_verdict_event(claim_id, EventType.CLAIM_ASSERT, ClaimTruth.SUPPORTED, at, evidence)

    def refute_claim(self, claim_id: str, at: DiscoursePosition, evidence: str = "") -> None:
        """Append a CLAIM_REFUTE event. The believed claim row stays: someone did believe it."""
        self._claim_verdict_event(claim_id, EventType.CLAIM_REFUTE, ClaimTruth.REFUTED, at, evidence)

    def claim_truth(self, claim_id: str, at: DiscoursePosition | None = None) -> ClaimTruth:
        """Latest verdict event for the claim at or before `at`; replayed, never stored on the row."""
        verdict = ClaimTruth.UNRESOLVED
        for ev in self.iter_events(at):  # type: ignore[attr-defined]
            if ev.type in (EventType.CLAIM_ASSERT, EventType.CLAIM_REFUTE) and ev.payload.get("claim_id") == claim_id:
                verdict = ClaimTruth(str(ev.payload["verdict"]))
        return verdict

    def list_claims(
        self, novel_id: str, *, applies_to: str | None = None, include_superseded: bool = False
    ) -> list[ClaimObservation]:
        if not self._has_table("ledger_claim"):  # read-only open of a pre-v5 database: no representation tables
            return []
        sql = (
            "SELECT o.* FROM ledger_observation o JOIN ledger_claim c ON c.observation_id=o.id"
            " WHERE o.novel_id=? AND o.kind='CLAIM'"
        )
        params: list[object] = [novel_id]
        if applies_to is not None:
            sql += " AND c.applies_to=?"
            params.append(applies_to)
        if not include_superseded:
            sql += " AND o.superseded_by IS NULL"
        sql += " ORDER BY o.disc_chapter, o.disc_offset, o.id"
        return [c for c in (self._ledger_from_row(r) for r in self.conn.execute(sql, params)) if isinstance(c, ClaimObservation)]

    # ---- Phase D: frames ----------------------------------------------

    def frame_type_of(self, frame_id: str | None) -> FrameType:
        """Frame of a ledger row; no frame, an unknown frame or a pre-frame row is PRIMARY."""
        if not frame_id:
            return FrameType.PRIMARY
        r = self.conn.execute("SELECT frame_type FROM narrative_segment WHERE id=?", (frame_id,)).fetchone()
        return FrameType(r["frame_type"]) if r and r["frame_type"] else FrameType.PRIMARY

    def frame_reliability(self, frame_id: str | None) -> float | None:
        """Narrator/source reliability recorded on the frame; None when unrated or the column is absent (old database)."""
        if not frame_id:
            return None
        try:
            r = self.conn.execute("SELECT frame_reliability FROM narrative_segment WHERE id=?", (frame_id,)).fetchone()
        except sqlite3.OperationalError:
            return None
        return r["frame_reliability"] if r else None

    def frame_chain(self, frame_id: str) -> list[str]:
        """The frame and its ancestors, innermost first; cycle-safe because a bad parent pointer must not hang a query."""
        chain: list[str] = []
        cur: str | None = frame_id
        while cur and cur not in chain:
            chain.append(cur)
            r = self.conn.execute("SELECT parent_segment_id FROM narrative_segment WHERE id=?", (cur,)).fetchone()
            cur = r["parent_segment_id"] if r else None
        return chain

    # ---- Phase E: continuity edges ------------------------------------

    def add_continuity_edge(self, novel_id: str, edge: ContinuityEdge) -> int:
        """Persist a continuity edge. Deliberately writes no event and touches no self row: it is not a merge."""
        iv = edge.interval
        cur = self.conn.execute(
            "INSERT INTO continuity_edge(novel_id, kind, src_kind, src_id, dst_kind, dst_id, timeline_id,"
            " story_from_lb, story_from_ub, story_to_lb, story_to_ub, learned_chapter, learned_offset,"
            " evidence, status, confidence) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                novel_id,
                edge.kind.value,
                edge.src_kind.value,
                edge.src_id,
                edge.dst_kind.value,
                edge.dst_id,
                edge.timeline_id,
                iv.from_lb,
                iv.from_ub,
                iv.to_lb,
                iv.to_ub,
                edge.learned_at_pos.chapter,
                edge.learned_at_pos.offset,
                edge.evidence,
                edge.status.value,
                edge.confidence,
            ),
        )
        return int(cur.lastrowid or 0)

    def list_continuity_edges(
        self,
        novel_id: str,
        *,
        kind: ContinuityKind | None = None,
        src_id: str | None = None,
        dst_id: str | None = None,
        timeline_id: str | None = None,
        status: EdgeStatus | None = None,
    ) -> list[ContinuityEdge]:
        sql = "SELECT * FROM continuity_edge WHERE novel_id=?"
        params: list[object] = [novel_id]
        for col, val in (("kind", kind), ("src_id", src_id), ("dst_id", dst_id), ("timeline_id", timeline_id), ("status", status)):
            if val is not None:
                sql += f" AND {col}=?"
                params.append(val.value if hasattr(val, "value") else val)
        sql += " ORDER BY id"
        return [
            ContinuityEdge(
                kind=ContinuityKind(r["kind"]),
                src_kind=TargetKind(r["src_kind"]),
                src_id=r["src_id"],
                dst_kind=TargetKind(r["dst_kind"]),
                dst_id=r["dst_id"],
                timeline_id=r["timeline_id"],
                interval=FuzzyInterval(
                    from_lb=r["story_from_lb"], from_ub=r["story_from_ub"], to_lb=r["story_to_lb"], to_ub=r["story_to_ub"]
                ),
                learned_at_pos=DiscoursePosition(chapter=r["learned_chapter"], offset=r["learned_offset"]),
                evidence=r["evidence"],
                status=EdgeStatus(r["status"]),
                confidence=r["confidence"],
                source_row_id=int(r["id"]),
            )
            for r in self.conn.execute(sql, params)
        ]

    def set_continuity_edge_status(self, edge_id: int, status: EdgeStatus) -> None:
        self.conn.execute("UPDATE continuity_edge SET status=? WHERE id=?", (status.value, edge_id))

    # ---- Phase I: hypotheses ------------------------------------------

    def add_hypothesis(self, h: Hypothesis) -> None:
        self.conn.execute(
            "INSERT INTO hypothesis(id, novel_id, kind, subject_id, candidate_id, score, status, support_json,"
            " contradict_json, dependency_json, created_chapter, created_offset, revised_chapter, revised_offset)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                h.id,
                h.novel_id,
                h.kind,
                h.subject_id,
                h.candidate_id,
                h.score,
                h.status.value,
                json.dumps(h.support),
                json.dumps(h.contradict),
                json.dumps(h.dependency),
                h.created_pos.chapter,
                h.created_pos.offset,
                h.revised_pos.chapter if h.revised_pos else None,
                h.revised_pos.offset if h.revised_pos else None,
            ),
        )
        self._enforce_hypothesis_top_k(h.novel_id, h.kind, h.subject_id)

    def _enforce_hypothesis_top_k(self, novel_id: str, kind: str, subject_id: str) -> None:
        """Keep the best HYPOTHESIS_TOP_K active candidates; demote the rest to SUPERSEDED, never delete them.

        Enforced in the store rather than asked of callers: every producer
        (retrieval, scorer, collective inference) writes here, and one that
        forgot the bound would silently grow an unranked candidate list.
        """
        rows = self.conn.execute(
            "SELECT id FROM hypothesis WHERE novel_id=? AND kind=? AND subject_id=? AND status='ACTIVE'"
            " ORDER BY score DESC, id",
            (novel_id, kind, subject_id),
        ).fetchall()
        for r in rows[HYPOTHESIS_TOP_K:]:
            self.conn.execute("UPDATE hypothesis SET status='SUPERSEDED' WHERE id=?", (r["id"],))

    def get_hypothesis(self, hyp_id: str) -> Hypothesis | None:
        r = self.conn.execute("SELECT * FROM hypothesis WHERE id=?", (hyp_id,)).fetchone()
        return self._hypothesis_from_row(r) if r else None

    @staticmethod
    def _hypothesis_from_row(r: sqlite3.Row) -> Hypothesis:
        return Hypothesis(
            id=r["id"],
            novel_id=r["novel_id"],
            kind=r["kind"],
            subject_id=r["subject_id"],
            candidate_id=r["candidate_id"],
            score=r["score"],
            status=HypothesisStatus(r["status"]),
            support=json.loads(r["support_json"]),
            contradict=json.loads(r["contradict_json"]),
            dependency=json.loads(r["dependency_json"]),
            created_pos=DiscoursePosition(chapter=r["created_chapter"], offset=r["created_offset"]),
            revised_pos=DiscoursePosition(chapter=r["revised_chapter"], offset=r["revised_offset"] or 0)
            if r["revised_chapter"] is not None
            else None,
        )

    def list_hypotheses(
        self,
        novel_id: str,
        *,
        kind: str | None = None,
        subject_id: str | None = None,
        status: HypothesisStatus | None = None,
    ) -> list[Hypothesis]:
        sql = "SELECT * FROM hypothesis WHERE novel_id=?"
        params: list[object] = [novel_id]
        for col, val in (("kind", kind), ("subject_id", subject_id), ("status", status.value if status else None)):
            if val is not None:
                sql += f" AND {col}=?"
                params.append(val)
        sql += " ORDER BY score DESC, id"
        return [self._hypothesis_from_row(r) for r in self.conn.execute(sql, params)]

    def revise_hypothesis(
        self,
        hyp_id: str,
        *,
        score: float,
        at: DiscoursePosition,
        support: list[str] | None = None,
        contradict: list[str] | None = None,
    ) -> None:
        """Re-score in place (evidence arrived) and re-apply the top-k bound."""
        h = self.get_hypothesis(hyp_id)
        if h is None:
            raise KeyError(hyp_id)
        self.conn.execute(
            "UPDATE hypothesis SET score=?, support_json=?, contradict_json=?, revised_chapter=?, revised_offset=?"
            " WHERE id=?",
            (
                score,
                json.dumps(h.support if support is None else support),
                json.dumps(h.contradict if contradict is None else contradict),
                at.chapter,
                at.offset,
                hyp_id,
            ),
        )
        self._enforce_hypothesis_top_k(h.novel_id, h.kind, h.subject_id)

    def set_hypothesis_status(self, hyp_id: str, status: HypothesisStatus, at: DiscoursePosition | None = None) -> None:
        h = self.get_hypothesis(hyp_id)
        if h is None:
            raise KeyError(hyp_id)
        self.conn.execute(
            "UPDATE hypothesis SET status=?, revised_chapter=COALESCE(?, revised_chapter),"
            " revised_offset=COALESCE(?, revised_offset) WHERE id=?",
            (status.value, at.chapter if at else None, at.offset if at else None, hyp_id),
        )
        if status is HypothesisStatus.ACTIVE:
            self._enforce_hypothesis_top_k(h.novel_id, h.kind, h.subject_id)

    def promote_hypothesis(
        self, hyp_id: str, writer: Callable[[Hypothesis], str], at: DiscoursePosition
    ) -> str:
        """Promote an ACTIVE hypothesis: `writer` writes the canonical row through existing store APIs and returns its ref.

        The hypothesis table never becomes canonical state by itself (replan
        "Canonical projection only via promotion gates"); `projection_support`
        is what lets a later revelation find every canonical row that rested
        on a hypothesis and repair it by dependency.
        """
        h = self.get_hypothesis(hyp_id)
        if h is None:
            raise KeyError(hyp_id)
        if h.status is not HypothesisStatus.ACTIVE:
            raise ValueError(f"only an ACTIVE hypothesis can be promoted; {hyp_id} is {h.status.value}")
        canonical_ref = writer(h)
        self.set_hypothesis_status(hyp_id, HypothesisStatus.PROMOTED, at)
        for sib in self.list_hypotheses(h.novel_id, kind=h.kind, subject_id=h.subject_id, status=HypothesisStatus.ACTIVE):
            self.set_hypothesis_status(sib.id, HypothesisStatus.SUPERSEDED, at)
        for ev in h.support or [""]:
            self.conn.execute(
                "INSERT OR IGNORE INTO projection_support(canonical_ref, hypothesis_id, evidence_ref) VALUES (?,?,?)",
                (canonical_ref, hyp_id, ev),
            )
        return canonical_ref

    def projection_support_for(self, canonical_ref: str) -> list[tuple[str, str]]:
        """(hypothesis id, evidence ref) pairs that justified this canonical row."""
        return [
            (r["hypothesis_id"], r["evidence_ref"])
            for r in self.conn.execute(
                "SELECT hypothesis_id, evidence_ref FROM projection_support WHERE canonical_ref=?"
                " ORDER BY hypothesis_id, evidence_ref",
                (canonical_ref,),
            )
        ]

    # ---- Phase K: epistemic states ------------------------------------

    def add_epistemic_state(self, novel_id: str, st: EpistemicState) -> int:
        iv = st.interval
        cur = self.conn.execute(
            "INSERT INTO epistemic_state(novel_id, agent_id, attitude, proposition_ref, learned_chapter,"
            " learned_offset, forgotten_chapter, forgotten_offset, story_from_lb, story_from_ub, story_to_lb,"
            " story_to_ub, communicated_to, evidence) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                novel_id,
                st.agent_id,
                st.attitude.value,
                st.proposition_ref,
                st.learned_at.chapter,
                st.learned_at.offset,
                st.forgotten_at.chapter if st.forgotten_at else None,
                st.forgotten_at.offset if st.forgotten_at else None,
                iv.from_lb,
                iv.from_ub,
                iv.to_lb,
                iv.to_ub,
                st.communicated_to,
                st.evidence,
            ),
        )
        return int(cur.lastrowid or 0)

    def list_epistemic_states(
        self, novel_id: str, *, agent_id: str | None = None, proposition_ref: str | None = None
    ) -> list[EpistemicState]:
        if not self._has_table("epistemic_state"):  # read-only open of a pre-v5 database: no representation tables
            return []
        sql = "SELECT * FROM epistemic_state WHERE novel_id=?"
        params: list[object] = [novel_id]
        if agent_id is not None:
            sql += " AND agent_id=?"
            params.append(agent_id)
        if proposition_ref is not None:
            sql += " AND proposition_ref=?"
            params.append(proposition_ref)
        sql += " ORDER BY learned_chapter, learned_offset, id"
        return [
            EpistemicState(
                agent_id=r["agent_id"],
                attitude=Attitude(r["attitude"]),
                proposition_ref=r["proposition_ref"],
                learned_at=DiscoursePosition(chapter=r["learned_chapter"], offset=r["learned_offset"]),
                forgotten_at=DiscoursePosition(chapter=r["forgotten_chapter"], offset=r["forgotten_offset"] or 0)
                if r["forgotten_chapter"] is not None
                else None,
                interval=FuzzyInterval(
                    from_lb=r["story_from_lb"], from_ub=r["story_from_ub"], to_lb=r["story_to_lb"], to_ub=r["story_to_ub"]
                ),
                communicated_to=r["communicated_to"],
                evidence=r["evidence"],
                source_row_id=int(r["id"]),
            )
            for r in self.conn.execute(sql, params)
        ]

    # ---- Phase M: world rules -----------------------------------------

    def add_world_rule(self, rule: WorldRule) -> None:
        iv = rule.interval
        self.conn.execute(
            "INSERT OR REPLACE INTO world_rule(id, novel_id, antecedent, consequent, scope, story_from_lb,"
            " story_from_ub, story_to_lb, story_to_ub, source_claim_id, exceptions_json, certainty)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                rule.id,
                rule.novel_id,
                rule.antecedent,
                rule.consequent,
                rule.scope,
                iv.from_lb,
                iv.from_ub,
                iv.to_lb,
                iv.to_ub,
                rule.source_claim_id,
                json.dumps(rule.exceptions),
                rule.certainty,
            ),
        )

    def list_world_rules(self, novel_id: str, *, scope: str | None = None) -> list[WorldRule]:
        sql = "SELECT * FROM world_rule WHERE novel_id=?"
        params: list[object] = [novel_id]
        if scope is not None:
            sql += " AND scope=?"
            params.append(scope)
        return [
            WorldRule(
                id=r["id"],
                novel_id=r["novel_id"],
                antecedent=r["antecedent"],
                consequent=r["consequent"],
                scope=r["scope"],
                interval=FuzzyInterval(
                    from_lb=r["story_from_lb"], from_ub=r["story_from_ub"], to_lb=r["story_to_lb"], to_ub=r["story_to_ub"]
                ),
                source_claim_id=r["source_claim_id"],
                exceptions=json.loads(r["exceptions_json"]),
                certainty=r["certainty"],
            )
            for r in self.conn.execute(sql + " ORDER BY id", params)
        ]

    def possible_consequences(self, novel_id: str, *, scope: str | None = None, position: float | None = None) -> list[WorldRule]:
        """Rules whose validity window may cover `position`. Read-only by construction: a consequent is a
        possibility offered to a caller, and this method writes nothing."""
        rules = self.list_world_rules(novel_id, scope=scope)
        if position is None:
            return rules
        return [r for r in rules if r.interval.contains(position) is not Certainty.EXCLUDED]
