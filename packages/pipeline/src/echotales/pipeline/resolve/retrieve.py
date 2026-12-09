"""Candidate retrieval for global resolution (docs/design/plans.md Section 6 Phase 6, step 1).

Given a local mention group, produce the top-k entities it might denote. k=10
is enough: the point of retrieval is to bound the scoring work, not to decide
anything. Precision comes later, from the evidence vector.

Two complementary retrievers, because either alone fails on this content:

**Lexical (BM25 over known aliases).** Catches the ordinary case where a
mention shares surface form with a confirmed alias, and survives honorific
drift once the query is stripped ("Elder Wang" → "Wang").

**Contextual (embedding similarity).** Catches the case lexical retrieval
cannot: "Fang Yuan" and "Liu Guan Yi" share no characters at all, yet a
disguise identity appears in the same regions, with the same associates, doing
the same kinds of things. That contextual footprint is the only retrievable
signal linking them.

Sentence-transformers is an optional extra. Without it, a deterministic
bag-of-words cosine stands in — worse, but it keeps the ranking behaviour and
the whole pipeline runnable.
"""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass, field

from echotales.core.enums import TargetKind
from echotales.core.models import Candidate
from echotales.pipeline.ingest.normalize import (
    comparison_key,
    name_tokens,
    romanization_skeleton,
    strip_honorifics,
    token_set_key,
)

DEFAULT_K = 10

#: Retrieval score given to a candidate reached only through a name-variant key. Set low and not
#: tuned: weight set after measurement (see CandidateRetriever.last_variant_features).
VARIANT_RETRIEVAL_FLOOR = 0.05


@dataclass(slots=True)
class EntityProfile:
    """What retrieval knows about one candidate entity.

    Grows as the entity is seen: every confirmed mention adds surface forms and
    context. This is the accumulation half of "incremental resolution with
    evidence accumulation".
    """

    target_id: str
    target_kind: TargetKind
    label: str
    aliases: set[str] = field(default_factory=set)
    confirmed_aliases: set[str] = field(default_factory=set)
    provisional_aliases: set[str] = field(default_factory=set)
    confirmation_contexts: dict[str, set[str]] = field(default_factory=dict)
    active_offices: set[str] = field(default_factory=set)
    faction: str = ""
    #: Bag of context terms drawn from the entity's mention neighbourhoods.
    context_terms: Counter[str] = field(default_factory=Counter)
    first_chapter: float = 0.0
    last_chapter: float = 0.0
    mention_count: int = 0
    #: Selves seen speaking with this entity; feeds speech-partner scoring.
    speech_partners: Counter[str] = field(default_factory=Counter)
    #: Norm of `context_terms`, rebuilt only after `observe` changes it. Recomputed per
    #: candidate per group it was 8.6 s of a 57 s ORV ch1-40 run and grows with the profile.
    _context_norm: float | None = field(default=None, init=False, repr=False, compare=False)

    def observe(
        self,
        surface: str,
        context: str,
        chapter: float,
        *,
        confirmed: bool = False,
        context_id: str | None = None,
    ) -> None:
        self.aliases.add(surface)
        key = comparison_key(surface)
        if key:
            ctx_tag = context_id or f"ch:{chapter:g}"
            ctxs = self.confirmation_contexts.setdefault(key, set())
            ctxs.add(ctx_tag)
            if confirmed or len(ctxs) >= 2:
                self.confirmed_aliases.add(surface)
                self.provisional_aliases.discard(surface)
            elif surface not in self.confirmed_aliases:
                self.provisional_aliases.add(surface)
        self.context_terms.update(_terms(context))
        self._context_norm = None
        self.mention_count += 1
        if self.first_chapter == 0.0:
            self.first_chapter = chapter
        self.last_chapter = max(self.last_chapter, chapter)

    def confirm_alias(self, surface: str) -> None:
        self.aliases.add(surface)
        self.confirmed_aliases.add(surface)
        self.provisional_aliases.discard(surface)

    def context_norm(self) -> float:
        if self._context_norm is None:
            self._context_norm = _norm(self.context_terms)
        return self._context_norm

    @property
    def alias_keys(self) -> set[str]:
        return {comparison_key(a) for a in self.aliases if comparison_key(a)}

    @property
    def confirmed_alias_keys(self) -> set[str]:
        return {comparison_key(a) for a in self.confirmed_aliases if comparison_key(a)}


_STOP = frozenset(
    ["the", "a", "an", "and", "or", "but", "if", "when", "while", "of", "to", "in", "on", "at", "by", "for", "with", "from", "as", "is", "was", "were", "are", "be", "been", "being", "he", "she", "it", "they", "them", "his", "her", "its", "their", "this", "that", "these", "those", "there", "here", "then", "now", "not", "no", "yes", "had", "has", "have", "do", "did", "does", "will", "would", "could", "should", "may", "might", "must", "one", "two", "said", "say", "says", "very", "much", "many", "more", "most"]
)


