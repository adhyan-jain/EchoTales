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
stays the crowd. The silent people of a group are dealt from the same troupe (`assign_group_casts`).
"""

import re
from dataclasses import dataclass, replace

from echotales.pipeline.bible.world_style import _QUOTED, _UNASSERTED
from echotales.pipeline.render.expressions import face, speaking_face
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
# person, "looking on fearfully" a fearful one, "eyes that were gleaming" a sharp, lit gaze (not glowing eyes).
_NORMAL = {"wound": "wounded", "wounds": "wounded", "fearfully": "fearful", "gleaming": "sharp, lit gaze",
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
# shape, so people are dealt visibly unlike ones. No sex, age, skin tone, injury or era: those need the text.
# The second hair is for a person the text calls older: v12's elders, asked only for "every face different", were
# two men repeated (long white beard, black goatee), so baldness and beard shape have to be spelled out too.
# They must also stay ordinary, dignified faces: v15 asked for hooked and flat noses, bald crowns and cloth headwraps,
# and the owner read the result as a cartoon crowd and the clan's ruling elders as beggars (2026-12-22).
_LOOKS = (
    ("broad square face, strong jaw, thick straight brows", "hair in a neat topknot",
     "iron-grey hair in a neat topknot, full grey beard"),
    ("long lean face, straight nose, narrow eyes", "long loose dark hair", "long white hair, drooping white moustache"),
    ("round full face, heavy-lidded eyes", "hair tied at the nape", "grey hair combed back, short grey beard"),
    ("angular face, high cheekbones, keen eyes", "hair in one tight braid", "silver hair in a low knot, clean-shaven"),
    ("fine-boned face, arched brows, sharp chin", "short tousled hair", "white hair tied back, pointed white beard"),
    ("heavy oval face, deep-set eyes, stern mouth", "hair combed back from a high forehead",
     "thick greying hair, broad grey beard"),
)
# Six named people of a crowd also read as one when dressed in one colour; used only where the text dresses nobody.
_TONES = ("dark brown", "deep blue", "dark red", "black", "forest green", "slate grey")
# RI ch1's besiegers are "warriors" from "all of the major factions", yet every one of them was sent as the same silk
# robe and jade crown, so the siege read as townsfolk yelling. Gear is a casting choice, made only where the scene's own
# words say its people fight; the wording names no period, because the world clause in the same prompt does.
_MARTIAL = re.compile(r"\b(?:warriors?|warlords?|soldiers?|fighters?|heroes|veterans?|army|armies|troops|knights|"
                      r"swordsmen|besiegers)\b", re.I)
_FACTIONS = re.compile(r"\b(?:factions|sects|clans|houses|tribes|guilds|orders|kingdoms|armies|gangs)\b", re.I)
# A crowd's name does not say who is in it, so the scene may; villagers who watch warriors stay villagers.
_UNSPECIFIED = re.compile(r"\b(?:crowd|mob|throng|group|party|band|horde|gathering|line|enemies|attackers)$", re.I)
_GEAR = {"older": "scarred veteran in ornate battle-worn armour", "young": "in fitted light armour, weapon in hand",
         "": "in battle-worn armour, weapon in hand"}
_COLLECTIVE = re.compile(r"\b(?:crowd|mob|throng|group|party|band|gang|squad|crew|troop|army|audience|council|family|"
                         r"assembly|gathering|people|men|women|children|folk|\w+folk|line|horde)$", re.I)
# What a person still looks like once the shouting stops. RI ch1 p026 has the besiegers watching in awe, and dealing
# them the scene's "roaring" and "sneering" would contradict the beat's own expression.
_LASTING = {"injured", "wounded", "bleeding", "bloodied", "bandaged", "scarred", "limping", "frail", "gaunt", "stout",
            "burly", "haggard", "bearded"}
_LISTENER_MOOD = re.compile(
    r"\b(worr(?:y|ied|ying|ies)|fear(?:ful|fully|s|ed)?|afraid|terror|terrified|dread(?:ed|ful)?|panic\w*|horror|"
    r"anxi(?:ous|ety)|uneas(?:y|e)|nervous\w*|concern(?:ed)?|alarm(?:ed)?|grief|griev\w*|sorrow\w*|sad(?:ly|ness|dened)?|despair\w*|"
    r"regret\w*|tense|tension|grim)\b",
    re.I,
)
_SMILE_WORDS = re.compile(r"\b(?:grin(?:s|ning|ned)?|smil(?:e|es|ing|ed)|eager|delight\w*)\b", re.I)


_MIXED = re.compile(r"\b(?:some|others?|several|a few)\b", re.I)


def _narration_mood(panel) -> str:
    """One sober mood the panel's narration gives everyone, or "" when it splits the group.

    Dialogue and the rest of the source block are not read: one "fear" shouted by a fighter turned a whole raging
    siege crowd fearful. "Some roaring, some looking on in fear" is a mixed crowd and keeps its variety."""
    narration = " ".join(letter.text for letter in panel.letters if getattr(letter.kind, "value", letter.kind) == "narration")
    match = _LISTENER_MOOD.search(narration)
    return match.group(1).casefold() if match and not _MIXED.search(narration) else ""


_LOWERED = re.compile(r"\b(?:kneel\w*|knelt|kowtow\w*|prostrat\w*|bow(?:ed|ing|s)?|heads? knock\w*|"
                      r"heads knocked)\b", re.I)
_PLACES = ("at left", "at right", "behind at left", "behind at right")


@dataclass(frozen=True)
class PerformerSlot:
    span_id: str
    role_id: str
    role_name: str
    ordinal: int
    cue: str  # "" when the disclosed text gives nothing
    age: str = ""
    look: str = ""  # casting choice, not evidence: keeps this face unlike the other slots' faces
    gear: str = ""  # casting choice, only for a group the text says fights
    faction: bool = False  # the text says the group is several factions, so each person wears their own colours
    line: str = ""  # what they say, whose punctuation shapes the mouth
    person: str = ""  # the roster id of someone already cast, whose approved face is reused


@dataclass(frozen=True)
class GroupCast:
    """The people one panel draws from a group, in depth order; the first stands in front unless a speaker does."""

    role_name: str
    members: tuple[PerformerSlot, ...]
    around: str = ""  # the speaker or named character who already holds the front, if any
    garment: str = ""  # the roster's own wording of the group's clothes
    feeling: str = ""  # the group's own feeling, not that of a named character it surrounds
    turn: int = 0  # board position, so one person does not wear one expression all chapter


def _cast_member(roster, role_id: str, ordinal: int):
    """Someone already cast takes the first places of the troupe; dealt looks fill the rest."""
    role = (roster or {}).get(role_id)
    index = ordinal % len(_LOOKS)
    return role.members[index] if role and index < len(role.members) else None


def _look(ordinal: int, age: str, cue: str) -> str:
    face, hair, older_hair = _LOOKS[ordinal % len(_LOOKS)]
    if "bearded" in cue:  # the text's beard wins over a casting choice: "clean-shaven, bearded" asked for both
        older_hair = older_hair.replace("clean-shaven", "short beard")
    return f"{face}, {older_hair if age == 'older' else hair}"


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


def _group_roles(panels) -> dict[str, dict[str, str]]:
    # Other groups count only where they share the scene: RI ch1's clan elders (a later scene) must not knock out
    # the siege's own "experienced elders, but also young heroes".
    roles: dict[str, dict[str, str]] = {}
    for panel in panels:
        for member in panel.cast:
            if is_anonymous(member.entity_id):
                roles.setdefault(panel.segment_id, {})[member.entity_id] = _head(member.name)
    return roles


def _group_traits(role_id, role_name, block, panel, source_blocks, segments, roles) -> tuple[list[str], list[str]]:
    others = {noun for other, noun in roles.get(panel.segment_id, {}).items()
              if other != role_id and noun and noun != _head(role_name)}
    group = _group_sentences(role_name, source_blocks, _scope(block, (segments or {}).get(panel.segment_id)), others)
    return tuple(list(dict.fromkeys(word for clause in group for word in _found(pattern, clause)))
                 for pattern in (_AGE, _CONDITION))


def _kit(role_id, role_name, block, panel, source_blocks, segments, roles, age, cue) -> tuple[str, bool]:
    """Fighting gear and separate faction colours, each only where the scene's narration supports it."""
    own = bool(_MARTIAL.search(role_name))
    if not own and not _UNSPECIFIED.search(role_name.strip()):
        return "", False
    others = {noun for other, noun in roles.get(panel.segment_id, {}).items()
              if other != role_id and noun and noun != _head(role_name)}
    text = " . ".join(_group_sentences(role_name, source_blocks, _scope(block, (segments or {}).get(panel.segment_id)), others))
    if not own and not _MARTIAL.search(text):
        return "", False
    gear = _GEAR.get(age, _GEAR[""])
    if any(word in cue for word in ("wounded", "injured", "bleeding", "bloodied")):
        gear += ", one sleeve torn and bloodstained"
    return gear, bool(_FACTIONS.search(text))


