"""Phase 3 orchestration: the three-layer mention detector.

Layer 1 (NER) and layer 2 (gazetteer) run over every chapter; layer 3 (LLM
sweep) is gated. The layers are merged with the gazetteer winning on overlap:
a confirmed alias matched exactly is higher-precision evidence than a
statistical span, and it also carries a target id the NER span does not.

The gazetteer is rebuilt at window boundaries rather than per chapter. That is
the compounding mechanism -- as the confirmed alias set grows, an increasing
share of mentions resolve by exact match at zero cost.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

from echotales.core.enums import (
    AliasType,
    ReferenceMode,
    ResolutionMethod,
    SpanType,
)
from echotales.core.models import Chapter, Mention
from echotales.core.store import Store
from echotales.pipeline.config import Settings, get_settings
from echotales.pipeline.ingest.normalize import comparison_key, non_name_reason
from echotales.pipeline.llm.tasks import Task
from echotales.pipeline.mentions.alias_type import classify_alias_type
from echotales.pipeline.mentions.chapter_ner import (
    NameCache,
    VocabularyDetector,
    chunk_text,
    extract_chapter_names,
)
from echotales.pipeline.mentions.commonness import (
    CommonnessProfile,
    build_profile,
    credit_surfaces,
    looks_like_credit,
)
from echotales.pipeline.mentions.gazetteer import Gazetteer, seed_from_lexicon
from echotales.pipeline.mentions.hybrid import HybridDetector, build_hybrid_detector
from echotales.pipeline.mentions.lexicon import Lexicon
from echotales.pipeline.mentions.ner import (
    HeuristicDetector,
    MentionDetector,
    NerSpan,
    get_detector,
)
from echotales.pipeline.mentions.ner_classify import ClassifyCache, LlmNameClassifier
from echotales.pipeline.mentions.parenthetical import (
    find_parentheticals,
)
from echotales.pipeline.mentions.proposers import (
    ProposalChannel,
    is_first_person_narration_text,
    propose_all_channels,
)
from echotales.pipeline.mentions.referentiality import merge_and_filter_proposals
from echotales.pipeline.mentions.seed import seed_from_volume
from echotales.pipeline.spans import classify_chapter

log = logging.getLogger(__name__)


@dataclass(slots=True)
class MentionReport:
    novel_id: str
    chapters: int = 0
    mentions: int = 0
    by_alias_type: dict[str, int] = field(default_factory=dict)
    by_method: dict[str, int] = field(default_factory=dict)
    dropped_generic: int = 0
    gazetteer_size: int = 0
    parentheticals: dict[str, int] = field(default_factory=dict)
    #: Share of mentions resolved by exact gazetteer match, per window. The
    #: compounding curve -- expected to rise as reading proceeds.
    gazetteer_hit_rate_by_window: list[tuple[int, float]] = field(default_factory=list)
    dropped_common_noun: int = 0
    dropped_credit: int = 0
    #: Pronouns, contractions and interjections refused by `non_name_reason` (the detector trims them before this).
    dropped_non_name: int = 0
    credit_surfaces: set[str] = field(default_factory=set)
    #: Layer 1 provenance. `llm_calls` is 0 on a deterministic run.
    detector_name: str = ""
    llm_calls: int = 0
    llm_surfaces: int = 0
    llm_rejected: int = 0
    #: Hybrid detector only: candidates per route (accept, reject, classifier_accept, classifier_reject). Empty on the
    #: legacy path. The escalation rate (non-negotiable 7) is the classifier share of this.
    hybrid_routes: dict[str, int] = field(default_factory=dict)

    def summary(self) -> str:
        lines = [
            f"{self.novel_id}: {self.mentions:,} mentions over {self.chapters} chapters",
            "  by alias type: "
            + ", ".join(f"{k}={v}" for k, v in sorted(self.by_alias_type.items())),
            "  by method: " + ", ".join(f"{k}={v}" for k, v in sorted(self.by_method.items())),
            f"  generic descriptors dropped: {self.dropped_generic:,}",
            f"  common nouns dropped: {self.dropped_common_noun:,}  "
            f"credits dropped: {self.dropped_credit:,}",
            f"  final gazetteer size: {self.gazetteer_size:,}",
            f"  layer 1: {self.detector_name or 'heuristic'}  "
            f"llm calls={self.llm_calls:,}  surfaces kept={self.llm_surfaces:,}  "
            f"rejected={self.llm_rejected:,}",
        ]
        if self.hybrid_routes:
            lines.append("  hybrid routes: " + ", ".join(f"{k}={v}" for k, v in sorted(self.hybrid_routes.items())))
        if self.parentheticals:
            lines.append(
                "  parentheticals: "
                + ", ".join(f"{k}={v}" for k, v in sorted(self.parentheticals.items()))
            )
        if self.gazetteer_hit_rate_by_window:
            curve = "  ".join(
                f"w{w}:{r:.0%}" for w, r in self.gazetteer_hit_rate_by_window
            )
            lines.append(f"  gazetteer hit rate by window: {curve}")
        return "\n".join(lines)


#: Span types whose mentions denote someone physically in the scene.
_PRESENT_SPANS = frozenset(
    {SpanType.NARRATION_ACTION, SpanType.NARRATION_DESCRIPTION, SpanType.DIALOGUE}
)


def _reference_mode(span_type: SpanType) -> ReferenceMode:
    """Map a span type onto whether its mentions are physically present.

    Only `PRESENT` mentions get drawn in panels or counted for voice-collision
    avoidance. Without this, a chapter that merely *names* nine characters
    produces a panel containing nine, most of them absent or dead.
    """
    if span_type is SpanType.INNER_MONOLOGUE:
        return ReferenceMode.INNER_THOUGHT_REFERENCE
    if span_type is SpanType.NARRATION_EXPOSITION:
        return ReferenceMode.NARRATOR_REFERENCE
    if span_type is SpanType.DIALOGUE:
        # A name spoken inside dialogue usually refers to someone elsewhere;
        # presence is decided later from the scene cast, not from the mention.
        return ReferenceMode.DIALOGUE_REFERENCE
    if span_type in _PRESENT_SPANS:
        return ReferenceMode.PRESENT
    return ReferenceMode.NARRATOR_REFERENCE


def detect_mentions_in_chapter(
    chapter: Chapter,
    *,
    gazetteer: Gazetteer,
    lexicon: Lexicon,
    detector: MentionDetector,
    segment_id: str = "",
    known_entities: frozenset[str] = frozenset(),
    profile: CommonnessProfile | None = None,
    credits: set[str] | None = None,
    detector_label: str | None = None,
    model_id: str | None = None,
    multichannel: bool = False,
) -> tuple[list[Mention], dict[str, int]]:
    """Run layers 1 and 2 over one chapter and merge them.

    `detector_label` / `model_id` are what a span without its own provenance is recorded under ("llm:<model>" for the
    vocabulary pass). Left None they are inferred: "heuristic" for the capitalisation fallback, else the detector's
    name. A span that carries provenance (the hybrid detector's) records that instead.
    """
    detector_label = detector_label or ("heuristic" if isinstance(detector, HeuristicDetector) else detector.name)
    mentions: list[Mention] = []
    stats: dict[str, int] = {
        "generic": 0, "gazetteer": 0, "ner": 0, "parenthetical": 0,
        "common_noun": 0, "credit": 0, "non_name": 0,
    }
    credits = credits or set()
    superseded = 0

    def rejected(surface: str, *, label: str = "character") -> str | None:
        """Why a surface must not become an entity, or None.

        The determiner-rate test's premise is "a personal name is not preceded
        by 'the'/'a'" (commonness.py). That premise is specific to *people* --
        "the Spring Autumn Cicada" and "the Gu Yue clan" take a determiner as
        naturally as "the guard" does, because items, locations and
        organisations are ordinarily introduced with an article in English.
        Measured on RI ch1-5 gold: the filter deleted the central plot item
        (94.8% determiner rate) and the clan name (23.9%) outright, alongside
        the role nouns it was built to catch. `label` comes from layer 1's own
        classification, so this costs nothing extra to know -- it was already
        being computed and discarded at `_make_mention`.
        """
        # The same predicate the speaker tier uses; also catches a model-returned "I'm" or "Hahaha".
        if label == "character" and non_name_reason(surface) in ("pronoun", "interjection"):
            return "non_name"
        if (
            label == "character" and profile is not None and type(detector).__name__ == "HeuristicDetector"
            and profile.only_capitalised_at_sentence_start(surface)
        ):
            return "non_name"
        if label == "character" and profile is not None and profile.is_common_noun(surface):
            return "common_noun"
        # Any label: a class that pluralises is no individual whatever it is called (RI ch5 "Predicaments", accepted
        # 12 times as an organisation because the determiner exemption above is for non-persons).
        if profile is not None and profile.is_plural_class(surface):
            return "common_noun"
        if surface in credits or looks_like_credit(surface):
            return "credit"
        return None

    chapter_spans = list(classify_chapter(chapter))
    include_1sg_nar = False
    lowercase_words: frozenset[str] = frozenset()
    if multichannel:
        nar_text = "\n".join(
            sp.text for sp in chapter_spans
            if sp.span_type in (SpanType.NARRATION_ACTION, SpanType.NARRATION_EXPOSITION)
        )
        include_1sg_nar = is_first_person_narration_text(nar_text)
        lowercase_words = frozenset(w for w in re.findall(r"\b[a-z]+\b", chapter.story_text))

    for span in chapter_spans:
        if span.span_type in (SpanType.NON_DIEGETIC, SpanType.SYSTEM_WINDOW):
            continue

        text = span.text
        reference_mode = _reference_mode(span.span_type)

        # Layer 2 first: exact matches are higher precision and carry a target.
        gaz_hits = gazetteer.find(text)
        taken: list[tuple[int, int]] = [(h.start, h.end) for h in gaz_hits]

        for hit in gaz_hits:
            if not hit.alias_type.enters_graph:
                stats["generic"] += 1
                continue
            reason = rejected(hit.surface)
            if reason:
                stats[reason] += 1
                continue
            stats["gazetteer"] += 1
            mentions.append(
                _make_mention(
                    chapter,
                    span,
                    surface=hit.surface,
                    offset=span.start + hit.start,
                    alias_type=hit.alias_type,
                    reference_mode=reference_mode,
                    method=ResolutionMethod.GAZETTEER_EXACT,
                    target_id=hit.target_id,
                    confidence=0.95,
                    segment_id=segment_id,
                    index=len(mentions) + superseded,
                    detector="gazetteer",
                )
            )

        # Layer 1: statistical spans, minus anything the gazetteer already has.
        raw_ner = [s for s in detector.detect(text) if not _blocked_by_gazetteer(s, taken)]
        if multichannel:
            merged_props = merge_and_filter_proposals(
                propose_all_channels(
                    text,
                    span_type=span.span_type,
                    ner_spans=raw_ner,
                    lexicon=lexicon,
                    include_1sg_in_narration=include_1sg_nar,
                    lowercase_words=lowercase_words,
                ),
                text=text,
                lexicon=lexicon,
            )
            for mp in merged_props:
                if _blocked_by_gazetteer_coords(mp.start, mp.end, taken):
                    continue
                alias_type, confidence = classify_alias_type(
                    mp.surface, lexicon=lexicon, is_address=mp.is_address
                )
                # Suppress common nouns/credits for rigid proper-name candidates, while allowing
                # referential non-rigid nominals/titles/relationals/pronouns into Mention persistence.
                if alias_type.enters_graph:
                    reason = rejected(mp.surface, label=mp.entity_label)
                    if reason:
                        stats[reason] += 1
                        continue
                stats["ner"] += 1
                lo, hi = span.start + mp.start, span.start + mp.end
                is_pron_only = mp.channels == (ProposalChannel.PRONOUN.value,)
                if not is_pron_only:
                    inside = [
                        m for m in mentions
                        if m.block_index == span.block_index
                        and m.method is ResolutionMethod.GAZETTEER_EXACT
                        and lo <= m.offset and m.offset + len(m.text) <= hi
                        and len(m.text) < hi - lo
                    ]
                    for m in inside:
                        mentions.remove(m)
                        stats["gazetteer"] -= 1
                        superseded += 1
                taken.append((mp.start, mp.end))
                prov = (
                    _provenance(mp.ner_span, detector_label, model_id)  # type: ignore[arg-type]
                    if mp.ner_span is not None
                    else {
                        "detector": "+".join(mp.channels) or "multichannel",
                        "model_id": model_id,
                        "ner_score": mp.score,
                    }
                )
                prov["evidence_json"] = mp.to_evidence_json(
                    prov.get("evidence_json") if isinstance(prov.get("evidence_json"), str) else None
                )
                mentions.append(
                    _make_mention(
                        chapter,
                        span,
                        surface=mp.surface,
                        offset=lo,
                        alias_type=alias_type,
                        reference_mode=reference_mode,
                        method=ResolutionMethod.SCORED,
                        target_id=None,
                        confidence=min(confidence, mp.score),
                        segment_id=segment_id,
                        index=len(mentions) + superseded,
                        entity_label=mp.entity_label or None,
                        **prov,
                    )
                )
        else:
            for ner_span in raw_ner:
                alias_type, confidence = classify_alias_type(ner_span.text, lexicon=lexicon)
                if not alias_type.enters_graph:
                    stats["generic"] += 1
                    continue
                reason = rejected(ner_span.text, label=ner_span.label)
                if reason:
                    stats[reason] += 1
                    continue
                stats["ner"] += 1
                # The longer name replaces any accepted gazetteer mention inside it ("Miss" in "Miss Bingley"), or the
                # same words would be two overlapping mentions.
                lo, hi = span.start + ner_span.start, span.start + ner_span.end
                # Offsets are block-relative, so the block has to match: comparing ranges alone deleted any earlier
                # gazetteer mention in the chapter that shared these offsets (313 lost on LotM, 156 of them "Klein").
                inside = [
                    m for m in mentions
                    if m.block_index == span.block_index
                    and m.method is ResolutionMethod.GAZETTEER_EXACT and lo <= m.offset and m.offset + len(m.text) <= hi
                    and len(m.text) < hi - lo
                ]
                for m in inside:
                    mentions.remove(m)
                    stats["gazetteer"] -= 1
                    superseded += 1  # keeps `index` unique: mention ids are `m{index}`, so a reused index would overwrite
                taken.append((ner_span.start, ner_span.end))
                mentions.append(
                    _make_mention(
                        chapter,
                        span,
                        surface=ner_span.text,
                        offset=span.start + ner_span.start,
                        alias_type=alias_type,
                        reference_mode=reference_mode,
                        method=ResolutionMethod.SCORED,
                        target_id=None,
                        confidence=min(confidence, ner_span.score),
                        segment_id=segment_id,
                        index=len(mentions) + superseded,
                        entity_label=ner_span.label.strip().lower() or None,
                        **_provenance(ner_span, detector_label, model_id),
                    )
                )

        for paren in find_parentheticals(text, known_entities=known_entities):
            stats["parenthetical"] += 1
            stats[f"paren_{paren.kind.value}"] = stats.get(f"paren_{paren.kind.value}", 0) + 1

    return mentions, stats


def _blocked_by_gazetteer_coords(p_start: int, p_end: int, taken: list[tuple[int, int]]) -> bool:
    for start, end in taken:
        if end <= p_start or start >= p_end:
            continue
        if p_start <= start and end <= p_end and (end - start) < (p_end - p_start):
            continue
        return True
    return False


def _blocked_by_gazetteer(span: NerSpan, taken: list[tuple[int, int]]) -> bool:
    """Whether a gazetteer hit already owns this NER span's text.

    A hit that lies strictly *inside* the NER span does not own it: the gazetteer is seeded with honorific prefixes
    (Mr., Mrs., Miss, Sir, Lady), so it matched the bare "Mr" in "Mr. Bingley" first, and the full-name span was then
    skipped as overlapping. The bare hit is itself dropped as a common noun, so the whole name vanished: in Pride and
    Prejudice ch2 the model returned Mr. Bennet, Mrs. Bennet and Mr. Bingley and none became a mention (25 candidate
    spans, 20 dropped as the bare honorific). The longer span supersedes the shorter hit."""
    return _blocked_by_gazetteer_coords(span.start, span.end, taken)


def _provenance(span: NerSpan, detector_label: str, model_id: str | None) -> dict[str, object]:
    """The provenance columns for a Layer-1 mention. The legacy score is recorded as the detector's raw score even
    though it is the vocabulary pass's fixed 0.85: that is what the span carried, and a reader of the column can tell
    it from a hybrid score by `detector`."""
    if span.provenance is not None:
        p = span.provenance
        return {
            "detector": p.detector, "model_id": p.model_id, "model_version": p.model_version,
            "ner_score": p.ner_score, "evidence_json": p.evidence_json,
        }
    return {"detector": detector_label, "model_id": model_id, "ner_score": span.score}


def _overlaps(span: NerSpan, taken: list[tuple[int, int]]) -> bool:
    return any(s < span.end and span.start < e for s, e in taken)


def _make_mention(
    chapter: Chapter,
    span: object,
    *,
    surface: str,
    offset: int,
    alias_type: AliasType,
    reference_mode: ReferenceMode,
    method: ResolutionMethod,
    target_id: str | None,
    confidence: float,
    segment_id: str,
    index: int,
    entity_label: str | None = None,
    detector: str | None = None,
    model_id: str | None = None,
    model_version: str | None = None,
    ner_score: float | None = None,
    evidence_json: str | None = None,
) -> Mention:
    span_type = getattr(span, "span_type", SpanType.NARRATION_ACTION)
    return Mention(
        block_index=getattr(span, "block_index", 0),
        id=f"{chapter.novel_id}:{chapter.number:g}:m{index}",
        novel_id=chapter.novel_id,
        segment_id=segment_id or f"{chapter.novel_id}:{chapter.number:g}:main0",
        chapter=chapter.number,
        offset=offset,
        text=surface,
        alias_type=alias_type,
        span_type=span_type,
        reference_mode=reference_mode,
        target_id=target_id,
        confidence=confidence,
        method=method,
        entity_label=entity_label,
        end_offset=offset + len(surface),
        # Lookup only: normalisation never merges entities, the resolver's gate does (see `candidate.NameCandidate`).
        search_key=comparison_key(surface),
        detector=detector,
        model_id=model_id,
        model_version=model_version,
        ner_score=ner_score,
        evidence_json=evidence_json,
    )


DETECTOR_MODES = ("llm", "hybrid", "fast", "heuristic", "multichannel")


def resolve_detector_mode(cfg: Settings, client: object | None) -> str:
    """The Layer-1 detector this run uses: an explicit `mentions.detector` always wins, otherwise `ECHOTALES_COMPUTE`.

    Default, when absent: local-low "fast" (GLiNER alone, no LLM; the laptop the project is developed on runs one model
    at a time, and fast costs about an eighth of the hybrid's compute for 0.881 vs 0.903 boundary F1), local-high and
    cloud "hybrid". A stub run (stub llm_mode, a stub backend, or no client at all) keeps today's legacy path so tests and
    CI never load a model. A missing `ml` extra falls back to the legacy path inside `build_hybrid_detector`, with a warning.
    """
    mode = cfg.mentions_detector.strip().lower()
    if mode:
        if mode not in DETECTOR_MODES:
            raise ValueError(f"mentions.detector {mode!r} is not one of {', '.join(DETECTOR_MODES)}")
        return mode
    from echotales.pipeline.compute import LOCAL_LOW, parse_mode
    from echotales.pipeline.config import LLMMode, ModelBackend

    if client is None or cfg.llm_mode is LLMMode.STUB or getattr(client, "backend", None) is ModelBackend.STUB:
        return "llm"
    return "fast" if parse_mode(getattr(cfg, "compute", LOCAL_LOW)) == LOCAL_LOW else "hybrid"


def detect_mentions(
    novel_id: str,
    store: Store,
    *,
    lexicon: Lexicon | None = None,
    detector: MentionDetector | None = None,
    settings: Settings | None = None,
    use_commonness_filter: bool = True,
    commit_every: int = 25,
    client: object | None = None,
) -> MentionReport:
    """Run mention detection over a whole novel.

    The gazetteer is seeded from the lexicon before reading starts, so
    transferable titles are recognised as titles from chapter one instead of
    being mistaken for names until evidence accumulates.

    When `client` is supplied, layer 1 becomes a two-step pass: one model call
    per chapter decides *which surface forms are names*, and those forms are
    then matched over the chapter's spans exactly. See `chapter_ner.py` for why
    the model is not asked for offsets.
    """
    cfg = settings or get_settings()
    lex = lexicon or Lexicon()
    report = MentionReport(novel_id=novel_id)

    mode = resolve_detector_mode(cfg, client)
    #: "heuristic" is chosen on purpose, so a client does not turn the model back on.
    use_client = client is not None and mode != "heuristic"

    #: Explicit detector wins; otherwise the model decides layer 1 per chapter.
    fixed_detector = detector or (None if use_client else get_detector())
    chapter_ner = (
        get_detector(client, novel_id=novel_id) if use_client and detector is None
        else None
    )
    llm_model = getattr(client, "model_for", lambda _t: "")(Task.NER) if chapter_ner is not None else ""
    detector_label = f"llm:{llm_model}" if chapter_ner is not None else None
    report.detector_name = (
        chapter_ner.name if chapter_ner is not None else (fixed_detector or get_detector()).name
    )
    name_cache = (
        NameCache(
            Path(cfg.lexicon_path) / f"{novel_id}-ner-cache.json",
            model=llm_model,
        )
        if chapter_ner is not None
        else None
    )

    # Grammatical pre-pass over the whole volume.
    #
    # Capitalisation cannot separate a role noun from a personal name in this
    # content -- both run ~0% lowercase. Determiner and plural *rates* can, and
    # both are corpus-derived, so this needs no model and no hand-written list.
    profile = None
    seed_names: list[str] = []
    if use_commonness_filter:
        corpus = "\n".join(c.story_text for c in store.iter_chapters(novel_id))
        seeds, _ = seed_from_volume(novel_id, store, lexicon=lex)
        candidates = [c.surface for c in seeds.values()]
        seed_names = candidates
        profile = build_profile(corpus, candidates)
        report.credit_surfaces = credit_surfaces(corpus, candidates)

    # Hybrid: built after the grammatical pre-pass because it borrows the Layer-0 seeds and the commonness profile.
    # Every model voter runs over the whole volume BEFORE the chapter loop, so GLiNER is unloaded before the first
    # ollama call and is loaded once, not once per chapter.
    hybrid: HybridDetector | None = None
    classify_cache: ClassifyCache | None = None
    classifier: LlmNameClassifier | None = None
    if mode in ("hybrid", "fast", "multichannel") and detector is None:
        from echotales.pipeline.config import LLMMode, ModelBackend

        if mode != "multichannel" or (
            client is not None and cfg.llm_mode is not LLMMode.STUB and getattr(client, "backend", None) is not ModelBackend.STUB
        ):
            if client is not None and mode == "hybrid":
                classify_cache = ClassifyCache(
                    Path(cfg.lexicon_path) / f"{novel_id}-ner-classify-cache.json",
                    model=getattr(client, "model_for", lambda _t: "")(Task.NER_CLASSIFY),
                )
                classifier = LlmNameClassifier(client, novel_id=novel_id, cache=classify_cache)
            hybrid = build_hybrid_detector(
                cfg,
                client=client,
                classifier=classifier,
                seed_names=seed_names,
                is_wordlike=profile.only_capitalised_at_sentence_start if profile is not None else None,
                fast=mode in ("fast", "multichannel"),
            )
            if hybrid is not None:
                chapter_ner, name_cache, detector_label = hybrid, None, None
                report.detector_name = "multichannel" if mode == "multichannel" else hybrid.name
                hybrid.precompute([t for c in store.iter_chapters(novel_id) for t in chunk_text(c.story_text)])
        else:
            classify_cache = classifier = None

    gazetteer = Gazetteer()
    seed_from_lexicon(gazetteer, lex)
    gazetteer.build()

    known_entities: set[str] = set()
    #: Raw surfaces, for the model roster. `known_entities` holds comparison
    #: keys, which are normalised past the point of being readable in a prompt.
    known_entities_surface: set[str] = set()
    pending: list[Mention] = []
    window_index = 0
    window_gaz = 0
    window_total = 0

    for i, chapter in enumerate(store.iter_chapters(novel_id), start=1):
        segments = store.get_segments(novel_id, chapter.number)
        segment_id = segments[0].id if segments else ""

        det = fixed_detector
        if chapter_ner is not None:
            # The roster turns "find the characters" into "find the characters
            # not already listed", which is both easier and stops the model
            # re-deriving the same cast with a different spelling each chapter.
            names = extract_chapter_names(
                chapter_ner,
                chapter.story_text,
                known_names=sorted(known_entities_surface),
                chapter=chapter.number,
                cache=name_cache,
            )
            if hybrid is None:
                report.llm_calls += names.calls
            report.llm_surfaces += len(names.surfaces)
            report.llm_rejected += names.rejected
            det = VocabularyDetector(
                names.surfaces, provenance=names.provenance, scores=names.scores,
                occurrences=names.occurrences,
            )

        assert det is not None
        mentions, stats = detect_mentions_in_chapter(
            chapter,
            gazetteer=gazetteer,
            lexicon=lex,
            detector=det,
            segment_id=segment_id,
            known_entities=frozenset(known_entities),
            profile=profile,
            credits=report.credit_surfaces,
            detector_label=detector_label,
            model_id=llm_model or None,
            multichannel=mode == "multichannel",
        )

        # Full re-derivation, not an incremental update -- clear this
        # chapter's existing rows before extending `pending` with the fresh
        # set. See `Store.delete_mentions_for_chapter`'s docstring.
        store.delete_mentions_for_chapter(novel_id, chapter.number)
        pending.extend(mentions)
        report.chapters += 1
        report.mentions += len(mentions)
        report.dropped_generic += stats.get("generic", 0)
        report.dropped_common_noun += stats.get("common_noun", 0)
        report.dropped_credit += stats.get("credit", 0)
        report.dropped_non_name += stats.get("non_name", 0)
        window_gaz += stats.get("gazetteer", 0)
        window_total += stats.get("gazetteer", 0) + stats.get("ner", 0)

        for key, value in stats.items():
            if key.startswith("paren_"):
                name = key.removeprefix("paren_")
                report.parentheticals[name] = report.parentheticals.get(name, 0) + value

        for mention in mentions:
            report.by_alias_type[mention.alias_type.value] = (
                report.by_alias_type.get(mention.alias_type.value, 0) + 1
            )
            if mention.method:
                report.by_method[mention.method.value] = (
                    report.by_method.get(mention.method.value, 0) + 1
                )

        # Grow the vocabulary from rigid names seen this chapter. In the full
        # system the resolver confirms these; here they are provisional, which
        # is why they enter the gazetteer without a target id.
        for mention in mentions:
            # A common-word surface the hybrid accepted on context alone ("Will", "Hope") is not fed back as a
            # confirmed alias: next chapter it would be accepted at every "will" with no context check.
            if (
                mention.alias_type is AliasType.RIGID_NAME and mention.confidence >= 0.7
                and (hybrid is None or mention.detector not in ("hybrid", "fast")
                     or hybrid.may_promote(mention.text, mention.evidence_json))
            ):
                lex.learn(mention.text)
                gazetteer.add(mention.text, AliasType.RIGID_NAME)
                from echotales.pipeline.ingest.normalize import comparison_key

                known_entities.add(comparison_key(mention.text))
                known_entities_surface.add(mention.text)

        # Window boundary: rebuild the automaton and record the hit rate.
        if i % cfg.window_size == 0:
            gazetteer.build()
            window_index += 1
            rate = window_gaz / window_total if window_total else 0.0
            report.gazetteer_hit_rate_by_window.append((window_index, rate))
            window_gaz = window_total = 0

        if i % commit_every == 0:
            store.add_mentions(pending)
            store.conn.commit()
            pending.clear()
            # Flushed on the same cadence as the store commit, not only at the
            # end. A 199-chapter run is ~35 minutes of GPU time; losing it to
            # an interruption at chapter 175 because the cache only wrote once
            # at the very end happened once already during this project.
            if name_cache is not None:
                name_cache.flush()
            if classify_cache is not None:
                classify_cache.flush()

    if pending:
        store.add_mentions(pending)
    store.conn.commit()

    if window_total:
        window_index += 1
        report.gazetteer_hit_rate_by_window.append(
            (window_index, window_gaz / window_total)
        )
    if name_cache is not None:
        name_cache.flush()
    if classify_cache is not None:
        classify_cache.flush()
    if hybrid is not None:
        report.hybrid_routes = dict(hybrid.route_counts)
        report.llm_calls = classifier.calls if classifier is not None else 0
    report.gazetteer_size = len(gazetteer)

    # Persist the detection half of the compounding curve. It was computed on
    # every run since the stage was written and never stored anywhere, so
    # non-negotiable #8 ("the gazetteer compounds") could only ever be quoted
    # from a terminal someone had scrolled past. A failed write must not fail
    # the stage -- the curve is regenerated by any rerun, 35 minutes of
    # detection is not.
    from echotales.pipeline.eval.compounding import record_detection_half

    try:
        from echotales.pipeline import paths

        # Scratch runs must not overwrite the tracked run-of-record curve.
        record_detection_half(
            novel_id,
            window_size=cfg.window_size,
            points=list(report.gazetteer_hit_rate_by_window),
            root=None if store.is_canonical else paths.SCRATCH_DIR / "eval" / "compounding",
        )
    except OSError as exc:
        log.warning("could not persist the compounding curve for %s: %s", novel_id, exc)
    return report
