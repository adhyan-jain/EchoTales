"""Deterministic validators for `SceneBreakdown` provenance, dialogue completeness, and literal-simile hygiene."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from echotales.pipeline.knowledge.breakdown.context_pack import SceneContextPack
from echotales.pipeline.knowledge.breakdown.schema import (
    EvidenceSpan,
    MustNotShow,
    ReviewFlag,
    SceneBreakdown,
)
from echotales.pipeline.knowledge.common import norm

_SIMILE_RE = re.compile(
    r"\b(?:like|as\s+(?:if|though)|resembl(?:e|ed|ing)|as\s+a)\s+([a-z0-9' -]{3,40})",
    re.I,
)
_METAPHOR_AMBIENT_RE = re.compile(
    r"\b(?:(?:black\s+)?velvet\s+curtain|(?:crimson|silken|blood-red)\s+(?:veil|curtain|shroud)|(?:['‘“])?(?:veil|curtain|shroud)(?:['’”])?)\b",
    re.I,
)


def _scrub_inline_figurative(
    text: str,
    ev: EvidenceSpan,
    bd: SceneBreakdown,
    mns_existing_toks: set[str],
    blocks: dict[int, str],
    source_tag: str,
) -> str:
    """Strip literal simile/ambient-metaphor phrases from text and mirror them into `must_not_show`."""
    out = text
    for pat in (_SIMILE_RE, _METAPHOR_AMBIENT_RE):
        while True:
            m = pat.search(out)
            if not m:
                break
            veh = (m.group(1) if pat.groups else m.group(0)).strip(" .,;:")
            veh_toks = _content_tokens(veh)
            if veh_toks and not (veh_toks & mns_existing_toks) and is_evidence_verbatim(ev, blocks):
                bd.must_not_show.append(
                    MustNotShow(
                        item=veh,
                        reason=f"Sanitized figurative phrase inside {source_tag} — must not be drawn physically.",
                        applies_to_blocks=[ev.block_index],
                        evidence=ev,
                    )
                )
                mns_existing_toks |= veh_toks
            out = (out[: m.start()] + " " + out[m.end() :]).strip(" ,;:-")
    return out
_STOPWORDS = frozenset({
    "the", "and", "with", "that", "this", "from", "into", "were", "was", "have", "has", "just",
    "only", "like", "very", "such", "piece", "kind", "sort", "form", "way", "still", "more",
    "all", "some", "there", "been", "they", "their", "them", "what", "which", "about", "made",
})


@dataclass(slots=True)
class ValidationReport:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    verbatim_total: int = 0
    verbatim_ok: int = 0

    @property
    def valid(self) -> bool:
        return not self.errors

    @property
    def verbatim_rate(self) -> float:
        return self.verbatim_ok / self.verbatim_total if self.verbatim_total else 1.0


def is_evidence_verbatim(ev: EvidenceSpan, blocks_by_index: dict[int, str]) -> bool:
    """Return True iff `ev.quote` (>= 3 chars) appears verbatim inside `blocks_by_index[ev.block_index]`."""
    if ev.block_index not in blocks_by_index:
        return False
    q = norm(ev.quote).strip(" .,;:\"'“”‘’…!?-")
    if len(q) < 3:
        return False
    return q in norm(blocks_by_index[ev.block_index])


def _check_evidence(ev: EvidenceSpan, blocks_by_index: dict[int, str], path: str, rep: ValidationReport) -> None:
    rep.verbatim_total += 1
    if ev.block_index not in blocks_by_index:
        rep.errors.append(f"{path}: block_index {ev.block_index} outside scene blocks")
        return
    q = norm(ev.quote).strip(" .,;:\"'“”‘’…!?-")
    min_len = 2 if path.startswith("utterances[") else 3
    if len(q) < min_len:
        raw_q = ev.quote.strip()
        if path.startswith("utterances[") and ("…" in raw_q or ".." in raw_q) and raw_q in blocks_by_index[ev.block_index]:
            return
        rep.errors.append(f"{path}: quote too short/empty ({ev.quote!r})")
        return
    blk_norm = norm(blocks_by_index[ev.block_index])
    if q not in blk_norm:
        rep.errors.append(f"{path}: quote {ev.quote!r} not verbatim in block {ev.block_index}")
        return
    rep.verbatim_ok += 1


def _content_tokens(text: str) -> set[str]:
    return {t for t in re.findall(r"[a-z]{4,}", text.lower()) if t not in _STOPWORDS}


def validate_breakdown(
    bd: SceneBreakdown,
    pack: SceneContextPack,
    *,
    sanitize_similes: bool = True,
) -> ValidationReport:
    """Validate provenance, speaker/addressee rules, quote coverage, and figurative object guards."""
    rep = ValidationReport()
    blocks = pack.blocks_by_index

    # 1. Verify verbatim evidence across every fact in the breakdown
    _check_evidence(bd.time.evidence, blocks, "time", rep)
    _check_evidence(bd.location.evidence, blocks, "location", rep)

    declared_refs: set[str] = {"NARRATOR", "SELF", "UNKNOWN"}
    group_ids: set[str] = set()

    for i, p in enumerate(bd.participants.named):
        _check_evidence(p.evidence, blocks, f"participants.named[{i}]({p.entity_id})", rep)
        declared_refs.add(p.entity_id)

    for i, g in enumerate(bd.participants.groups):
        _check_evidence(g.evidence, blocks, f"participants.groups[{i}]({g.group_id})", rep)
        group_ids.add(g.group_id)
        declared_refs.add(g.group_id)
        declared_refs.add(f"GROUP:{g.group_id}")

    for i, s in enumerate(bd.participants.speaker_slots):
        _check_evidence(s.evidence, blocks, f"participants.speaker_slots[{i}]({s.slot_id})", rep)
        declared_refs.add(s.slot_id)
        if s.member_of and s.member_of not in group_ids:
            rep.errors.append(f"speaker_slots[{i}]({s.slot_id}): member_of={s.member_of!r} not in participants.groups")

    for i, sp in enumerate(bd.spatial_layout):
        _check_evidence(sp.evidence, blocks, f"spatial_layout[{i}]", rep)
        if sp.subject_ref not in declared_refs:
            rep.warnings.append(f"spatial_layout[{i}]: subject_ref {sp.subject_ref!r} not in declared participants/groups")

    for i, bt in enumerate(bd.beats):
        _check_evidence(bt.evidence, blocks, f"beats[{i}]", rep)

    for i, obj in enumerate(bd.object_states):
        _check_evidence(obj.evidence, blocks, f"object_states[{i}]({obj.object_id})", rep)

    for i, fig in enumerate(bd.figurative_spans):
        _check_evidence(fig.evidence, blocks, f"figurative_spans[{i}]", rep)

    for i, mns in enumerate(bd.must_not_show):
        _check_evidence(mns.evidence, blocks, f"must_not_show[{i}]", rep)

    # 2. Check utterances: speaker != addressee, resolved refs, verbatim evidence, coverage
    seen_line_ids: set[str] = set()
    for i, u in enumerate(bd.utterances):
        seen_line_ids.add(u.line_id)
        _check_evidence(u.evidence, blocks, f"utterances[{i}]({u.line_id})", rep)
        if u.gender_evidence is not None:
            _check_evidence(u.gender_evidence, blocks, f"utterances[{i}]({u.line_id}).gender", rep)
        elif u.gender != "unknown":
            rep.warnings.append(f"utterances[{i}]({u.line_id}): missing gender_evidence for gender={u.gender}")
        if not u.speaker_ref.strip():
            rep.errors.append(f"utterances[{i}]({u.line_id}): empty speaker_ref")
        elif u.speaker_ref not in declared_refs:
            rep.warnings.append(f"utterances[{i}]({u.line_id}): speaker_ref {u.speaker_ref!r} undeclared")
        if u.kind == "speech" and u.speaker_ref == u.addressee_ref and u.speaker_ref not in ("UNKNOWN", "SELF"):
            rep.errors.append(f"utterances[{i}]({u.line_id}): speech speaker_ref == addressee_ref ({u.speaker_ref!r})")

    # Check every substantive pre-extracted quote has an utterance
    for q in pack.extracted_quotes:
        inner = q["quote"].strip("“”\"' ").strip()
        # Single-word mid-sentence scare/emphasis quotes without terminal punctuation can be omitted unless in own line
        words = inner.split()
        is_substantive = len(words) >= 3 or (len(inner) >= 4 and inner[-1] in ".!?…,")
        if is_substantive and q["line_id"] not in seen_line_ids:
            rep.errors.append(f"missing utterance for quote {q['line_id']}: {inner[:50]!r}")

    # 3. Figurative-object safety guard: figurative vehicles must NOT leak into physical object_states
    fig_tokens: list[tuple[set[str], EvidenceSpan, str]] = []
    for fig in bd.figurative_spans:
        toks = _content_tokens(fig.non_literal_vehicle) - _content_tokens(fig.literal_subject)
        if toks:
            fig_tokens.append((toks, fig.evidence, fig.non_literal_vehicle))

    # Also sweep raw prose for uncaptured "like a ..." similes so figurative phrases warn loudly
    mns_existing_toks = _content_tokens(" ".join(f"{m.item} {m.reason}" for m in bd.must_not_show))
    loc_obj_same_blk: dict[int, set[str]] = {}
    for obj in bd.object_states:
        loc_obj_same_blk.setdefault(obj.evidence.block_index, set()).update(_content_tokens(obj.name + " " + obj.state_description))
    vd_toks = _content_tokens(" ".join(bd.location.visual_details))

    for bidx, text in blocks.items():
        for m in _SIMILE_RE.finditer(text):
            phrase = m.group(1).strip(" .,;:")
            toks = _content_tokens(phrase)
            if toks and not any(toks & _content_tokens(f.non_literal_vehicle + " " + f.span_text) for f in bd.figurative_spans):
                rep.warnings.append(f"block {bidx}: potential uncaptured simile phrase {m.group(0)!r}")
                if (
                    sanitize_similes
                    and not (toks & mns_existing_toks)
                    and (toks & (loc_obj_same_blk.get(bidx, set()) | vd_toks))
                ):
                    bd.must_not_show.append(
                        MustNotShow(
                            item=f"literal {phrase}",
                            reason="Sanitized uncaptured prose simile phrase echoed in scene description.",
                            applies_to_blocks=[bidx],
                            evidence=EvidenceSpan(block_index=bidx, quote=m.group(0)),
                        )
                    )
                    mns_existing_toks |= toks

    if sanitize_similes:
        for toks, ev, veh in fig_tokens:
            if is_evidence_verbatim(ev, blocks) and not (toks & mns_existing_toks):
                bd.must_not_show.append(
                    MustNotShow(
                        item=veh,
                        reason="Mirrored figurative simile/metaphor vehicle — must not be drawn physically.",
                        applies_to_blocks=[ev.block_index],
                        evidence=ev,
                    )
                )
                mns_existing_toks |= toks

    if sanitize_similes and fig_tokens:
        bd.location.visual_details = [
            vd
            for vd in bd.location.visual_details
            if not any(len(_content_tokens(vd) & toks) >= 1 for toks, _ev, _v in fig_tokens)
        ]

    # Strip inline simile/metaphor comparisons (e.g. "flapping like war flag", "black velvet curtain") cleanly
    if sanitize_similes:
        cleaned_vds: list[str] = []
        for vd in bd.location.visual_details:
            vd_clean = _scrub_inline_figurative(
                vd, bd.location.evidence, bd, mns_existing_toks, blocks, "visual_details"
            )
            if vd_clean:
                cleaned_vds.append(vd_clean)
        bd.location.visual_details = cleaned_vds

        for obj in bd.object_states:
            cleaned_desc = _scrub_inline_figurative(
                obj.state_description, obj.evidence, bd, mns_existing_toks, blocks, "object_state"
            )
            obj.state_description = cleaned_desc or "present"

    kept_objs = []
    mns_existing = {norm(m.item) for m in bd.must_not_show}
    for obj in bd.object_states:
        name_toks = _content_tokens(obj.name)
        desc_toks = _content_tokens(obj.state_description)
        leaked = next(
            (
                (v, ev)
                for toks, ev, v in fig_tokens
                if len(name_toks & toks) >= 2 or (len((name_toks | desc_toks) & toks) >= 1 and obj.evidence.block_index == ev.block_index)
            ),
            None,
        )
        if leaked is not None:
            veh, ev = leaked
            msg = f"figurative vehicle {veh!r} promoted to physical object_state {obj.name!r}"
            rep.errors.append(msg)
            if sanitize_similes:
                bd.review_flags.append(ReviewFlag(field=f"object_states:{obj.object_id}", severity="warning", message=msg))
                if norm(veh) not in mns_existing and is_evidence_verbatim(ev, blocks):
                    bd.must_not_show.append(
                        MustNotShow(
                            item=veh,
                            reason="Sanitized figurative simile/metaphor vehicle — must not be drawn physically.",
                            applies_to_blocks=[ev.block_index],
                            evidence=ev,
                        )
                    )
                    mns_existing.add(norm(veh))
                continue
        kept_objs.append(obj)
    if sanitize_similes and len(kept_objs) != len(bd.object_states):
        bd.object_states = kept_objs

    return rep