def _dealt(words: list[str], ordinal: int) -> str:
    return words[ordinal % len(words)] if words else ""


def assign_performer_slots(panels, source_blocks: dict[int, str], segments=None, roster=None) -> dict[str, PerformerSlot]:
    """Map panel id to the slot of the first anonymous-role spoken span it shows.

    Walks the board once so ordinals follow reading order: a span repeated in several panels reuses its slot,
    different spans of one role get different ordinals.
    """
    slot_of: dict[str, PerformerSlot] = {}
    per_role: dict[str, int] = {}
    result: dict[str, PerformerSlot] = {}
    roles = _group_roles(panels)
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
                ages, conditions = _group_traits(speaker, cast[speaker], block, panel, source_blocks, segments, roles)
                # Own words first; otherwise deal the group's ages and conditions out in turn so slots differ.
                own_age = [w for w in own if w in ("young", "older", "middle-aged")]
                own_rest = [w for w in own if w not in own_age]
                age = own_age[0] if own_age else _dealt(ages, ordinal)
                cue = ", ".join(own_rest[:2]) if own_rest else _dealt(conditions, ordinal)
                kit = _kit(speaker, cast[speaker], block, panel, source_blocks, segments, roles, age, cue)
                known = _cast_member(roster, speaker, ordinal)
                if known:
                    age = known.age
                    cue = ", ".join(w for w in own_rest[:2] if w not in _LASTING)
                slot_of[span] = PerformerSlot(
                    span, speaker, cast[speaker], ordinal, cue, age, known.look if known else _look(ordinal, age, cue),
                    *kit, line=letter.text, person=known.id if known else "")
            result.setdefault(panel.panel_id, slot_of[span])
            break
    return result


