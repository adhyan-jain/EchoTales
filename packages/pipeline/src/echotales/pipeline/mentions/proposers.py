"""Multi-channel recall-oriented mention proposers (EGIS Priority 2).

Generates character-offset-preserving candidate spans across five independent
grammatical channels without novel-specific hardcoding:
  1. NER / vocabulary spans (delegated from existing detectors + gazetteer)
  2. Dialogue vocatives & forms of address (`is_address=True`)
  3. Relational & possessive NPs (`his uncle`, `Arthur's sister`)
  4. Definite & qualified title/office nominals (`the clan head`, `Supreme Elder`)
  5. Singular personal pronouns & definite/indefinite person nominals

Channels only *propose* mentions; non-negotiable #4 remains enforced downstream
so `GENERIC_DESCRIPTOR` and `RELATIONAL_DEICTIC` mentions never pollute `alias_binding`.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import StrEnum

from echotales.core.enums import SpanType
from echotales.pipeline.mentions.alias_type import _ROLE_NOUNS, _TRANSFERABLE_TITLE_NOUNS
from echotales.pipeline.mentions.lexicon import Lexicon


class ProposalChannel(StrEnum):
    """Independent channel that proposed a candidate mention."""

    NER = "ner"
    GAZETTEER = "gazetteer"
    VOCATIVE = "vocative"
    RELATIONAL = "relational"
    TITLE_OFFICE = "title_office"
    PRONOUN = "pronoun"
    NOMINAL = "nominal"


@dataclass(slots=True)
class MentionProposal:
    """One channel proposal in local text coordinates `[start, end)`."""

    surface: str
    start: int
    end: int
    channel: ProposalChannel
    entity_label: str = "character"
    score: float = 0.70
    is_address: bool = False
    metadata: dict[str, object] = field(default_factory=dict)
    ner_span: object | None = None


_KINSHIP_RELATION_NOUNS = frozenset(
    {
        "father",
        "mother",
        "brother",
        "sister",
        "son",
        "daughter",
        "uncle",
        "aunt",
        "cousin",
        "nephew",
        "niece",
        "grandfather",
        "grandmother",
        "grandson",
        "granddaughter",
        "husband",
        "wife",
        "spouse",
        "fiance",
        "fiancee",
        "parent",
        "child",
        "sibling",
        "master",
        "teacher",
        "disciple",
        "apprentice",
        "mentor",
        "lord",
        "lady",
        "patron",
        "benefactor",
        "steward",
        "servant",
        "maid",
        "attendant",
        "friend",
        "companion",
        "partner",
        "rival",
        "enemy",
        "captain",
        "commander",
        "leader",
        "chief",
        "elder",
    }
)

_VOCATIVE_KINSHIP_OR_RANK = (
    _KINSHIP_RELATION_NOUNS
    | _TRANSFERABLE_TITLE_NOUNS
    | frozenset(
        {
            "sir",
            "madam",
            "ma'am",
            "miss",
            "mr",
            "mrs",
            "ms",
            "dear",
            "my dear",
            "my lord",
            "my lady",
            "your lordship",
            "your ladyship",
            "your grace",
            "your highness",
            "your majesty",
            "junior brother",
            "senior brother",
            "junior sister",
            "senior sister",
            "elder brother",
            "elder sister",
            "young master",
            "young lady",
            "old master",
            "old man",
        }
    )
)

_PERSON_DESCRIPTOR_ADJECTIVES = (
    r"(?:young|old|elder|elderly|little|small|tall|short|thin|stout|fat|pale|"
    r"dark|fair|handsome|pretty|beautiful|ugly|scarred|masked|hooded|robed|"
    r"cloaked|wounded|blind|lame|strange|unknown|mysterious|new|good|poor|"
    r"dear|sweet|noble|royal|junior|senior|first|second|third|grand|chief|supreme)"
)

_RELATIONAL_HEAD_PATTERN = "|".join(sorted(_KINSHIP_RELATION_NOUNS, key=len, reverse=True))
_RELATIONAL_NP_RE = re.compile(
    rf"\b(?P<poss>(?:my|your|our|his|her|their|[A-Z][a-zA-Z'’\-]+(?:'s|’s)))\s+"
    rf"(?P<mod>(?:{_PERSON_DESCRIPTOR_ADJECTIVES}\s+){{0,2}})"
    rf"(?P<head>(?:junior\s+brother|senior\s+brother|junior\s+sister|senior\s+sister|"
    rf"young\s+master|{_RELATIONAL_HEAD_PATTERN}))\b",
    re.IGNORECASE,
)

# Careful with case on `my/your/our/his/her/their`: only sentence-initial or lowercase,
# whereas proper possessive `<Name>'s` keeps capitalization requirement on `<Name>`.
_PROPER_POSS_HEAD_RE = re.compile(r"^[A-Z][a-zA-Z'’\-]+(?:'s|’s)$")
_PRON_POSS_WORDS = frozenset({"my", "your", "our", "his", "her", "their"})

_TITLE_NOUNS_SORTED = "|".join(
    sorted(
        {
            *_TRANSFERABLE_TITLE_NOUNS,
            "first supreme elder",
            "second supreme elder",
            "third supreme elder",
            "supreme elder",
            "head elder",
            "colonel",
            "general",
            "commander",
            "captain",
            "magistrate",
            "governor",
            "chancellor",
            "steward",
            "warden",
            "patriarch",
            "matriarch",
            "emperor",
            "empress",
            "king",
            "queen",
            "prince",
            "princess",
            "duke",
            "duchess",
            "marquis",
            "earl",
            "viscount",
            "baron",
            "baroness",
            "bishop",
            "archon",
        },
        key=len,
        reverse=True,
    )
)

_TITLE_NOMINAL_RE = re.compile(
    rf"\b(?:(?:the|this|that)\s+)?(?:(?:first|second|third|fourth|senior|junior|grand|chief|supreme|high|acting|former|late)\s+){{0,2}}"
    rf"(?:{_TITLE_NOUNS_SORTED})\b",
    re.IGNORECASE,
)

# Qualified Title + Surname/Name (`Lord Vane`, `Lady Catherine`, `Senior Lord Fang`, `Elder Rowan`)
_QUALIFIED_TITLE_NAME_RE = re.compile(
    r"\b(?:(?:Senior|Junior|Old|Young|First|Second|Third|Grand|Chief|Supreme)\s+)?"
    r"(?:Lord|Lady|Elder|Master|Sir|Madam|Madame|Count|Baron|Duke|Prince|Princess|King|Queen|Captain|Colonel|Doctor|Dr\.?|Mr\.?|Mrs\.?|Miss|Ms\.?)"
    r"\s+[A-Z][a-zA-Z'’\-]+(?:\s+[A-Z][a-zA-Z'’\-]+)?\b"
)

_NOMINAL_HEADS_SORTED = "|".join(
    sorted(
        _ROLE_NOUNS
        | {
            "gentleman",
            "fellow",
            "chap",
            "housekeeper",
            "butler",
            "governess",
            "clergyman",
            "officer",
            "stranger",
            "enemy",
            "intruder",
            "assassin",
            "spy",
            "traveler",
            "traveller",
            "rider",
        },
        key=len,
        reverse=True,
    )
)

_PERSON_NOMINAL_RE = re.compile(
    rf"\b(?P<det>the|a|an|this|that)\s+"
    rf"(?P<mods>(?:{_PERSON_DESCRIPTOR_ADJECTIVES}\s+){{0,2}})"
    rf"(?P<head>{_NOMINAL_HEADS_SORTED})\b",
    re.IGNORECASE,
)

_SINGULAR_PRONOUN_3SG_RE = re.compile(r"\b(?:he|him|his|himself|she|her|hers|herself)\b", re.IGNORECASE)
_SINGULAR_PRONOUN_1SG_RE = re.compile(r"\b(?:I|me|my|mine|myself)\b", re.IGNORECASE)
_SINGULAR_PRONOUN_1P2P_RE = re.compile(
    r"\b(?:i|me|my|mine|myself|you|your|yours|yourself)\b",
    re.IGNORECASE,
)


def is_first_person_narration_text(narration_text: str, *, min_hits: int = 4) -> bool:
    """True when non-dialogue narration uses first-person (`I/me/my`) at narrative scale."""
    return len(_SINGULAR_PRONOUN_1SG_RE.findall(narration_text)) >= min_hits

# Vocative slots inside dialogue:
#   - Quote-initial before comma/exclamation/question: `"Lord Vane, wait..."`
#   - Comma-bounded inside dialogue: `"... listen well, Warden Gareth, ..."`
#   - Pre-terminal before `.!?`: `"... welcome home, Mother."`
_VOCATIVE_BOUNDARY_RE = re.compile(
    r"(?:^|[\"'“‘(\[,;—–\-]\s*|,\s+)"
    r"(?P<phrase>[A-Za-z][A-Za-z'’\.\-]*(?:\s+[A-Za-z][A-Za-z'’\.\-]*){0,3}?)"
    r"(?=\s*(?:[,!?;]|[\"'”’]))"
)
_VOCATIVE_NON_PERSON_EXACT = frozenset(
    {
        "yes",
        "no",
        "well",
        "ah",
        "oh",
        "hey",
        "hi",
        "hello",
        "please",
        "indeed",
        "perhaps",
        "maybe",
        "alas",
        "wait",
        "stop",
        "look",
        "listen",
        "come",
        "here",
        "there",
        "now",
        "then",
        "today",
        "tonight",
        "tomorrow",
        "however",
        "therefore",
        "meanwhile",
        "furthermore",
        "really",
        "truly",
        "surely",
        "thank you",
        "excuse me",
        "of course",
        "my god",
        "good god",
        "good heavens",
        "dear me",
        "ay",
        "aye",
        "but",
        "why",
        "what",
        "how",
        "when",
        "where",
        "who",
        "which",
        "that",
        "this",
        "for",
        "so",
        "and",
        "or",
        "nor",
        "yet",
        "still",
        "though",
        "although",
        "because",
        "since",
        "while",
        "neither",
        "either",
        "tell",
        "say",
        "let",
        "thank",
        "pardon",
        "sorry",
        "never",
        "always",
        "nothing",
        "something",
        "anything",
        "everything",
        "someone",
        "everyone",
        "nobody",
        "nonsense",
        "patience",
        "mercy",
        "married",
        "dead",
        "gone",
    }
)


_SPEECH_ATTRIBUTION_VERBS = frozenset(
    {
        "said",
        "asked",
        "replied",
        "answered",
        "cried",
        "whispered",
        "muttered",
        "murmured",
        "sighed",
        "began",
        "added",
        "exclaimed",
        "shouted",
        "called",
        "laughed",
        "smiled",
        "nodded",
        "thought",
        "felt",
        "returned",
        "observed",
        "remarked",
        "repeated",
        "continued",
        "interrupted",
        "told",
        "spoke",
        "demanded",
        "inquired",
    }
)
_VOCATIVE_ALLOWED_LOWER_PREFIXES = frozenset(
    {
        "my",
        "dear",
        "your",
        "our",
        "old",
        "young",
        "little",
        "big",
        "elder",
        "senior",
        "junior",
        "first",
        "second",
        "third",
        "grand",
        "chief",
        "supreme",
        "great",
        "poor",
        "good",
        "sweet",
        "honorable",
        "honourable",
    }
)


def _is_vocative_person_phrase(
    phrase: str,
    lexicon: Lexicon | None = None,
    *,
    lowercase_words: frozenset[str] = frozenset(),
) -> bool:
    s = phrase.strip()
    if not s or len(s) > 40:
        return False
    low = s.casefold().rstrip(".")
    if low in _VOCATIVE_NON_PERSON_EXACT:
        return False

    words = s.split()
    if len(words) == 1:
        w = words[0].rstrip(".")
        wl = w.casefold()
        if wl in _VOCATIVE_KINSHIP_OR_RANK:
            return True
        if lexicon is not None and lexicon.alias_type_for(s) is not None:
            return True
        if wl in lowercase_words or wl in _SPEECH_ATTRIBUTION_VERBS:
            return False
        # Capitalized single proper name not in stop-interjections or lowercase prose vocabulary
        return bool(w[0].isupper() and wl not in {"i", "god", "heaven", "heavens"})

    # Reporting clauses trailing dialogue (", said Meg,", ", sighed Beth") are narration tags, never vocatives.
    if words[0].casefold() in _SPEECH_ATTRIBUTION_VERBS:
        return False
    allowed_lower = _VOCATIVE_ALLOWED_LOWER_PREFIXES | _VOCATIVE_KINSHIP_OR_RANK
    if any(w[0].islower() and w.casefold().rstrip(".") not in allowed_lower for w in words):
        return False

    if low in _VOCATIVE_KINSHIP_OR_RANK:
        return True
    if low.startswith(("dear ", "my dear ")):
        tail = re.sub(r"^(?:my\s+)?dear\s+", "", s, flags=re.I).strip()
        if tail and (tail[0].isupper() or tail.casefold() in _VOCATIVE_KINSHIP_OR_RANK):
            return True
    if lexicon is not None and (
        lexicon.alias_type_for(s) is not None
        or any(lexicon.alias_type_for(tok) is not None for tok in words)
    ):
        return True
    # Direct address with honorific or multi-word capitalized name (`Lord Fang`, `Mr. Bennet`, `Arthur Vane`)
    if _QUALIFIED_TITLE_NAME_RE.fullmatch(s):
        return True
    return bool(
        all(w[0].isupper() or w.casefold().rstrip(".") in _VOCATIVE_KINSHIP_OR_RANK for w in words)
        and any(w[0].isupper() for w in words)
    )


def propose_vocatives(
    text: str,
    *,
    span_type: SpanType,
    lexicon: Lexicon | None = None,
    lowercase_words: frozenset[str] = frozenset(),
) -> list[MentionProposal]:
    """Propose forms of direct address inside dialogue spans."""
    if span_type is not SpanType.DIALOGUE or not text:
        return []
    out: list[MentionProposal] = []
    for m in _VOCATIVE_BOUNDARY_RE.finditer(text):
        phrase = m.group("phrase").strip()
        if not phrase:
            continue
        start = m.start("phrase")
        end = start + len(phrase)
        if not _is_vocative_person_phrase(
            phrase, lexicon=lexicon, lowercase_words=lowercase_words
        ):
            continue
        out.append(
            MentionProposal(
                surface=phrase,
                start=start,
                end=end,
                channel=ProposalChannel.VOCATIVE,
                score=0.80,
                is_address=True,
                metadata={"vocative": True},
            )
        )
    return out


def propose_relational_nps(
    text: str,
    *,
    lexicon: Lexicon | None = None,
) -> list[MentionProposal]:
    """Propose possessive/relational NPs (`his uncle`, `Arthur's sister`, `my father`)."""
    if not text:
        return []
    out: list[MentionProposal] = []
    for m in _RELATIONAL_NP_RE.finditer(text):
        poss = m.group("poss")
        if poss.casefold() not in _PRON_POSS_WORDS and not _PROPER_POSS_HEAD_RE.match(poss):
            continue
        surf = m.group(0)
        head = m.group("head").casefold()
        out.append(
            MentionProposal(
                surface=surf,
                start=m.start(),
                end=m.end(),
                channel=ProposalChannel.RELATIONAL,
                score=0.78,
                metadata={
                    "possessor": poss,
                    "relation_head": head,
                },
            )
        )

    if lexicon is not None and lexicon.relational_deictics:
        for rel in lexicon.relational_deictics:
            rel_s = rel.strip()
            if not rel_s:
                continue
            pat = re.compile(rf"\b{re.escape(rel_s)}\b", re.IGNORECASE)
            for m in pat.finditer(text):
                out.append(
                    MentionProposal(
                        surface=m.group(0),
                        start=m.start(),
                        end=m.end(),
                        channel=ProposalChannel.RELATIONAL,
                        score=0.76,
                        metadata={"relation_head": rel_s.casefold()},
                    )
                )
    return out


def propose_title_nominals(
    text: str,
    *,
    lexicon: Lexicon | None = None,
) -> list[MentionProposal]:
    """Propose qualified title+name pairs (`Lord Vane`) and definite/bare offices (`the clan head`)."""
    if not text:
        return []
    out: list[MentionProposal] = []
    seen_spans: set[tuple[int, int]] = set()

    for m in _QUALIFIED_TITLE_NAME_RE.finditer(text):
        sp = (m.start(), m.end())
        seen_spans.add(sp)
        out.append(
            MentionProposal(
                surface=m.group(0),
                start=m.start(),
                end=m.end(),
                channel=ProposalChannel.TITLE_OFFICE,
                score=0.82,
                metadata={"qualified_title": True},
            )
        )

    for m in _TITLE_NOMINAL_RE.finditer(text):
        sp = (m.start(), m.end())
        if sp in seen_spans:
            continue
        surf = m.group(0)
        # Skip bare lowercase single generic rank inside mid-sentence when preceded by another determiner/modifier;
        # require either determiner ("the supreme elder"), leading capital ("Supreme Elder"), or multi-word office.
        words = surf.split()
        if len(words) == 1 and not surf[0].isupper():
            continue
        seen_spans.add(sp)
        out.append(
            MentionProposal(
                surface=surf,
                start=m.start(),
                end=m.end(),
                channel=ProposalChannel.TITLE_OFFICE,
                score=0.74,
                metadata={"office_phrase": surf.casefold()},
            )
        )

    if lexicon is not None:
        titles = sorted(lexicon.all_titles, key=len, reverse=True)
        for title in titles:
            t_s = title.strip()
            if not t_s:
                continue
            pat = re.compile(rf"\b(?:the\s+|a\s+)?{re.escape(t_s)}\b", re.IGNORECASE)
            for m in pat.finditer(text):
                sp = (m.start(), m.end())
                if sp in seen_spans:
                    continue
                seen_spans.add(sp)
                out.append(
                    MentionProposal(
                        surface=m.group(0),
                        start=m.start(),
                        end=m.end(),
                        channel=ProposalChannel.TITLE_OFFICE,
                        score=0.76,
                        metadata={"lexicon_title": t_s},
                    )
                )
    return out


def propose_person_nominals(
    text: str,
    *,
    lexicon: Lexicon | None = None,
) -> list[MentionProposal]:
    """Propose singular person-headed nominal phrases (`the scarred stranger`, `a young lady`)."""
    if not text:
        return []
    out: list[MentionProposal] = []
    for m in _PERSON_NOMINAL_RE.finditer(text):
        out.append(
            MentionProposal(
                surface=m.group(0),
                start=m.start(),
                end=m.end(),
                channel=ProposalChannel.NOMINAL,
                score=0.68,
                metadata={"nominal_head": m.group("head").casefold()},
            )
        )
    if lexicon is not None and lexicon.generic_descriptors:
        for desc in lexicon.generic_descriptors:
            d_s = desc.strip()
            if not d_s:
                continue
            pat = re.compile(rf"\b{re.escape(d_s)}\b", re.IGNORECASE)
            for m in pat.finditer(text):
                out.append(
                    MentionProposal(
                        surface=m.group(0),
                        start=m.start(),
                        end=m.end(),
                        channel=ProposalChannel.NOMINAL,
                        score=0.65,
                        metadata={"nominal_head": d_s.casefold()},
                    )
                )
    return out


def propose_pronouns(
    text: str,
    *,
    span_type: SpanType = SpanType.NARRATION_ACTION,
    include_1sg_in_narration: bool = False,
) -> list[MentionProposal]:
    """Propose singular personal/possessive pronouns."""
    if not text:
        return []
    out: list[MentionProposal] = []
    for m in _SINGULAR_PRONOUN_3SG_RE.finditer(text):
        out.append(
            MentionProposal(
                surface=m.group(0),
                start=m.start(),
                end=m.end(),
                channel=ProposalChannel.PRONOUN,
                score=0.75,
                metadata={"person": "3sg"},
            )
        )
    if span_type in (SpanType.DIALOGUE, SpanType.INNER_MONOLOGUE):
        for m in _SINGULAR_PRONOUN_1P2P_RE.finditer(text):
            low = m.group(0).casefold()
            out.append(
                MentionProposal(
                    surface=m.group(0),
                    start=m.start(),
                    end=m.end(),
                    channel=ProposalChannel.PRONOUN,
                    score=0.72,
                    metadata={"person": "1sg" if low.startswith(("i", "m")) else "2p"},
                )
            )
    elif include_1sg_in_narration:
        for m in _SINGULAR_PRONOUN_1SG_RE.finditer(text):
            out.append(
                MentionProposal(
                    surface=m.group(0),
                    start=m.start(),
                    end=m.end(),
                    channel=ProposalChannel.PRONOUN,
                    score=0.72,
                    metadata={"person": "1sg"},
                )
            )
    return out


def propose_all_channels(
    text: str,
    *,
    span_type: SpanType,
    ner_spans: Sequence[object] = (),
    lexicon: Lexicon | None = None,
    include_nominals: bool = True,
    include_pronouns: bool = True,
    include_1sg_in_narration: bool = False,
    lowercase_words: frozenset[str] = frozenset(),
) -> list[MentionProposal]:
    """Run all mention proposal channels over one text block and return flat proposals."""
    proposals: list[MentionProposal] = []
    for ns in ner_spans:
        proposals.append(
            MentionProposal(
                surface=ns.text,
                start=int(ns.start),
                end=int(ns.end),
                channel=ProposalChannel.NER,
                entity_label=(getattr(ns, "label", "character") or "character").strip().lower(),
                score=float(getattr(ns, "score", 0.7)),
                ner_span=ns,
            )
        )
    proposals.extend(
        propose_vocatives(
            text, span_type=span_type, lexicon=lexicon, lowercase_words=lowercase_words
        )
    )
    proposals.extend(propose_relational_nps(text, lexicon=lexicon))
    proposals.extend(propose_title_nominals(text, lexicon=lexicon))
    if include_nominals:
        proposals.extend(propose_person_nominals(text, lexicon=lexicon))
    if include_pronouns:
        proposals.extend(
            propose_pronouns(
                text,
                span_type=span_type,
                include_1sg_in_narration=include_1sg_in_narration,
            )
        )
    return proposals
