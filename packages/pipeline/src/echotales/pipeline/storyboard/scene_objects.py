"""Source phrases and nonvisual references for the current place in a scene."""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from functools import lru_cache

from echotales.pipeline.bible.world_style import (
    _OUTDOOR_MARKERS,
    _RAIN,
    _UNASSERTED,
    classify_setting_scope,
)
from echotales.pipeline.reader.quotes import QUOTE
from echotales.pipeline.segment.presence import _parser

# Four short phrases (about 12 tokens): on the real ceremony the altar case, incense, hall and
# tablets are all stated, and three slots dropped the tablets, the very object the prayer faces.
OBJECT_LIMIT = 4
_QUOTES = re.compile(rf"{QUOTE.pattern}|‘[^’]*(?:’|$)|(?<!\w)'[^'\n]+'(?!\w)")
_IRREAL = re.compile(r"\b(?:if|as though|unless|would|could|might|imagin\w*|dream\w*)\b", re.I)
_HYPOTHETICAL = re.compile(r"\b(?:if|as though|unless|imagin\w*|dream\w*)\b", re.I)
_ADDRESS = re.compile(r"pray(?:s|ed|ing)?|bless(?:es|ed|ing)?|thank(?:s|ed|ing)?", re.I)
# A shouted name is a vocative for someone in the room; only a prayer or blessing
# request makes its addressee an absent party (a real chapter lost its protagonist
# from the opening panels when every quoted name counted as absent).
_REQUEST = re.compile(r"\b(?:pray\w*|bless\w*)\b", re.I)
_MENTION = re.compile(r"remember\w*|recall\w*|mention\w*|discuss\w*|think\w*|thought|miss(?:es|ed|ing)?", re.I)
_SPEECH = re.compile(r"say\w*|said|tell\w*|told|speak\w*|spoke|ask\w*|whisper\w*|writ\w*|wrote", re.I)
_MOVEMENT = re.compile(r"walk\w*|step\w*|go(?:es|ing)?|went|mov\w*|return\w*|run\w*|ran|pass\w*|cross\w*|head\w*", re.I)
_ENTER = re.compile(r"enter(?:s|ed|ing)?", re.I)
_NONPRESENT = re.compile(r"dead|deceased|late|absent|away|missing|buried|died|gone", re.I)
_PLACEMENT = re.compile(
    r"be|is|was|were|are|stand\w*|stood|sit\w*|sat|hang\w*|hung|lay|lie[sd]?|rest\w*|"
    r"contain\w*|hold\w*|held|fac(?:e|es|ed|ing)|see\w*|saw|look\w*|"
    r"burn\w*|glow\w*|flicker\w*|shine\w*|shone|simmer\w*", re.I,
)
_SPATIAL = {
    "on", "in", "inside", "beside", "behind", "under", "above", "against", "along", "around", "between",
    "at", "by", "near", "beneath", "below", "over", "outside",
}
_HOLDING = re.compile(r"fac(?:e|es|ed|ing)|hold\w*|held|hous\w*|contain\w*|carrying", re.I)
_POSTURE = re.compile(
    r"stand\w*|stood|sit\w*|sat|hang\w*|hung|lay|lie[sd]?|lying|rest\w*|burn\w*|glow\w*|flicker\w*", re.I,
)
_LEAVE = re.compile(r"leav\w*|left|exit\w*", re.I)
# Spans of time, quantities and states were emitted as scene objects ("a short
# while", "deep thoughts"); they are never constructions a camera can frame.
# Plural spans ("two years") and sounds or gestures ("let out a cough") passed as
# objects in a real chapter; neither is something a set designer places.
_NOT_PHYSICAL = re.compile(
    r"(?:while|period|moment|instant|time|day|night|week|month|year|hour|minute|morning|evening|afternoon|"
    r"season|decade|century|age)s?|one|ones|others|people|folk|thoughts?|"
    r"(?:cough|sigh|breath|gasp|laugh|scream|cry|groan|sneeze|yawn|shout|whisper|roar|grunt|sound|noise|"
    r"gaze|glance|smile|frown|nod)s?|\w{3,}(?:tions?|sions?|ness|ity|ities|isms?)",
    re.I,
)
# A passive "was held" or "took place" subject is an event, not a fixture.
_EVENT = re.compile(r"begin\w*|began|begun|start\w*|commenc\w*|conclud\w*|end(?:s|ed|ing)?|happen\w*|occur\w*", re.I)
_WEAR = re.compile(r"wear\w*|wore|worn|cloth(?:e|es|ed|ing)|dress(?:es|ed|ing)?|clad|attire[sd]?|garb\w*", re.I)
_CONTACT = {"on", "beside", "behind", "under", "above", "against", "between", "around", "along"}
# A manner phrase ("in a similar fashion", "in a quiet way") borrows the spatial preposition.
_MANNER = {"similar", "same", "different", "quiet", "strange", "certain", "particular", "special", "peculiar"}
# Frame grammar. The apertures and light nouns are what a camera can see through or be lit by; whether a
# place is enclosed is never read from a building word but from the construction around it.
_OPENING = re.compile(r"windows?|doors?|doorways?|archways?|gates?|shutters?|openings?|balcon(?:y|ies)|verandas?", re.I)
_LIGHT_NOUN = re.compile(r"lights?|lamps?|candles?|lanterns?|torch(?:es)?|bulbs?|chandeliers?", re.I)
# "the sound of rain on the roof" and "rain drummed" are heard from inside; they say nothing about what is seen.
_AUDIBLE = re.compile(
    r"sounds?|noises?|patter\w*|drumm?\w*|hiss\w*|rattl\w*|echo\w*|hear\w*|heard|listen\w*|tapp\w*|pound\w*|roar\w*|"
    r"whisper\w*", re.I)