def assign_group_casts(panels, source_blocks: dict[int, str], segments, slots, roster=None) -> dict[str, GroupCast]:
    """Name the individual people drawn for a visible group, so a silent crowd is not one face repeated.

    A group keeps one small troupe per scene. The person who spoke as slot N is member N of it, so an accuser from
    one panel stands behind the next one, and members nobody has heard yet take the ages and conditions the text
    gives the group.
    """
    roles = _group_roles(panels)
    named = {m.name for panel in panels for m in panel.cast if not is_anonymous(m.entity_id)}
    spoken: dict[tuple[str, str], dict[int, PerformerSlot]] = {}
    for panel in panels:
        if slot := slots.get(panel.panel_id):
            spoken.setdefault((panel.segment_id, slot.role_id), {}).setdefault(slot.ordinal % len(_LOOKS), slot)
    turn: dict[tuple[str, str], int] = {}
    shown: set[tuple[str, str]] = set()
    feelings: dict[tuple[str, str], str] = {}
    result: dict[str, GroupCast] = {}
    for index, panel in enumerate(panels):
        # Faces are specks in an extreme wide shot, and an insert shows a thing, not people.
        if panel.withheld or panel.shape == "text_only" or panel.shot in ("extreme_wide", "insert"):
            continue
        slot = slots.get(panel.panel_id)
        groups = [m for m in panel.cast if is_anonymous(m.entity_id)
                  and (_COLLECTIVE.search(m.name.strip()) or re.search(r"[^s]s$", m.name.strip(), re.I))]
        if slot:
            groups = [m for m in groups if m.entity_id == slot.role_id]
        if not groups:
            continue
        # A silent group with lowered heads shows no faces. Describing them anyway turned RI ch1 p032's clan head and
        # elders round to face the reader, with their backs to the tablets they pray to.
        prose = " ".join([panel.visual, *(source_blocks.get(b, "") for b in panel.source_blocks)])
        if slot is None and _LOWERED.search(prose):
            continue
        present = [m.name for m in panel.cast if not is_anonymous(m.entity_id)]
        # The board's cast can miss the person a beat is about: p026 lists only the crowd around Fang Yuan. Describing
        # five onlookers, and then only three around him, both pushed him out of the picture, so describe none.
        if slot is None and not present and any(re.search(rf"\b{re.escape(n)}\b", panel.visual) for n in named):
            continue
        member = groups[0]
        key = (panel.segment_id, member.entity_id)
        block = min(panel.source_blocks) if panel.source_blocks else None
        ages, conditions = _group_traits(member.entity_id, member.name, block, panel, source_blocks, segments, roles)
        if slot is None:
            conditions = [word for word in conditions if word in _LASTING]
        troupe = []
        for ordinal in range(len(_LOOKS)):
            age, cue = _dealt(ages, ordinal), _dealt(conditions, ordinal)
            person = spoken.get(key, {}).get(ordinal) or PerformerSlot(
                "", member.entity_id, member.name, ordinal, cue, age, _look(ordinal, age, cue),
                *_kit(member.entity_id, member.name, block, panel, source_blocks, segments, roles, age, cue))
            if not person.person and (known := _cast_member(roster, member.entity_id, ordinal)):
                person = replace(person, age=known.age, cue="", look=known.look, person=known.id)
            if slot is None:
                person = replace(person, cue=", ".join(w for w in person.cue.split(", ") if w in _LASTING))
            troupe.append(person)
        # Named characters share the frame's few legible places, so they leave room for fewer of the group.
        count = 3 if present or len(panel.cast) > 1 else 5
        if slot:
            first, count = slot.ordinal + 1, count - 1
            # RI ch1 answered every line of the elders' talk with the same row of five faces. Once the group has been
            # seen, a tighter shot belongs to its speaker, whose face then has the pixels for an expression.
            if key in shown:
                count = min(count, {"close": 1, "medium_close": 2}.get(panel.shot, count))
        else:
            first = turn.get(key, 0)
            turn[key] = first + 1
        shown.add(key)
        role = (roster or {}).get(member.entity_id)
        # A panel states one feeling. Beside a named character it is theirs, so a hostile crowd keeps the feeling it
        # last had alone instead of turning calm with the man it surrounds. A sober mood the narration states wins, for
        # this panel only, so one worried beat does not decide the rest of the scene.
        if not present and panel.emotion:
            feelings[key] = panel.emotion
        result[panel.panel_id] = GroupCast(
            member.name, tuple(troupe[(first + step) % len(troupe)] for step in range(count)),
            "the speaker" if slot else present[0] if present else "", role.garment if role else "",
            _narration_mood(panel) or feelings.get(key, ""), index)
    return result


