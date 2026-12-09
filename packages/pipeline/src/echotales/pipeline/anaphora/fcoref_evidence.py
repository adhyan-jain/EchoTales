"""Local coreference evidence extraction (E1, MIT-licensed `biu-nlp/f-coref`).

Feeds chapter-local pronoun and nominal coreference links from a local model as
Mention evidence on top of EchoTales' incremental resolver, obeying:
  - NN1: strictly chapter-local and segment/layer-scoped; never clusters or
    merges distinct Self entities across chapters.
  - NN4: every pronoun and generic/relational nominal receives an AliasType
    with `enters_graph=False` and never enters `alias_binding`.
  - NN9: precision over recall; clusters touching multiple conflicting
    resolved entities are declined by default (`conflict_policy="decline"`).
"""

from __future__ import annotations

import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from echotales.core.enums import AliasType, ReferenceMode, SpanType, TargetKind
from echotales.core.models import MAIN_TIMELINE, Block, Mention, NarrativeSegment
from echotales.core.store import Store
from echotales.pipeline.ingest.normalize import comparison_key, non_name_reason
from echotales.pipeline.mentions import load_or_seed
from echotales.pipeline.mentions.alias_type import classify_alias_type
from echotales.pipeline.mentions.lexicon import Lexicon

log = logging.getLogger(__name__)

_MALE_3SG_PRONOUNS = frozenset({"he", "him", "his", "himself"})
_FEMALE_3SG_PRONOUNS = frozenset({"she", "her", "hers", "herself"})
_THIRD_SINGULAR_PRONOUNS = _MALE_3SG_PRONOUNS | _FEMALE_3SG_PRONOUNS
_FIRST_SINGULAR_PRONOUNS = frozenset({"i", "me", "my", "mine", "myself"})
_SECOND_PERSON_PRONOUNS = frozenset({"you", "your", "yours", "yourself"})
_REJECTED_PRONOUNS = frozenset(
    {
        "it",
        "its",
        "itself",
        "they",
        "them",
        "their",
        "theirs",
        "themselves",
        "we",
        "us",
        "our",
        "ours",
        "ourselves",
    }
)
_PLURAL_DETERMINER = re.compile(
    r"^(?:these|those|both|two|three|four|five|six|several|many|some|all|most|few)\b",
    re.I,
)
_POSSESSIVE_LED_NP = re.compile(
    r"^(?:my|your|our|his|her|their|its|the\s+(?:two|three|four|five|pair|couple))\b",
    re.I,
)
_POSSESSIVE_CLITIC_TAIL = re.compile(r"^(?:['\u2019]s|['\u2019])(?=\W|$)")
_MALE_HONORIFIC_RE = re.compile(
    r"^(?:mr|sir|lord|master|father|brother|uncle|king|prince)\.?\b",
    re.I,
)
_FEMALE_HONORIFIC_RE = re.compile(
    r"^(?:mrs|miss|ms|lady|madam|madame|mother|sister|aunt|queen|princess)\.?\b",
    re.I,
)
_PLURAL_HEAD_NOUN = re.compile(
    r"(?:men|women|people|sisters|brothers|girls|boys|children|parents|friends|"
    r"gentlemen|ladies|servants|officers|soldiers|guests|others)$",
    re.I,
)
_PERSON_ENTITY_LABELS = frozenset({"", "character", "person"})
_DEFAULT_MODES = frozenset({"3sg_pron", "nom"})
_DEFAULT_MAX_ANCHOR_DISTANCE = 1500
_MAX_CHUNK_CHARS = 12_000
FCOREF_MODEL_ID = "biu-nlp/f-coref"


class LocalCorefPredictor(Protocol):
    """Produces character-offset coreference clusters per input text."""

    def predict_clusters(self, texts: Sequence[str]) -> list[list[list[tuple[int, int]]]]: ...


@dataclass(slots=True)
class FCorefReport:
    """Summary of coreference evidence mentions attached across processed chapters."""

    chapters: int = 0
    clusters_seen: int = 0
    clusters_accepted: int = 0
    declined_conflicts: int = 0
    declined_unanchored: int = 0
    skipped_layer_boundary: int = 0
    added: int = 0