_CEASE = re.compile(r"stop\w*|ceas\w*|eas(?:e|es|ed|ing)|clear\w*|lift\w*|end(?:s|ed|ing)?|fad\w*", re.I)
_ENCLOSING = re.compile(r"fill\w*|echo\w*|resound\w*|crowd\w*|pack\w*|lin(?:e|ed|es)", re.I)
_ACT = re.compile(r"fac(?:e|es|ed|ing)|kneel\w*|knelt|bow\w*|prostrat\w*|pray\w*", re.I)
_TOWARD = {"before", "toward", "towards", "facing"}
_COPULA = re.compile(r"be|is|was|were|are|been|being", re.I)
_SUBJECT = {"nsubj", "nsubjpass"}
_NOMINAL = {"NOUN", "PROPN"}


@dataclass(frozen=True)
class SceneObject:
    phrase: str
    head: str
    block: int = -1  # source block, so a shot can rank its own and nearest evidence first
    tier: int = 3  # 1 holding/fronted/posture, 2 on/beside/behind..., 3 in/at/into and anything weaker


@dataclass
class BlockEvidence:
    objects: list[SceneObject] = field(default_factory=list)
    absent: set[str] = field(default_factory=set)
    present: set[str] = field(default_factory=set)
    destination: str | None = None
    stands_in: str = ""  # "In the hallway, ..." names where we are without anyone moving there
    # Frame facts. A place change in the block clears the ones stated before it.
    enclosure: str = ""  # "interior" | "exterior" | "" when the block does not say
    opening: str = ""  # a stated window/door phrase, e.g. "open window"
    weather: str = ""  # a visible weather word as written ("rain"), never a sound of it
    exposed: bool = False  # the weather is stated of the open world, not seen through an opening
    weather_ended: bool = False
    lights: list[str] = field(default_factory=list)
    facing: tuple[str, str] | None = None  # (phrase, head) of the object a group act is directed at


def _noun_head(token):
    nominal = token.pos_ in _NOMINAL or (
        token.pos_ in {"ADJ", "VERB"} and any(child.dep_ == "det" for child in token.children)
    )
    return nominal and token.dep_ not in {"compound", "flat", "nummod"}


def _name(token):
    # A bare head covers common-noun addresses. Keep compounds together for names.
    start = token.i
    while start and token.doc[start - 1].dep_ in {"compound", "flat", "amod"}:
        modifier = token.doc[start - 1]
        if modifier.pos_ != "PROPN":
            break
        start -= 1
    return token.doc[start : token.i + 1].text


def _role(token):
    # Conjoined recipients inherit the role of the first recipient.
    root = token
    while root.dep_ in {"conj", "appos"}:
        root = root.head
    parent = root.head
    verb = parent.head if parent.pos_ == "ADP" else parent
    return root, parent, verb


def _absent_term(token):
    """The name that grammar marks as not in the room, or None.

    Common nouns qualify only as the target of a prayer/blessing/thanks verb or
    with an explicit dead/absent modifier: "night", "ceremony" and "purity" were
    removed from prompts when any mentioned noun counted. Vocatives never qualify.
    """
    root, parent, verb = _role(token)
    if token.i + 1 < len(token.doc) and token.doc[token.i + 1].text == "," and (
            token.i == token.sent.start or token.doc[token.i - 1].text in {",", "\"", "“", "‘", "'"}):
        return None  # a plain vocative addresses someone in the room ("Demon, 300 years ago you ...")
    objectish = root.dep_ in {"dobj", "iobj", "pobj", "dative"}
    addressed = objectish and _ADDRESS.fullmatch(verb.text)
    marked = any(_NONPRESENT.fullmatch(child.text) for child in root.children
                 if child.dep_ in {"amod", "compound", "acomp", "advmod", "attr", "relcl"})
    marked = marked or (root.dep_ in _SUBJECT and (_NONPRESENT.fullmatch(verb.text) or any(
        _NONPRESENT.fullmatch(child.text) for child in verb.children
        if child.dep_ in {"acomp", "advmod", "attr"})))
    if (addressed or marked) and not (token.pos_ != "PROPN" and _NOT_PHYSICAL.fullmatch(token.lower_)):
        return _name(token)
    if token.pos_ != "PROPN":
        return None
    named = (
        any(child.lower_ == "no" and child.dep_ == "det" for child in root.children)
        or (root.dep_ in _SUBJECT and any(child.dep_ == "neg" for child in verb.children)
            and any(child.lower_ in {"here", "there", "present"} for child in verb.children))
        or (objectish and (_MENTION.fullmatch(verb.text) or parent.lower_ == "about"))
        or (verb.dep_ == "ccomp" and (_SPEECH.fullmatch(verb.head.text) or _MENTION.fullmatch(verb.head.text)))
    )
    return _name(token) if named else None