def _colours(person: PerformerSlot) -> str:
    return f"{_TONES[person.ordinal % len(_TONES)]} faction colours" if person.faction else ""


def armed_groups(panels, source_blocks: dict[int, str], segments) -> dict[str, dict[str, str]]:
    """Panel id to the fighting gear of each group the text calls fighters, for panels that describe no one singly.

    RI ch1 p026 put the period's silk robes and jade crowns on the warriors besieging a cliff.
    """
    roles = _group_roles(panels)
    out: dict[str, dict[str, str]] = {}
    for panel in panels:
        block = min(panel.source_blocks) if panel.source_blocks else None
        for member in panel.cast:
            if not is_anonymous(member.entity_id):
                continue
            gear, factions = _kit(member.entity_id, member.name, block, panel, source_blocks, segments, roles, "", "")
            if gear:
                out.setdefault(panel.panel_id, {})[member.entity_id] = gear + (
                    ", each faction in its own colours under its own tall war banner" if factions else "")
    return out


def _expression(person: PerformerSlot, feeling: str, turn: int, *, speaking: bool) -> str:
    # "roaring" or "sneering" in the text is already this person's face; an injury is not an expression.
    if any(word not in _LASTING for word in person.cue.split(", ") if word):
        return ""
    turn += person.ordinal % len(_LOOKS)  # one shift for the whole panel keeps its people different from each other
    cue = speaking_face(feeling, person.line, turn) if speaking else face(feeling, turn)
    if _LISTENER_MOOD.search(feeling or "") and _SMILE_WORDS.search(cue):
        return ""
    return cue


