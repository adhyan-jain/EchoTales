"""Discourse pronoun linker: dialogue speaker/addressee plus salience, with abstention.

Why this exists (P&P chapters 1-20 error decomposition, `data/eval/egis_dev_decomposition_full.json`):
EGIS detects 96% of gold mentions but leaves 78% of pronouns unlinked. 44% of gold
pronouns are first/second person (I, me, my, you, your) and were 0% linked because the
E1 predictor path rejects them; the third-person rest was ~38% linked. First/second
person pronouns are not a coreference-model problem, they are a *speaker and addressee*
problem, so this module attributes quotes first and resolves from that.

Contract (non-negotiables 1, 4, 9):
  - Only attaches still-unresolved pronoun mentions to an *existing* Self. It never
    creates a Self, never merges two Selves, and never touches `alias_binding`; the
    pronoun keeps its GENERIC_DESCRIPTOR alias type so it cannot promote an alias.
  - A link is one mention-row update with its features in `evidence_json`, so it is
    reversible by clearing `target_id` where `method == PRONOUN_DISCOURSE`
    (`retract_discourse_links`) with no cascade needed.
  - Abstains when the best candidate is below `min_score` or within `min_margin` of the
    runner-up. Unknown gender is compatible with anything (unknown is not incompatible).
  - Strictly chapter-local and past-only: candidates are earlier mentions in the same
    chapter, so no future narrative and no gold label is read.
Every rule is a flag on `DiscourseConfig` so each can be ablated.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import NamedTuple

from echotales.core.enums import AliasType, ResolutionMethod, TargetKind
from echotales.core.models import Mention
from echotales.core.store import Store

_QUOTE_RE = re.compile(r"[“\"](.*?)[”\"]", re.S)
_SENT_END_RE = re.compile(r"[.!?]\s+(?=[A-Z“\"'‘])")
_SPEECH_VERBS = (
    "said|replied|cried|answered|asked|added|continued|observed|returned|exclaimed|"
    "rejoined|inquired|repeated|whispered|murmured|shouted|called|declared|"
    "interposed|resumed|began|persisted|urged|remarked|suggested|protested|"
    "answered|enquired|interrupted|insisted|assured|explained|stammered|sighed"
)
_SPEECH_RE = re.compile(rf"\b(?:{_SPEECH_VERBS})\b", re.I)
_FIRST = frozenset({"i", "me", "my", "mine", "myself"})
_SECOND = frozenset({"you", "your", "yours", "yourself"})
_MALE = frozenset({"he", "him", "his", "himself"})
_FEMALE = frozenset({"she", "her", "hers", "herself"})
_REFLEXIVE = frozenset({"himself", "herself"})
_MALE_HON = re.compile(
    r"^(?:mr|sir|lord|master|father|brother|uncle|king|prince|colonel|captain)\b\.?", re.I
)
_FEMALE_HON = re.compile(
    r"^(?:mrs|miss|ms|lady|madam|madame|mother|sister|aunt|queen|princess|mamma|mama)\b\.?", re.I
)
_VOCATIVE_TAIL = re.compile(r"^\s*[,.!?;:]?\s*$")


@dataclass(slots=True)
class DiscourseConfig:
    first_person: bool = True
    second_person: bool = True
    third_person: bool = True
    continuation: bool = True
    alternation: bool = True  # unattributed turn = the other participant of the previous turns
    use_resolved_pronouns: bool = (
        True  # E1-linked he/she are salience anchors and may be the subject of 'said'
    )
    two_party: bool = (
        True  # unattributed turn in a two-person exchange = the participant who did not just speak
    )
    exclude_participants_in_quote: bool = (
        True  # "he/she" inside a quote rarely names speaker/addressee
    )
    subject_bonus: bool = (
        False  # dev ablation: +first-in-sentence subject bonus lowered LEA F1 31.25 -> 29.96
    )
    continuity_bonus: bool = True
    binding_penalty: bool = True  # non-reflexive object pronoun avoids the clause subject
    # Attribution routes whose dev link accuracy was ~40-50% (two_party, alt_addressee,
    # alt_prev_speaker, vocative): a speaker/addressee chosen this way is withheld when listed.
    blocked_sources: frozenset[str] = frozenset()
    min_score: float = 0.55
    min_margin: float = 0.25
    window_sentences: int = 2
    speaker_window_chars: int = 140
    turn_gap_chars: int = (
        90  # text allowed between adjacent quotes for them to count as consecutive turns
    )


_ALT = frozenset({"alt_addressee", "alt_prev_speaker"})
# Operating points measured on P&P dev ch 1-20 (data/eval/pronoun_discourse_operating_points_dev.json):
# high_confidence LEA F1 30.8 / 10.3 wrong per 100 gold; balanced 32.8 / 12.5; full 34.3 / 15.1.
OPERATING_POINTS: dict[str, frozenset[str]] = {
    "high_confidence": _ALT | {"two_party"},
    "balanced": _ALT,
    "experimental": frozenset(),
}


def config_for(point: str) -> DiscourseConfig:
    return DiscourseConfig(blocked_sources=OPERATING_POINTS[point])


class _Person(NamedTuple):
    lo: int
    hi: int
    target_id: str
    group: str
    surface: str
    sentence: int


@dataclass(slots=True)
class DiscourseReport:
    chapters: int = 0
    pronouns_seen: int = 0
    linked: int = 0
    linked_first: int = 0
    linked_second: int = 0
    linked_third: int = 0
    abstained_no_speaker: int = 0
    abstained_no_addressee: int = 0
    abstained_ambiguous: int = 0
    abstained_no_candidate: int = 0
    quotes: int = 0
    quotes_attributed: int = 0
    by_rule: dict[str, int] = field(default_factory=dict)


def _gender_of_surface(surface: str) -> str | None:
    if _MALE_HON.match(surface):
        return "m"
    if _FEMALE_HON.match(surface):
        return "f"
    return None


def retract_discourse_links(
    store: Store, novel_id: str, *, chapters: list[float] | None = None
) -> int:
    """Undo discourse links (reversibility): the pronoun returns to unresolved.

    `chapters` limits the retraction so a name correction recomputes only the chapters it touched.
    """
    sql = "UPDATE mention SET target_kind=NULL, target_id=NULL, local_group_id=NULL, method=NULL WHERE novel_id=? AND method=?"
    args: list = [novel_id, ResolutionMethod.PRONOUN_DISCOURSE.value]
    if chapters is not None:
        sql += f" AND chapter IN ({','.join('?' for _ in chapters)})"
        args += list(chapters)
    cur = store.conn.execute(sql, args)
    store.conn.commit()
    return cur.rowcount


def link_pronouns_discourse(
    store: Store,
    novel_id: str,
    *,
    chapters: list[float] | None = None,
    config: DiscourseConfig | None = None,
) -> DiscourseReport:
    cfg = config or DiscourseConfig()
    rep = DiscourseReport()
    if chapters is None:
        chapters = [
            float(r["number"])
            for r in store.conn.execute(
                "SELECT number FROM chapter WHERE novel_id=? ORDER BY number", (novel_id,)
            )
        ]
    for ch in chapters:
        chapter = store.get_chapter(novel_id, ch)
        if chapter is None:
            continue
        rep.chapters += 1
        mentions = store.get_mentions(novel_id, ch)
        for bi, block in enumerate(chapter.blocks):
            ms = [m for m in mentions if m.block_index == bi]
            if ms and block.text:
                _link_block(store, block.text, ms, cfg, rep)
    store.conn.commit()
    return rep


def _is_person(m: Mention) -> bool:
    return (
        m.target_id is not None
        and m.target_kind == TargetKind.SELF
        and (m.entity_label or "").casefold() in ("", "character", "person")
        and m.alias_type != AliasType.GENERIC_DESCRIPTOR
    )


def _link_block(
    store: Store, text: str, mentions: list[Mention], cfg: DiscourseConfig, rep: DiscourseReport
) -> None:
    sent_starts = [0] + [m.end() for m in _SENT_END_RE.finditer(text)]

    def sent_of(pos: int) -> int:
        lo, hi = 0, len(sent_starts) - 1
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if sent_starts[mid] <= pos:
                lo = mid
            else:
                hi = mid - 1
        return lo

    quotes = [(m.start(), m.end()) for m in _QUOTE_RE.finditer(text)]
    rep.quotes += len(quotes)

    def quote_of(pos: int) -> int | None:
        for i, (a, b) in enumerate(quotes):
            if a <= pos < b:
                return i
        return None

    persons: list[_Person] = sorted(
        (
            _Person(
                m.offset,
                m.offset + len(m.text),
                m.target_id or "",
                m.local_group_id or m.id,
                m.text,
                sent_of(m.offset),
            )
            for m in mentions
            if (_is_person(m) and m.text.casefold() not in _FIRST | _SECOND | _MALE | _FEMALE)
            or (
                cfg.use_resolved_pronouns
                and m.target_id is not None
                and m.target_kind == TargetKind.SELF
                and m.text.casefold() in _MALE | _FEMALE
            )
        ),
        key=lambda p: p.lo,
    )
    pronouns = sorted(
        (
            m
            for m in mentions
            if m.target_id is None
            and m.alias_type == AliasType.GENERIC_DESCRIPTOR
            and m.text.casefold() in (_FIRST | _SECOND | _MALE | _FEMALE)
        ),
        key=lambda m: m.offset,
    )
    rep.pronouns_seen += len(pronouns)
    if not pronouns:
        return

    # Entity gender from honorifics in any of its resolved surfaces (unknown stays unknown).
    votes: dict[str, set[str]] = {}
    for p in persons:
        g = _gender_of_surface(p.surface)
        if g:
            votes.setdefault(p.target_id, set()).add(g)
    gender = {t: next(iter(v)) for t, v in votes.items() if len(v) == 1}
    group_of = {p.target_id: p.group for p in persons}

    updates: list[tuple[str, str, str, float, str, str, str]] = []
    last_referent: dict[str, str] = {}  # gender -> target of previous third-person pronoun link
    speaker: dict[int, str] = {}
    addressee: dict[int, str] = {}
    src: dict[tuple[str, int], str] = {}

    def commit(m: Mention, target: str, conf: float, rule: str, feats: dict) -> None:
        updates.append(
            (
                TargetKind.SELF.value,
                target,
                group_of.get(target, target),
                round(conf, 3),
                ResolutionMethod.PRONOUN_DISCOURSE.value,
                json.dumps({"rule": rule, **feats}, sort_keys=True),
                m.id,
            )
        )
        rep.linked += 1
        rep.by_rule[rule] = rep.by_rule.get(rule, 0) + 1

    def third_person(m: Mention, qi: int | None) -> bool:
        low = m.text.casefold()
        g = "m" if low in _MALE else "f"
        s_here = sent_of(m.offset)
        excluded: set[str] = set()
        if cfg.exclude_participants_in_quote and qi is not None:
            excluded = {x for x in (speaker.get(qi), addressee.get(qi)) if x}
        scores: dict[str, float] = {}
        feats_by: dict[str, dict] = {}
        for p in persons:
            if (
                p.hi > m.offset
                or s_here - p.sentence > cfg.window_sentences
                or p.target_id in excluded
            ):
                continue
            known = gender.get(p.target_id)
            if known is not None and known != g:
                continue
            d = s_here - p.sentence
            first_in_sentence = not any(q.sentence == p.sentence and q.lo < p.lo for q in persons)
            score = (1.0, 0.6, 0.35)[min(d, 2)]
            if cfg.subject_bonus and first_in_sentence:
                score += 0.5
            if cfg.continuity_bonus and last_referent.get(g) == p.target_id:
                score += 0.4
            if cfg.binding_penalty and low == "him" and d == 0 and first_in_sentence:
                score -= 0.6
            if low in _REFLEXIVE and d == 0 and first_in_sentence:
                score += 0.5
            if known == g:
                score += 0.2
            if score > scores.get(p.target_id, -9):
                scores[p.target_id] = score
                feats_by[p.target_id] = {
                    "sent_dist": d,
                    "subject": first_in_sentence,
                    "gender_checked": known == g,
                }
        if not scores:
            rep.abstained_no_candidate += 1
            return False
        ranked = sorted(scores.items(), key=lambda kv: -kv[1])
        top_t, top_s = ranked[0]
        margin = top_s - (ranked[1][1] if len(ranked) > 1 else 0.0)
        if top_s < cfg.min_score or (len(ranked) > 1 and margin < cfg.min_margin):
            rep.abstained_ambiguous += 1
            return False
        commit(
            m,
            top_t,
            min(0.9, 0.5 + 0.2 * margin + 0.1 * top_s),
            "third_person_salience",
            {
                **feats_by[top_t],
                "score": round(top_s, 3),
                "margin": round(margin, 3),
                "n_cand": len(ranked),
            },
        )
        rep.linked_third += 1
        last_referent[g] = top_t
        persons.append(
            _Person(
                m.offset, m.offset + len(m.text), top_t, group_of.get(top_t, top_t), m.text, s_here
            )
        )
        persons.sort(key=lambda p: p.lo)
        return True

    # ---- pass 1: narration third-person pronouns (they often are the subject of "said") -------
    deferred: list[Mention] = []
    for m in pronouns:
        low = m.text.casefold()
        if low in _FIRST | _SECOND:
            deferred.append(m)
        elif quote_of(m.offset) is None:
            if cfg.third_person:
                third_person(m, None)
        else:
            deferred.append(m)

    # ---- speaker / addressee per quote -------------------------------------------------------
    attr_end: dict[int, int] = {}
    for qi, (qa, qb) in enumerate(quotes):
        nxt = quotes[qi + 1][0] if qi + 1 < len(quotes) else len(text)
        after_end = min(qb + cfg.speaker_window_chars, nxt)
        after = text[qb:after_end]
        stop = re.search(r"[.!?]\s|\n", after)
        if stop:
            after = after[: stop.end()]
            after_end = qb + stop.end()
        floor = max(
            attr_end.get(qi - 1, 0), quotes[qi - 1][1] if qi else 0, qa - cfg.speaker_window_chars
        )
        # Leading attribution lives in the quote's own sentence; `,--\n` ("said,--" then a new line) is the
        # one case where the attribution legitimately sits across a line break.
        lead = text[floor:qa].rstrip()
        lead_end = floor + len(lead)
        cut = max((m.end() for m in re.finditer(r"[.!?]\s|\n", lead)), default=0)
        if lead.endswith(",--") or lead.endswith(":"):
            cut = max((m.end() for m in re.finditer(r"[.!?]\s", lead)), default=0)
        # (window text, window start, window end) tried in order: trailing then leading attribution.
        found: _Person | None = None
        for wtxt, wlo, whi in ((after, qb, after_end), (lead[cut:], floor + cut, lead_end)):
            v = _SPEECH_RE.search(wtxt)
            if not v:
                continue
            vpos = wlo + v.start()
            before_v = [p for p in persons if wlo <= p.lo and p.hi <= vpos]
            after_v = [p for p in persons if vpos <= p.lo < whi]
            # Subject precedes the verb ("Mr. Bennet observed") or follows it ("said Miss Bingley").
            # A person after the verb behind "to" is the addressee, never the speaker.
            if before_v:
                found = before_v[-1]
            elif after_v:
                head = after_v[0]
                if re.search(r"\bto\s+$", text[vpos : head.lo]):
                    addressee[qi] = head.target_id
                    src[("a", qi)] = "to_phrase"
                else:
                    found = head
            if found is not None:
                attr_end[qi] = whi if wlo == qb else qb
                break
        attr_end.setdefault(qi, qb)
        continues = (
            found is None
            and cfg.continuation
            and qi > 0
            and "\n" not in text[quotes[qi - 1][1] : qa]
            and qi - 1 in speaker
        )
        if continues:
            speaker[qi] = speaker[qi - 1]
            src[("s", qi)] = "same_paragraph"
            rep.quotes_attributed += 1
        if found is not None:
            speaker[qi] = found.target_id
            src[("s", qi)] = "verb_adjacent"
            rep.quotes_attributed += 1
        # Vocative: a person mention at a quote edge, set off by punctuation.
        if qi not in addressee:
            for p in (p for p in persons if qa <= p.lo and p.hi <= qb):
                at_end = _VOCATIVE_TAIL.match(text[p.hi : qb - 1]) is not None
                at_start = text[qa + 1 : p.lo].strip() == "" and text[p.hi : p.hi + 2].strip(" ")[
                    :1
                ] in {",", "!", "?"}
                if (at_end or at_start) and p.target_id != speaker.get(qi):
                    addressee[qi] = p.target_id
                    src[("a", qi)] = "vocative"
                    break

    if cfg.alternation:
        for qi in range(len(quotes)):
            consecutive = (
                qi > 0
                and len(text[quotes[qi - 1][1] : quotes[qi][0]].strip()) <= cfg.turn_gap_chars
            )
            if qi not in speaker and consecutive:
                prev_sp = speaker.get(qi - 1)
                prev_ad = addressee.get(qi - 1)
                recent = {
                    x
                    for j in range(max(0, qi - 4), qi)
                    for x in (speaker.get(j), addressee.get(j))
                    if x
                }
                if cfg.two_party and prev_sp is not None and len(recent) == 2 and prev_sp in recent:
                    speaker[qi] = next(x for x in recent if x != prev_sp)
                    src[("s", qi)] = "two_party"
                elif prev_ad is not None and prev_ad != prev_sp:
                    speaker[qi] = prev_ad
                    src[("s", qi)] = "alt_addressee"
                elif qi > 1 and speaker.get(qi - 2) not in (None, prev_sp) and prev_sp is not None:
                    speaker[qi] = speaker[qi - 2]
                    src[("s", qi)] = "alt_two_back"
            if (
                qi not in addressee
                and consecutive
                and speaker.get(qi - 1) not in (None, speaker.get(qi))
            ):
                addressee[qi] = speaker[qi - 1]
                src[("a", qi)] = "alt_prev_speaker"

    # ---- pass 2: first/second person from the speaker table, then in-quote third person ------
    for m in deferred:
        low = m.text.casefold()
        qi = quote_of(m.offset)
        if low in _FIRST:
            if not cfg.first_person:
                continue
            tgt = speaker.get(qi) if qi is not None else None
            if tgt is not None and src.get(("s", qi)) in cfg.blocked_sources:
                tgt = None
            if tgt is None:
                rep.abstained_no_speaker += 1
                continue
            commit(m, tgt, 0.8, "first_person_speaker", {"quote": qi, "src": src.get(("s", qi))})
            rep.linked_first += 1
        elif low in _SECOND:
            if not cfg.second_person:
                continue
            tgt = addressee.get(qi) if qi is not None else None
            if tgt is not None and src.get(("a", qi)) in cfg.blocked_sources:
                tgt = None
            if tgt is None:
                rep.abstained_no_addressee += 1
                continue
            commit(
                m, tgt, 0.75, "second_person_addressee", {"quote": qi, "src": src.get(("a", qi))}
            )
            rep.linked_second += 1
        elif cfg.third_person:
            third_person(m, qi)

    if updates:
        store.conn.executemany(
            "UPDATE mention SET target_kind=?, target_id=?, local_group_id=?, confidence=?, method=?, "
            "evidence_json=? WHERE id=?",
            updates,
        )