def _destination(root, parent, verb):
    """"enter" for a new place, "leave" when the place is left and the next is unknown, else None."""
    # A location phrase by itself can describe a fixture. Require a transition.
    # "walked out of the temple" once set the temple as the destination.
    if root.dep_ == "pobj" and parent.lower_ == "of" and verb.lower_ == "out" and _MOVEMENT.fullmatch(verb.head.text):
        return "leave"
    if root.dep_ == "dobj" and root.pos_ == "NOUN" and _LEAVE.fullmatch(verb.text):
        return "leave"
    if (root.dep_ == "dobj" and _ENTER.fullmatch(verb.text)) or (root.dep_ == "pobj" and (
            (parent.lower_ == "into" and _MOVEMENT.fullmatch(verb.text))
            or (parent.lower_ in {"inside", "outside", "in", "at"} and parent.i == parent.sent.start + 1
                and parent.doc[parent.i - 1].lower_ == "now"))):
        return "enter"
    return None


_FRONTED = {"in", "at", "within", "amid", "across"}


def _stands_in(sentence) -> str:
    """The built or open place an opening phrase puts us in: "In the hallway, sighs were heard"."""
    match = re.match(r"\s*(?:in|inside|at)\s+(the\s+(?:[\w'-]+\s+){0,2}?[\w'-]+)\s*,", sentence.text, re.I)
    return match.group(1) if match and classify_setting_scope(match.group(1)) != "unknown" else ""


def _fronted_locative(token, root, verb, sentence):
    """"introduce" for "In the middle of the town stood a great chapel." opening a block.

    A real chapter's village establishing shots took the ceremony pavilion's lights because nothing marked
    the move. Containment prepositions only: "Behind the altar stood a bell" stays a fixture of the room.
    """
    if sentence.start != 0 or root is not token or token.pos_ != "NOUN" or token.i < verb.i:
        return None
    if root.dep_ not in {"dobj", "attr", "nsubj"} or not _PLACEMENT.fullmatch(verb.text) or verb.dep_ != "ROOT":
        return None
    if not _described(token) or _NOT_PHYSICAL.fullmatch(token.lower_):
        return None
    fronted = [c for c in verb.children if c.dep_ == "prep" and c.i < verb.i and c.lower_ in _FRONTED
               and any(g.dep_ == "pobj" and g.pos_ == "NOUN" for g in c.children)]
    return "introduce" if fronted else None


def _nominal_phrase(token, sentence_start):
    start = token.i
    while start > sentence_start:
        prev = token.doc[start - 1]
        if prev.lower_ in {"holding", "containing"} or (
            prev.pos_ not in {"ADJ", "NUM"} and prev.dep_ not in {"amod", "compound", "nummod"}
        ):
            break
        start -= 1
    return token.doc[start : token.i + 1]


def _object_phrases(sentence, eligible):
    # Keep source slices intact when a relation binds two physical nouns.
    doc = sentence.doc
    chunks = {i: chunk for chunk in sentence.noun_chunks if chunk.root.pos_ in _NOMINAL for i in range(chunk.start, chunk.end)}

    def following(start):
        if start < sentence.end and doc[start].pos_ == "DET":
            start += 1
        chunk = chunks.get(start)
        return doc[start:chunk.end] if chunk is not None else None

    for head, span in eligible.items():
        end = span.end

        while end < sentence.end:
            connector = end + (doc[end].text == ",")
            if connector + 1 < sentence.end and doc[connector].lower_ == "all":
                connector += 1  # "..., all housing plaques"
            if connector >= sentence.end or doc[connector].lower_ not in {"with", "holding", "housing", "containing", "carrying", "of"}:
                break
            linked = following(connector + 1)
            if linked is None:
                break
            end = linked.end
        tail = doc[end : sentence.end].text
        sides = re.match(r"on (?:both|either) sides?(?: of\b)?", tail, re.I)
        if sides:
            end += len(sides.group().split())
            if sides.group().lower().endswith(" of"):
                linked = following(end)
                end = linked.end if linked is not None else end - 1
        yield head, SceneObject(doc[span.start:end].text, head.lower_)


_QUANTIFIER = {"both", "either", "each", "all", "every", "some", "any", "no", "neither"}


def _described(token):
    # "on both sides" is a position, not a thing: a bare quantifier describes nothing.
    return any(child.dep_ in {"amod", "nummod", "compound"} or (child.dep_ == "det" and child.lower_ not in _QUANTIFIER)
               for child in token.children)