_GROUP_FRAMINGS = (
    "medium wide shot from a low three-quarter angle, figures seen from the knees up staggered in depth",
    "over-the-shoulder view past the nearest figure, facing the rest of the group",
    "high three-quarter wide shot looking diagonally down over the staggered group",
    "medium wide shot from the side, one figure large in front, the others receding behind at an angle",
)


def group_shot(cast: GroupCast, shot: str, *, occurrence: int | None = None) -> str:
    """Five described people in a "close shot" is a contradiction that drew rows of cropped busts, so clothing,
    gear and place never showed (RI ch1 p001-p003 and p036). Vary angle, depth and focus across consecutive panels."""
    if len(cast.members) < 3 or shot not in ("close", "medium_close", "extreme_close", "medium"):
        return ""
    index = cast.turn if occurrence is None else occurrence
    return _GROUP_FRAMINGS[index % len(_GROUP_FRAMINGS)]


def slot_clause(slot: PerformerSlot, feeling: str = "", turn: int = 0) -> str:
    speaker = f"{slot.age} speaker" if slot.age else "speaker"
    return f"one distinct {speaker} in front of the {slot.role_name}, " + ", ".join(
        filter(None, (slot.cue, _expression(slot, feeling, turn, speaking=True), slot.look, slot.gear, _colours(slot))))


def group_clause(cast: GroupCast, *, garment: str) -> str:
    """One described person per place. `garment` is the clothing the text gives the whole group, if it gives any."""
    garment = cast.garment or garment
    places = _PLACES if cast.around else ("in front", *_PLACES)
    people = []
    for place, person in zip(places, cast.members, strict=False):
        # A reviewed roster may say "elderly woman", which already names a person.
        who = person.age if re.search(r"\b(?:woman|man|girl|boy)$", person.age) else f"{person.age} person".strip()
        who = f"{'an' if who[0] in 'aeiou' else 'a'} {who}"
        tone = _colours(person) or ("" if garment or person.gear else f"in {_TONES[person.ordinal % len(_TONES)]}")
        people.append(f"{place} {who}, " + ", ".join(filter(None, (
            person.look, person.cue, _expression(person, cast.feeling, cast.turn, speaking=False), person.gear, tone))))
    return (f"clearly different people of the {cast.role_name} {f'around {cast.around}' if cast.around else 'in view'}: "
            + "; ".join(people)
            # One shared outfit would undo each fighter's own gear, so it is not repeated over it.
            + (f"; every one of them in {garment}" if garment and not any(p.gear for p in cast.members) else "")
            + (f"; more of the {cast.role_name} beyond them" if len(cast.members) > 2 else "")
            + ("; tall war banners in each faction's colours above them"
               if len(cast.members) > 2 and any(p.faction for p in cast.members) else ""))
