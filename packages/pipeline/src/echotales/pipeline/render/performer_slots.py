"""Visual performer slots for anonymous group roles, separate from the authoritative `speaker_id`.

RI ch1 v10 p001-p003 and p023 (four spoken turns) were all assigned one reviewed role, so the prompts read
"besieging crowd speaks, besieging crowd wears ..." four times and the renderer drew one cloned crowd of
young, clean-faced men. The speaker id stays the role (lettering, voices and the story contract read it);
only the picture gets a slot keyed by the spoken source span, so a span shown in two panels keeps one face
and four turns ask for four.

A slot's appearance comes only from words the reader has already seen: descriptors in narration that names
the group, and the speaker's own first-person words or the narration around their line. Where the text says
nothing, no age, sex or build is written; the slots are told apart by an illustrator's casting choice of face
shape and hair arrangement (`_LOOKS`), never reported as a story fact. A chorus line (many voices, one line)
stays the crowd.
"""

import re
from dataclasses import dataclass

from echotales.pipeline.bible.world_style import _QUOTED, _UNASSERTED
from echotales.pipeline.render.subjects import _CHORUS, _SPEECH, is_anonymous

# Generic age and condition words only; nothing here belongs to one novel or genre. An age word decides who the
# slot is, a condition word how they look, so four slots can read "older, roaring" / "young, sneering".
_AGE = re.compile(r"\b(?:young|youthful|old|elderly|aged|elders?|middle[- ]aged|gr[ae]y[- ]haired|white[- ]haired)\b", re.I)
_CONDITION = re.compile(
    r"\b(?:injured|wounded|wounds?|bleeding|bloodied|bandaged|scarred|limping|frail|gaunt|stout|burly|"
    r"fearful(?:ly)?|frightened|terrified|anxious|nervous|furious|enraged|grim|determined|resolute|wary|"
    r"exhausted|weary|trembling|haggard|bearded|roaring|shouting|jeering|sneering|glaring|gleaming)\b",
    re.I,
)
# The spelling in the text is not the spelling a picture needs: "holding onto their wounds" draws a wounded
# person, "looking on fearfully" a fearful one, "eyes that were gleaming" gleaming eyes.
_NORMAL = {"wound": "wounded", "wounds": "wounded", "fearfully": "fearful", "gleaming": "gleaming eyes",
           "young": "young", "youthful": "young", "middle-aged": "middle-aged", "middle aged": "middle-aged"}
# A plural group of people, or the distributive "some were ...", marks a sentence that describes the people
# present. RI ch1 described its besieging crowd ("not just the experienced elders, but also young and talented
# heroes ... some holding onto their wounds while looking on fearfully") without the role's own noun, so a
# head-noun match found nothing and four turns got the same face.
_PEOPLE = re.compile(
    r"\b(?:people|crowd|throng|mob|onlookers|spectators|villagers|townsfolk|soldiers|guards|warriors|fighters|"
    r"heroes|elders|disciples|students|men|women|children|figures|enemies|attackers|factions|members|everyone)\b"
    r"|\bsome (?:were|was|of them|\w+ing)\b",
    re.I,
)
# A sentence about a later change is an event, not the scene's standing state, so it never colours a face drawn
# before it.
_CHANGE = re.compile(r"\b(?:later|afterwards|became|become|grew|grown|turned into|by then)\b", re.I)
# Only what the speaker says of themself: "my older brother" describes the brother, not the speaker.
_FIRST_PERSON = re.compile(r"\bI(?:'m|’m| am| was| feel| have been)\b")
# Asking for "a different face from the other speakers" named no feature, and v13's portraits, prompted with only
# "older, roaring" / "young, sneering", came back as one man with four beards. A picture must give a face some
# shape, so the slots are dealt visibly unlike ones. No sex, age, skin tone, injury or era: those need the text.
_LOOKS = (
    "broad square face, heavy jaw, thick straight brows, hair in a rough topknot",
    "long narrow face, hooked nose, thin lips, loose uneven hair",
    "round full-cheeked face, small eyes, flat nose, hair under a cloth headwrap",
    "angular face, high cheekbones, wide-set eyes, hair in one tight braid",
    "small pointed face, large round eyes, upturned nose, short tousled hair",
    "heavy oval face, deep-set eyes, crooked nose, hair combed back from a high forehead",
)


@dataclass(frozen=True)
class PerformerSlot:
    span_id: str
    role_id: str
    role_name: str
    ordinal: int
    cue: str  # "" when the disclosed text gives nothing
    age: str = ""
    crowd: str = ""  # what the scene's text says the group is made of, drawn behind the speaker
    look: str = ""  # casting choice, not evidence: keeps this face unlike the other slots' faces


def _block_of(span_id: str, panel) -> int | None:
    # Span ids end ":<block>:<line>"; a panel's own block list is the fallback for ids that do not.
    parts = span_id.split(":")
    if len(parts) >= 2 and parts[-2].isdigit():
        return int(parts[-2])
    return min(panel.source_blocks) if panel.source_blocks else None


# "not just the elders, but also young heroes" adds, it does not deny: the negation filter dropped RI ch1's only
# description of its crowd.
_ADDITIVE = re.compile(r"\bnot (?:just|only|merely|simply)\b", re.I)


def _sentences(text: str) -> list[str]:
    # Whole sentences, not comma clauses: "the crowd stood, some of them old" keeps its noun and its cue together.
    # Quoted speech and hedged or negated sentences are not evidence of what is drawn.
    parts = re.split(r"[.!?\n]", _QUOTED.sub(" ", text))
    return [part for part in parts if part.strip() and not _UNASSERTED.search(_ADDITIVE.sub(" ", part))]