def _physical(token, root, parent, verb, agents):
    """Whether a common noun is a built or placed thing the scene stands on.

    Only grammar admits it: the object of a spatial preposition or of a
    facing/holding verb, or the subject of a placement verb that has a spatial
    phrase. "boy", "qualifications" and "a short while" passed the older
    "any multi-word phrase" test and drew people and abstractions.
    """
    if token.pos_ != "NOUN" or token.dep_ in {"appos", "acomp", "compound"}:
        return False
    if _NOT_PHYSICAL.fullmatch(token.lower_) or token.lower_ in agents:
        return False
    if not _described(token) or any(child.dep_ == "poss" and child.pos_ in {"PRON", "PROPN"} for child in token.children):
        return False  # "his body" and "her robes" belong to a person, not to the set
    fronted = [c for c in verb.children if c.dep_ == "prep" and c.lower_ in _SPATIAL and c.i < verb.i
               and any(g.dep_ == "pobj" and g.pos_ == "NOUN" for g in c.children)]
    if token.dep_ == "attr":
        # "On both sides of the plaques was copper incense": the subject follows its fronted place.
        return bool(fronted) and token.i > verb.i and _COPULA.fullmatch(verb.text) is not None
    if token.dep_ == "poss":
        # "the lamp's fire flickered": a light source is placed by what burns in it.
        return parent.dep_ in _SUBJECT and bool(_POSTURE.fullmatch(parent.head.text))
    if _WEAR.fullmatch(verb.text) or (
            root.dep_ == "pobj" and parent.lower_ == "in" and (
                _WEAR.fullmatch(verb.text)
                or (_COPULA.fullmatch(verb.text) and not any(c.dep_ == "det" for c in token.children)))):
        return False  # clothing is wardrobe, not scenery
    if root.dep_ in _SUBJECT and (_SPEECH.fullmatch(verb.text) or _MENTION.fullmatch(verb.text)
                                  or _ADDRESS.fullmatch(verb.text) or _EVENT.fullmatch(verb.text)
                                  or any(c.dep_ == "dobj" and c.lower_ == "place" for c in verb.children)):
        return False
    if root.dep_ == "dobj" and any(c.dep_ == "prt" and c.lower_ in {"out", "off"} for c in verb.children):
        return False
    holds = token.i + 1 < len(token.doc) and token.doc[token.i + 1].lower_ in {"holding", "housing", "containing", "carrying"}
    if holds:
        return True  # the parser often hangs "cabinet" off its participle, so read the order.
    if (root.dep_ == "pobj" and parent.lower_ == "in"
            and any(c.dep_ == "det" and c.lower_ in {"a", "an"} for c in token.children)
            and any(c.dep_ == "amod" and c.lower_ in _MANNER for c in token.children)):
        return False
    if root.dep_ == "pobj" and parent.lower_ == "of" and parent.head.dep_ == "pobj" and parent.head.head.lower_ in _SPATIAL:
        return True  # "on both sides of the tablets" names the tablets, not the sides.
    if root.dep_ == "pobj" and parent.lower_ in _SPATIAL:
        # A part-word such as "front" defers to the thing it belongs to; a described
        # noun ("a quiet hall of dust") is itself the place.
        part = not any(child.dep_ in {"amod", "nummod", "compound"} for child in token.children)
        return not (part and any(child.dep_ == "prep" and child.lower_ == "of"
                                 and any(g.dep_ == "pobj" and g.pos_ == "NOUN" for g in child.children)
                                 for child in token.children))
    if root.dep_ in {"dobj", "pobj"} and _HOLDING.fullmatch(verb.text) and parent.lower_ not in {"by", "as", "of"}:
        return True
    if root.dep_ in _SUBJECT:
        # "An older man stood behind Kit" places a person beside a person; only a
        # place or thing as the anchor makes the subject a fixture.
        spatial = any(c.dep_ == "prep" and c.lower_ in _SPATIAL and any(g.dep_ == "pobj" and g.pos_ == "NOUN" for g in c.children)
                      for c in verb.children)
        if _POSTURE.fullmatch(verb.text) and spatial:
            return True
        # A fronted place before the verb puts the subject there ("Behind the altar stood a bell").
        if fronted and token.i > verb.i:
            return True
        # Passive "was held" describes an event; only an active holder is a container.
        return (root.dep_ == "nsubj" and bool(_HOLDING.fullmatch(verb.text))
                and any(c.dep_ in {"amod", "compound"} for c in token.children))
    return False


def _tier(token, root, parent, verb):
    """Construction strength: holding, fronted or posture (1) beat contact prepositions (2) beat containment (3)."""
    if token.i + 1 < len(token.doc) and token.doc[token.i + 1].lower_ in {"holding", "housing", "containing", "carrying"}:
        return 1
    if root.dep_ == "pobj":
        prep = parent.head.head if parent.lower_ == "of" and parent.head.dep_ == "pobj" else parent
        if prep.lower_ in _SPATIAL:
            return 2 if prep.lower_ in _CONTACT else 3
    if root.dep_ in {"dobj", "pobj"} and _HOLDING.fullmatch(verb.text):
        return 1
    return 1 if token.dep_ in {"attr", "poss"} or root.dep_ in _SUBJECT else 3

def _bare_chunk(chunk):
    # Source words only: the article and possessive are scenery grammar, not part of the object's name.
    tokens = list(chunk)
    while tokens and tokens[0].pos_ in {"DET", "PRON"}:
        tokens.pop(0)
    # A sentence-initial capital is position, not a name.
    return " ".join(t.text if t.pos_ == "PROPN" or t.i != t.sent.start else t.lower_ for t in tokens)


