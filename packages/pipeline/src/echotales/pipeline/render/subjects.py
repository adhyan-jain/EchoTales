"""Source-bounded subject corrections for reviewed storyboard renders."""

import re

from echotales.pipeline.bible.world_style import _QUOTED, narrated_clauses
from echotales.pipeline.storyboard.schema import LetterKind, Purpose, Shot

_SPEECH = {LetterKind.SPEECH, LetterKind.SHOUT, LetterKind.WHISPER, LetterKind.DREAD}
_DIALOGUE = {Purpose.DIALOGUE, Purpose.BEAT, Purpose.CROWD_INDIVIDUAL}
_SPEAKS = r"(?:said|spoke|asked|replied|answered|shouted|called out|whispered|murmured|cried(?: out)?|exclaimed|accused|yelled|snapped|bellowed)"
_OLDER = r"(?:elderly|aged|older|old|gr[ae]y[- ]haired|white[- ]haired|wrinkled)"
_PERSON = r"(?:man|woman|person|speaker|figure|stranger|visitor|villager|onlooker|guard|merchant|servant|captain|official|elder|attendant)"
_INDIVIDUAL = rf"(?:(?:{_OLDER}|young|middle[- ]aged)\s+)?{_PERSON}|(?:an?\s+)?elder|someone|somebody|one of (?:the )?[\w -]+?"
_CROWD = re.compile(r"\b(?:crowd|mob|throng|onlookers|bystanders|assembly|gathering)\b", re.I)
_CHORUS = re.compile(r"\b(?:in unison|in chorus|all together|together cried|together shouted)\b", re.I)
_GROUP = r"(?:elders|participants|attendants|mourners|worshippers|villagers|visitors|guards|soldiers|people|crowd|group)"
_POSE = (
    r"(?P<kowtow>kowtow(?:ed|ing|s)?)|(?P<prostrate>prostrat(?:ed themselves|e themselves|ing themselves)|lay prostrate)|"
    r"(?P<kneel>kneel(?:ed|ing|s)?|knelt|(?:fell|sank|dropped) to (?:their|both) knees)"
)


def is_anonymous(entity_id: str) -> bool:
    return ":anon:" in entity_id or entity_id.startswith(("anon:", "crowd:", "unknown:", "unresolved:"))


def _attribution(source: str, utterance: str) -> str:
    # The reviewed anonymous ID in v6 was reliable. The panel visual drew the
    # crowd and the person being addressed, so tie the subject to the actual turn.
    normalized = utterance.strip("“”\"‘’' ,.!?;:").casefold()
    quotes = list(_QUOTED.finditer(source))
    matched = [m for m in quotes if m.group()[1:-1].strip(" ,.!?;:").casefold() == normalized]
    if len(matched) != 1:
        return ""
    match = matched[0]
    before = source[quotes[quotes.index(match) - 1].end() if quotes.index(match) else 0:match.start()]
    after = source[match.end():]
    before = re.split(r"[.!?;]", before)[-1].strip(" ,:")
    after = re.split(r"[.!?;“\"]", after.lstrip(" ,:"))[0]
    candidates = [before, after]
    if not before or _CHORUS.search(" ".join(candidates)):
        candidates = [after] if not before and not _CHORUS.search(after) else []
    for text in candidates:
        if not text or not narrated_clauses(text):
            continue
        loc = r"(?:\s+(?:in|from|among|at|by|inside|outside|along)\s+(?:the\s+)?[\w-]+(?:\s+[\w-]+){0,2})?"
        move = r"(?:\s+(?:stepped|stood|walked|pushed|emerged|leaned|turned)(?:\s+[\w-]+){0,8}?\s+and)?"
        subject = re.match(
            rf"^(?:(?:from|in|among) the (?:crowd|assembly|gathering),?\s+)?"
            rf"(?:an?|the)\s+(?P<subject>{_INDIVIDUAL})(?=\s|$)"
            rf"{loc}{move}\s+{_SPEAKS}\b",
            text, re.I,
        ) or re.match(
            rf"^(?:{_SPEAKS}\s+)?(?P<subject>someone|somebody|one of (?:the\s+)?{_GROUP}){loc}{move}\s+{_SPEAKS}\b",
            text, re.I,
        )
        if not subject:
            subject = re.match(rf"^{_SPEAKS}\s+(?:an?|the)\s+(?P<subject>{_INDIVIDUAL})(?=\s|$)", text, re.I)
        if subject:
            return subject["subject"].lower()
    return ""


def _collective_pose(panel, source: str) -> str:
    # V6 rendered a standing group when the posture lived only in prose.
    # A directly attributed physical action is needed. Prayer by itself is insufficient.
    cast = {member.name.casefold() for member in panel.cast} | set()
    for text in narrated_clauses(source):
        match = re.match(
            rf"^(?:(?:all|both)(?: of)?\s+)?(?:the\s+)?(?P<group>{_GROUP})\s+"
            rf"(?:(?:all|both|then|slowly|together|in unison|one by one)\s+)*(?:{_POSE})\b",
            text, re.I,
        )
        if not match or match["group"].casefold() not in cast:
            continue
        group = match["group"].lower()
        in_rows = " in rows" if re.search(r"\bin (?:\w+ )?rows\b", text, re.I) else ""
        if match["kowtow"]:
            # Diffusion draws bare "kowtow" as a standing bow; spell out knees and foreheads on the floor.
            return f"the {group} kneeling{in_rows} with both knees and foreheads pressed to the floor"
        if match["prostrate"]:
            return f"the {group} lie prostrate{in_rows}, bodies low to the ground"
        return f"the {group} kneel{in_rows}, knees clearly on the ground"
    return ""


def project_subject(panel, source: str, *, fixed_view: bool, visibility_bound: bool) -> dict:
    if panel.withheld or panel.invented or panel.layer not in {"present", "past"} or panel.shape == "text_only":
        return {}
    if panel.purpose in {Purpose.BEAT, Purpose.ESTABLISHING, Purpose.HERO}:
        action = _collective_pose(panel, source)
        if action:
            return {"actor_action": action, "shots": () if fixed_view else (Shot.WIDE, Shot.OVERHEAD)}
    lines = [letter for letter in panel.letters if letter.kind in _SPEECH]
    if panel.purpose not in _DIALOGUE or len(lines) != 1 or not lines[0].source_span_id:
        return {}
    speaker = lines[0].speaker_id
    if not speaker or not is_anonymous(speaker) or all(member.entity_id != speaker for member in panel.cast):
        return {}
    label = _attribution(source, lines[0].text)
    if not label:
        return {}
    older = re.match(_OLDER, label, re.I) is not None
    # An elder title alone can signify rank. Keep only explicit appearance as an age cue.
    subject = label if older else "individual speaker"
    if _CROWD.search(source + " " + panel.visual) and not visibility_bound and not fixed_view:
        return {"solo": speaker, "subject": f"single {subject}", "shots": (Shot.MEDIUM_CLOSE, Shot.CLOSE)}
    if older:
        return {"speaker": speaker, "subject": subject}
    return {}