def _found(pattern, clause: str) -> list[str]:
    out: list[str] = []
    for match in pattern.finditer(clause):
        word = re.sub(r"\s+", " ", match.group().lower())
        word = _NORMAL.get(word, word)
        if pattern is _AGE and word not in ("young", "middle-aged"):
            # "elders", "aged", "grey-haired": the picture needs an older person, not a rank.
            word = "older"
        if word not in out:
            out.append(word)
    return out


def _words(clause: str) -> list[str]:
    return _found(_AGE, clause) + _found(_CONDITION, clause)


def _head(name: str) -> str:
    return name.casefold().split()[-1] if name.split() else ""


def _group_sentences(role_name: str, blocks: dict[int, str], scope: range, others: set[str]) -> list[str]:
    noun = _head(role_name)
    named = re.compile(rf"\b{re.escape(noun)}s?\b", re.I) if noun else None
    # A sentence about another anonymous group ("the elders kowtowed") describes them, not this speaker.
    other = re.compile(r"\b(?:" + "|".join(re.escape(o) for o in sorted(others)) + r")s?\b", re.I) if others else None
    out = []
    for index in sorted(i for i in blocks if i in scope):
        for clause in _sentences(blocks[index]):
            if _CHANGE.search(clause) or (other and other.search(clause) and not (named and named.search(clause))):
                continue
            if (named and named.search(clause)) or _PEOPLE.search(clause):
                out.append(clause)
    return out


def _own_cues(line: str, block_text: str) -> list[str]:
    # The speaker's own first-person clauses, then narration outside the quotes in the line's own block.
    cues: list[str] = []
    for clause in re.split(r"[,.;!?]", line):
        if _FIRST_PERSON.search(clause):
            cues.extend(w for w in _words(clause) if w not in cues)
    for clause in _sentences(block_text):
        cues.extend(w for w in _words(clause) if w not in cues)
    return cues


def _scope(block: int | None, segment) -> range:
    # The people standing in one place are described once for the whole scene, as R01a/R02 found for its objects
    # and walls: RI ch1 describes the crowd in block 12, after the first three turns it shows. Without a segment,
    # only what the reader has seen so far counts.
    if block is None:
        return range(0)
    if segment is not None and segment.block_from <= block <= segment.block_to:
        return range(segment.block_from, segment.block_to + 1)
    return range(0, block + 1)


def assign_performer_slots(panels, source_blocks: dict[int, str], segments=None) -> dict[str, PerformerSlot]:
    """Map panel id to the slot of the first anonymous-role spoken span it shows.

    Walks the board once so ordinals follow reading order: a span repeated in several panels reuses its slot,
    different spans of one role get different ordinals.
    """
    slot_of: dict[str, PerformerSlot] = {}
    per_role: dict[str, int] = {}
    result: dict[str, PerformerSlot] = {}
    # Other groups count only where they share the scene: RI ch1's clan elders (a later scene) must not knock out
    # the siege's own "experienced elders, but also young heroes".
    roles: dict[str, dict[str, str]] = {}
    for p in panels:
        for m in p.cast:
            if is_anonymous(m.entity_id):
                roles.setdefault(p.segment_id, {})[m.entity_id] = _head(m.name)
    for panel in panels:
        if panel.withheld or panel.shape == "text_only":
            continue
        cast = {member.entity_id: member.name for member in panel.cast}
        for letter in panel.letters:
            span, speaker = letter.source_span_id, letter.speaker_id
            if letter.kind not in _SPEECH or not span or not speaker or not is_anonymous(speaker) or speaker not in cast:
                continue
            block = _block_of(span, panel)
            text = source_blocks.get(block, "") if block is not None else ""
            if _CHORUS.search(text):
                continue
            if span not in slot_of:
                ordinal = per_role.get(speaker, 0)
                per_role[speaker] = ordinal + 1
                own = _own_cues(letter.text, text)
                group = _group_sentences(cast[speaker], source_blocks,
                                         _scope(block, (segments or {}).get(panel.segment_id)),
                                         {n for rid, n in roles.get(panel.segment_id, {}).items()
                                          if rid != speaker and n and n != _head(cast[speaker])})
                ages = [w for clause in group for w in _found(_AGE, clause)]
                ages = list(dict.fromkeys(ages))
                conditions = list(dict.fromkeys(w for clause in group for w in _found(_CONDITION, clause)))
                # Own words first; otherwise deal the group's ages and conditions out in turn so slots differ.
                own_age = [w for w in own if w in ("young", "older", "middle-aged")]
                own_rest = [w for w in own if w not in own_age]
                age = own_age[0] if own_age else (ages[ordinal % len(ages)] if ages else "")
                cue = ", ".join(own_rest[:2]) if own_rest else (
                    conditions[ordinal % len(conditions)] if conditions else "")
                # One word ("older", from the role noun "elders") says nothing the cast line does not; a mix needs two.
                crowd = ", ".join(ages + conditions) if len(ages + conditions) > 1 else ""
                slot_of[span] = PerformerSlot(span, speaker, cast[speaker], ordinal, cue, age, crowd,
                                                _LOOKS[ordinal % len(_LOOKS)])
            result.setdefault(panel.panel_id, slot_of[span])
            break
    return result


def slot_clause(slot: PerformerSlot) -> str:
    speaker = f"{slot.age} speaker" if slot.age else "speaker"
    clause = f"one distinct {speaker} in front of the {slot.role_name}, " + ", ".join(filter(None, (slot.cue, slot.look)))
    if slot.crowd:
        clause += f"; behind, the {slot.role_name} is a mix of {slot.crowd}"
    return clause