def _frame_facts(sentence, result):
    """Add one asserted sentence's enclosure, opening, weather, light and facing evidence to *result*."""
    chunks = {i: chunk for chunk in sentence.noun_chunks for i in range(chunk.start, chunk.end)}
    audible = any(_AUDIBLE.fullmatch(t.text) for t in sentence)
    asserted = not _UNASSERTED.search(sentence.text)
    interior = exterior = False
    opening = ""
    for token in sentence:
        low = token.lower_
        has_object = any(child.dep_ == "pobj" for child in token.children)
        if low in {"inside", "indoors"} and token.pos_ in {"ADP", "ADV"} and (
                not has_object or (_MOVEMENT.fullmatch(token.head.text) or _PLACEMENT.fullmatch(token.head.text)
                                   or re.fullmatch(r"kneel\w*|knelt|gather\w*", token.head.text, re.I))):
            # "memories buried deep inside the heart" turned seven cliff-top panels into a room:
            # "inside X" places people only when X is where someone goes, stands or kneels.
            interior = True
        # "outside the corridor" places the rain relative to a room; only the bare adverb says where we are.
        elif low in {"outside", "outdoors"} and token.pos_ == "ADV":
            exterior = True
        # "the opening ceremony" is not a gap in a wall: RI ch1 was drawn with "rain outside the opening ceremony".
        if (token.pos_ == "NOUN" and _OPENING.fullmatch(token.text) and token.i in chunks
                and not (low == "opening" and token.dep_ in {"compound", "amod"})):
            opening = opening or _bare_chunk(chunks[token.i])
        if (token.pos_ == "NOUN" and _LIGHT_NOUN.fullmatch(token.text) and token.i in chunks and asserted
                and token.dep_ not in {"compound"}):
            phrase = _bare_chunk(chunks[token.i])
            if phrase and phrase not in result.lights:
                result.lights.append(phrase)
        if token.pos_ == "NOUN" and token.dep_ in {"nsubjpass", "nsubj"} and not _NOT_PHYSICAL.fullmatch(low):
            # "The hall was filled with ...", "the nave echoed with ...": the subject is enclosed by what fills it.
            verb = token.head
            if (_ENCLOSING.fullmatch(verb.text) and any(c.dep_ == "prep" and c.lower_ == "with" for c in verb.children)
                    and not _OUTDOOR_MARKERS.search(low)):
                interior = True
        if token.pos_ in {"VERB", "AUX"} and _ACT.fullmatch(token.text) and asserted:
            for child in token.children:
                target = child
                if child.dep_ == "prep" and child.lower_ in _TOWARD:
                    target = next((g for g in child.children if g.dep_ == "pobj"), None)
                elif not (child.dep_ == "dobj" and token.lower_ == "facing"):
                    continue
                if target is not None and target.pos_ == "NOUN" and target.i in chunks:
                    result.facing = (_bare_chunk(chunks[target.i]), target.lower_)
    for token in sentence:
        if token.pos_ == "NOUN" and _RAIN.fullmatch(token.text):
            if token.dep_ in {"nsubj", "nsubjpass"} and _CEASE.fullmatch(token.head.text):
                result.weather_ended = True
            elif not audible and asserted:
                result.weather = token.lower_
                result.exposed = not opening and not any(
                    t.lower_ == "outside" and t.pos_ == "ADP" for t in sentence)
    if opening and not audible:
        result.opening = opening
    if interior:
        result.enclosure = "interior"
    elif exterior:
        result.enclosure = "exterior"


@lru_cache(maxsize=256)
def block_evidence(text: str) -> BlockEvidence:
    # The offline parser is shared with presence detection. Without its model,
    # keep the quote guard and abstain from guessing noun heads.
    nlp = _parser()
    result = BlockEvidence()
    for quote in _QUOTES.finditer(text):
        utterance = quote.group()[1:].rstrip("\"”’'")
        if nlp is not None:
            for token in nlp(utterance):
                if _noun_head(token) and (term := _absent_term(token)):
                    result.absent.add(term)
        address, comma, rest = utterance.partition(",")
        label = re.sub(r"^(?:(?:O|Oh|Dear|the|my|our)\s+)+", "", address.strip(), flags=re.I)
        if (comma and _REQUEST.search(rest) and re.fullmatch(r"[^\W\d_]+(?:[-'’ ][^\W\d_]+){0,3}", label)
                and not re.match(r"^(?:I|you|he|she|we|they|it|yes|no|well|please)\b", label, re.I)
                and (nlp is None or any(t.pos_ in _NOMINAL for t in nlp(label)))):
            result.absent.add(label)

    if nlp is None:
        return result
    prose = _QUOTES.sub(lambda match: " " * len(match.group()), text)
    doc = nlp(prose)
    # A noun that speaks, thinks or walks elsewhere in the block is a person.
    agents = {t.lower_ for t in doc if t.dep_ in _SUBJECT and t.pos_ == "NOUN" and (
        _SPEECH.fullmatch(t.head.text) or _MENTION.fullmatch(t.head.text) or _MOVEMENT.fullmatch(t.head.text))}
    for sentence in doc.sents:
        if not result.stands_in:
            result.stands_in = _stands_in(sentence)
        if _IRREAL.search(sentence.text):
            # Only a stated hypothetical makes a name unreal; "would"/"could" are ordinary narration,
            # and a capitalised sentence opener ("Pity", "Parents") is often a common noun.
            if _HYPOTHETICAL.search(sentence.text):
                result.absent.update(
                    _name(t) for t in sentence
                    if t.pos_ == "PROPN" and t.dep_ != "compound" and (t.i != sentence.start or t.dep_ == "flat"
                                                                      or any(c.dep_ in {"compound", "flat"} for c in t.children)))
            continue
        eligible = {}
        tiers = {}
        for token in sentence:
            if not _noun_head(token):
                continue
            root, parent, verb = _role(token)
            if term := _absent_term(token):
                result.absent.add(term)
                continue
            if (move := _destination(root, parent, verb) or _fronted_locative(token, root, verb, sentence)):
                result.destination = _nominal_phrase(token, sentence.start).text if move in {"enter", "introduce"} else ""
                result.objects.clear()
                result.present.clear()
                eligible.clear()
                result.enclosure = result.opening = result.weather = ""
                result.exposed = result.weather_ended = False
                result.lights.clear()
                result.facing = None
                # Going into a common-noun place encloses us; a proper name ("Marrow Hill") or a marked
                # open-air noun says nothing about walls.
                # A structure introduced by a fronted locative says nothing about walls yet.
                result.enclosure = "interior" if (
                    move == "enter" and token.pos_ == "NOUN" and not _OUTDOOR_MARKERS.search(result.destination)
                ) else ""
                continue
            if ((root.dep_ in _SUBJECT and verb.dep_ not in {"ccomp", "xcomp"})
                    or (token.pos_ == "PROPN" and parent.lower_ in {"beside", "alongside"})):
                result.present.add(_name(token))
            if _physical(token, root, parent, verb, agents):
                eligible[token] = _nominal_phrase(token, sentence.start)
                tiers[token] = _tier(token, root, parent, verb)
        # A phrase linked to a physical one by with/of is physical too ("plaques
        # and tin cups" after "tiers of").
        for _ in range(2):
            for token in sentence:
                root, parent, _verb = _role(token)
                if (token not in eligible and token.pos_ == "NOUN" and root.dep_ == "pobj"
                        and parent.lower_ in {"with", "of"} and parent.head in eligible
                        and _described(token)
                        and not _NOT_PHYSICAL.fullmatch(token.lower_) and token.lower_ not in agents):
                    eligible[token] = _nominal_phrase(token, sentence.start)
                    tiers[token] = tiers.get(parent.head, 3)
        _frame_facts(sentence, result)
        result.objects.extend(
            replace(item, tier=tiers[head]) for head, item in _object_phrases(
                sentence, dict(sorted(eligible.items(), key=lambda kv: kv[0].i))))
    return result


