"""Extra candidate-retrieval channels for the Phase F recall measurement (replan "Candidate retrieval must be
evaluated separately"; R041, R082, R025, R107).

Separate module on purpose: `CandidateRetriever.retrieve` keeps its default behaviour. Each channel here proposes
candidate target ids for one mention from a single kind of evidence, so its recall can be measured alone and as a
marginal gain over the default retriever. A channel is only worth adding when that marginal gain is positive
(ITER2 WP6); the measured result is in data/eval/replan/candidate_recall_dev.json.

Every function is deterministic, CPU-only and uses only state that exists before the query mention (the caller
observes mentions in discourse order), so a recall number cannot leak the answer.
"""

from __future__ import annotations

import re
from collections import Counter, OrderedDict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

from echotales.pipeline.ingest.normalize import comparison_key, strip_honorifics
from echotales.pipeline.resolve.retrieve import CandidateRetriever, _cosine, _norm, _terms

#: How many distinct recently mentioned entities the discourse channel offers. Not tuned: P&P scenes rarely hold more
#: than a handful of live characters, so the channel is a short list by construction.
RECENT_N = 10
#: Chapters back that still count as "active" for the persona/timeline channel.
ACTIVE_CHAPTERS = 3


def _words(text: str) -> list[str]:
    return re.findall(r"\w+", text.casefold())


@dataclass(slots=True)
class ChannelState:
    """Discourse-order bookkeeping shared by the recency and timeline channels."""

    recent: OrderedDict[str, None] = field(default_factory=OrderedDict)
    by_chapter: dict[int, Counter[str]] = field(default_factory=dict)

    def observe(self, target_id: str, chapter: float) -> None:
        self.recent.pop(target_id, None)
        self.recent[target_id] = None
        self.by_chapter.setdefault(int(chapter), Counter())[target_id] += 1


def surface_channel(retriever: CandidateRetriever, surface: str, k: int) -> list[str]:
    """BM25 over known aliases alone: the lexical half of the default retriever, without its context blend."""
    tokens = _terms(surface)
    bare = strip_honorifics(surface)
    if bare != surface:
        tokens.extend(_terms(bare))
    key = comparison_key(surface)
    if key:
        tokens.append(key)
    return [tid for tid, _ in retriever._bm25.search(tokens, k=k) if tid in retriever.profiles]


def context_channel(retriever: CandidateRetriever, context: str, k: int) -> list[str]:
    """Context-term cosine over every profile: the contextual half of the default retriever, without its shortlist."""
    terms = Counter(_terms(context))
    norm = _norm(terms)
    scored = [
        (_cosine(terms, p.context_terms, norm_a=norm, norm_b=p.context_norm()), tid)
        for tid, p in retriever.profiles.items()
    ]
    scored = [s for s in scored if s[0] > 0]
    scored.sort(key=lambda s: (-s[0], s[1]))
    return [tid for _, tid in scored[:k]]


def designation_channel(retriever: CandidateRetriever, surface: str, k: int) -> list[str]:
    """Title + family-name designations ("Miss Bennet") reach every entity that carries the bare name.

    Lexical BM25 already ranks exact alias hits; this channel exists for the case where the designation shares
    only its bare name token with an alias ("Miss Bennet" vs "Elizabeth Bennet", "Jane Bennet"), ranked by how
    often the entity has been seen, since a bare family name is ambiguous by itself.
    """
    bare = strip_honorifics(surface)
    if not bare or bare == surface:
        return []
    want = set(_words(bare))
    if not want:
        return []
    hits: list[tuple[int, str]] = []
    for tid, p in retriever.profiles.items():
        for alias in p.aliases | {p.label}:
            if want <= set(_words(strip_honorifics(alias))):
                hits.append((p.mention_count, tid))
                break
    hits.sort(key=lambda h: (-h[0], h[1]))
    return [tid for _, tid in hits[:k]]


def recent_channel(state: ChannelState, retriever: CandidateRetriever, k: int = RECENT_N) -> list[str]:
    """The last `k` distinct entities mentioned, most recent first (what a pronoun or a bare noun most likely resumes)."""
    return [t for t in reversed(state.recent) if t in retriever.profiles][:k]


def persona_channel(
    state: ChannelState, retriever: CandidateRetriever, chapter: float, k: int, window: int = ACTIVE_CHAPTERS
) -> list[str]:
    """Entities active in the story window around `chapter`, by mention count; never one first seen later.

    Persona/timeline compatibility reduced to what a pre-resolution reader can know: an entity that last
    appeared many chapters ago is a poor candidate for a bare reference now, and one not yet introduced is
    impossible.
    """
    counts: Counter[str] = Counter()
    for ch in range(int(chapter) - window + 1, int(chapter) + 1):
        counts.update(state.by_chapter.get(ch, {}))
    ranked = sorted(
        (t for t in counts if t in retriever.profiles and retriever.profiles[t].first_chapter <= chapter),
        key=lambda t: (-counts[t], t),
    )
    return ranked[:k]


def proposal_channel(
    retriever: CandidateRetriever, co_member_targets: Iterable[str | None], k: int
) -> list[str]:
    """External coreference proposal: the entities already resolved among the mention's cluster co-members.

    `co_member_targets` are the resolved target ids of the other mentions in the proposing system's cluster
    (f-coref here). A proposal is evidence, not a link: it only nominates, ranked by how many co-members agree.
    """
    votes = Counter(t for t in co_member_targets if t and t in retriever.profiles)
    return [t for t, _ in sorted(votes.items(), key=lambda kv: (-kv[1], kv[0]))[:k]]


def union_topk(ranked_lists: Sequence[Sequence[str]], k: int) -> list[str]:
    """Union of each channel's top-`k`, first-seen order, so the candidate-set size is reported, not hidden."""
    seen: dict[str, None] = {}
    for lst in ranked_lists:
        for t in lst[:k]:
            seen.setdefault(t, None)
    return list(seen)