class FCorefPredictor:
    """Lazy wrapper around `fastcoref.FCoref` with `transformers` 5.x shim and CUDA unload."""

    def __init__(self, *, model_name: str = FCOREF_MODEL_ID, device: str | None = None) -> None:
        self.model_name = model_name
        self._requested_device = device
        self._model: Any = None

    def _ensure_loaded(self) -> Any:
        if self._model is not None:
            return self._model
        import torch
        from fastcoref import FCoref
        from fastcoref.coref_models.modeling_fcoref import FCorefModel

        # transformers >= 5.x expects `all_tied_weights_keys` during weight tying inspection.
        if not hasattr(FCorefModel, "all_tied_weights_keys"):
            FCorefModel.all_tied_weights_keys = {}
        dev = self._requested_device or ("cuda" if torch.cuda.is_available() else "cpu")
        self._model = FCoref(model_name_or_path=self.model_name, device=dev, enable_progress_bar=False)
        return self._model

    def predict_clusters(self, texts: Sequence[str]) -> list[list[list[tuple[int, int]]]]:
        if not texts:
            return []
        model = self._ensure_loaded()
        preds = model.predict(texts=list(texts))
        return [p.get_clusters(as_strings=False) for p in preds]

    def unload(self) -> None:
        if self._model is None:
            return
        self._model = None
        try:
            import torch

            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        except Exception:
            pass


def classify_coref_span(
    surface: str,
    *,
    lexicon: Lexicon | None = None,
) -> tuple[str, AliasType] | None:
    """Classify a candidate span from a coreference cluster, enforcing NN4.

    Returns `(mode_tag, AliasType)` or `None` when the span should be ignored
    (plural, neuter, overly long clause, or non-pronoun rigid name).
    Every pronoun and generic nominal is guaranteed `AliasType.enters_graph == False`.
    """
    s = surface.strip()
    if not s or "\n" in s:
        return None
    low = s.casefold()
    if low in _REJECTED_PRONOUNS:
        return None
    if low in _THIRD_SINGULAR_PRONOUNS:
        return ("3sg_pron", AliasType.GENERIC_DESCRIPTOR)
    if low in _FIRST_SINGULAR_PRONOUNS:
        return ("1sg_pron", AliasType.GENERIC_DESCRIPTOR)
    if low in _SECOND_PERSON_PRONOUNS:
        return ("2_pron", AliasType.GENERIC_DESCRIPTOR)
    if non_name_reason(s) in ("pronoun", "interjection"):
        return None
    words = s.split()
    if len(words) > 5 or len(s) > 48:
        return None
    if any(ch in s for ch in '",;!?()[]'):
        return None
    if _PLURAL_DETERMINER.match(s) or _POSSESSIVE_LED_NP.match(s) or _PLURAL_HEAD_NOUN.search(words[-1].strip(".,'s")):
        return None
    alias_type, _conf = classify_alias_type(s, lexicon=lexicon)
    if alias_type.enters_graph:
        return ("prop", alias_type)
    return ("nom", alias_type)


def _story_block_layout(blocks: Sequence[Block]) -> tuple[str, list[tuple[int, int, int]]]:
    """Join story-content blocks with `\\n\\n` matching coref_score/Chapter coordinate space."""
    parts: list[str] = []
    ranges: list[tuple[int, int, int]] = []
    pos = 0
    for block in blocks:
        if not block.block_type.is_story_content:
            continue
        if parts:
            pos += 2
        start = pos
        end = start + len(block.text)
        parts.append(block.text)
        ranges.append((start, end, block.index))
        pos = end
    return "\n\n".join(parts), ranges