_JOINT = re.compile(r"\b(?:with|holding|housing|containing|of)\b", re.I)
_TRAIL = re.compile(r"(?:[\s,]+|\b(?:of|with|to|for|and|the|a|an|all|by|from)\b)+$", re.I)


def _without_absent(item: SceneObject, blocked: re.Pattern) -> SceneObject | None:
    """Keep the source modifiers of an object whose owner or recipient is absent.

    "all housing memorial plaques of the Forebears" collapsed to a bare head and then lost
    the length ranking; cutting only the absent tail keeps "memorial plaques".
    """
    match = blocked.search(item.phrase)
    prefix = _TRAIL.sub("", item.phrase[: match.start()]) if match else item.phrase
    joints = list(_JOINT.finditer(prefix))
    if joints and joints[-1].end() < len(prefix):
        prefix = prefix[joints[-1].end():].strip(" ,")
    if prefix and not blocked.search(prefix) and re.search(r"[^\W\d_]", prefix):
        head = item.head if re.search(r"(?<!\w)" + re.escape(item.head) + r"(?!\w)", prefix, re.I) else prefix.split()[-1].lower()
        return SceneObject(prefix, head, item.block, item.tier)
    # An absent owner's name can modify a visible noun. Preserve the
    # head in its original spelling even when the full phrase is unsafe.
    found = re.search(r"(?<!\w)" + re.escape(item.head) + r"(?!\w)", item.phrase, re.I)
    if not found or blocked.search(found.group()):
        return None
    return SceneObject(found.group(), item.head, item.block, item.tier)


def scene_object_phrases(
    objects: list[SceneObject], blocked: re.Pattern | None = None, *, first: int | None = None,
    people: frozenset[str] = frozenset(),
) -> list[str]:
    # Rank: construction strength first (a manner phrase borrowing "in" must lose to a held
    # case), then the shot's own block, the nearest block either way, the longest phrase;
    # ties keep source order.
    grounded = []
    person_words = {word for name in people for word in re.findall(r"\w+", name)}
    for item in objects:
        if blocked and blocked.search(item.phrase):
            item = _without_absent(item, blocked)
            if item is None:
                continue
        if item.head in person_words or any(name in item.phrase.casefold() for name in people):
            continue  # a group of people ("clan elders") is cast, not scenery
        if item.tier == 3:
            # "in/at/into X" names where the action happens, which the place clause already
            # carries; as an object it filled the fourth slot with the room itself ("cold hall").
            continue
        if len(item.phrase.split()) == 1:
            # A set piece the author wants drawn arrives described ("tall black case"). On a real
            # chapter, bare nouns were body parts, abstractions and the room itself ("body",
            # "consequences", "heart", "hallway"), and each one took a mandatory prompt slot.
            continue
        grounded.append(item)
    if first is None:
        key = lambda item: (item.tier, -len(item.phrase.split()))  # noqa: E731
    else:
        key = lambda item: (item.tier, item.block != first, abs(first - item.block), -len(item.phrase.split()))  # noqa: E731
    chosen = []
    heads = set()
    for item in sorted(grounded, key=key):
        if item.head in heads or any(
            re.search(r"(?<!\w)" + re.escape(item.phrase) + r"(?!\w)", phrase, re.I)
            or re.search(r"(?<!\w)" + re.escape(phrase) + r"(?!\w)", item.phrase, re.I) for phrase in chosen
        ):
            continue
        chosen.append(item.phrase)
        heads.add(item.head)
        if len(chosen) == OBJECT_LIMIT:
            break
    return chosen


def absent_pattern(absent: set[str], present: set[str], names=()) -> re.Pattern | None:
    # A term that is a sub-part of a present name ("Rook" in "Silas Rook") would
    # delete that person from later panels; whole-word matching alone does not stop it.
    keep = [name.casefold() for name in (*present, *names)]
    terms = {
        term.casefold() for term in absent
        if not any(re.search(r"(?<!\w)" + re.escape(term.casefold()) + r"(?!\w)", name) for name in keep)
    }
    return re.compile(
        r"(?<!\w)(?:" + "|".join(re.escape(term) for term in sorted(terms, key=lambda t: (-len(t), t))) + r")(?!\w)",
        re.I,
    ) if terms else None


