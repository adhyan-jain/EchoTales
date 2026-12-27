"""A feeling word turned into faces a picture can show, a different one for each person who shares the beat.

RI ch1's prompts ended in one word for the whole panel ("rage", "tense" on 12 panels), so every face got the same
scowl (owner, 2026-12-22: "they all have the same emotion"). An image model cannot draw "tense"; it can draw a
clenched jaw or a sideways glance. The feeling comes from the board; which person shows it in which way is an
illustrator's casting choice, like the face shapes in `performer_slots`, never a story fact.
"""

import re

# Six ways each, one per member of a group's troupe. No wording may imply age, sex or genre.
_FAMILIES = (
    (r"rage|anger|angry|fury|furious|hostil\w*|hatred|defian\w*|intense|intensity|outrage\w*|contempt\w*|disdain\w*|scorn\w*|disgust\w*|"
     r"vengeful\w*|righteous\w*|indignan\w*",
     ("teeth bared, brows drawn down hard", "lip curled in a cold sneer", "jaw clenched, silent hard stare",
      "head thrown back mid-shout, fierce sharp gaze", "eyes narrowed to slits, mouth a thin line",
      "nostrils flared, chin thrust forward")),
    (r"tens\w+|wary|wariness|cautio\w+|suspicio\w+|unease|uneasy|anxi\w+|nervous\w*|worr\w+|suspense|"
     r"doubt\w*|concern\w*|skeptic\w*|sceptic\w*|impatien\w*",
     ("brows knitted, lips pressed together", "eyes cut sideways in a doubtful glance", "one eyebrow raised, unconvinced",
      "eyes wide, leaning in to listen", "frowning down in thought, eyes lowered", "mouth tight, swallowing hard")),
    (r"fear\w*|afraid|terror|terrified|dread|panic\w*|horror",
     ("eyes wide with fear, mouth open", "face drawn, shrinking back", "brows lifted, lips trembling",
      "staring frozen, jaw slack", "eyes squeezed half shut, flinching", "teeth gritted, sweat on the brow")),
    (r"awe|wonder|amaze\w*|astonish\w*|shock\w*|surpris\w*|stunned|admir\w*|disbelie\w*",
     ("mouth fallen open, eyes wide", "head tilted up, sharp, lit gaze", "brows high, breath held",
      "eyes shielded with one hand, squinting up", "half turned away, looking back in disbelief", "lips parted, frozen still")),
    (r"grief|griev\w*|sad\w*|sorrow\w*|melanchol\w*|resign\w*|despair\w*|regret\w*|lonel\w*|longing|nostalgi\w*|wistful\w*|"
     r"disappoint\w*|weary|weariness",
     ("eyes lowered, faint sad smile", "gaze far away, brows softly drawn together", "eyes glistening, lips closed",
      "head bowed, eyes shut", "tired eyes, mouth slack", "looking aside, jaw loose")),
    (r"hop\w+|joy\w*|happ\w+|delight\w*|excite\w*|eager\w*|pride|proud|relie\w+|"
     r"anticipati\w*|amus\w*|grate\w*|gratitude",
     ("eyes bright, corners of the mouth lifting", "long breath out, shoulders dropping, soft smile",
      "broad open smile", "small private smile, eyes lowered", "brows raised, eager look", "satisfied nod, eyes half closed")),
    (r"ambiti\w+|scheming|greed\w*|cunning|calculat\w*|sly",
     ("faint knowing smile, half-lidded eyes", "stroking the chin, sharp watchful gaze", "polite smile that stops short of the eyes",
      "watching a neighbour from the corner of the eye", "eyes lowered, one corner of the mouth raised",
      "blank face, sharp fixed stare")),
    # Without a row for it, "envious" kept the board's old "tense" (RI ch1 p042, elders on a rival branch's genius).
    (r"env(?:y|ious)\w*|jealous\w*|bitter\w*|resent\w*|grudg\w*|sour",
     ("mouth twisted, eyes fixed sideways on a rival", "tight smile, eyes cold", "chin down, glaring up from under the brows",
      "lips pursed, looking away", "brows pinched, corner of the mouth pulled down", "slow exhale through the nose, jaw set")),
    (r"authorit\w*|determin\w*|resol\w+|confiden\w*|dignit\w*|dignified|powerful|command\w*|stern",
     ("level commanding gaze, chin raised", "steady eyes, firm closed mouth", "brows set, eyes fixed ahead",
      "slight confident smile, direct stare", "stern look down, mouth firm", "steady focused gaze")),
    (r"solemn\w*|respect\w*|devot\w*|sincer\w*|reveren\w*|pious|earnest\w*|plead\w*|deferen\w*|polite\w*",
     ("eyes closed, face still", "head slightly bowed, calm grave face", "eyes raised, earnest look",
      "lips moving in quiet prayer", "grave eyes, mouth closed", "brows gathered in concentration")),
    (r"calm\w*|peace\w*|relax\w*|refresh\w*|contemplat\w*|reflect\w*|thoughtful|serene|composed|curio\w*",
     ("soft unhurried gaze, face at rest", "eyes half closed, slow breath, faint smile", "looking into the distance, thoughtful",
      "eyes lowered in thought", "relaxed brow, quiet smile", "head tilted, mild curious look")),
)
_COMPILED = tuple((re.compile(rf"\b(?:{words})\b", re.I), faces) for words, faces in _FAMILIES)