def _chunk_blocks_for_chapter(
    blocks: Sequence[Block],
    *,
    max_chars: int = _MAX_CHUNK_CHARS,
) -> list[tuple[str, int, list[tuple[int, int, int]]]]:
    """Split a long chapter at block boundaries so Longformer stays under token limit."""
    full_text, ranges = _story_block_layout(blocks)
    if not ranges:
        return []
    if len(full_text) <= max_chars:
        return [(full_text, 0, ranges)]

    story_blocks = [b for b in blocks if b.block_type.is_story_content]
    chunks: list[tuple[str, int, list[tuple[int, int, int]]]] = []
    cur_start = ranges[0][0]
    cur_end = ranges[0][1]
    cur_ranges = [ranges[0]]

    for rng in ranges[1:]:
        prospective_len = rng[1] - cur_start
        if prospective_len > max_chars and cur_ranges:
            chunks.append((full_text[cur_start:cur_end], cur_start, cur_ranges))
            cur_start = rng[0]
            cur_ranges = [rng]
        else:
            cur_ranges.append(rng)
        cur_end = rng[1]
    if cur_ranges:
        chunks.append((full_text[cur_start:cur_end], cur_start, cur_ranges))
    del story_blocks
    return chunks


def _timeline_of(chapter_num: float, block_index: int, segments: Sequence[NarrativeSegment]) -> str:
    for seg in segments:
        if (seg.chapter_from, seg.offset_from) <= (chapter_num, block_index) <= (seg.chapter_to, seg.offset_to):
            return seg.timeline_id
    return MAIN_TIMELINE


def _abs_to_block(pos: int, block_ranges: Sequence[tuple[int, int, int]]) -> tuple[int, int] | None:
    for lo, hi, bi in block_ranges:
        if lo <= pos <= hi:
            return bi, pos - lo
    return None


def _is_person_anchor(mention: Mention) -> bool:
    if not mention.target_id or not mention.alias_type.enters_graph:
        return False
    if mention.alias_type is AliasType.RELATIONAL_DEICTIC:
        return False
    label = (mention.entity_label or "").casefold()
    return label in _PERSON_ENTITY_LABELS


def _span_matches_anchor(ch_text: str, a: int, b: int, mlo: int, mhi: int) -> bool:
    """Return True when `[a, b)` denotes `[mlo, mhi)` as its head rather than modifying a post-head noun."""
    if max(a, mlo) >= min(b, mhi):
        return False
    if b > mhi:
        tail = ch_text[mhi:b].strip()
        # Reject possessive-modifier NPs ("Elizabeth's brother") and conjoined/post-modified spans
        # while allowing bare possessive clitics ("Mr. Bennet 's") or trailing punctuation.
        tail_wo_clitic = _POSSESSIVE_CLITIC_TAIL.sub("", tail).strip()
        if any(ch.isalnum() for ch in tail_wo_clitic):
            return False
    return True


def _pronoun_gender(surface: str) -> str | None:
    low = surface.strip().casefold()
    if low in _MALE_3SG_PRONOUNS:
        return "M"
    if low in _FEMALE_3SG_PRONOUNS:
        return "F"
    return None


def _honorific_gender(text: str) -> str | None:
    s = text.strip()
    if _FEMALE_HONORIFIC_RE.match(s):
        return "F"
    if _MALE_HONORIFIC_RE.match(s):
        return "M"
    return None