def _terms(text: str) -> list[str]:
    """Content words from a piece of context."""
    return [
        w
        for raw in text.lower().split()
        if (w := raw.strip(".,;:!?\"'“”‘’()[]—–-")) and len(w) > 2 and w not in _STOP
    ]


class BM25Index:
    """Minimal BM25 over entity alias sets.

    Implemented here rather than pulled from a library because the corpus is
    tiny (one short document per entity) and the tuning that matters is the
    tokenisation, not the ranking function.
    """

    def __init__(self, k1: float = 1.5, b: float = 0.75) -> None:
        self.k1 = k1
        self.b = b
        self._docs: dict[str, list[str]] = {}
        self._df: Counter[str] = Counter()
        self._avg_len = 0.0
        #: token -> docs containing it, so `search` visits only docs that can score > 0
        #: (every doc was scored per query: 6.3 s of the ORV ch1-40 run, growing with entities).
        self._postings: dict[str, set[str]] = {}
        #: first-insertion rank, to return ties in the same order a full scan of `_docs` would.
        self._rank: dict[str, int] = {}
        self._total_len = 0

    def add(self, target_id: str, tokens: list[str]) -> None:
        if target_id in self._docs:
            old = self._docs[target_id]
            self._total_len -= len(old)
            for token in set(old):
                self._df[token] -= 1
                self._postings[token].discard(target_id)
        else:
            self._rank[target_id] = len(self._rank)
        self._docs[target_id] = tokens
        self._total_len += len(tokens)
        for token in set(tokens):
            self._df[token] += 1
            self._postings.setdefault(token, set()).add(target_id)
        if self._docs:
            self._avg_len = self._total_len / len(self._docs)

    def score(self, query: list[str], target_id: str) -> float:
        doc = self._docs.get(target_id)
        if not doc:
            return 0.0
        n = len(self._docs)
        counts = Counter(doc)
        total = 0.0
        for token in query:
            df = self._df.get(token, 0)
            if df == 0:
                continue
            idf = math.log(1 + (n - df + 0.5) / (df + 0.5))
            tf = counts.get(token, 0)
            if tf == 0:
                continue
            denom = tf + self.k1 * (1 - self.b + self.b * len(doc) / (self._avg_len or 1))
            total += idf * (tf * (self.k1 + 1)) / denom
        return total

    def search(self, query: list[str], k: int = DEFAULT_K) -> list[tuple[str, float]]:
        reachable: set[str] = set()
        for token in set(query):
            reachable |= self._postings.get(token, set())
        scored = [
            (target_id, score)
            for target_id in sorted(reachable, key=self._rank.__getitem__)
            if (score := self.score(query, target_id)) > 0
        ]
        scored.sort(key=lambda kv: kv[1], reverse=True)
        return scored[:k]


def _norm(c: Counter[str]) -> float:
    return math.sqrt(sum(v * v for v in c.values()))


def _cosine(
    a: Counter[str],
    b: Counter[str],
    *,
    norm_a: float | None = None,
    norm_b: float | None = None,
) -> float:
    """Cosine over term counts.

    The fallback when sentence-transformers is unavailable. Weaker than a
    learned embedding at spotting paraphrase, but it does capture the signal
    that matters most here: shared associates, shared locations, shared
    vocabulary.
    """
    if not a or not b:
        return 0.0
    # Walk the smaller side: `set(b)` per candidate scaled with the profile's whole vocabulary.
    # Integer counts, so the dot product does not depend on summation order.
    small, large = (a, b) if len(a) <= len(b) else (b, a)
    shared = [t for t in small if t in large]
    if not shared:
        return 0.0
    dot = sum(a[t] * b[t] for t in shared)
    na = _norm(a) if norm_a is None else norm_a
    nb = _norm(b) if norm_b is None else norm_b
    return dot / (na * nb) if na and nb else 0.0