def visual_text(text: str, blocked: re.Pattern | None, old_heads: frozenset[str] = frozenset()) -> str:
    if not old_heads and (not blocked or not blocked.search(text)):
        return text
    # Dropping a clause keeps a forbidden noun from becoming a negative prompt.
    # Keep a visible action when its trailing recipient is the only leak.
    kept = []
    clauses = re.split(r"(?<=[.!?])\s+|[;,]\s*", text)
    parser = _parser() if old_heads else None
    for clause in clauses:
        if parser and any(_noun_head(token) and token.lower_ in old_heads for token in parser(clause)):
            continue
        target = blocked.search(clause) if blocked else None
        if target:
            before = clause[:target.start()]
            tail = re.search(r"\b(?:to|for)\s+(?:the\s+)?$", before, re.I)
            if tail and re.search(r"\b(?:pray\w*|prayer|bless\w*|thank\w*)\b", before, re.I):
                clause = before[:tail.start()]
            else:
                continue
        if clause := clause.strip():
            kept.append(clause)
    return text if clauses == kept else ", ".join(kept)

@dataclass(frozen=True)
class SceneFrame:
    """The one reading of the setting at a panel, from the source disclosed up to it.

    A real chapter graded every panel after a rainy opening "Cool diffuse rain light" and drew the
    lit indoor prayer as a grey outdoor courtyard, because place, lighting and weather were each kept
    by their own tracker. Every setting-dependent clause now reads this object instead.
    """

    enclosure: str = "unknown"  # interior | exterior | unknown (unknown adds no setting wording)
    place: str | None = None  # None: the panel is outside any segment and keeps its planned place
    opening: str = ""
    weather: str = ""
    lights: tuple[str, ...] = ()
    facing: str = ""
    since: int = -1  # first block of the current place

    @property
    def scope(self) -> str:
        return {"interior": "indoor", "exterior": "outdoor"}.get(self.enclosure, "unknown")

    @property
    def ambient_rain(self) -> bool:
        return bool(self.weather) and self.enclosure == "exterior"

    @property
    def rain_visible(self) -> bool:
        # Weather is world state outdoors; indoors it exists only through a stated opening.
        return bool(self.weather) and (self.enclosure == "exterior" or (self.enclosure == "interior" and bool(self.opening)))

    @property
    def place_clause(self) -> str:
        place = frame_text(self.place or "", self)
        if self.enclosure == "interior" and place:
            return f"inside the {_ARTICLE.sub('', place)}"
        return place

    @property
    def weather_clause(self) -> str:
        return f"{self.weather} outside the {self.opening}" if (
            self.weather and self.enclosure == "interior" and self.opening) else ""


_ARTICLE = re.compile(r"^(?:the|a|an)\s+", re.I)
_CONTRADICTS_INTERIOR = re.compile(r"\b(?:courtyards?|outdoors?|exterior)\b", re.I)


def _without(text: str, pattern: re.Pattern) -> str:
    if not pattern.search(text):
        return text
    # Removed, never negated: Z-Image runs CFG-free, so "no rain" primes rain.
    phrase = re.compile(
        r"\s*\b(?:in|at|on|across|over|through|under|into|within|amid|beneath|by)\s+"
        r"(?:(?:the|a|an|its|their|this|that)\s+)?(?:[\w'-]+\s+){0,2}?" + pattern.pattern, re.I)
    kept = []
    for clause in re.split(r"(?<=[.!?])\s+|[;,]\s*", text):
        if pattern.search(clause):
            clause = phrase.sub("", clause)
            if pattern.search(clause) or not re.search(r"\w", clause):
                continue
        if clause.strip():
            kept.append(clause.strip())
    return ", ".join(kept)


def frame_text(text: str, frame: SceneFrame) -> str:
    """Drop what contradicts the frame: weather it cannot see, and outdoor wording inside walls."""
    if not text:
        return text
    if not frame.rain_visible:
        text = _without(text, _RAIN)
    if frame.enclosure == "interior":
        text = _without(text, _CONTRADICTS_INTERIOR)
    return text


_KNEEL = re.compile(r"\b(?:kneel\w*|knelt|prostrat\w*)\b", re.I)
_BOW = re.compile(r"\b(?:bow\w*|kowtow\w*)\b", re.I)


def plural_subject(text: str) -> bool:
    # A group is a plural or counted subject ("twelve people kneel"), read from grammar, not from a cast count alone.
    nlp = _parser()
    if nlp is None or not text:
        return False
    return any(t.dep_ == "nsubj" and (t.tag_ in {"NNS", "NNPS"} or any(c.dep_ == "nummod" for c in t.children))
               for t in nlp(text))


def orientation_clause(frame: SceneFrame, visual: str, *, group: bool) -> str:
    """Face a stated altar: kneeling and bowing figures turn to the object the text says they face."""
    if not frame.facing:
        return ""
    verb = "kneeling" if _KNEEL.search(visual) else "bowing" if _BOW.search(visual) else ""
    if not verb:
        return ""
    return f"all facing the {frame.facing}" if group else f"{verb} toward the {frame.facing}"