def apply_coref_evidence(
    store: Store,
    novel_id: str,
    *,
    chapters: Sequence[float] | None = None,
    predictor: LocalCorefPredictor | None = None,
    lexicon: Lexicon | None = None,
    allow_modes: frozenset[str] = _DEFAULT_MODES,
    conflict_policy: str = "decline",
    max_anchor_distance: int | None = _DEFAULT_MAX_ANCHOR_DISTANCE,
    device: str | None = None,
    commit_every: int = 25,
) -> FCorefReport:
    """Attach chapter-local pronoun and nominal mentions using a local coref predictor.

    Obeys NN1 (no cross-chapter clustering; never merges Self entities), NN4
    (never writes to `alias_binding`; forces `enters_graph=False`), and NN9
    (`conflict_policy="decline"` skips clusters touching >1 resolved entity).
    """
    if conflict_policy not in ("decline", "nearest"):
        raise ValueError(f"conflict_policy must be 'decline' or 'nearest', got {conflict_policy!r}")

    lex = lexicon if lexicon is not None else load_or_seed(None)
    report = FCorefReport()

    ch_nums = (
        sorted(float(c) for c in chapters)
        if chapters is not None
        else [float(r["number"]) for r in store.conn.execute(
            "SELECT number FROM chapter WHERE novel_id=? ORDER BY number", (novel_id,)
        ).fetchall()]
    )
    if not ch_nums:
        return report

    chapter_objs = {c: store.get_chapter(novel_id, c) for c in ch_nums}
    chunks_by_ch: dict[float, list[tuple[str, int, list[tuple[int, int, int]]]]] = {}
    all_texts: list[str] = []
    text_index: list[tuple[float, int, list[tuple[int, int, int]]]] = []
    for c in ch_nums:
        ch_obj = chapter_objs.get(c)
        if ch_obj is None:
            continue
        ch_chunks = _chunk_blocks_for_chapter(ch_obj.blocks)
        chunks_by_ch[c] = ch_chunks
        for chunk_text, ch_offset, rngs in ch_chunks:
            all_texts.append(chunk_text)
            text_index.append((c, ch_offset, rngs))

    if not all_texts:
        return report

    owns_predictor = predictor is None
    active_predictor: LocalCorefPredictor = (
        predictor if predictor is not None else FCorefPredictor(device=device)
    )
    try:
        raw_clusters_list = active_predictor.predict_clusters(all_texts)
    finally:
        if owns_predictor and isinstance(active_predictor, FCorefPredictor):
            active_predictor.unload()

    clusters_by_ch: dict[float, list[list[tuple[int, int]]]] = {c: [] for c in ch_nums}
    for (c, ch_offset, _rngs), raw_clusters in zip(text_index, raw_clusters_list, strict=True):
        for cl in raw_clusters:
            clusters_by_ch[c].append([(a + ch_offset, b + ch_offset) for a, b in cl])

    segments = store.get_segments(novel_id)

    for idx_ch, ch_num in enumerate(ch_nums, start=1):
        ch_obj = chapter_objs.get(ch_num)
        if ch_obj is None:
            continue
        report.chapters += 1
        ch_text, block_ranges = _story_block_layout(ch_obj.blocks)
        if not block_ranges:
            continue
        starts = {bi: lo for lo, _hi, bi in block_ranges}

        existing = store.get_mentions(novel_id, ch_num)
        abs_mentions: list[tuple[int, int, Mention]] = []
        occupied_resolved: list[tuple[int, int]] = []
        unresolved_spans: list[tuple[int, int, Mention]] = []
        for m in existing:
            if m.block_index not in starts:
                continue
            lo = starts[m.block_index] + m.offset
            hi = lo + len(m.text)
            abs_mentions.append((lo, hi, m))
            if m.target_id is not None:
                occupied_resolved.append((lo, hi))
            else:
                unresolved_spans.append((lo, hi, m))

        new_mentions: list[Mention] = []
        updated_rows: list[tuple[str, str, str, float, str, str]] = []
        seq = len(existing) + 10_000

        for cl in clusters_by_ch.get(ch_num, ()):
            report.clusters_seen += 1
            anchors: list[tuple[int, int, Mention]] = []
            for a, b in cl:
                if b <= a or a < 0 or b > len(ch_text):
                    continue
                for mlo, mhi, m in abs_mentions:
                    if _is_person_anchor(m) and _span_matches_anchor(ch_text, a, b, mlo, mhi):
                        anchors.append((a, b, m))
                        break
            if not anchors:
                report.declined_unanchored += 1
                continue

            anchor_targets = {m.target_id for _, _, m in anchors if m.target_id}
            if conflict_policy == "decline" and len(anchor_targets) > 1:
                report.declined_conflicts += 1
                continue

            pron_genders = {
                g
                for a, b in cl
                if 0 <= a < b <= len(ch_text) and (g := _pronoun_gender(ch_text[a:b])) is not None
            }
            if len(pron_genders) > 1:
                report.declined_conflicts += 1
                continue

            anchor_genders = {
                g for _a, _b, m in anchors if (g := _honorific_gender(m.text)) is not None
            }
            if len(anchor_genders) == 1 and pron_genders and pron_genders != anchor_genders:
                report.declined_conflicts += 1
                continue

            accepted_in_cluster = False
            for a, b in cl:
                if b <= a or a < 0 or b > len(ch_text):
                    continue
                if any(max(a, olo) < min(b, ohi) for olo, ohi in occupied_resolved):
                    continue
                loc = _abs_to_block(a, block_ranges)
                if loc is None:
                    continue
                bi, off_in_block = loc
                tl = _timeline_of(ch_num, bi, segments)
                same_tl_anchors = [
                    anc for anc in anchors if _timeline_of(ch_num, anc[2].block_index, segments) == tl
                ]
                if not same_tl_anchors:
                    report.skipped_layer_boundary += 1
                    continue

                if max_anchor_distance is not None:
                    near_anchors = [
                        anc
                        for anc in same_tl_anchors
                        if min(abs(a - anc[0]), abs(a - anc[1])) <= max_anchor_distance
                    ]
                    if not near_anchors:
                        continue
                else:
                    near_anchors = same_tl_anchors

                surf = ch_text[a:b]
                kind_res = classify_coref_span(surf, lexicon=lex)
                if kind_res is None:
                    continue
                kind, alias_type = kind_res
                if kind not in allow_modes:
                    continue
                # NN4: guaranteed non-graph-entering; never enter alias_binding.
                if alias_type.enters_graph:
                    alias_type = AliasType.GENERIC_DESCRIPTOR

                tl_targets = {anc[2].target_id for anc in near_anchors}
                if conflict_policy == "decline" and len(tl_targets) > 1:
                    continue

                if len(tl_targets) == 1:
                    chosen = near_anchors[0][2]
                else:
                    preceding = [anc for anc in near_anchors if anc[0] <= a]
                    chosen = (
                        max(preceding, key=lambda x: x[0])[2]
                        if preceding
                        else min(near_anchors, key=lambda x: abs(x[0] - a))[2]
                    )

                # Prefer resolving an existing unresolved Mention (e.g. from multichannel
                # proposal detection) in-place rather than leaving an unresolved singleton.
                match_idx: int | None = None
                for idx_u, (ulo, uhi, um) in enumerate(unresolved_spans):
                    if ulo == a and uhi == b:
                        match_idx = idx_u
                        break
                    if (a <= ulo and uhi <= b) or (ulo <= a and b <= uhi):
                        u_kind = classify_coref_span(um.text, lexicon=lex)
                        if u_kind is not None and u_kind[0] == kind:
                            match_idx = idx_u
                            break

                if match_idx is not None:
                    ulo, uhi, um = unresolved_spans.pop(match_idx)
                    assert chosen.target_id is not None
                    updated_rows.append(
                        (
                            TargetKind.SELF.value,
                            chosen.target_id,
                            chosen.local_group_id or chosen.id,
                            0.80,
                            chosen.method.value,
                            um.id,
                        )
                    )
                    occupied_resolved.append((ulo, uhi))
                    accepted_in_cluster = True
                    continue

                seq += 1
                new_mentions.append(
                    Mention(
                        id=f"{novel_id}:{ch_num:g}:fc{seq}",
                        novel_id=novel_id,
                        segment_id=chosen.segment_id,
                        chapter=ch_num,
                        offset=off_in_block,
                        text=surf,
                        alias_type=alias_type,
                        span_type=SpanType.NARRATION_ACTION,
                        reference_mode=ReferenceMode.PRESENT,
                        speaker_self_id=None,
                        target_kind=TargetKind.SELF,
                        target_id=chosen.target_id,
                        local_group_id=chosen.local_group_id or chosen.id,
                        confidence=0.80,
                        method=chosen.method,
                        block_index=bi,
                        entity_label="character",
                        end_offset=off_in_block + len(surf),
                        search_key=comparison_key(surf),
                        detector="fcoref",
                        model_id=FCOREF_MODEL_ID,
                    )
                )
                occupied_resolved.append((a, b))
                accepted_in_cluster = True

            if accepted_in_cluster:
                report.clusters_accepted += 1

        if updated_rows:
            store.conn.executemany(
                "UPDATE mention SET target_kind=?, target_id=?, local_group_id=?, confidence=?, method=? "
                "WHERE id=?",
                updated_rows,
            )
            report.added += len(updated_rows)
        if new_mentions:
            store.add_mentions(new_mentions)
            report.added += len(new_mentions)
        if idx_ch % commit_every == 0:
            store.conn.commit()

    store.conn.commit()
    return report