class CandidateRetriever:
    """Top-k retrieval over the accumulated entity profiles."""

    def __init__(self, k: int = DEFAULT_K) -> None:
        self.k = k
        self.profiles: dict[str, EntityProfile] = {}
        self._bm25 = BM25Index()
        #: See `_prominent`. `None` means "not built"; `_prominent_at` records
        #: the profile count it was built at, so entity creation invalidates it.
        self._prominent_cache: list[EntityProfile] | None = None
        self._prominent_at = -1
        #: name token -> entities whose aliases contain it; see `ambiguous_tokens`.
        self._token_owners: dict[str, set[str]] = {}
        self._ambiguous: frozenset[str] | None = None
        #: comparison_key / token_set_key / romanization_skeleton -> entities holding an alias with it.
        #: `_key_owners` backs `shared_alias_keys` (the exact-match pre-filter's uniqueness check); the
        #: other two only widen retrieval and never decide anything.
        self._key_owners: dict[str, set[str]] = {}
        self._order_owners: dict[str, set[str]] = {}
        self._skeleton_owners: dict[str, set[str]] = {}
        #: Per `retrieve()` call: candidate id -> retrieval-only name-variant signals that reached it
        #: ("name_order_match", "romanization_variant_match"). Weight in scoring is zero: they are
        #: not in `EvidenceVector`/`SCORED_FEATURES`, so they cannot move a probability until a
        #: weight is set after measurement.
        self.last_variant_features: dict[str, frozenset[str]] = {}

    def add_entity(self, profile: EntityProfile) -> None:
        replaced = profile.target_id in self.profiles
        self.profiles[profile.target_id] = profile
        if replaced:
            self._rebuild_token_owners()
        else:
            for alias in profile.aliases:
                self._own_tokens(alias, profile.target_id)
        self._reindex(profile)

    def _own_tokens(self, alias: str, target_id: str) -> None:
        if key := comparison_key(alias):
            self._key_owners.setdefault(key, set()).add(target_id)
        if order := token_set_key(alias):
            self._order_owners.setdefault(order, set()).add(target_id)
        if skeleton := romanization_skeleton(alias):
            self._skeleton_owners.setdefault(skeleton, set()).add(target_id)
        for token in name_tokens(alias):
            owners = self._token_owners.setdefault(token, set())
            if target_id not in owners:
                owners.add(target_id)
                if len(owners) > 1:
                    self._ambiguous = None

    def _rebuild_token_owners(self) -> None:
        self._token_owners = {}
        self._ambiguous = None
        self._key_owners, self._order_owners, self._skeleton_owners = {}, {}, {}
        for profile in self.profiles.values():
            for alias in profile.aliases:
                self._own_tokens(alias, profile.target_id)

    def shared_alias_keys(self) -> frozenset[str]:
        """Comparison keys held by two or more entities' aliases.

        An exact key hit on one of these is not an identity: two clans' "the clan head", or a surface
        two earlier links already merged. The exact-match pre-filter ignores them so the scored gate
        (which defers a near-tie) decides."""
        return frozenset(k for k, ids in self._key_owners.items() if len(ids) > 1)

    def ambiguous_tokens(self) -> frozenset[str]:
        """Name components shared by two or more entities' aliases.

        Kept incrementally: recomputing it from every alias per mention group was 20 s of a 57 s
        ORV ch1-40 run (35%) and grows with the cast. Aliases enter only through `observe` and
        `add_entity`, which are the two places that update it.
        """
        if self._ambiguous is None:
            self._ambiguous = frozenset(
                token for token, ids in self._token_owners.items() if len(ids) > 1
            )
        return self._ambiguous

    def observe(
        self,
        target_id: str,
        surface: str,
        context: str,
        chapter: float,
        *,
        target_kind: TargetKind = TargetKind.SELF,
        label: str | None = None,
        confirmed: bool = False,
        context_id: str | None = None,
    ) -> EntityProfile:
        """Record a confirmed mention against an entity, creating it if new."""
        profile = self.profiles.get(target_id)
        if profile is None:
            profile = EntityProfile(
                target_id=target_id,
                target_kind=target_kind,
                label=label or surface,
                first_chapter=chapter,
            )
            self.profiles[target_id] = profile
        is_new_alias = surface not in profile.aliases
        profile.observe(surface, context, chapter, confirmed=confirmed, context_id=context_id)
        if is_new_alias:
            self._own_tokens(surface, target_id)
        self._reindex(profile)
        return profile

    def _reindex(self, profile: EntityProfile) -> None:
        tokens: list[str] = []
        for alias in profile.aliases:
            bare = strip_honorifics(alias)
            tokens.extend(_terms(alias))
            if bare != alias:
                tokens.extend(_terms(bare))
            key = comparison_key(alias)
            if key:
                tokens.append(key)
        self._bm25.add(profile.target_id, tokens)

    def _prominent(self, want: int) -> list[EntityProfile]:
        """The most-mentioned entities, cached (Section 4.2).

        This ranking was the residual superlinear term: re-sorting every
        profile once per mention group made retrieval O(groups x entities
        log entities), measured at 7.6 -> 9.1 -> 11.7 ms/group across 20/40/80
        chapters after the shortlist fix had already removed the larger one.

        **A stale ranking is a correctness non-issue, which is what makes
        caching legitimate here.** This list is a recall *tail*: the shortlist
        above is the real answer, and these are appended so that a disguise
        identity sharing no surface form with its holder stays retrievable at
        all. Whether the 30th-most-mentioned entity is currently ranked 30th
        or 32nd changes nothing about that. Rebuilt whenever an entity is
        created (the only change that can introduce a genuinely new candidate)
        and on `refresh_prominent()` at window boundaries; mention-count drift
        between those points is deliberately tolerated.
        """
        if self._prominent_cache is None or self._prominent_at != len(self.profiles):
            self._prominent_cache = sorted(
                self.profiles.values(), key=lambda p: p.mention_count, reverse=True
            )
            self._prominent_at = len(self.profiles)
        return self._prominent_cache[:want]

    def refresh_prominent(self) -> None:
        """Drop the cached ranking so the next retrieval rebuilds it.

        Called at window boundaries, where accumulated mention counts have
        moved enough that the tolerated drift above is worth clearing.
        """
        self._prominent_cache = None

    def retrieve(
        self,
        surface: str,
        context: str,
        *,
        k: int | None = None,
        blocked_ids: frozenset[str] = frozenset(),
        office_holder_ids: frozenset[str] = frozenset(),
        relation_target_ids: frozenset[str] = frozenset(),
        speaker_id: str | None = None,
    ) -> list[Candidate]:
        """Top-k candidates for a mention, blending lexical and contextual scores."""
        limit = k or self.k
        if not self.profiles:
            return []

        query_tokens = _terms(surface)
        bare = strip_honorifics(surface)
        if bare != surface:
            query_tokens.extend(_terms(bare))
        key = comparison_key(surface)
        if key:
            query_tokens.append(key)

        lexical = dict(self._bm25.search(query_tokens, k=limit * 3))
        max_lexical = max(lexical.values(), default=0.0)

        context_terms = Counter(_terms(context))
        context_norm = _norm(context_terms)

        # Only consider the lexical shortlist plus the most prominent entities.
        #
        # Scoring every profile made retrieval O(groups x entities): measured
        # 7.5 ms/group at 20 chapters rising to 15.3 ms/group at 40, which
        # times out well before a full volume. The prominent-entity tail is
        # kept because a disguise identity shares no surface form with its
        # holder and would never reach the BM25 shortlist -- dropping it
        # entirely would make the flagship case unretrievable.
        considered: dict[str, EntityProfile] = {
            tid: self.profiles[tid] for tid in lexical if tid in self.profiles
        }
        if len(considered) < limit * 3:
            for profile in self._prominent(limit * 3):
                considered.setdefault(profile.target_id, profile)

        # Name-variant recall: an entity whose alias has the same token set (Satoru Gojo / Gojo Satoru)
        # or consonant skeleton (Yoo Joonghyuk / Yu Jung-hyeok) joins the pool so it gets *scored*.
        # Equality here is never a link; the gate decides on the evidence vector.
        variant: dict[str, set[str]] = {}
        for feature, owners, vkey in (
            ("name_order_match", self._order_owners, token_set_key(surface)),
            ("romanization_variant_match", self._skeleton_owners, romanization_skeleton(surface)),
        ):
            for tid in owners.get(vkey, ()) if vkey else ():
                if tid in self.profiles and tid not in self._key_owners.get(key, ()):
                    variant.setdefault(tid, set()).add(feature)
        self.last_variant_features = {t: frozenset(f) for t, f in variant.items()}
        for tid in variant:
            considered.setdefault(tid, self.profiles[tid])
        for tid in office_holder_ids | relation_target_ids:
            if tid in self.profiles:
                considered.setdefault(tid, self.profiles[tid])

        scored: list[Candidate] = []
        for target_id, profile in considered.items():
            if target_id in blocked_ids:
                continue
            lex = lexical.get(target_id, 0.0) / max_lexical if max_lexical else 0.0
            ctx = _cosine(
                context_terms, profile.context_terms,
                norm_a=context_norm, norm_b=profile.context_norm(),
            )
            # Neither signal is trusted alone: lexical alone misses disguise
            # identities entirely, contextual alone confuses everyone who
            # shares a setting.
            blended = 0.65 * lex + 0.35 * ctx
            if target_id in office_holder_ids:
                blended += 0.25
            if target_id in relation_target_ids:
                blended += 0.35
            if speaker_id and profile.speech_partners.get(speaker_id, 0) > 0:
                blended += 0.15
            if target_id in variant:
                # Floor only so a variant-only candidate is not dropped as zero; ranking among
                # variants is by context. Value is a recall knob, not a measured weight.
                blended = max(blended, VARIANT_RETRIEVAL_FLOOR)
            if blended <= 0.0:
                continue
            scored.append(
                Candidate(
                    target_kind=profile.target_kind,
                    target_id=target_id,
                    label=profile.label,
                    retrieval_score=blended,
                )
            )

        scored.sort(key=lambda c: c.retrieval_score, reverse=True)
        return scored[:limit]

    def __len__(self) -> int:
        return len(self.profiles)