def project_scene(board, source_blocks: dict[int, str]):
    # Rebuild from the source prefix even for a previously saved storyboard.
    # Planned visuals can be replaced by subject projection before dispatch.
    segments = {segment.segment_id: segment for segment in board.segments}
    withheld = {block for panel in board.panels if panel.withheld for block in panel.source_blocks}
    board_names = {member.name for panel in board.panels for member in panel.cast if member.name}
    for panel in board.panels:
        segment = segments.get(panel.segment_id)
        first = min(panel.source_blocks, default=-1)
        cast_names = {member.name for member in panel.cast if member.name}
        if first not in source_blocks or (segment is not None and segment.chapter != board.chapter):
            yield panel.panel_id, [], None, None, frozenset(), SceneFrame()
            continue
        if segment is None or not segment.block_from <= first <= segment.block_to:
            evidence = block_evidence(source_blocks[first])
            yield panel.panel_id, [], absent_pattern(evidence.absent, evidence.present, cast_names), None, frozenset(), SceneFrame()
            continue
        objects = []
        old_heads = set()
        absent, present = set(), set()
        destination = None
        prefix = []
        enclosure, opening, weather, place, since = "", "", "", segment.place, segment.block_from
        lights, stated, exposed = (), [], False
        recovered = False
        for block in range(segment.block_from, min(first, segment.block_to) + 1):
            if block in withheld and block != first:
                continue
            text = source_blocks.get(block, "")
            evidence = block_evidence(text)
            # Leaving a room while the scene already stands in another one brings the person here. RI ch1's clan
            # head "was the last to walk out of the temple" and joined the elders in the hallway.
            joins = recovered and evidence.destination == ""
            if evidence.destination is not None and not joins:
                recovered = False
                destination = evidence.destination
                old_heads.update(item.head for item in objects)
                objects.clear()
                present.clear()
                prefix.clear()
                # A place change resets the frame: weather, lamps and an altar belong to the old place.
                enclosure = opening = weather = ""
                exposed, stated = False, []
                place, since = evidence.destination, block
            if not place and evidence.stands_in and block not in withheld:
                # After "walked out of the temple" RI ch1's elders had no place at all for 24 panels, although the
                # next sentence opens "In the hallway,".
                place, since, recovered = evidence.stands_in, block, True
            if block in withheld:
                # A withheld beat discloses nothing about its setting beyond the planned place.
                prefix.append(text)
                absent.update(evidence.absent)
                present.update(evidence.present)
                objects.extend(replace(item, block=block) for item in evidence.objects)
                continue
            enclosure = evidence.enclosure or enclosure
            opening = evidence.opening or opening
            weather = "" if evidence.weather_ended else evidence.weather or weather
            exposed = False if evidence.weather_ended else evidence.exposed or exposed
            if block == first:
                lights = tuple(evidence.lights)
            if evidence.facing:
                stated.append(evidence.facing)
            prefix.append(text)
            absent.update(evidence.absent)
            present.update(evidence.present)
            objects.extend(replace(item, block=block) for item in evidence.objects)
        for member in segment.referenced_cast:
            if member.name and member.name not in cast_names and any(re.search(r"(?<!\w)" + re.escape(member.name) + r"(?!\w)", text, re.I) for text in prefix):
                absent.add(member.name)
        blocked = absent_pattern(absent, present, cast_names)
        # The physical set of a room exists from the first panel there: a prayer shot one
        # sentence before the altar is described still stands in front of it. This reads only
        # objects (never absent/present/identity, which stay prefix-bound), stops at the next
        # place change and never leaves the segment, so nothing from another place or chapter enters.
        ahead_absent = set()
        ahead_enclosure = ""
        for block in range(first + 1, segment.block_to + 1):
            if block in withheld:
                continue
            evidence = block_evidence(source_blocks.get(block, ""))
            if evidence.destination is not None and not (recovered and evidence.destination == ""):
                break
            if not place and evidence.stands_in:
                place, since, recovered = evidence.stands_in, block, True
            ahead_absent.update(evidence.absent)
            # Walls are part of the room's set too: the prayer shots came before "the hall was filled
            # with light thuds" and went out with no interior wording, which Z-Image draws as a courtyard.
            ahead_enclosure = ahead_enclosure or evidence.enclosure
            objects.extend(replace(item, block=block) for item in evidence.objects)
            if evidence.facing:
                stated.append(evidence.facing)
        object_blocked = absent_pattern(absent | ahead_absent, present, cast_names)
        phrases = []
        if not panel.withheld and panel.layer == segment.layer and panel.layer not in {"imagined", "dream"}:
            # Any cast member of the board is a person, not scenery: on a real chapter "clan
            # elders" standing in a corridor became a prop in twelve panels they were absent from.
            people = frozenset(name.casefold() for name in (*cast_names, *board_names, *(n for n in present if n[:1].isupper())))
            phrases = scene_object_phrases(objects, object_blocked, first=first, people=people)
        # Only a stated object can be faced, so "facing the door" never invents an altar.
        heads = {item.head for item in objects}
        facing = next((phrase for phrase, head in reversed(stated) if head in heads), "")
        if not enclosure and exposed:
            enclosure = "exterior"  # text evidence of the open world beats the planned place
        enclosure = enclosure or ahead_enclosure
        if not enclosure:
            # Only a frame still unknown after reading its own blocks falls back to the planned place.
            enclosure = {"indoor": "interior", "outdoor": "exterior"}.get(
                classify_setting_scope(place or "", panel.visual), "unknown")
        frame = SceneFrame(enclosure, place, opening, weather, lights, facing, since)
        yield panel.panel_id, phrases, blocked, destination, frozenset(old_heads - {item.head for item in objects}), frame
