"""E3 Inference Layer: attributed claims, temporal transitions, retractions, and observer belief state.

Extracts quote-verified relations, role/state transitions, and attributed belief claims
per chapter window via the local model tier (`ModelClient` / `LLMRouter`), stores them in
EchoTales' bitemporal core graph (`relation`, `attribute`, `observation`, `resolution_event`),
and answers character/reader queries via `StateResolver.state_of()` plus deterministic
epistemic filtering.
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass
from typing import Any, cast

from echotales.core.enums import (
    OBSERVER_READER,
    AssertedBy,
    EventType,
    TargetKind,
    TruthStatus,
)
from echotales.core.interval import FuzzyInterval
from echotales.core.models import (
    Attribute,
    DiscoursePosition,
    Observation,
    Relation,
    ResolutionEvent,
    Self,
    StateOfResult,
)
from echotales.core.readset import observable_ref
from echotales.core.state import StateResolver
from echotales.core.store import Store
from echotales.pipeline.knowledge.common import (
    artifact_id,
    has_artifact,
    model_id_of,
    norm,
    put_artifact,
    quote_in,
)
from echotales.pipeline.llm.base import LLMParseError, LLMRequest, capability_scale
from echotales.pipeline.llm.tasks import Task
from pydantic import BaseModel, Field

log = logging.getLogger(__name__)

SINGLE_VALUED_CLAIM_KEYS = frozenset(
    {"role", "title", "marital_status", "location", "affiliation", "status", "occupation"}
)
_WINDOW_CHARS = 7500
_ENTITY_KEY_CLEAN = re.compile(r"[^a-z0-9 ]+")
_BARE_PRONOUNS = frozenset(
    {
        "i",
        "me",
        "my",
        "mine",
        "myself",
        "you",
        "your",
        "yours",
        "he",
        "him",
        "his",
        "himself",
        "she",
        "her",
        "hers",
        "herself",
        "it",
        "its",
        "itself",
        "we",
        "us",
        "our",
        "they",
        "them",
        "their",
        "this",
        "that",
        "these",
        "those",
    }
)


class ExtractedRelation(BaseModel):
    quote: str
    subject: str
    relation_type: str
    object: str
    witnesses: list[str] = Field(default_factory=list)
    observer: str = "reader"
    truth_status: str = "TRUE"
    is_transition: bool = False
    contradicts_earlier: bool = False
    block: int | None = None


class ExtractedClaim(BaseModel):
    quote: str
    subject: str
    key: str
    value: str
    witnesses: list[str] = Field(default_factory=list)
    observer: str = "reader"
    truth_status: str = "TRUE"
    is_transition: bool = False
    contradicts_earlier: bool = False
    retracted_claim_hint: str = ""
    block: int | None = None


class ChapterClaimsOut(BaseModel):
    witnesses_present: list[str] = Field(default_factory=list)
    relations: list[ExtractedRelation] = Field(default_factory=list)
    claims: list[ExtractedClaim] = Field(default_factory=list)


class StateProbeAnswerOut(BaseModel):
    rationale: str = ""
    answer: str = ""


@dataclass(slots=True)
class ClaimsExtractReport:
    chapters: int = 0
    skipped: int = 0
    windows: int = 0
    relations_added: int = 0
    claims_added: int = 0
    observations_added: int = 0
    transitions_closed: int = 0
    retracted: int = 0
    rejected_quote: int = 0
    rejected_entity: int = 0
    seconds: float = 0.0


def _complete_with_client[SchemaT: BaseModel](
    client: Any,
    task: Task,
    prompt: str,
    schema: type[SchemaT],
    *,
    novel_id: str = "",
    chapter: float | None = None,
    max_tokens: int = 1200,
    system: str = "",
) -> SchemaT:
    """Invoke either `ModelClient` (`complete(task, prompt, schema, ...)`) or `LLMRouter`."""
    if not hasattr(client, "complete"):
        raise TypeError(f"Unsupported client object: {type(client).__name__}")
    for attempt in range(2):
        cap = max_tokens if attempt == 0 else max(max_tokens, 1600)
        try:
            try:
                res = client.complete(
                    task,
                    prompt,
                    schema,
                    novel_id=novel_id,
                    chapter=chapter,
                    max_tokens=cap,
                )
                return cast(SchemaT, res.value)
            except TypeError:
                req = LLMRequest(
                    stage=task.value,
                    prompt=prompt,
                    system=system,
                    max_tokens=cap,
                )
                res = client.complete(req, schema, novel_id=novel_id, chapter=chapter)
                return cast(SchemaT, res.value)
        except LLMParseError as exc:
            log.warning(
                "LLMParseError in %s (%s ch=%s, attempt=%d): %s",
                schema.__name__,
                novel_id,
                chapter,
                attempt + 1,
                exc,
            )
    if schema is StateProbeAnswerOut:
        return cast(SchemaT, StateProbeAnswerOut(rationale="LLMParseError", answer="Unknown"))
    return schema()


def _build_entity_lookup(store: Store, novel_id: str) -> tuple[dict[str, Self], dict[str, str]]:
    """Return `(self_by_id, normalized_name -> self_id)` across Selves and aliases."""
    selves = store.all_selves(novel_id)
    by_id = {e.id: e for e in selves}
    name_map: dict[str, str] = {}
    for e in selves:
        for form in (e.canonical_label,):
            k = norm(form)
            if k:
                name_map.setdefault(k, e.id)
        for b in store.get_aliases_for(e.kind, e.id):
            k = norm(b.alias)
            if k:
                name_map.setdefault(k, e.id)
    return by_id, name_map


def _resolve_entity_id(
    surface: str,
    by_id: dict[str, Self],
    name_map: dict[str, str],
) -> str | None:
    s = norm(surface)
    if not s or s in _BARE_PRONOUNS:
        return None
    if s in name_map:
        return name_map[s]
    # Word-boundary fallback over known aliases (never match short substrings inside unrelated words).
    cleaned = _ENTITY_KEY_CLEAN.sub(" ", s).strip()
    if not cleaned or cleaned in _BARE_PRONOUNS:
        return None
    if cleaned in name_map:
        return name_map[cleaned]
    if len(cleaned) < 3:
        return None
    s_pat = re.compile(rf"\b{re.escape(cleaned)}\b")
    matches = []
    for alias_k, eid in name_map.items():
        if len(alias_k) < 3 or alias_k in _BARE_PRONOUNS:
            continue
        if s_pat.search(alias_k) or re.search(rf"\b{re.escape(alias_k)}\b", cleaned):
            matches.append(eid)
    unique = set(matches)
    if len(unique) == 1:
        return next(iter(unique))
    return None


def _resolve_observer_id(
    observer: str,
    by_id: dict[str, Self],
    name_map: dict[str, str],
) -> str:
    low = norm(observer)
    if not low or low in ("reader", "narrator", "system", "unknown"):
        return OBSERVER_READER
    eid = _resolve_entity_id(observer, by_id, name_map)
    return eid if eid is not None else OBSERVER_READER


def _witness_set(
    fact_witnesses: list[str],
    obs_id: str,
    present_ids: set[str],
    by_id: dict[str, Self],
    name_map: dict[str, str],
) -> set[str]:
    non_reader = [
        w for w in fact_witnesses
        if norm(w) not in ("", "reader", "narrator", "system", "unknown")
    ]
    if non_reader:
        wids = {
            wid
            for w in non_reader
            if (wid := _resolve_entity_id(w, by_id, name_map)) is not None
        }
        return wids | ({obs_id} if obs_id != OBSERVER_READER else set())
    if obs_id != OBSERVER_READER:
        return {obs_id}
    return present_ids


def _truth_status(raw: str) -> TruthStatus:
    up = raw.strip().upper()
    if up == "FALSE":
        return TruthStatus.FALSE
    if up == "CLAIMED":
        return TruthStatus.CLAIMED
    return TruthStatus.TRUE


def _split_long_block(text: str, max_chars: int) -> list[str]:
    """Split oversized single-block chapters along newline/sentence boundaries."""
    if len(text) <= max_chars:
        return [text]
    chunks: list[str] = []
    cur: list[str] = []
    cur_len = 0
    for para in text.splitlines():
        p = para.strip()
        if not p:
            continue
        if len(p) > max_chars:
            if cur:
                chunks.append("\n".join(cur))
                cur, cur_len = [], 0
            # Split extra-long single paragraph on sentence breaks.
            sentences = re.split(r"(?<=[.!?])\s+", p)
            s_buf: list[str] = []
            s_len = 0
            for sent in sentences:
                if s_buf and s_len + len(sent) + 1 > max_chars:
                    chunks.append(" ".join(s_buf))
                    s_buf, s_len = [], 0
                s_buf.append(sent)
                s_len += len(sent) + 1
            if s_buf:
                chunks.append(" ".join(s_buf))
            continue
        if cur and cur_len + len(p) + 1 > max_chars:
            chunks.append("\n".join(cur))
            cur, cur_len = [], 0
        cur.append(p)
        cur_len += len(p) + 1
    if cur:
        chunks.append("\n".join(cur))
    return chunks or [text[:max_chars]]


def _windows_for_chapter(blocks: list[Any], *, max_chars: int | None = None, scale: float | None = None) -> list[tuple[str, str, list[int]]]:
    """Group chapter story blocks into bounded windows `(tagged_text, plain_text, block_indices)`."""
    if max_chars is None:
        # 7,500 chars was a 7B-context limit; scaled by the provider's declared context (floor 1.0).
        max_chars = int(_WINDOW_CHARS * (capability_scale() if scale is None else scale))
    story_blocks = [b for b in blocks if b.block_type.is_story_content and b.text.strip()]
    if not story_blocks:
        return []
    out: list[tuple[str, str, list[int]]] = []
    cur_tagged: list[str] = []
    cur_plain: list[str] = []
    cur_idx: list[int] = []
    cur_len = 0
    for b in story_blocks:
        for seg in _split_long_block(b.text.strip(), max_chars):
            line = f"#{b.index}: {seg}"
            if cur_tagged and cur_len + len(line) > max_chars:
                out.append(("\n".join(cur_tagged), "\n".join(cur_plain), cur_idx))
                cur_tagged, cur_plain, cur_idx, cur_len = [], [], [], 0
            cur_tagged.append(line)
            cur_plain.append(seg)
            cur_idx.append(b.index)
            cur_len += len(line) + 1
    if cur_tagged:
        out.append(("\n".join(cur_tagged), "\n".join(cur_plain), cur_idx))
    return out


def _norm_punct(text: str) -> str:
    return re.sub(r"\s+([,.;:!?\'\"])", r"\1", norm(text))


def _quote_matches(quote: str, text: str) -> bool:
    """Match verbatim quote even when source text has spaced punctuation (e.g. `Name ,`)."""
    if quote_in(quote, text):
        return True
    q = _norm_punct(quote).strip(" .,;:\"'…")
    return len(q) >= 8 and q in _norm_punct(text)


def _prompt_window(entities: list[str], tagged_window: str, scale: float | None = None) -> str:
    # 35 entities / 5 relations / 7 claims were sized for the 4,096-token local model; a provider that declares a
    # larger `ModelCapabilities` scales them (floor 1.0, so Track A prompts are byte-identical).
    k = capability_scale() if scale is None else scale
    n_cast, n_rel, n_claims = int(35 * k), int(5 * k), int(7 * k)
    cast = ", ".join(entities[:n_cast]) if entities else "(none pre-identified; use character/object names stated in passage)"
    return (
        f"Known entities in scope: {cast}\n\n"
        f"Extract ONLY facts EXPLICITLY stated in the passage as compact JSON (at most {n_rel} relations and {n_claims} claims; empty arrays if none).\n"
        "NEVER invent roles, traits, or marital_status (like 'single') unless literally stated, and DO NOT extract non-events like 'did not witness' or 'unaware'.\n"
        "Focus strictly on:\n"
        "1. Relations: family/kinship (`parent`, `child`, `sibling`, `spouse`, `engaged`), social/organizational (`employer`, `subordinate`, `member`, `ally`, `enemy`, `suitor`, `deceived`, `colleague`, `teacher`).\n"
        "2. Durable states & transitions: `role`, `title`, `affiliation`, `marital_status`, `location` (for characters AND for named items/objects inside containers or moved between places — ALWAYS use the exact Known entity/item as `subject`, `key`='location', `value`=<place/container>), `accusation`, `belief`, `secret`, and exposed lies/contradictions.\n"
        "DO NOT extract fleeting sensations, desires/intents, or decorative props.\n"
        "Field rules:\n"
        "- quote (FIRST): copy an EXACT verbatim substring from the passage text (10-100 chars, no `#N:` prefix) proving the fact.\n"
        "- subject / object: ALWAYS use an exact name from 'Known entities in scope' (resolve pronouns like 'he'/'she' to the character; if an item inside a container is described/moved, use that Known item as subject).\n"
        "- value: crisp 1-6 word value (when an object is placed/moved, state the exact container/place name).\n"
        "- witnesses: REQUIRED list of SPECIFIC CHARACTER NAMES from 'Known entities in scope' who directly saw, heard, or performed THAT quoted event (NEVER put 'reader' or 'narrator' in witnesses; omit anyone who left earlier, stayed absent, or was unaware).\n"
        "- observer: 'reader' for objective narrative facts, or the SPECIFIC character name if held as a private/subjective belief.\n"
        "- truth_status: 'TRUE' (established fact), 'CLAIMED' (unverified rumor/accusation/assertion), 'FALSE' (exposed falsehood).\n"
        "- is_transition: true whenever a character role/title/affiliation/marital_status OR a character/item location changes or replaces an earlier state.\n"
        "- contradicts_earlier: true ONLY when new evidence/letter/testimony explicitly disproves a prior claim or lie (set retracted_claim_hint).\n\n"
        f"Passage:\n{tagged_window}"
    )


def _log_retract(store: Store, novel_id: str, chapter: float, detail: dict[str, Any]) -> None:
    cur_seq = store.next_seq()
    ev = ResolutionEvent(
        id=f"{novel_id}:retract:{cur_seq}",
        seq=cur_seq,
        type=EventType.RETRACT,
        payload=detail,
        cause_pos=DiscoursePosition(chapter=int(chapter), offset=0),
        confidence=1.0,
    )
    store.append_event(ev)


def _norm_key(raw: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", raw.casefold()).strip("_") or "status"


def _stem_overlap(a: str, b: str) -> bool:
    wa = {w[:5] for w in re.findall(r"[a-z]+", norm(a)) if len(w) >= 4}
    wb = {w[:5] for w in re.findall(r"[a-z]+", norm(b)) if len(w) >= 4}
    return bool(wa & wb)


def extract_claims_for_novel(
    store: Store,
    client: Any,
    novel_id: str,
    *,
    chapters: list[float] | None = None,
    force: bool = False,
) -> ClaimsExtractReport:
    """Extract quote-verified relations, state transitions, retractions, and observations."""
    t0 = time.perf_counter()
    report = ClaimsExtractReport()
    model = model_id_of(client)
    scale = capability_scale(client)
    by_id, name_map = _build_entity_lookup(store, novel_id)

    ch_nums = (
        sorted(chapters)
        if chapters is not None
        else [ch.number for ch in store.iter_chapters(novel_id)]
    )

    for ch_num in ch_nums:
        art = artifact_id("e3_claims", novel_id, model, f"{ch_num:g}")
        if not force and has_artifact(store, art):
            report.skipped += 1
            continue
        ch_obj = store.get_chapter(novel_id, ch_num)
        if ch_obj is None:
            continue

        windows = _windows_for_chapter(ch_obj.blocks, scale=scale)
        if not windows:
            continue
        report.chapters += 1

        # Entities mentioned in this chapter keep entity prompts grounded across all TargetKinds.
        ch_mentions = store.get_mentions(novel_id, ch_num)
        active_labels = sorted(
            {
                by_id[m.target_id].canonical_label
                for m in ch_mentions
                if m.target_id and m.target_id in by_id
            }
        )
        if not active_labels:
            active_labels = [e.canonical_label for e in list(by_id.values())[:25]]

        for tagged, plain, _block_idx in windows:
            report.windows += 1
            # Refresh entity lookup in case earlier chapters resolved aliases
            out: ChapterClaimsOut = _complete_with_client(
                client,
                Task.READER,
                _prompt_window(active_labels, tagged, scale),
                ChapterClaimsOut,
                novel_id=novel_id,
                chapter=ch_num,
                max_tokens=900,
            )

            present_ids: set[str] = set()
            for w_name in out.witnesses_present:
                wid = _resolve_entity_id(w_name, by_id, name_map)
                if wid:
                    present_ids.add(wid)

            pos = DiscoursePosition(chapter=int(ch_num), offset=0)

            for er in out.relations:
                if not _quote_matches(er.quote, plain):
                    report.rejected_quote += 1
                    continue
                src_id = _resolve_entity_id(er.subject, by_id, name_map)
                dst_id = _resolve_entity_id(er.object, by_id, name_map)
                if not src_id or not dst_id or src_id == dst_id:
                    report.rejected_entity += 1
                    continue
                obs_id = _resolve_observer_id(er.observer, by_id, name_map)
                ts = _truth_status(er.truth_status)
                rel_type = _norm_key(er.relation_type)

                existing_rels = store.get_relations(src_id)
                if er.contradicts_earlier:
                    for existing_rel in existing_rels:
                        if (
                            existing_rel.source_row_id is not None
                            and existing_rel.retracted_at is None
                            and existing_rel.learned_at_pos.chapter < ch_num
                            and (existing_rel.dst_self == dst_id or existing_rel.type == rel_type)
                        ):
                            store.retract_relation(existing_rel.source_row_id, pos)
                            report.retracted += 1
                            _log_retract(
                                store,
                                novel_id,
                                ch_num,
                                {"kind": "relation", "row_id": existing_rel.source_row_id, "type": existing_rel.type},
                            )

                if er.is_transition:
                    for existing_rel in existing_rels:
                        if (
                            existing_rel.source_row_id is not None
                            and existing_rel.retracted_at is None
                            and existing_rel.interval.to_ub > ch_num
                            and existing_rel.type in ("engaged", "spouse", rel_type)
                            and existing_rel.interval.from_lb < ch_num
                        ):
                            closed = FuzzyInterval(
                                from_lb=existing_rel.interval.from_lb,
                                from_ub=existing_rel.interval.from_ub,
                                to_lb=ch_num,
                                to_ub=ch_num,
                            )
                            store.set_relation_interval(existing_rel.source_row_id, closed)
                            report.transitions_closed += 1

                already_active_rel = any(
                    r.dst_self == dst_id
                    and r.type == rel_type
                    and r.retracted_at is None
                    and r.interval.to_ub > ch_num
                    and r.truth_status is ts
                    for r in existing_rels
                )
                rel = Relation(
                    src_self=src_id,
                    dst_self=dst_id,
                    type=rel_type,
                    interval=FuzzyInterval.open_ended(ch_num),
                    learned_at_pos=pos,
                    observer_id=OBSERVER_READER,
                    asserted_by=AssertedBy.CHARACTER if obs_id != OBSERVER_READER else AssertedBy.NARRATOR,
                    truth_status=ts,
                    evidence=f'"{er.quote[:160]}" [ch{ch_num:g}]',
                    confidence=0.80,
                )
                if not already_active_rel:
                    store.add_relation(novel_id, rel)
                    report.relations_added += 1

                ref = observable_ref(rel)
                for wid in _witness_set(er.witnesses, obs_id, present_ids, by_id, name_map):
                    if wid != OBSERVER_READER:
                        store.add_observation(Observation(observer_id=wid, fact_ref=ref, learned_at_pos=pos))
                        report.observations_added += 1

            for ec in out.claims:
                if not _quote_matches(ec.quote, plain):
                    report.rejected_quote += 1
                    continue
                subj_id = _resolve_entity_id(ec.subject, by_id, name_map)
                if not subj_id:
                    report.rejected_entity += 1
                    continue
                obs_id = _resolve_observer_id(ec.observer, by_id, name_map)
                key = _norm_key(ec.key)
                ts = _truth_status(ec.truth_status)
                # Enforce EGIS attributed-claims discipline: uncorroborated character
                # assertions (dialogue quotes or self/identity claims) remain CLAIMED
                # until narrator-confirmed or refuted.
                quoted_speech = ('"' in ec.quote or "'" in ec.quote or "“" in ec.quote) and obs_id != OBSERVER_READER
                if (
                    not ec.contradicts_earlier
                    and (quoted_speech or key in ("claimed_identity", "accusation"))
                    and ts is TruthStatus.TRUE
                ):
                    ts = TruthStatus.CLAIMED
                existing_attrs = store.get_attributes(TargetKind.SELF, subj_id)

                if ec.contradicts_earlier:
                    hint = ec.retracted_claim_hint or ec.value
                    for existing_attr in existing_attrs:
                        if (
                            existing_attr.source_row_id is not None
                            and existing_attr.retracted_at is None
                            and existing_attr.learned_at_pos.chapter < ch_num
                            and (
                                existing_attr.key == key
                                or existing_attr.truth_status is TruthStatus.CLAIMED
                                or _stem_overlap(existing_attr.value, hint)
                            )
                        ):
                            store.retract_attribute(existing_attr.source_row_id, pos)
                            report.retracted += 1
                            _log_retract(
                                store,
                                novel_id,
                                ch_num,
                                {
                                    "kind": "attribute",
                                    "row_id": existing_attr.source_row_id,
                                    "target_id": subj_id,
                                    "key": existing_attr.key,
                                },
                            )

                if ec.is_transition or key in SINGLE_VALUED_CLAIM_KEYS:
                    for existing_attr in existing_attrs:
                        if (
                            existing_attr.source_row_id is not None
                            and existing_attr.retracted_at is None
                            and existing_attr.key == key
                            and norm(existing_attr.value) != norm(ec.value)
                            and existing_attr.interval.from_lb < ch_num
                            and existing_attr.interval.to_ub > ch_num
                        ):
                            closed = FuzzyInterval(
                                from_lb=existing_attr.interval.from_lb,
                                from_ub=existing_attr.interval.from_ub,
                                to_lb=ch_num,
                                to_ub=ch_num,
                            )
                            store.set_attribute_interval(existing_attr.source_row_id, closed)
                            report.transitions_closed += 1

                val_clean = ec.value.strip()[:200]
                already_active_attr = any(
                    a.key == key
                    and norm(a.value) == norm(val_clean)
                    and a.retracted_at is None
                    and a.interval.to_ub > ch_num
                    and a.truth_status is ts
                    for a in existing_attrs
                )
                attr = Attribute(
                    target_kind=TargetKind.SELF,
                    target_id=subj_id,
                    key=key,
                    value=val_clean,
                    interval=FuzzyInterval.open_ended(ch_num),
                    learned_at_pos=pos,
                    observer_id=OBSERVER_READER,
                    asserted_by=AssertedBy.CHARACTER if obs_id != OBSERVER_READER else AssertedBy.NARRATOR,
                    truth_status=ts,
                    evidence=f'"{ec.quote[:160]}" [ch{ch_num:g}]',
                    confidence=0.80,
                )
                if not already_active_attr:
                    store.add_attribute(novel_id, attr)
                    report.claims_added += 1

                ref = observable_ref(attr)
                for wid in _witness_set(ec.witnesses, obs_id, present_ids, by_id, name_map):
                    if wid != OBSERVER_READER:
                        store.add_observation(Observation(observer_id=wid, fact_ref=ref, learned_at_pos=pos))
                        report.observations_added += 1

        put_artifact(store, art, {"chapter": ch_num, "model": model})
        store.conn.commit()

    report.seconds = round(time.perf_counter() - t0, 2)
    return report


def format_epistemic_context(
    store: Store,
    novel_id: str,
    *,
    query_chapter: float,
    observer_name: str = "reader",
    focus_entities: list[str] | None = None,
) -> str:
    """Compile strictly `(query_chapter, observer)`-gated facts via `StateResolver.state_of()`."""
    by_id, name_map = _build_entity_lookup(store, novel_id)
    obs_id = _resolve_observer_id(observer_name, by_id, name_map)
    kpos = DiscoursePosition(chapter=int(query_chapter), offset=0)
    resolver = StateResolver(store, novel_id)
    obs_times = store.observations_for(obs_id) if obs_id != OBSERVER_READER else {}

    target_ids: list[str] = []
    if focus_entities:
        for fn in focus_entities:
            eid = _resolve_entity_id(fn, by_id, name_map)
            if eid and eid not in target_ids:
                target_ids.append(eid)
    if not target_ids:
        target_ids = [
            e.id
            for e in store.all_selves(novel_id)
            if e.first_attested_pos.chapter <= query_chapter
        ][:20]

    lines: list[str] = [
        f"Query Story Chapter: {query_chapter:g} | Observer: {observer_name} ({obs_id})"
    ]
    for tid in target_ids:
        ent = by_id.get(tid)
        if ent is None:
            continue
        st: StateOfResult = resolver.state_of(
            tid, position=query_chapter, knowledge_pos=kpos, observer_id=obs_id
        )
        # Preserve closed-by-unseen-event beliefs when querying a character observer,
        # and surface earlier witnessed/known closed states so temporal comparisons are clear.
        attrs = dict(st.attributes)
        all_attrs = store.get_attributes(TargetKind.SELF, tid)
        closed_history: list[str] = []
        if obs_id != OBSERVER_READER:
            by_key_latest: dict[str, tuple[float, str]] = {}
            for a in all_attrs:
                if a.key in attrs:
                    continue
                if a.retracted_at is not None and a.retracted_at <= kpos:
                    continue
                if a.learned_at_pos > kpos:
                    continue
                seen_at = obs_times.get(observable_ref(a))
                if seen_at is not None and seen_at <= kpos:
                    prev = by_key_latest.get(a.key)
                    if prev is None or seen_at.chapter >= prev[0]:
                        by_key_latest[a.key] = (float(seen_at.chapter), a.value)
            for k, (ch_seen, v) in by_key_latest.items():
                attrs[k] = f"{v} (observed @ ch{ch_seen:g}; no subsequent change observed by {observer_name})"

        for a in all_attrs:
            if a.retracted_at is not None and a.retracted_at <= kpos:
                continue
            if a.learned_at_pos > kpos:
                continue
            if (
                a.interval.to_ub <= query_chapter
                and a.key in attrs
                and norm(attrs[a.key].split(" (observed @")[0]) != norm(a.value)
                and (
                    obs_id == OBSERVER_READER
                    or (observable_ref(a) in obs_times and obs_times[observable_ref(a)] <= kpos)
                )
            ):
                closed_history.append(f"{a.key}={a.value} [ch{a.interval.from_lb:g}->ch{a.interval.to_ub:g}]")

        attr_learned: dict[str, float] = {}
        for a in all_attrs:
            if (
                a.retracted_at is None
                and a.learned_at_pos <= kpos
                and a.key in st.attributes
                and norm(st.attributes[a.key]) == norm(a.value)
            ):
                attr_learned[a.key] = float(a.learned_at_pos.chapter)

        claimed_keys = {
            a.key
            for a in all_attrs
            if a.retracted_at is None and a.truth_status is TruthStatus.CLAIMED and a.key in attrs and attrs[a.key] == a.value
        }
        rel_strs = [f"{rt} -> {by_id[dst].canonical_label if dst in by_id else dst}" for rt, dst in st.relationships]
        attr_strs = []
        for k, v in sorted(attrs.items()):
            tag = " [CLAIMED]" if k in claimed_keys else ""
            ch_tag = f" [learned @ ch{attr_learned[k]:g}]" if k in attr_learned and k in st.attributes else ""
            attr_strs.append(f"{k}={v}{tag}{ch_tag}")

        claim_strs = [
            f"{c.key}={c.value} [CLAIMED by {c.asserted_by.value}]"
            for c in st.claims
            if c.retracted_at is None or c.retracted_at > kpos
        ]
        # Surface retractions visible up to `query_chapter` cleanly without hiding them as true.
        retracted_notes = []
        for a in all_attrs:
            if (
                a.retracted_at is not None
                and a.retracted_at <= kpos
                and (obs_id == OBSERVER_READER or observable_ref(a) in obs_times)
            ):
                retracted_notes.append(f"RETRACTED@{a.retracted_at.chapter:g}({a.key}={a.value})")
        for r in store.get_relations(tid):
            if (
                r.retracted_at is not None
                and r.retracted_at <= kpos
                and (obs_id == OBSERVER_READER or observable_ref(r) in obs_times)
            ):
                dst_label = by_id[r.dst_self].canonical_label if r.dst_self in by_id else r.dst_self
                retracted_notes.append(f"RETRACTED@{r.retracted_at.chapter:g}({r.type}->{dst_label})")

        if st.aliases or attr_strs or claim_strs or rel_strs or closed_history or retracted_notes:
            lines.append(f"\nEntity: {ent.canonical_label}")
            if st.aliases:
                lines.append(f"  Known aliases: {', '.join(st.aliases[:8])}")
            if attr_strs:
                lines.append(f"  States/Roles: {'; '.join(attr_strs)}")
            if claim_strs:
                lines.append(f"  Unconfirmed character claims: {'; '.join(claim_strs)}")
            if closed_history:
                lines.append(f"  Prior states (now superseded): {'; '.join(closed_history[-5:])}")
            if rel_strs:
                lines.append(f"  Relations: {'; '.join(rel_strs)}")
            if retracted_notes:
                lines.append(f"  Exposed falsehoods: {'; '.join(retracted_notes)}")
        elif obs_id != OBSERVER_READER:
            lines.append(f"\nEntity: {ent.canonical_label}\n  Observer {observer_name} has NO observed facts about this identity up to ch {query_chapter:g}.")

    return "\n".join(lines)


def answer_probe_e3(
    store: Store,
    client: Any,
    novel_id: str,
    *,
    question: str,
    query_chapter: float,
    observer_name: str = "reader",
    focus_entities: list[str] | None = None,
) -> StateProbeAnswerOut:
    """Answer a narrative state/ToM/retraction question solely from observer/time-scoped KG state."""
    kg_context = format_epistemic_context(
        store,
        novel_id,
        query_chapter=query_chapter,
        observer_name=observer_name,
        focus_entities=focus_entities,
    )
    prompt = (
        f"{kg_context}\n\n"
        f"Question: {question}\n"
        "Answer concisely and directly based STRICTLY on the facts visible to the specified observer up to the queried chapter. "
        "Reason strictly from that observer's epistemic state:\n"
        "- Do NOT assume unseen future events happened.\n"
        "- ONLY if a state explicitly says '(observed @ chX; no subsequent change observed by ...)' AND there is no move action or `Prior states (now superseded)` for that entity, that observer believes it remained in that state.\n"
        "- If `Prior states (now superseded)` is listed, or an observed relocation/watch action shows it was moved to a new location `[learned @ chN]`, the entity DID change state in this observer's view.\n"
        "- If an observer has NO observed facts about an identity or connection at all, state clearly that they do not know it.\n"
        "- If a belief was retracted after an earlier chapter, treat it according to what holds at the queried chapter."
    )
    return _complete_with_client(
        client,
        Task.READER,
        prompt,
        StateProbeAnswerOut,
        novel_id=novel_id,
        chapter=query_chapter,
        max_tokens=300,
    )