def family(feeling: str) -> int | None:
    # The last feeling word is the head of the phrase: "calm confidence" is confidence, "hopeful yet cautious" caution.
    found = [(match.start(), i) for i, (words, _) in enumerate(_COMPILED) for match in words.finditer(feeling or "")]
    return max(found)[1] if found else None


def face(feeling: str, turn: int) -> str:
    """The `turn`-th way to show a feeling; "" when the word names no feeling known here."""
    index = family(feeling)
    if index is None:
        return ""
    faces = _COMPILED[index][1]
    return faces[turn % len(faces)]


def speaking_face(feeling: str, line: str, turn: int) -> str:
    """How a person says a line: its own punctuation says whether they shout, ask or simply speak."""
    text = line.rstrip("”\"’' ")
    mouth = ("mouth open wide, shouting" if text.endswith("!") else "mouth open, asking sharply" if text.endswith("?")
             else "mouth open, speaking")
    return ", ".join(filter(None, (mouth, face(feeling, turn))))


_FACE_HIDDEN = re.compile(r"\bforehead\b[^.;]{0,40}\b(?:floor|ground)\b|\bprostrat\w*|\bface[- ]down\b", re.I)
_EYES_SHUT = re.compile(r"\beyes?\b(?:\s+\w+){0,2}?\s+(?:shut|closed)\b|"
                        r"\b(?:shut|shuts|close|closes|closed)\s+(?:his|her|their|my|your)\s+eyes\b", re.I)
_USES_EYES = re.compile(r"\b(?:eyes?|gaze|glance|look|looking|stare|staring|squint\w*)\b", re.I)
_EYES_CLOSED_CUE = re.compile(r"\beyes\b[^,]*\b(?:shut|closed)\b", re.I)


def face_seen(cue: str, action: str) -> str:
    """The cue, or "" when the action hides the face or shuts the eyes the cue needs open."""
    if _FACE_HIDDEN.search(action):
        return ""
    if _EYES_SHUT.search(action) and _USES_EYES.search(cue) and not _EYES_CLOSED_CUE.search(cue):
        return ""
    return cue


def plan_faces(panels) -> dict[str, str]:
    """One lead's expression per panel. A feeling that returns later in the chapter is shown another way."""
    turns: dict[tuple[tuple[str, ...], int], int] = {}
    out = {}
    for panel in panels:
        index = family(panel.emotion)
        if index is None or not panel.cast:
            continue
        key = (tuple(member.entity_id for member in panel.cast), index)
        out[panel.panel_id] = face(panel.emotion, turns.get(key, 0))
        turns[key] = turns.get(key, 0) + 1
    return out
