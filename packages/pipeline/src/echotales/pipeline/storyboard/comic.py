"""The picture route: paragraphs become pictures, a local model says what each shows, code writes the prompt.

The planner's boards lettered a chapter well and drew it badly: a prompt assembled from dozens of fields came out as
people standing in a row. Trials (2026-12-24) showed the same image model draws a moment well from one short natural
paragraph, so the model is asked one small question per picture and everything it gets wrong repeatedly (colours,
light, invented weapons, one gesture for everybody) is taken out or asked again by code. Pure functions; the model
call, the renderer and the files belong to the caller.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import re
import zlib
from collections.abc import Callable
from enum import Enum
from pathlib import Path

from echotales.core.loss_audit import record_interstage_loss
from echotales.pipeline.llm.base import LLMError
from echotales.pipeline.render.performer_slots import _COLLECTIVE, _LOOKS
from echotales.pipeline.storyboard.chapter_setup import _FACE, _look
from pydantic import BaseModel, Field, create_model

_WORDS, _SHORT = 65, 25  # words one picture can carry; a second speaker gets their own picture past the short mark
_NOTE_WORDS = 1500  # the scene must fit a 4096-token context
_SPOKEN = {"speech", "thought"}
# Few front-on views: a real run drew the lead facing us in most pictures.
_RHYTHM = ("wide", "side", "face", "behind", "away", "waist", "detail", "below", "above", "face")
_VIEW_ASK = {
    "wide": "wide: the whole place with small figures", "full": "full: whole bodies, head to foot",
    "waist": "waist: one or two people from the waist up", "face": "face: one face close",
    "detail": "detail: only hands or one object the passage names, filling the frame; no faces, nobody standing",
    "behind": "behind: we look past the back of someone's shoulder; describe what they see, not their face or front",
    "below": "below: looking up at someone who holds the power",
    "side": "side: seen exactly from the side, faces in profile, looking across the picture",
    "above": "above: looking down from high up",
    "away": "away: only what the main person is looking at; that person is not in the picture",
    "told": ("told: the thing the passage tells about, as it happened then, with the people, era and place it names, "
             "which may be modern; not the one telling or remembering it"),
    "ring": "ring: from high above, many people around one",
    "quiet": "quiet: time passing, seen from directly above; the place, and nobody close or in particular",
    "thought": "thought: the idea the passage reflects on as one symbolic image, with nobody from this scene in it",
}
# A real run drew every picture as the lead in front of rows of people facing us; each line now says what is cut off.
_VIEW_LINE = {
    "wide": "Wide view from high up and to one side, small figures, nobody looking at the viewer.",
    "full": "Full-length view from a three-quarter angle, the main figure off centre.",
    "waist": "Medium shot from the waist up, three-quarter angle, one or two people fill the frame.",
    "face": "Extreme close-up: only one face fills the frame, cropped at chin and forehead.",
    "detail": "Tight insert shot: only the hands or the one object fill the frame.",
    "behind": "Seen from behind over one shoulder, looking at what they see.",
    "below": "Low angle from the ground, looking steeply up.",
    "side": "Strict side view, faces in profile, looking across the frame.",
    "above": "High angle looking down on heads and shoulders.",
    "away": "Shot of the surroundings and the others alone, seen at an angle.",
    "told": ("A remembered moment from another time: pale washed background with much empty white, soft gold swirls "
             "at the edges, no black shadow; clothes and place of the time it tells of."),
    "quiet": "Seen from directly above, the place still and quiet, small and far, no face visible.",
    "ring": "Very wide high-angle view from far above, the whole ring visible, small figures.",
    "thought": "A symbolic image of an idea, apart from this place and its people.",
    "feet": "Low shot at ground level, cut off at the knee: only the feet and the ground around them fill the frame.",
    "eyes": ("Extreme close crop: the two eyes, the brows and the bridge of the nose fill the whole frame from edge to "
             "edge, cut off at mid-forehead above and at the tip of the nose below."),
    "rows": "Seen from behind the kneeling rows, their backs to the viewer.",
    "charge": "Wide low view, the rush coming across the frame on a strong diagonal.",
    "impact": "Wide dynamic impact view, small figures against the force of it.",
}
_CLOSE = {"face", "detail", "waist"}
# Some twenty pictures of one hall all looked down its length from the same height. In a long indoor scene every second
# picture moves the viewer, to each side in turn; (side, height), and the height yields where the view sets its own.
_CAMERA = (("Seen from their left, a side wall close behind them", ", from above head height"),
           ("Seen from their right, a side wall close behind them", ", from the height of someone seated"))
_MOVABLE, _LONG_RUN = {"wide", "full", "waist", "face", "side", "below"}, 8
# One dominant hue, black, one opposite accent and a hard rim, as printed comics do; "even clear light" came out flat.
_LIGHT = (  # pattern on the scene's time, outdoors, indoors
    (r"night|midnight", "Deep indigo light and black shadow, one warm orange accent, hard rim light.",
     "Deep indigo dark and black shadow, one warm orange lamp accent, hard rim light."),
    (r"evening|dusk|sunset", "Burning crimson sunset light and black shadow, one cold teal accent, hard rim light.",
     "Amber lamplight and black shadow, one cold blue accent, hard rim light."),
    (r"dawn|sunrise|morning", "Rose-violet dawn light and black shadow, one pale gold accent, hard rim light.",
     "Pale gold window light and black shadow, one violet accent, hard rim light."),
    (r"", "Cold slate-blue daylight and black shadow, one warm red accent, hard rim light.",
     "Dim jade-green light and black shadow, one warm candle-orange accent, hard rim light."),
)
_FADED = "Neutral faded light, muted washed-out colour."
# The character the novel returns to most gets a face nobody else can be dealt.
_LEAD_FACE = ("a lean sharp-featured face, high hard cheekbones, narrow piercing dark eyes, thin straight brows, "
              "a pointed jaw, clear pale skin")
_SHAPES = ("a broad square face with a strong jaw", "a long lean face with a straight nose", "a round full face",
           "an angular face with high cheekbones", "a fine-boned face with a sharp chin", "a heavy oval face",
           "a short wide face with a flat nose", "a narrow face with a hooked nose")
_EYES = ("thick straight brows", "narrow eyes", "heavy-lidded eyes", "keen wide-set eyes", "arched brows",
         "deep-set eyes and a stern mouth", "small bright eyes", "drooping eyes and a soft mouth")

SYSTEM = """You are the artist of a manga. You get one passage and the view the page needs, and you describe the one drawing that makes a reader feel the passage.
How you work:
- SCENE is only where things stand. Never contradict it. What happens in the drawing comes from PASSAGE alone, never from what you know comes later.
- First copy into `words` the words of PASSAGE that your drawing shows: one stretch, at most 25 words, exactly as written. Then draw those words and nothing else.
- Find the instant that carries the passage, and what the people in it want or hide.
- Show it by what bodies do: weight, distance, hands busy with something, where the eyes go. Never only "stands" or "looks".
- Each person does something of their own. The one who speaks is caught in the middle of speaking.
- Faces are exact: this person's feeling now, which may be calm, amused, bored, ashamed, tired.
- People who watch are turned to what they watch, seen from the side or behind, never in rows facing us.
- A figure of speech is not a thing. Draw only people, objects and weather the passage, IN IT or PLACE gives.
- A laugh, a smile, tears, a scream or closed eyes only when the passage has them. A calm or quiet person stays calm.
- Fire, smoke, glow and magic only when the passage has them.
- 45 to 70 words, plain present tense, foreground first, then what is behind it. No names of feelings alone, no camera words, no clothes or hair colour, no sun, light or shadow, no comparisons. Nobody is dead and nobody holds a weapon unless the passage says so."""
_QUESTION = ("SCENE: {scene}\nPLACE: {place}\nIN IT: {things}\nPEOPLE: {people}\nJUST BEFORE: {before}\nVIEW: {view}\n"
             "PASSAGE:\n{text}")
_EXAMPLES = (  # invented, so nothing here belongs to one novel
    (dict(scene="Ilse smuggles letters past the inspector in a box she says holds buttons. She is good at this and enjoys it.",
          place="a harbour customs shed, indoors", things="long counter; stacked crates", people="Ilse; the inspector",
          before="Ilse has carried the box across the whole town.", view=_VIEW_ASK["waist"],
          text='(the inspector says) "And this one?"\nIlse smiled as if nobody had ever asked her anything easier. "Buttons," she said.'),
     dict(words="Ilse smiled as if nobody had ever asked her anything easier.", instant="Ilse lies with an easy smile", who=["Ilse", "the inspector"],
          picture="Ilse leans one elbow on the counter in front of the box, half covering its lid with her sleeve, chin tipped up, smiling with her mouth while her eyes stay on the inspector's hand. Across the counter the inspector bends over the box, one finger already hooked under the string, his eyebrows lifted. Stacked crates rise behind them.")),
    (dict(scene="Bram feeds a hungry girl more than the rules allow and will not speak of it. Pia is ashamed of needing it.",
          place="a school kitchen, indoors", things="a steaming pot; a row of bowls", people="Old Bram; Pia",
          before="Pia has not eaten since the day before.", view=_VIEW_ASK["detail"],
          text="Bram said nothing. He filled her bowl to the brim, looked at it, and added one more spoon."),
     dict(words="He filled her bowl to the brim, looked at it, and added one more spoon.",
          instant="Bram gives one more spoon", who=["Old Bram", "Pia"],
          picture="Old Bram's thick, spotted hand tips one last spoon over a bowl that is already full, broth trembling at the rim. On the other side of the bowl Pia's thin fingers hold the edge of the table, the knuckles just letting go. Steam drifts across both hands, and the row of empty bowls blurs away behind.")),
    (dict(scene="The queen has wanted this war for years and is only bored by the talk. Oda knows the talking is over.",
          place="the audience hall, indoors", things="twelve steps; braziers", people="the queen; the envoys; Marshal Oda",
          before="The treaty lies torn on the steps.", view=_VIEW_ASK["wide"],
          text='"Then it is war," the queen said, and yawned. The envoys all began to speak at once. Only Marshal Oda had already turned to leave.'),
     dict(words="\"Then it is war,\" the queen said, and yawned.", instant="the hall breaks up while the queen yawns", who=["the queen", "the envoys", "Marshal Oda"],
          picture="The long hall between two rows of braziers. High on the twelve steps the queen sits sideways in her chair, the back of her hand to her yawning mouth. At the foot of the steps the envoys crowd forward, arms out, talking over one another, one stooping for the torn treaty. In the foreground Marshal Oda strides toward us, already past them, eyes on the door.")),
)
# A remembered or general passage is apart from the scene: handed the scene's note and place, the model drew the
# present mountain and its people in place of what was told (real run, 2026-12-24).
_APART_SYSTEM = """You are the artist of a manga. You get one passage that stands apart from the story's present: something remembered or told about, or a general thought. You describe the one drawing for it.
How you work:
- Use only what PASSAGE itself tells: its people, its era, its place and its things. The era may be modern.
- Clothes and place belong to the time PASSAGE names. Say what kind of clothes, never their colour.
- First copy into `words` the words of PASSAGE that your drawing shows: one stretch, at most 25 words, exactly as written. Then draw those words and nothing else.
- A laugh, a smile, tears, a scream or closed eyes only when the passage has them.
- 35 to 60 words, plain present tense, foreground first. No camera words, no clothes or hair colour, no sun, light or shadow, no comparisons."""
_APART_QUESTION = "VIEW: {view}\nPASSAGE:\n{text}"
_APART_EXAMPLES = {  # invented
    "told": (dict(view=_VIEW_ASK["told"],
                  text="Years ago, before the war, Ilse's grandmother sold eels from a tin bath outside the railway station."),
             dict(words="Ilse's grandmother sold eels from a tin bath outside the railway station.",
                  instant="a grandmother sells eels",
                  picture="A stout old woman in a padded work jacket squats on the pavement beside a wide tin bath, one wet fist lifting a twisting eel toward a traveller in a long buttoned overcoat who leans back with his suitcase. Behind them the doors of the railway station stand open and people hurry through without stopping.")),
    "thought": (dict(view=_VIEW_ASK["thought"],
                     text="A promise, she had learned, is a rope: the longer you hold it, the heavier it gets."),
                dict(words="A promise, she had learned, is a rope: the longer you hold it, the heavier it gets.",
                     instant="a rope grows heavy in the hands",
                     picture="Two small raw hands haul a thick wet rope up out of black water, knuckles straining, the fibres biting into the palms. Below the hands the rope grows thicker and thicker as it goes down, and heavy dripping coils of it pile up around a pair of bare feet.")),
}
_NOTE_SYSTEM = ("You tell the artist of a manga where things stand in a scene of a novel, so that every drawing of it agrees. "
                "Say only the standing situation: who has the upper hand, what each side wants, and who is meant by each "
                "nickname or insult. No events: nothing that anyone does in turn, no feeling that comes and goes, no "
                "outcome, and nothing that happens later in the scene. At most 60 words. Only what the text says.")

# Things a model adds to a picture for drama. Each is refused unless the scene's own text has it.
_PROPS = re.compile(r"\b(fire|flame|smoke|mist|claw|horn|sword|blade|spear|dagger|knife|hilt|bow|axe|corpse|bodies|dead|"
                    r"fallen|net|book|scroll|lantern|banner|child|cup|"
                    # Scenery and props a model invents for mood. Walls, doors and floors are left out: any room has them.
                    r"leaf|leaves|tree|forest|bamboo|cliff|peak|mountain|river|lake|pool|waterfall|sea|cloud|moon|star|"
                    r"flower|petal|blossom|boulder|shell|cicada|bird|snake|insect|wolf|bridge|statue|throne|altar|candle|"
                    r"lamp|brazier|vase|jar|mirror|letter|coin|chain|rope|cage|coffin|grave|skull|bone|mask|fan|bell|drum)"
                    r"(?:s|es)?\b")
# (what it is called, how a picture shows it, what in the passage allows it)
_EXPRESSIONS = tuple((name, re.compile(drawn, re.I), re.compile(told, re.I)) for name, drawn, told in (
    ("laugh", r"\b(?:laugh|chuckl|cackl)\w*", r"\b(?:laugh|chuckl|cackl|guffaw|haha)\w*|\bha ha\b"),
    ("smile", r"\b(?:smil|grin|smirk)\w*", r"\b(?:smil|grin|smirk|sneer|beam)\w*"),
    ("crying", r"\b(?:tearful\w*|in tears|with tears|tears (?:in|on|down|run|roll|stream|well)\w*|crying|weep\w*|sobb?\w*)\b",
     r"\b(?:tears?|tearful\w*|cry\w*|cried|cries|weep\w*|wept|sob\w*)\b"),
    ("scream", r"\b(?:scream|shriek)\w*", r"\b(?:scream|shriek|howl|roar|yell)\w*"),
    ("closed eyes", r"\beyes (?:are |half[- ])?(?:closed|shut)\b|\b(?:closed|shut) eyes\b|"
                    r"\b(?:clos|shut)\w* (?:his|her|their) eyes\b",
     r"\beyes\W+(?:\w+\W+){0,3}(?:clos|shut)\w*|\b(?:clos|shut)\w*\W+(?:\w+\W+){0,3}eyes\b"),
))
_CALM = re.compile(r"\b(?:calm\w*|quiet\w*|expressionless\w*|impassive\w*|placid\w*|composed|indifferent\w*|unmoved)\b", re.I)
# The most visual sentence, for a picture built without the model: bodies and things that can be drawn.
_MOVES = (r"\b(?:ran|rose|fell|knelt|stood|sat|raised|lifted|turned|stepped|pointed|grabbed|held|threw|leapt|walked|"
          r"stared|looked|bowed|charged|flew|clenched|covered|poured|shook)\b")
_TOUCH = re.compile(r"\b(?:hug\w*|embrac\w*|arms? a?round|touch\w*|(?:hand|arm)s? on (?:his|her|their|the) "
                    r"(?:shoulder|arm|back|chest)|(?:grips?|holds?|clasps?|clutches) (?:his|her|their|the other's) "
                    r"(?:hands?|arms?|shoulders?|sleeves?))\b", re.I)
_TOUCH_TOLD = re.compile(r"\b(?:hug\w*|embrac\w*|grab\w*|gripp?\w*|h[oe]ld\w*|touch\w*|pull\w*|push\w*|pat(?:ted|s)?|"
                         r"slap\w*|kiss\w*|carr(?:y|ied|ies)|clasp\w*|clutch\w*)\b", re.I)
# Owner review (2026-12-24): people praying were drawn bowing to each other.
_WORSHIP = re.compile(r"\b(?:pray\w*|worship\w*|kowtow\w*|altars?|shrines?|memorial tablets?|incense|offerings? to)\b", re.I)
_GESTURE = {"hand", "hands", "arm", "arms", "eyes", "jaw", "lips", "fist", "fists", "brow", "brows", "fingers"}
_COLOURED = re.compile(r"\b(?:dark|black|white|grey|gray|green|red|blue|golden|pale|brown|yellow|purple|silver|crimson)"
                       r"[ -](robes?|sleeves?|cloaks?|coats?|gowns?|dress|tunics?|shirts?|hair|beard)\b", re.I)


# The director opened most pictures with the lead standing in the middle, whatever view was asked.
_FRONT = re.compile(r"\b(?:stands?|standing|sits?|sitting|kneels?|kneeling) (?:at|in) the (?:cent(?:er|re)|middle)\b|"
                    r"\bfac(?:es|ing) (?:the viewer|us)\b", re.I)


class Note(BaseModel):
    scene: str


#: (system, prompt, schema, temperature, seed) -> schema instance
Ask = Callable[..., BaseModel]


def _fold(pictures: list[dict]) -> list[dict]:
    """A beat with nothing to draw lends its words to the neighbouring picture of its scene. `letters` holds, by block, the
    short text that stands for a whole block; a folded block has its own entry or none, so its words are still shown."""
    out: list[dict] = []
    waiting: list[int] = []
    spoken: dict[int, str] = {}
    for p in pictures:
        words = {p["blocks"][0]: p["text"]} if p.get("text") else {}
        if p.get("caption"):  # a jump in time: one short line for everything the picture covers
            words = {**dict.fromkeys(p["blocks"], ""), p["blocks"][0]: p["caption"]}
        if not p["picture"].strip():
            if out and out[-1]["scene"] == p["scene"]:
                before = out[-1]["letters"]
                joined = {b: f"{before[b]} {t}".strip() if b in before else t for b, t in words.items()}
                out[-1] = {**out[-1], "blocks": [*out[-1]["blocks"], *p["blocks"]], "letters": {**before, **joined}}
                continue
            if any(q["scene"] == p["scene"] and q["picture"].strip() for q in pictures):
                waiting += p["blocks"]
                spoken = {**spoken, **{b: f"{spoken[b]} {t}".strip() if b in spoken else t for b, t in words.items()}}
                continue
        joined = {b: f"{spoken[b]} {t}".strip() if b in spoken else t for b, t in words.items()}
        out.append({**p, "blocks": [*waiting, *p["blocks"]], "letters": {**spoken, **joined}})
        waiting, spoken = [], {}
    return out


def _digest(*values) -> str:
    return hashlib.sha256(json.dumps(values, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _count(blocks: dict[int, str], ids: list[int]) -> int:
    return sum(len(blocks[i].split()) for i in ids)


_SPAN = r"(?:an?|one|two|three|four|five|six|seven|eight|nine|ten|twelve|\d+|several|many|a few|some|half an?)"
_TIME_PASSES = re.compile(
    rf"\bfor {_SPAN} (?:whole |full )?(?:hours?|days?|nights?|weeks?|months?|years?)\b(?! of (?:his|her|their) life)|"
    rf"\b(?:{_SPAN} )?(?:hours?|days?|weeks?|months?|years?) (?:later|passed|went by)\b|\btime (?:passed|went by)\b|"
    r"\b(?:until|till) (?:the )?(?:evening|night|dawn|morning|dusk|noon|sunset)(?: (?:came|fell|arrived))?\b", re.I)
_ENOUGH = 8  # words left after `trim`; at 15 "his face is pale, but the light catches his skin" lost to the bare book text
_TIME_ONLY = 20  # a longer block has something else to draw as well


def time_passes(text: str) -> str:
    """The words that say time goes by inside a scene, or "". Time remembered or only supposed does not pass."""
    for sentence in _sentences(text):  # an "as if" elsewhere in the block says nothing about the hours
        if (found := _TIME_PASSES.search(sentence)) and not (_MEMORY.search(sentence) or _UNREAL.search(sentence)):
            return found[0]
    return ""


def beats(blocks: dict[int, str], contract: dict) -> list[dict]:
    """Every story block in exactly one picture, in order; a picture never crosses a scene or a change of speaker."""
    speakers, starts = contract.get("speakers", {}), [s["start"] for s in contract["scenes"]]
    out: list[dict] = []
    for i in sorted(blocks):
        scene = max((n for n, start in enumerate(starts) if start <= i), default=0)
        who = speakers.get(str(i))
        cur = out[-1]["blocks"] if out else []
        if out and out[-1]["scene"] == scene and not re.search(r"\w", blocks[i]):  # a row of dots gets no drawing
            cur.append(i)
            continue
        # A climax folded into the lines before it was drawn as people standing about; it gets its own picture, and a
        # block that holds the rush and the blow gets one for each.
        persons = [n for n in contract["scenes"][scene]["present_names"] if not is_group(n)]
        if found := [] if who else _actions(blocks[i]):
            for k, (kind, clause) in enumerate(found, 1):
                split = {"text": clause, "part": k} if len(found) > 1 else {}
                out.append({"scene": scene, "blocks": [i], "action": kind, **split})
            continue
        # Time going by is one quiet picture of its own, not one more of whoever it happens to.
        if wait := "" if who else time_passes(blocks[i]):
            out.append({"scene": scene, "blocks": [i], "wait": wait})
            continue
        said = {speakers[str(b)] for b in cur if str(b) in speakers}
        # A crowd's lines come from different mouths, so each gets its own picture.
        voice = (who and is_group(who)) or (any(is_group(s) for s in said) and len(blocks[i].split()) > 3)
        # What some of a crowd do is its own picture too.
        groups = [n for n in contract["scenes"][scene]["present_names"] if is_group(n)]
        acting = (not who and any(_shows(g, blocks[i]) for g in groups)
                  and (bool(said) or not any(_shows(g, blocks[b]) for b in cur for g in groups)))
        # After what a group did, narration about one person is a new picture; sharing one, it drew only the longer half.
        turned = bool(not who and cur and not said and any(_shows(g, blocks[cur[0]]) for g in groups)
                      and _subject(blocks[i], persons, "", groups, "")[0] == "person")
        if (not out or out[-1]["scene"] != scene or "action" in out[-1] or "wait" in out[-1] or voice or acting or turned or _count(blocks, [*cur, i]) > _WORDS
                or (who and said and (who not in said or _count(blocks, cur) > _SHORT))):
            out.append({"scene": scene, "blocks": [i]})
        else:
            cur.append(i)
    return out


def _tagged(blocks: dict[int, str], speakers: dict, ids: list[int]) -> str:
    return "\n".join((f"({speakers[str(i)]} says) " if str(i) in speakers else "") + blocks[i] for i in ids)


def _views(pictures: list[dict], blocks: dict[int, str]) -> list[str]:
    """A fixed rhythm, the first picture of a scene wide; worship is always seen from behind or from far."""
    out: list[str] = []
    scene, place = None, 0
    for p in pictures:
        place = place + 1 if p["scene"] == scene else 0
        scene = p["scene"]
        view = _RHYTHM[place % len(_RHYTHM)]
        if _WORSHIP.search(" ".join(blocks[i] for i in p["blocks"])):
            view = "wide" if out[-1:] == ["behind"] else "behind"
        out.append(view)
    return out


def tidy(text: str) -> str:
    """Without comparisons, light and shadow, and colours of clothes and hair, which the cast and the scene own."""
    text = re.sub(r"[,—–-]*\s*\b(?:as if|as though|like)\b[^.,;]*", "", text)
    mood = re.compile(r"\b(?:the air|silence|tension|shadows?|sun(?:light|set|rise)?|moonlight|weight of)\b", re.I)
    keep = []
    for s in _sentences(text):  # by clause: whole sentences went, and with them all three answers for one picture
        parts = [p for p in re.split(r"(?:,|;) ", s) if not mood.search(p)]
        if parts and not mood.search(re.split(r"(?:,|;) ", s)[0]):
            keep.append(s if len(parts) == len(re.split(r"(?:,|;) ", s)) else ", ".join(parts).rstrip(" .!?") + ".")
    return _COLOURED.sub(r"\1", " ".join(keep)).replace(" .", ".").strip()


def _gestures(text: str) -> set[tuple]:
    words = re.findall(r"[a-z]+", text.lower())
    return {tuple(words[i:i + 3]) for i in range(len(words) - 2) if _GESTURE & set(words[i:i + 3])}


def _named_in(name: str, text: str) -> bool:
    return re.search(rf"\b{re.escape(name)}\b", text) is not None


def _plain(text: str) -> str:
    """For finding copied words: quote marks, spacing and capitals are what a model changes."""
    text = re.sub(r"[\"\u201c\u201d\u2018\u2019']", "", text.replace("\u2026", "..."))
    return " ".join(text.split()).casefold().strip(" .,;:!?-")


def _quoted(words: str, passage: str) -> bool:
    words = _plain(re.sub(r"^\([^)]* says\)\s*", "", words.strip()))
    return bool(words) and words in _plain(passage)


def _absent(text: str, allowed: str) -> list[str]:
    """Things a picture names that the story does not have here."""
    def stem(thing):
        return "(?:leaf|leaves)" if thing in ("leaf", "leaves") else f"{thing}(?:s|es)?"
    return [t for t in dict.fromkeys(_PROPS.findall(text.lower())) if not re.search(rf"\b{stem(t)}\b", allowed)]


def trim(text: str, *, scene_text: str, passage: str, others: list[str]) -> str:
    """The picture without the parts the story does not have; a sentence whose opening goes, goes whole.

    A real run threw away the whole description for one invented object, and 9 of 11 pictures of a scene were then
    drawn from a bare sentence of the book that shows nothing.
    """
    def bad(part):
        return (_absent(part, scene_text) or _FRONT.search(part) or any(_named_in(n, part) for n in others)
                or (_TOUCH.search(part) and not _TOUCH_TOLD.search(passage))
                or any(drawn.search(part) and not told.search(passage) for _, drawn, told in _EXPRESSIONS))

    kept = []
    for sentence in _sentences(text):
        if bad(sentence):
            first, *rest = re.split(r"(?:,|;) (?:and |while |as )?| while ", sentence.rstrip(".!?"))
            sentence = "" if bad(first) else ", ".join([first, *(c for c in rest if not bad(c))]) + "."
        kept.append(sentence)
    return " ".join(filter(None, kept))


def _faults(answer, *, scene_text: str, passage: str, past: list[set], others: list[str]) -> list[str]:
    text = answer.picture
    found = []
    words = getattr(answer, "words", None)
    if words is not None and not _quoted(words, passage):
        found.append("`words` is not in the passage; copy the words exactly")
    found += [f"there is no {thing} in the story here" for thing in _absent(text, scene_text)]
    calm = ", ".join(dict.fromkeys(w.lower() for w in _CALM.findall(passage)))
    for name, drawn, told in _EXPRESSIONS:
        if drawn.search(text) and not told.search(passage):
            found.append(f"the passage has no {name}" + (f"; it says {calm}, so the face shows that" if calm else ""))
    repeated = [" ".join(g) for g in _gestures(text) if any(g in p for p in past[-6:])]
    if len(repeated) > 1:
        found.append("these were already drawn: " + "; ".join(sorted(repeated)[:3]))
    if _FRONT.search(text):
        found.append("nobody stands in the middle facing us; begin with what the view asks for")
    if len(text.split()) < _ENOUGH:
        found.append("too little that can be seen")
    if _TOUCH.search(text) and not _TOUCH_TOLD.search(passage):
        found.append("nobody touches anybody in the story here")
    who = {w.value for w in getattr(answer, "who", [])}
    found += [f"{n} is not in your who list" for n in others if n not in who and _named_in(n, text)]
    return found


def _by_code(picture: dict, ids: list[int], blocks: dict[int, str], speakers: dict, present: list[str],
             things: list[str]) -> dict:
    """A drawing from the passage's own most visual sentence: a refused or empty answer drew the scene's ending, an
    invented object or nothing at all, and the text itself does none of that."""
    apart = picture["view"] in ("told", "thought")
    said = [i for i in ids if str(i) in speakers]
    person = ""
    if not apart and picture.get("who") != []:
        text = " ".join(blocks[i] for i in ids)
        named = [n for n in present if _named_in(n, text) or _named_in(n.split()[-1], text)]
        person = [*(picture.get("who") or []), *(speakers[str(i)] for i in said), *named, ""][0]
    groups = [g for g in present if is_group(g)] if person and not is_group(person) else []
    narration = [blocks[i] for i in ids if i not in said or apart]
    if not apart:  # a balloon carries the speech; what is left of "he said," is no picture
        narration = [part for block in narration for part in re.split(r"[\"\u201c][^\"\u201d]*[\"\u201d]", block)]
    found = [t.strip() for part in narration for t in _sentences(part.strip())
             if len(t.split()) >= 4 and not t.rstrip().endswith(",") and not _REFLECTION.match(t)
             and not any(_shows(g, t) for g in groups)]
    concrete = [_BODY, _MOVES, _PROPS.pattern, *(re.escape(t) for t in things)]
    best = max(found, default="", key=lambda t: sum(len(re.findall(p, t, re.I)) for p in concrete))
    if picture["view"] == "told":  # who somebody was comes first; "in the blink of an eye" won on its eye
        best = next((t for t in found if not _ONLY_REMEMBERING.search(t)), best)
    # An idea in the book's abstract words, or only that somebody remembers, is no picture; `_fold` moves the caption.
    if picture["view"] == "thought" or (picture["view"] == "told" and _ONLY_REMEMBERING.search(best)):
        return {"words": "", "instant": "", "who": [], "picture": "", "by": "code"}
    if person and not any(re.search(p, best, re.I) for p in concrete):  # nothing in it can be seen
        best = ""
    best = " ".join(best.split()[:50]).strip()
    drawn = tidy(best) or best
    if not person:
        drawn = drawn or " ".join(" ".join(blocks[i] for i in ids).split()[:50])
    elif not drawn:
        moods = _moods(" ".join(blocks[i] for i in ids))
        drawn = f"{person}, {', '.join(moods[:2]) or ('speaking, mouth open' if said else 'silent, eyes lowered in thought')}."
    elif not _named_in(person, drawn):
        drawn = f"{person} is here. {drawn}"
    return {"words": best, "instant": drawn, "who": [person] if person else [], "picture": drawn, "by": "code"}


def direct(pictures: list[dict], blocks: dict[int, str], contract: dict, ask: Ask, done: dict,
           save: Callable[[dict], None] = lambda done: None) -> list[dict]:
    """One scene note per scene and one question per picture. `done` holds earlier answers, keyed by the question."""
    speakers = contract.get("speakers", {})
    notes, answers = done.setdefault("scenes", {}), done.setdefault("pictures", {})
    everyone = sorted({n for s in contract["scenes"] for n in s["present_names"]})
    def shown(template, pairs):
        return "\n\nExamples.\n" + "\n\n".join(
            f"{template.format(**q)}\nANSWER: {json.dumps(a, ensure_ascii=False)}" for q, a in pairs)

    system = SYSTEM + shown(_QUESTION, _EXAMPLES)
    apart_systems = {view: _APART_SYSTEM + shown(_APART_QUESTION, [pair]) for view, pair in _APART_EXAMPLES.items()}
    past: list[set] = []
    out = []
    order = sorted(blocks)
    for p, view in zip(pictures, _views(pictures, blocks), strict=True):
        view = p.get("view", view)
        if p.get("picture"):  # written by the shot plan, nothing to ask
            out.append({**p, "faults": []})
            continue
        scene = contract["scenes"][p["scene"]]
        ids = [i for i in order if scene["start"] <= i <= scene["end"]]
        apart = view in ("told", "thought")
        first, passage = p["blocks"][0], " ".join(blocks[i] for i in p["blocks"])
        people = (p["who"] if "who" in p else scene["present_names"]) or ["nobody"]
        things = [t["words"] for t in scene["things"]]
        place = f"{scene['set'] or 'not said'}, {'indoors' if scene['indoors'] else 'outdoors'}"
        if view == "thought" and not _PROPS.search(passage.lower()):
            # An idea without one thing in it was drawn as a stranger with spread arms; its words go to a neighbour.
            out.append({**p, "view": view, "who": [], "words": "", "instant": "", "picture": "", "by": "code", "faults": []})
            continue
        if apart:
            asking = apart_systems[view]
            question = _APART_QUESTION.format(view=_VIEW_ASK[view], text=_tagged(blocks, speakers, p["blocks"]))
            fields, allowed = {}, passage
        else:
            before = " ".join(" ".join(blocks[i] for i in order if i < scene["start"]).split()[-150:])
            # Written from the whole scene, the note told its ending and half the pictures drew that ending.
            opening = ids[:max(1, (len(ids) + 1) // 2)]
            said = " ".join(_tagged(blocks, speakers, opening).split(" ")[:_NOTE_WORDS])
            prompt = f"PEOPLE THERE: {'; '.join(people)}\nJUST BEFORE: {before}\nSCENE:\n{said}"
            key = _digest(_NOTE_SYSTEM, prompt)  # an answer to an older instruction is not reused
            if key not in notes:
                try:
                    notes[key] = ask(_NOTE_SYSTEM, prompt, Note, 0.2, 7).scene
                    save(done)
                except LLMError as exc:
                    print(f"no scene note at block {scene['start']}: {type(exc).__name__}", flush=True)
            who = Enum("Who", {f"p{i}": n for i, n in enumerate(people)})
            fields = {"who": (list[who], Field(max_length=4))}
            allowed = " ".join([passage, *things, scene["set"] or ""])
            # "He holds the brass key", said of a key only spoken of, put it in the hand of 7 of 11 drawings.
            note = " ".join(t for t in _sentences(notes.get(key, "")) if not _absent(t, allowed.lower()))
            asking = system
            question = _QUESTION.format(
                scene=note or "not said", place=place, things="; ".join(things) or "not said", people="; ".join(people),
                before=" ".join(" ".join(blocks[i] for i in order if i < first).split()[-60:]) or "the chapter opens here",
                view=_VIEW_ASK[view], text=_tagged(blocks, speakers, p["blocks"]))
        asked = _digest(asking, question)
        if asked not in answers:
            schema = create_model("Picture", words=(str, ...), instant=(str, ...), **fields, picture=(str, ...))
            tries, refused = [], []
            retry = question
            for attempt in range(3):
                try:
                    reply = ask(asking, retry, schema, 0.4, 7 + attempt)
                except LLMError as exc:  # one bad answer must not stop a chapter: the passage itself is drawn
                    print(f"no direction at block {first}: {type(exc).__name__}", flush=True)
                    break
                reply.picture = tidy(reply.picture)
                named = [w.value for w in getattr(reply, "who", [])]
                if len(named) == 1 and not is_group(named[0]):  # a group beside one person has its own picture
                    reply.picture = " ".join(t for t in _sentences(reply.picture)
                                             # about the group, not "he turns toward the crowd"
                                             if not any(_shows(g, " ".join(t.split()[:5])) for g in everyone if is_group(g)))
                wrong = _faults(reply, scene_text=allowed.lower(), passage=passage, past=past, others=everyone)
                refused += [{"picture": reply.picture, "faults": wrong}] if wrong else []
                reply.picture = trim(reply.picture, scene_text=allowed.lower(), passage=passage,
                                     others=[n for n in everyone if n not in named])
                faults = _faults(reply, scene_text=allowed.lower(), passage=passage, past=past, others=everyone)
                if view == "told" and _ONLY_REMEMBERING.search(reply.words):
                    faults.append("`words` only says that somebody remembers; copy words that tell what is remembered")
                tries.append((len(faults), attempt, reply, faults))
                if not faults:
                    break
                retry = (f"{question}\nA first drawing was refused: {'; '.join(dict.fromkeys(wrong + faults))}. "
                         "Think of another moment of the body.")
            if not tries:  # not saved, so a rerun asks again
                out.append({**p, **_by_code({**p, "view": view}, p["blocks"], blocks, speakers, scene["present_names"], things),
                            "view": view, "faults": ["no answer"], **({"who": []} if apart else {"who": p["who"]} if "who" in p else {})})
                continue
            _, _, reply, faults = min(tries, key=lambda t: t[:2])
            # A slip in the copied words or a gesture seen before spoils no drawing; asking again was enough.
            if any(not f.startswith(("`words` is not", "these were already")) for f in faults):
                answer = _by_code({**p, "view": view}, p["blocks"], blocks, speakers, scene["present_names"], things)
            else:
                answer = {"words": reply.words, "instant": reply.instant,
                          "who": [w.value for w in getattr(reply, "who", [])], "picture": reply.picture}
            # What was refused is kept, so a prompt can be judged by what the model wrote and not by the stand-in.
            answers[asked] = {**answer, "faults": faults, "refused": refused}
            save(done)
        answer = answers[asked]
        past.append(_gestures(answer["picture"]))
        kept = {"who": []} if apart else {"who": p["who"]} if "who" in p else {}
        out.append({**p, **answer, "view": view, **kept})
    return _fold(out)


def casting(name: str, taken: set[str] = frozenset()) -> tuple[str, str]:
    """(face, hair) for somebody the novel does not describe: by the name, and never a face already dealt."""
    seed = int(_digest(name)[:8], 16)
    faces = [f"{shape} and {eyes}" for shape in _SHAPES for eyes in _EYES]
    order = [faces[(seed + i) % len(faces)] for i in range(len(faces))]
    # A novel has more people than there are faces; the last ones share a face, told apart by hair, age and dress.
    face = next((f for f in order if f not in taken), order[0])
    return face, _LOOKS[seed % len(_LOOKS)][1]


def _head(name: str) -> str:
    return re.split(r"\s+(?:of|from|in|at|with)\s+", name)[0].split()[-1]


def is_group(name: str) -> bool:
    """Several people under one name: "the factions of the north" is not a person with one face."""
    head = _head(name)
    return head.islower() and bool((head.endswith("s") and not head.endswith("ss")) or _COLLECTIVE.search(head)
                                   or head in ("people", "men", "women", "children", "folk"))


def _shows(group: str, text: str) -> bool:
    head = _head(group)
    forms = [head] if head == "others" else [head, head.removesuffix("es"), head.removesuffix("s")]  # not "the other"
    return re.search(rf"\b(?:{'|'.join(map(re.escape, forms))})\b", text, re.I) is not None


def stated(name: str, others: list[str], blocks: dict[int, str], ids: range) -> tuple[str, str]:
    """(hair, clothes) the scene's own words give this person; only blocks that name them and nobody else."""
    forms = "|".join(map(re.escape, [name, *(w for w in name.split() if len(w) > 2 and w[0].isupper())]))
    hair = clothes = ""
    for i in ids:
        text = blocks.get(i, "")
        if not re.search(rf"\b(?:{forms})\b", text) or any(_named_in(o, text) for o in others):
            continue
        if not hair:
            if m := re.search(r"\b(?:[Hh]is|[Hh]er) hair (?:was|is|had become|hung|fell|lay) ([a-z-]+)", text):
                hair = f"{m[1]} hair"
            elif m := re.search(r"\b(?:[Hh]is|[Hh]er) ((?:[a-z-]+ ){1,3}hair)\b", text):
                hair = m[1]
        if not clothes and (m := re.search(
                rf"\b(?:{forms}|[Hh]e|[Ss]he) (?:was )?(?:in|wore|wearing|dressed in) ([^.;!?]*?"
                r"\b(?:robes?|gowns?|armou?r|coat|cloak|dress|uniform|suit)\b[^.;!?]*)", text)):
            clothes = m[1].strip(" ,")
    return hair, clothes


_AGE_WORDS = r"(?:1?\d|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen)"
_YOUNG_BODY = (r"\b([Hh]is|[Hh]er) (?:own )?(young|youthful|childish|childlike|tiny)\b[^.;!?]{0,30}?"
               r"\b(?:hands?|palms?|face|body|limbs?|arms?|fingers)\b")


_ONCE = re.compile(r"\b(?:when|since|while|until|before|after|as if|like)\b[^,;.]*\byears old\b|\bhad been\b", re.I)


def body_age(name: str, others: list[str], blocks: dict[int, str], ids: range) -> tuple[str, str]:
    """(age word, "boy"/"girl"/"") of the body this scene itself shows, from blocks that name only this person.

    A stated age ("she was twelve years old") or the person's own body called young ("his young palms"). Rebirth
    wording alone says nothing about the body, so it is not used.
    """
    forms = "|".join(map(re.escape, [name, *(w for w in name.split() if len(w) > 2 and w[0].isupper())]))
    for i in ids:
        text = blocks.get(i, "")
        if not re.search(rf"\b(?:{forms})\b", text) or any(_named_in(o, text) for o in others):
            continue
        # "When he was ten years old" is about another day, and would leave a grown person young for the whole novel.
        text = " ".join(t for t in _sentences(text) if not _MEMORY.search(t) and not _ONCE.search(t))
        if m := re.search(rf"\b(?:{forms}|([Hh]e)|([Ss]he)) (?:was|is) (?:only |now |just )?({_AGE_WORDS}) years old", text):
            return f"{m[3]}-year-old", "boy" if m[1] else "girl" if m[2] else ""
        if m := re.search(_YOUNG_BODY, text):
            return ("child" if m[2] in ("childish", "childlike", "tiny") else "teenage"), \
                   "girl" if m[1].lower() == "her" else "boy"
    return "", ""


def _told(facts: list[dict], chapter: float, blocks: range) -> list[dict]:
    """Facts evidenced inside this scene: they are its current state, lasting or not."""
    return [f for f in facts if any(e["chapter"] == chapter and e["block"] in blocks for e in f["evidence"])]


def _era(facts: list[dict], chapter: float, blocks: range) -> list[dict]:
    """The facts told closest to this scene, never from a later chapter: a young body must not get old hair."""
    lasting = [f for f in facts if f["lasting"]]
    return (_told(facts, chapter, blocks) or [f for f in lasting if any(e["chapter"] == chapter for e in f["evidence"])]
            or [f for f in lasting if any(e["chapter"] < chapter for e in f["evidence"])])


def lead_of(cards: list[dict]) -> str:
    people = [c for c in cards if c["kind"] == "person"]
    return max(people, key=lambda c: sum(len(f["evidence"]) for f in c["facts"]))["name"] if people else ""


def looks(scene: dict, chapter: float, cards: list[dict], ids: dict[str, str], cast: dict[str, dict],
          roles: list[str], sexed: Callable[[dict, str], str], blocks: dict[int, str],
          registry: dict[str, dict]) -> tuple[dict, dict]:
    """(people, groups) of one scene, so that nobody in it is left to the image model's chance.

    The face is shared by every age of a person (owner review, 2026-12-24); age, hair and dress follow the scene,
    and what the text states beats a casting choice. `registry` keeps each casting choice for the whole novel.
    """
    people, groups = {}, {}
    span, lead = range(scene["start"], scene["end"] + 1), lead_of(cards)
    for name in scene["present_names"]:
        members = cast.get(name, {}).get("members", [])
        if is_group(name):
            groups[name] = {"garment": cast.get(name, {}).get("garment", "")}
            continue
        if len(members) == 1:  # an office with one holder is that person, speaking or not
            people[name] = {"id": members[0]["id"], "age": members[0]["age"], "look": members[0]["look"],
                            "clothes": cast[name]["garment"]}
            continue
        card = next((c for c in cards if c["kind"] == "person" and (
            c["name"].casefold() == name.casefold() or (c["entity_id"] and c["entity_id"] == ids.get(name)))), None)
        facts = {a: [f for f in card["facts"] if f["aspect"] == a] if card else [] for a in (*_FACE, "clothing")}
        key = (card or {"name": name})["name"]
        if key not in registry:
            face, hair = casting(key, {r["face"] for r in registry.values()})
            registry[key] = {"face": _LEAD_FACE if key == lead else face, "hair": hair}
        rest = [n for n in scene["present_names"] if n != name and not is_group(n)]
        hair, clothes = stated(name, rest, blocks, span)
        # A body that turned young stays young in the scenes and chapters after the one that showed it.
        now, since = scene.get("layer", "present") == "present", (chapter, scene["start"])
        years, sex = body_age(name, rest, blocks, span)
        if years and now:
            registry[key].setdefault("young", [*since, years, sex])
        elif now and (kept := registry[key].get("young")) and since > tuple(kept[:2]):
            years, sex = kept[2:]
        told = facts["hair"]
        if years and now:  # a young body's own hair may only be told chapters later; the grown body's never counts
            told = [f for f in told if any((e["chapter"], e["block"]) >= tuple(registry[key]["young"][:2]) for e in f["evidence"])]
        near = _era(told, chapter, span)
        if years and now and not near:
            near = [f for f in told if f["lasting"]]
        hair = hair or _look("hair", near)
        # Dress is a state: told in this scene, or worn since an earlier chapter; not carried across a chapter's scenes.
        worn = _told(facts["clothing"], chapter, span) or [
            f for f in facts["clothing"] if f["lasting"] and any(e["chapter"] < chapter for e in f["evidence"])]
        face = [_look(a, [f for f in facts[a] if f["lasting"]]) for a in ("face", "eyes", "skin")]
        face[0] = face[0] or registry[key]["face"]
        look = ", ".join(filter(None, (*face, hair or registry[key]["hair"], _look("build", _era(facts["build"], chapter, span)))))
        age = _look("age", _era(facts["age"], chapter, span)).removesuffix(" years old")
        age = sexed(card, age) if card else age
        person = re.sub(r"\W+", "-", key.casefold()).strip("-")
        if years:  # the same features on a young body, its own portrait, and none of the grown body's dress
            sex = sex or ("girl" if re.search(r"\b(?:woman|girl|lady)\b", age) else "boy")
            age, person = f"{years} {sex}", f"{person}-young"
            look = ", ".join(filter(None, (face[0], face[1], face[2], "the same features still smooth and soft-cheeked",
                                           hair or registry[key]["hair"], "slim narrow-shouldered build")))
            worn = _told(facts["clothing"], chapter, span)
        dress = ", ".join(part for part in dict.fromkeys(filter(None, (clothes, *_look("clothing", worn).split(", "))))
                          if part == clothes or part not in clothes)
        people[name] = {"id": person, "age": age, "look": look,
                        "clothes": dress or ("plain simple everyday clothes" if years else "")}
    return people, groups


def _article(phrase: str) -> str:
    return f"{'an' if phrase[:1].lower() in 'aeiou' else 'a'} {phrase}"


def _described(name: str, person: dict) -> str:
    """`Name, an old man with ..., in ...` for one person."""
    who = _article(person["age"]) if person.get("age") else "a person"
    worn = f", in {person['clothes']}" if person.get("clothes") else ""
    return f"{name}, {who} with {person['look']}{worn}"


def _eyes_of(look: str) -> str:
    """The eye close-up in the person's own features, so that it is the same face as in the other pictures."""
    def part(word, default):
        return next((re.sub(r"^(?:an?|the) ", "", p) for p in look.split(", ") if re.search(rf"\b{word}\b", p, re.I)), default)

    return (f"Two {part('eyes', 'dark eyes')}, {part('brows', 'straight brows')}, {part('skin', 'clear skin')}, a few loose "
            f"strands of {part('hair', 'dark hair')} across them, a steady look, unmoved.")


def _onlooking(text: str, groups: dict) -> bool:
    return bool(re.search(r"\b(?:crowd|onlookers)\b", text, re.I)) or any(_shows(g, text) for g in groups)


def _put_looks(text: str, who: list[str], people: dict, *, bare: bool = False) -> tuple[str, list[str]]:
    """Each named person's look once, where the name first stands; `bare` (a detail insert) gives no faces."""
    shown: list[str] = []
    missing = []
    for name in (n for n in who if n in people):
        # "Old Bram" is often written "Bram".
        forms = [name, *(w for w in name.split()[::-1] if len(w) > 2 and w[0].isupper())]
        found = next((m for f in forms if (m := re.search(rf"\b{re.escape(f)}(?P<own>['’]s)?\b", text))), None)
        age = people[name].get("age", "")
        if bare or len(shown) == 2:
            if found:
                text = text[:found.start()] + (_article(age) if age else "another person") + (found["own"] or "") + text[found.end():]
            continue
        shown.append(name)
        if found:
            look = _described(found[0].removesuffix(found["own"] or ""), people[name])
            his = "her" if re.search(r"\b(?:woman|girl|lady)\b", age) else "his" if re.search(r"\b(?:man|boy)\b", age) else "their"
            text = text[:found.start()] + look + (f", {his}" if found["own"] else ",") + text[found.end():]
        else:
            missing.append(_described(name, people[name]))
    if missing:
        text = f"{text} Also there: {'; '.join(missing)}."
    return text, shown


def _sentences(text: str) -> list[str]:
    return re.split(r"(?<=[.!?])\s+", text)


# ---- who each picture shows ---------------------------------------------------------------------------------
# A real run let the director choose, and a surrounded lead was drawn in every picture with nobody else (owner
# review, 2026-12-24). Who is shown is now read off the beat here; the director only draws what it is handed.

_RING = re.compile(r"\b(?:surround\w*|encircl\w*|all around (?:him|her|them)|ring of|closed in on|besieg\w*|"
                   r"faced? off|confront\w*|stand-?off)\b", re.I)
_MEMORY = re.compile(r"\b(?:memor(?:y|ies)|recall\w*|remember\w*|previous life|was originally|years? ago|"
                     r"years of (?:his|her) life|in the past)\b", re.I)
_ONLY_REMEMBERING = re.compile(r"\b(?:memor(?:y|ies)|remember\w*|recall\w*)\b", re.I)
_TITLE = re.compile(r"\b(?:chief|leader|patriarch|matriarch|captain|headman|(?:clan|family|village|sect|house) head|"
                    r"head of the (?:clan|family|village|sect|house))\b", re.I)
_THEY = re.compile(r"\b(?:enemies|everyone|the crowd|some (?:were|of them)|they|people)\b", re.I)
_MOODS = tuple((re.compile(rf"\b(?:{words})", re.I), shown) for words, shown in (
    ("roar", "roaring, mouth wide open"), ("sneer", "sneering, one lip curled"), ("wound", "clutching a bleeding wound"),
    ("fear|afraid|terrif", "fearful, shrinking back"), ("gleam|glint", "eyes gleaming"),
    ("startl|alerted|step(?:ped)? back", "badly startled, eyes wide and mouth open, flinching backward with one arm thrown up"), ("wary|wariness|caution|tense", "wary, weight held back"),
    ("surge|charg|lung", "lunging forward"), ("worr|anxi", "worried, brow knit"), ("relie[fv]|loosen", "relieved, shoulders loose"),
    ("got up|rose from|stood up", "rising from the floor"), ("laugh", "laughing"), ("sigh", "letting out a long breath"), ("startled|surpris|stunned", "taken aback, eyes wide"),
    ("discuss", "leaning in to talk"), ("disperse|walk\\w* out", "turning to leave, glancing back")))
_FEET = re.compile(r"\b(?:beneath|under|below|around|at) (?:[\w’']+ ){1,4}feet\b", re.I)
_GAZES = re.compile(r"\b(?:look(?:ed|ing|s)?|gaz(?:ed|ing|es)|star(?:ed|ing|es)) (?:up |out |down )?(?:at|toward|towards|over|into) the "
                    r"(?:\w+ )?(?:sun|sunset|sky|horizon|moon|stars|sea|valley|city|village|mountains?|rain|distance)\b", re.I)
_HURT = re.compile(r"\b(?:wounds?|wounded|bleeding|bloodied|bled|blood-?soaked|(?:covered|soaked|drenched|bathed) (?:in|with) (?:\w+ )?blood)\b", re.I)
_HANDS = re.compile(r"\b(?:hands?|fingers?|palms?|fists?)\b", re.I)
_EYES_TOLD = re.compile(r"\b(?:eyes|gaze|expression)\b", re.I)
_KNEELING = re.compile(r"\b(?:kneel\w*|knelt|kowtow\w*|followed suit)\b", re.I)
_FIGHTERS = re.compile(r"warrior|warlord|soldier|guard|hero|faction|army|bandit|hunter|knight|fighter", re.I)
_WEAPONS = ("gripping a long sword", "holding a tall spear", "with a broad sabre on one shoulder", "bracing a heavy staff",
            "with two short blades drawn", "drawing a bow")
_BUILDS = ("broad heavy build", "tall wiry build", "short stocky build", "slight narrow build", "stooped bony build",
           "straight athletic build")
_CUTS = ("dark layered clothes with a wide belt", "pale high-collared clothes", "patched travelling clothes and a mantle",
         "rich embroidered clothes", "plain close-fitted fighting clothes", "a fur-edged mantle over dull clothes")
_GROWN = ("middle-aged", "young", "old", "grown")
# "Arched brows" and "narrow eyes" came out as one face on six young men; these are what the image model does draw apart.
_MARKS = {"young": ("a thin scar across one cheek", "a cloth headband", "a wispy moustache", "a crooked broken nose"),
          "old": ("deep furrows across the brow", "a dark age spot on one temple", "one clouded blind eye", "sunken cheeks"),
          "woman": ("a small mole under one eye", "a cloth headscarf", "a thin scar on the chin", "heavy earrings"),
          "": ("a thick black beard", "a black patch over one eye", "a long drooping moustache", "a deep scar through one brow",
               "a short beard and grey temples")}
_FELT = re.compile(r"\b(?:shout|roar|sneer|smil|laugh|grin|frown|scowl|glar|cry|weep|sob|gasp|clench|grimac|yawn|smirk|"
                   r"fearful|wary|worried|startled|relieved|calm|bored|amused|ashamed|tired|furious|twisted|"
                   r"mouth|lips?|jaw|teeth|brows?|eyes|gaze)", re.I)


def feeling(text: str, name: str, look: str, *, alone: bool) -> str:
    """What this person's face shows in the picture. The face pass repaints each face from its portrait's words, and
    without this every face went back to the portrait's one frown."""
    mine = [s for s in _sentences(text) if alone or look in s or _named_in(name, s)]
    said = [c.strip(" .") for s in mine for c in s.replace(look, "").split(",") if _FELT.search(c)]
    return ", ".join(said[:2])


_ACTIONS = tuple((kind, re.compile(rf"\b(?:{words})\b", re.I)) for kind, words in (
    ("blast", r"explod\w+|explosion|blast\w*|(?:loud|deafening) (?:bang|boom)|engulf\w+|erupt\w+|shatter\w*|"
              r"burst (?:out|forth|into|apart)|burst of (?:light|energy|flames?|fire)"),
    ("charge", r"(?<!in )(?:charged(?! with)|charges|charging)|surged? forward|rush(?:ed|es|ing) (?:at|forward|towards?)|"
               r"lung(?:ed|es|ing)"),
    ("strike", r"struck|slash(?:ed|es)|stabb\w+|swung|punch(?:ed|es)"),
    ("collapse", r"collaps\w+|fell (?:dead|down|to the (?:ground|floor))|toppl\w+|crumpl\w+|died|lifeless"),
))
_IMPACT = {"charge": "Many bodies lunge forward at a full run, weapons swung, dust and cloth flying.",
           "blast": "A blinding burst of energy tears across the frame, shock wave, loose stones flying, people thrown back.",
           "strike": "The blow lands, weapon or hand mid-swing at the point of contact, impact lines.",
           "collapse": "The body is caught mid-fall as it hits the ground, dust rising."}
_UNREAL = re.compile(r"\b(?:would|could|will|might|may|should|if|never|not)\b|n[’']t\b", re.I)


def _actions(text: str) -> list[tuple[str, str]]:
    """What happens violently in a narrated block, in order, each with its own words. What is only told or
    supposed is not an event."""
    if _MEMORY.search(text):
        return []
    runs: list[list] = []
    for clause in re.findall(r"[^.;!?]+[.;!?…\"”’]*", text):
        kind = None if _UNREAL.search(clause) else next((k for k, p in _ACTIONS if p.search(clause)), None)
        if runs and (kind is None or kind == runs[-1][0]):
            runs[-1][1] += clause
        elif runs and runs[-1][0] is None:
            runs[-1] = [kind, runs[-1][1] + clause]
        else:
            runs.append([kind, clause])
    return [(kind, words.strip()) for kind, words in runs if kind]


_OPENER = re.compile(r"^(?:just|by|as|at|in|on|with|from|looking|around|behind|for|after|before|when|due|losing|now|then|"
                     r"but|immediately|not long|even|especially|soon)\b(?:(?!\b(?:was|were|had|is|are)\b)[^,])*,\s*", re.I)
_BODY = r"\b(?:wounds?|blood|hands?|eyes?|gaze|face|body|robes?|hair|palms?|feet|expression|lips?|heart|brows?|fists?)\b"
_REFLECTION = re.compile(r"^(?:to (?:be|live|die|become)\b|there (?:is|are) no\b|in short\b|in this world\b|those who\b|"
                         r"experience\b|the (?:use|nature|way) of\b|such (?:is|was)\b|(?:life|man|mankind) is\b)", re.I)


def _subject(narration: str, others: list[str], lead: str, groups: list[str], last: str) -> tuple[str, str, bool]:
    """Whom most of the narrated words are about, as (kind, name, is it their body). A group that is only mentioned
    took the picture from the person the sentences were about."""
    there = [*others, *([lead] if lead else [])]
    weight: dict[tuple[str, str], int] = {}
    body: dict[tuple[str, str], int] = {}
    named: set[tuple[str, str]] = set()
    for sentence in _sentences(narration):
        head = sentence.strip(" \"“‘")
        head = _OPENER.sub("", _OPENER.sub("", head))
        words = len(sentence.split())
        if _REFLECTION.match(head):
            weight["thought", ""] = weight.get(("thought", ""), 0) + words
            continue
        head = " ".join(head.split()[:10])
        found: list[tuple[int, str, str]] = []
        for name in there:
            if m := re.search(rf"\b(?:{re.escape(name)}|{re.escape(name.split()[-1])})\b", head):
                found.append((m.start(), "person", name))
        if len(others) == 1 and (m := _TITLE.search(head)):
            found.append((m.start(), "person", others[0]))
        for group in groups:
            if m := re.search(rf"\b{re.escape(_head(group))}", head, re.I):
                found.append((m.start(), "group", group))
        if m := re.search(r"\b(?:enemies|everyone|everybody|the crowd|some|they|people)\b", head, re.I):
            found.append((m.start(), "group", ""))
        if m := re.search(r"\b(?:he|she)\b", head, re.I):
            found.append((m.start(), "person", last))
        part = re.search(_BODY, " ".join(head.split()[:5]), re.I)
        if part:
            found.append((max(0, part.start() - 12), "person", last))
        elif m := re.search(r"\bhis\b", head, re.I):
            found.append((m.start(), "person", last))
        if not found:
            continue
        named |= {("person", n) for n in there if re.search(rf"\b{re.escape(n)}\b", sentence)}
        _, kind, name = min(found, key=lambda f: f[0])
        if kind == "person" and not name:
            continue
        weight[kind, name] = weight.get((kind, name), 0) + words
        if kind == "person":
            last = name
            body[kind, name] = body.get((kind, name), 0) + (words if part else -words)
    if not weight:
        return "", "", False
    key = max(weight, key=weight.get)
    return *key, body.get(key, 0) > 0 and key not in named  # hands alone never introduce a person who is named


# Owner review (2026-12-24): in a story where people fight with powers, a crowd holding swords and spears is wrong.
# (what a card says, short form for crowd views, three ways one person shows it)
_POWERS = tuple((re.compile(rf"\b(?:{words})", re.I), colour, short, ways) for words, colour, short, ways in (
    (r"fire|flame|burn", "orange", "{c} flames in one hand", (
        "{c} flames curling up from one raised palm", "{c} fire racing along both forearms",
        "a ball of {c} fire held back at the hip")),
    (r"lightning|thunder", "blue-white", "{c} lightning around a fist", (
        "{c} lightning crackling around one clenched fist", "{c} sparks jumping between spread fingers",
        "a jagged {c} bolt gripped overhead")),
    (r"(?:blade|sword|crescent)s? of|\w+blade|slash|sharp (?:light|wind|edge)", "pale blue", "a blade of {c} light", (
        "a curved blade of {c} light forming along the raised forearm", "a wide arc of {c} light flying off ahead of one outstretched palm",
        "thin crescents of {c} light circling one wrist")),
    (r"ice\b|icy|frost|freez", "white", "{c} ice around one hand", (
        "sharp shards of {c} ice hanging above one open hand", "{c} frost creeping up both arms",
        "a spike of {c} ice growing from the fist")),
    (r"poison|venom", "sickly green", "{c} poison seeping from the sleeves", (
        "{c} poison vapour seeping out of both sleeves", "{c} venom dripping from hooked fingers",
        "a {c} cloud gathering at the lips")),
    (r"wind\b|gust|whirlwind", "grey-green", "a {c} whirl of wind", (
        "a tight {c} whirl of wind wrapping one arm", "{c} wind spinning up around the feet",
        "a flat {c} disc of wind above the palm")),
    (r"arrow|beam|bolt|ray of", "golden", "{c} bolts of light", (
        "a {c} bolt of light gathering at two pointed fingers", "a {c} arrow of light drawn back without a bow",
        "small {c} darts of light floating by one shoulder")),
    (r"blast|explo|shock ?wave", "red", "a swelling ball of {c} force", (
        "a ball of {c} force swelling between both palms", "{c} light building in a fist drawn far back",
        "the ground cracking under a {c} glow at the feet")),
    (r"water|wave", "deep blue", "a whip of {c} water", (
        "a whip of {c} water rising from one hand", "{c} water coiling around the torso",
        "a sphere of {c} water turning above the palm")),
    (r"stone|rock|crush|iron", "grey", "stone over the fists", (
        "plates of {c} stone hardening over both fists", "{c} rubble lifting around the knees",
        "one arm thickened in a crust of {c} rock")),
))
_HUE = re.compile(r"\b(red|crimson|orange|golden|gold|yellow|green|blue|purple|violet|white|silver|black|pink|jade)\b", re.I)
_ATTACKS = re.compile(r"\b(?:attack\w*|charg\w+|lung\w+|surround\w*|encircl\w*|closed in|struck|strikes?|fired|hurl\w+)\b", re.I)
_THREATS = re.compile(r"\b(?:die|death|kill\w*|destroy\w*|surrender|give it up|hand (?:it )?over|pay for|no escape)\b", re.I)


def hostile(group: str, scene: dict, blocks: dict[int, str], speakers: dict) -> bool:
    """Whether a group threatens or fights in this scene. Elders who only talk of killing are in a meeting."""
    ids = [i for i in sorted(blocks) if scene["start"] <= i <= scene["end"]]
    if any(_shows(group, blocks[i]) and _ATTACKS.search(blocks[i]) for i in ids if str(i) not in speakers):
        return True
    if "elder" in group.lower():
        return False
    if any(speakers.get(str(i)) == group and _THREATS.search(blocks[i]) for i in ids):
        return True
    return bool(_FIGHTERS.search(group)) and any(_RING.search(blocks[i]) or _actions(blocks[i]) for i in ids)


# "Fireflies from a red cloud" and "clear as water" gave a crowd fire and water: the fact must be about fighting.
_FOUGHT = re.compile(r"\b(?:attack|hit|cut|struck|strike|slash|stab|pierc|wound|kill|shooting|shot|throw|threw|hurl|"
                     r"enem(?:y|ies)|battle|fight|offensive|spit)", re.I)


def powers(cards: list[dict]) -> list[tuple[str, str, tuple, str]]:
    """(colour, short form, ways, the fact) for each kind of attack the novel's cards show, in any chapter: how people
    of this world fight is casting for an invented crowd, and an opening battle has no earlier chapter to learn from."""
    out: dict[int, tuple] = {}
    for card in (c for c in cards if c["kind"] in ("item", "creature", "rank")):
        for fact in card["facts"]:
            if fact["aspect"] not in ("effect", "appearance"):
                continue
            said = f"{card['name']}: {fact['value']}"
            if not _FOUGHT.search(said):
                continue
            for k, (pattern, colour, short, ways) in enumerate(_POWERS):
                if k not in out and pattern.search(said):
                    hue = _HUE.search(fact["value"])
                    out[k] = (hue[0].lower() if hue else colour, short, ways, said)
    return [out[k] for k in sorted(out)]


def members(group: str, blocks: dict[int, str], end: int, garment: str, registry: dict[str, dict],
            count: int = 5, attacks: list[tuple] = ()) -> list[dict]:
    """A crowd as separate people. Age, dress and arms come from the chapter where it states them; the rest is
    casting, kept in `registry` so the same person comes back. With `attacks` (a hostile group in a story that has
    them) at most two keep a hand weapon; which power is whose is invented, and marked so in `registry`."""
    told = ""
    for i in (i for i in sorted(blocks) if i <= end and _shows(group, blocks[i])):
        if m := re.search(r"\b(?:[Tt]hey|[Aa]ll of them) (?:all )?(?:wore|were (?:dressed )?in) ([^.,;!?]+)", blocks[i]):
            told = m[1].strip()
    low, out = group.lower(), []
    # Every group dealt from the top gave three groups the same first man with the same blade.
    turn = zlib.crc32(low.encode())
    for k in range(count):
        key = f"{group} {k + 1}"
        if key not in registry:
            face, hair = casting(key, {r["face"] for r in registry.values()})
            registry[key] = {"face": face, "hair": hair}
        age = "old" if "elder" in low else "young" if "young" in low else _GROWN[k % len(_GROWN)]
        sex = "woman" if k % 3 == 2 and not re.search(r"\b(?:men|brothers|monks)\b", low) else "man"
        marks = _MARKS["woman" if sex == "woman" and age != "old" else age if age in _MARKS else ""]
        hair = registry[key]["hair"]
        if age == "old" and not re.search(r"\b(?:white|gr[ae]y|silver)", hair):
            hair = f"{hair.replace('dark ', '')}, all white"
        weapon, short = _WEAPONS[(turn + k) % len(_WEAPONS)] if _FIGHTERS.search(group) else "", ""
        # First, third and fifth, and a fourth where the cards have that many kinds.
        slot = {0: 0, 2: 1, 4: 2, 1: 3 if len(attacks) > 3 else None}.get(k) if attacks else None
        if slot is not None:
            colour, brief, ways, fact = attacks[(turn + slot) % len(attacks)]
            weapon, short = ways[(slot // len(attacks)) % len(ways)].format(c=colour), brief.format(c=colour)
            registry[key]["power"] = {"shown": weapon, "from": fact, "invented": True}
        out.append({"name": key, "id": f"{re.sub(r'[^a-z0-9]+', '-', low)}-{k + 1}", "age": f"{age} {sex}",
                    "look": f"{registry[key]['face']}, {hair}, {marks[(turn + k) % len(marks)]}, {_BUILDS[(turn + k) % len(_BUILDS)]}",
                    "clothes": told or garment or _CUTS[(turn + k) % len(_CUTS)],
                    "weapon": weapon, "short": short})
    return out


def _moods(text: str) -> list[str]:
    return [shown for pattern, shown in _MOODS if pattern.search(text)]


_TALK = (
    (r"time flies|blink of an eye|(?:just|only|like) (?:happened )?yesterday|in those days", "speaking with a faint wistful smile, gaze far away"),
    (r"wouldn[’']t dare|dare not|forgive|beg (?:you|your)|apologi[sz]e", "head lowered, hands cupped before the chest, uneasy"),
    (r"good ?night|take care|farewell|goodbye", "hands cupped in farewell, a polite tired smile"),
    (r"i hope|hopefully|let us hope", "speaking eagerly, brows lifted, one hand open"),
    (r"i wonder", "stroking the chin, head tilted, wondering aloud"),
    (r"agreed|you[’']re right|that[’']s right|indeed|keep it in mind", "nodding gravely, mouth open in mid-word"),
)


def _spoken_mood(line: str) -> str:
    if re.search(r"\b(?:careful|beware|watch out)\b", line, re.I):
        return "warning the others, wary"
    for words, shown in _TALK:  # five elders in a row were all "speaking, mouth open"
        if re.search(rf"\b(?:{words})\b", line, re.I):
            return shown
    if re.search(r"\b(?:die|death|hate\w*|damn|demon|bastard|destroy|kill\w*)\b", line, re.I):
        return "shouting, face twisted with hatred"
    if line.rstrip(' "”’\'').endswith("?"):
        return "asking, brow raised"
    return "shouting" if "!" in line else "speaking, mouth open"


def _one(person: dict, doing: str) -> str:
    worn = ", ".join(filter(None, (f"in {person['clothes']}" if person.get("clothes") else "", person.get("weapon", ""))))
    return ", ".join(filter(None, (f"{_article(person['age'] or 'person')} with {person['look']}", worn, doing))) + "."


def _lines(blocks: dict[int, str], speakers: dict, ids: list[int]) -> list[tuple[str, str]]:
    return [(speakers[str(i)], blocks[i]) for i in ids if str(i) in speakers]


BLOODIED = "blood streaked over face and clothes"


def shots(pictures: list[dict], blocks: dict[int, str], contract: dict, lead: str,
          looks: list[tuple[dict, dict]]) -> list[dict]:
    """Each beat with its view and who it shows. A shot of crowd members is written here in full; the others are
    left for the director. The lead is in at most half of a scene that has other people, never three times running."""
    speakers, views = contract.get("speakers", {}), _views(pictures, blocks)
    out, turn = [], 0
    for number, scene in enumerate(contract["scenes"]):
        mine = [(p, v) for p, v in zip(pictures, views, strict=True) if p["scene"] == number]
        if not mine:
            continue
        people, groups = looks[number]
        crowd = {g: [people[k] | {"name": k} for k in groups[g].get("members", [])] for g in groups}
        everyone = [m for g in groups for m in crowd[g]]
        named = [n for n in scene["present_names"] if n in people]
        others = [n for n in named if n != lead]
        shared = bool(others or everyone)
        said = [_lines(blocks, speakers, p["blocks"]) for p, _ in mine]
        ring = shared and everyone and _RING.search(" ".join(blocks[i] for i in sorted(blocks)
                                                             if scene["start"] <= i <= scene["end"]))
        taken = sum(bool(x) and x[0][0] == lead for x in said)
        if ring and lead in named and not (said[0] and said[0][0] == lead):  # the ring has the lead in it too
            taken += 1
        room = max(0, (len(mine) + 1) // 2 - taken)
        used: dict[str, int] = {}
        run, grouped = 0, set()
        seen: list[str] = []  # the lead's last two views

        last = lead if lead in named else others[0] if len(others) == 1 else ""  # whom "he" means so far

        def member(pool: list[dict], used: dict[str, int] = used) -> dict:
            person = min(pool, key=lambda one, used=used: used.get(one["name"], 0))  # the one seen least, so a face does not repeat
            used[person["name"]] = used.get(person["name"], 0) + 1
            return person

        for k, ((picture, view), lines) in enumerate(zip(mine, said, strict=True)):
            passage = " ".join(blocks[i] for i in picture["blocks"])
            speaker = lines[0][0] if lines else ""
            talked = " ".join(text for _, text in lines)
            narration = " ".join(blocks[i] for i in picture["blocks"] if str(i) not in speakers)
            about = sorted((g for g in groups if crowd[g] and _shows(g, narration)), key=lambda g: sum(used.get(m["name"], 0) for m in crowd[g]))
            named_here = [n for n in others if _named_in(n, narration) or _named_in(n.split()[-1], narration)]
            title = _TITLE.search(narration)
            if len(others) == 1 and title and not any(0 <= narration.lower().find(_head(g).lower()) < title.start()
                                                      for g in about):
                named_here = others  # "the chief", with one person there who can be meant
            # The lead's own lines come first: narration gives way so they never make three pictures running.
            spoken_next = [bool(x) and x[0][0] == lead for x in said[k + 1 : k + 3]]
            crowded = run >= 2 or bool(spoken_next and spoken_next[0] and (run >= 1 or all(spoken_next[1:] or [False])))
            shot = {**picture, "view": "side" if view == "away" else view, "who": []}
            want_lead = False
            kind, subject, of_body = ("", "", False) if speaker else _subject(narration, others, lead if lead in named else "",
                                                                            list(groups), last)
            last = speaker if speaker in people else subject if kind == "person" else last
            if picture.get("action"):
                happens = picture.get("text") or passage
                shot["who"] = [n for n in named if _named_in(n, happens)][:2]
                for name in sorted(shot["who"], key=len, reverse=True):
                    clothes = people[name].get("clothes")
                    shown = (f"one lone figure{f' in {clothes},' if clothes else ''}" if name == lead
                             else _article(people[name]["age"] or "person"))
                    if hurt(name, scene, blocks, speakers):  # the robe came out clean in the middle of the explosion
                        shown = f"{shown.rstrip(',')}, {BLOODIED},"
                    happens = re.sub(rf"\b{re.escape(name)}\b", lambda m, shown=shown: shown, happens)
                flung = list(dict.fromkeys(m["short"] for m in everyone if m.get("short")))[:3] if picture["action"] == "charge" else []
                shot.update(view="charge" if picture["action"] == "charge" else "impact", instant=picture["action"],
                            written=True, picture=f"{happens[0].upper()}{happens[1:].rstrip(' ;,:.!')}. {_IMPACT[picture['action']].replace(' weapons swung,', '') if flung else _IMPACT[picture['action']]} "
                                                  + (f"Among them: {', '.join(flung)}. " if flung else "")
                                                  + "Nobody stands still or poses.")
                want_lead = lead in shot["who"]
            elif ring and k == 0:
                def armed(m):
                    has = f"with {m['short']}" if m.get("short") else m["weapon"]
                    return _article(m["age"]) + (f" {has}" if has else "")

                ringed = list(dict.fromkeys([armed(crowd[g][0]) for g in groups if crowd[g]] + [armed(m) for m in everyone]))
                alone = people.get(lead, {}).get("clothes", "") if lead in named else ""
                shot.update(view="ring", who=[lead] if lead in named else [], instant="surrounded", written=True, picture=(
                    "A wide ring of many different people closes around one small lone figure"
                    f"{' in ' + alone if alone else ''} in the open middle. In the ring: {', '.join(ringed[:5])}. "
                    "Every one of them stands and dresses differently and all face inward."))
                want_lead = lead in named
            elif picture.get("wait"):
                shot.update(view="quiet", who=[])
                if ring and lead in named:  # the director knew no names here and put a stranger in the middle
                    clothes = people[lead].get("clothes")
                    shot.update(instant="time passes", written=True, picture=(
                        f"One small lone figure{f' in {clothes},' if clothes else ''} stands in the open middle. Far around it "
                        f"waits a wide ring of many different people, all facing inward, nobody moving: {'; '.join(_article(m['age']) + (f" in {m['clothes']}" if m.get('clothes') else '') for m in everyone[:4])}."))
                if len(passage.split()) <= _TIME_ONLY:  # nothing but the time: no director
                    place = scene["set"] or "the place"
                    phrase = picture["wait"]
                    shot["caption"] = f"{phrase[0].upper()}{phrase[1:]}."
                    if not shot.get("written"):
                        shot.update(instant="time passes", written=True,
                                    picture=f"{place[0].upper()}{place[1:]}, seen whole and from directly above, nothing moving.")
            elif speaker == lead and lead in named:
                want_lead = True
                shot["who"] = [lead]
            elif speaker and speaker in crowd and crowd[speaker]:
                person = member(crowd[speaker])
                turn += 1
                shot.update(view=("face", "waist", "below", "side")[turn % 4], who=[person["name"]], instant="speaks", written=True,
                            picture=_one(person, _spoken_mood(talked)))
            elif speaker and speaker in people:
                shot["who"] = [speaker]
            elif _WORSHIP.search(passage):
                shot["who"] = [n for n in others if _named_in(n, passage) or _named_in(n.split()[-1], passage)] or others[:1]
            elif named_here and title and named_here == others:
                shot["who"] = others
            elif (_MEMORY.search(narration) or any(_named_in(n, narration) for n in scene["absent_names"])
                  or (out and out[-1]["view"] == "told" and not (about or named_here)
                      and re.search(r"\b(?:he|she|him|his|her)\b", narration, re.I))):
                shot.update(view="told", who=[])
            elif kind == "thought":  # nobody said it, so it is nobody's face
                shot.update(view="thought", who=[])
            elif kind == "person":
                shot["who"] = [subject]
                want_lead = subject == lead
                if of_body or (want_lead and run >= 2):  # no third face of the same person: the hands or the wound
                    shot["view"] = "detail"
            elif (kind == "group" and crowd.get(subject or next(iter(crowd), ""))) or about or (everyone and _THEY.search(narration)):
                group = (subject if crowd.get(subject) else about[0] if about
                         else next(g for g in groups if crowd[g]))
                doing = _moods(narration)
                # Written as onlookers, people at prayer stood watching one another.
                if _KNEELING.search(narration) and _WORSHIP.search(" ".join(
                        blocks[i] for i in sorted(blocks) if scene["start"] <= i <= scene["end"])):
                    three = crowd[group][:3]
                    backs = ", ".join(_article(m["age"]) + (f" in {m['clothes']}" if m["clothes"] else "") for m in three)
                    shot.update(view="rows", who=[m["name"] for m in three], instant="kneels", written=True, picture=(
                        f"{backs[0].upper()}{backs[1:]}, kneeling with foreheads bowed to the floor. They kneel in rows, "
                        "all facing the same way toward what they honour; nobody faces another person."
                        + (f" Every one of them wears {three[0]['clothes']}." if len({m["clothes"] for m in three} - {""}) == 1 else "")))
                elif group not in grouped and len(crowd[group]) > 2:  # once together, then one at a time
                    grouped.add(group)
                    three = crowd[group][:3]
                    shot.update(view="waist", who=[m["name"] for m in three], instant="watching", written=True, picture=" ".join(
                        _one(m, doing[j % len(doing)] if doing else ("watching", "frowning", "holding still")[j])
                        for j, m in enumerate(three)))
                else:
                    person = member(crowd[group])
                    turn += 1
                    shot.update(view=("face", "waist", "side", "below")[turn % 4], who=[person["name"]], instant="reacts", written=True,
                                picture=_one(person, doing[turn % len(doing)] if doing else "watching closely"))
            elif named_here:
                shot["who"] = named_here[:2]
            elif lead in named:
                want_lead = True
                shot["who"] = [lead]
            else:
                shot["who"] = others[:1]
            if want_lead and shared:
                # The lead's own words, and what is narrated about the lead, are never handed to an onlooker.
                narrated = not (speaker == lead or shot["view"] == "ring" or picture.get("action")
                                or (kind, subject) == ("person", lead))
                if narrated and (crowded or room <= 0):  # someone watching takes the picture
                    if everyone:
                        person = member(everyone)
                        doing = _moods(passage)
                        turn += 1
                        shot.update(view=("face", "side", "waist")[turn % 3], who=[person["name"]], instant="watches", written=True,
                                    picture=_one(person, (doing[turn % len(doing)] + ", " if doing else "")
                                                 + "eyes fixed on someone outside the picture"))
                    else:
                        shot["who"] = [member([{"name": n} for n in others])["name"]]
                    want_lead = False
                elif narrated:
                    room -= 1
            if want_lead and shot["who"] == [lead] and not shot.get("written"):
                feet = next((s for s in _sentences(narration)[:1] if not speaker and _FEET.search(s)), "")  # what it opens with
                if feet:  # stained rock under somebody's feet was drawn from the waist up
                    ground = re.sub(rf"\b{re.escape(lead)}[’']s\b", "the", feet.rstrip(" .;,"))
                    clothes = people[lead].get("clothes")
                    shot.update(view="feet", instant="stands", written=True, picture=f"{ground}. The feet stand still"
                                                                                     f"{f', the hem of {clothes} hanging over them' if clothes else ''}.")
                elif gazed := _GAZES.search(passage):  # we see what is looked at; the director drew a second face there
                    clothes, seen_there = people[lead].get("clothes"), re.split(r"\b(?:at|toward|towards|over|into) ", gazed[0], maxsplit=1, flags=re.I)[-1]
                    shot.update(view="behind", instant="looks", written=True, picture=(
                        f"One person alone{f' in {clothes}' if clothes else ''}, seen only from the back, head and shoulders dark "
                        f"in the lower corner. Beyond, filling most of the picture, {seen_there}."))
                elif shot["view"] == "detail" and _EYES_TOLD.search(narration) and not _HANDS.search(narration):
                    shot.update(view="eyes", instant="watches", written=True,  # a hand was drawn for "their eyes were deep"
                                picture=_eyes_of(people[lead]["look"]))
                elif shot["view"] in seen:  # the same close-up twice within three pictures of one person
                    shot["view"] = next(v for v in ("side", "below", "waist", "face") if v not in seen)
            if want_lead:
                seen = [*seen, shot["view"]][-2:]
            run = run + 1 if want_lead else 0
            out.append(shot)
        movable = [x for x in out if x["scene"] == number and x["view"] in _MOVABLE]
        if scene["indoors"] and len(movable) >= _LONG_RUN:
            for n, x in enumerate(movable[1::2]):
                side, height = _CAMERA[n % len(_CAMERA)]
                x["camera"] = f"{side}{'' if x['view'] in ('wide', 'below') else height}."
    return out


def shot_list(pictures: list[dict], blocks: dict[int, str], speakers: dict, lead: str) -> str:
    """The chapter as a sequence, to be judged before anything is drawn."""
    rows = []
    for n, p in enumerate(pictures, 1):
        i = next((i for i in p["blocks"] if str(i) in speakers), p["blocks"][0])
        by = f"{speakers[str(i)]}: " if str(i) in speakers else ""
        text = p.get("text") or blocks[i]
        line = text if len(text) <= 70 else text[:67] + "..."
        rows.append(f"{n:>3} | s{p['scene']} | {p['view']:<6} | {', '.join(p['who']) or '-':<28} | {by}{line}")
    mine = sum(lead in p["who"] for p in pictures)
    rows.append(f"lead in {mine} of {len(pictures)} pictures")
    return "\n".join(rows)


_DARK = re.compile(r"chiaroscuro|shadow|dark|noir|saturat|costume|embroider|gloom", re.I)


_BUILT = re.compile(r"\b(?:architecture|buildings?|houses?|halls?|roofs?|tiled|towers?|pavilions?|temples?|palaces?|town|"
                    r"cit(?:y|ies)|villages?|streets?|courtyards?|gates?|inns?|entrance|stairs|walls?|manor|castle)\b", re.I)
_LAND = re.compile(r"\b(mountain|cliff|forest|valley|river|lake|cave|desert|sea|plain|swamp|snowfield|grassland)s?\b", re.I)


_HOURS = (  # words in the story, the hour they mean; in lower case, for a capital makes it a name
    ("night", r"(?<!last )(?<!every )(?<!day and )(?<!that )(?<!entire )(?<!whole )(?<!all )\b[Nn]ight\b|\b[Mm]idnight\b|\bmoon(?:light|lit)?\b|\b(?:lights|lamps|lanterns)\b"),
    ("evening", r"\b(?:dusk|sunset|setting sun|this evening)\b"),
    ("morning", r"\b(?:dawn|sunrise|daybreak|this morning|early morning)\b"),
    ("day", r"\b(?:noon|midday|afternoon|daylight|sunlight|sunshine)\b"),
)


def with_hours(scenes: list[dict], blocks: dict[int, str]) -> list[dict]:
    """The scenes, each with an hour. The reader leaves most as "not said" (6 of 7 in chapter 1), and a village seen by
    its lights in the rain was asked for in daylight. An hour comes from the scene's own words, else from the scene
    before it; never from a later one, which may be days on. A scene from another time lends and borrows nothing."""
    out = []
    for scene in scenes:
        text = " ".join(blocks[i] for i in sorted(blocks) if scene["start"] <= i <= scene["end"])
        found = [(m.start(), hour) for hour, words in _HOURS if (m := re.search(words, text))]
        told = scene["time_of_day"] if scene["time_of_day"].strip().lower() not in {"", "not said"} else ""
        out.append({**scene, "time_of_day": told or (min(found)[1] if found else "")})
    for before, scene in itertools.pairwise(out):
        if not scene["time_of_day"] and scene.get("layer") == before.get("layer") == "present":
            scene["time_of_day"] = before["time_of_day"]
    return out


def keep_dressed(scenes: list[dict], looks: list[tuple[dict, dict]]) -> None:
    """Nobody's clothes change between two scenes unless the text says so: a clan head left the prayer hall in robes
    of the image model's own choosing. Another body, or another time, starts afresh."""
    worn: dict[str, str] = {}
    for scene, (people, _) in zip(scenes, looks, strict=True):
        if scene.get("layer", "present") != "present":
            continue
        for person in people.values():
            person["clothes"] = person.get("clothes") or worn.get(person["id"], "")
            worn[person["id"]] = person["clothes"]


def _period(style: str, passage: str) -> str:
    """What people wear in a told moment: a child of the old world was drawn in a school uniform."""
    if re.search(r"\b(?:on|from|to) Earth\b|\bmodern\b", passage):
        return "Present-day Earth: modern plain shirt and trousers, a desk with books and a lamp."
    world = next((x for x in unbuilt(style).split(". ")[1:] if ":" in x), "")
    return f"Everyone wears {world.split(':', 1)[1].strip().rstrip('.')}." if world else ""


_COMPANY = re.compile(r"(?:Behind|Beside|Around|Before) (?:him|her), (?:the|an?) (?:\w+ ){0,2}(?:head|elders?|man|woman|men|women|"
                      r"guards?|servants?|crowd|figures?|people)\b")


def unbuilt(style: str) -> str:
    """The style without its sentence about buildings. A style file describes the whole novel's world, and its tiled
    roofs and lanterns were asked for on a bare mountain top and behind every portrait (chapter 1, 2026-12-24)."""
    return " ".join(s for s in _sentences(style) if not _BUILT.search(s))


_DRESS = re.compile(r"\b(?:costumes?|robes?|sash(?:es)?|cloth(?:es|ing)?|garments?|hair|faces?|eyes)\b", re.I)
_SOMEBODY = re.compile(r"\b(?:m[ae]n|wom[ae]n|boys?|girls?|child(?:ren)?|people|persons?|figures?|crowds?|elders?|guards?|"
                       r"servants?|villagers?|someone|everyone|he|she|they|him|her|his)\b", re.I)


def undressed(style: str) -> str:
    """The style without what it says of clothes, hair and faces. Asked for over an empty village, those words were drawn
    as a row of robed men nobody had mentioned (chapter 1, 2026-12-25)."""
    kept = [", ".join(part for part in s.rstrip(".").split(", ") if not _DRESS.search(part)) for s in _sentences(style)]
    return " ".join(f"{s}." for s in kept if s and not s.endswith(":"))


def _place(scene: dict, blocks: dict[int, str]) -> tuple[str, bool]:
    """(the place in words, whether buildings belong in it). With no place read, open land the scene's text names most."""
    things = " ".join(t["words"] for t in scene["things"])
    built = scene["indoors"] or bool(_BUILT.search(f"{scene['set']} {things}"))
    if scene["set"]:
        inside = "indoors, walls on every side and roof beams overhead"  # "indoors" was drawn as a courtyard
        return f"{scene['set'][0].upper()}{scene['set'][1:]}, {inside if scene['indoors'] else 'outdoors'}.", built
    land = [] if scene["indoors"] else [m.lower() for i in sorted(blocks) if scene["start"] <= i <= scene["end"]
                                        for m in _LAND.findall(blocks[i])]
    return (f"Open {max(land, key=land.count)} land under a wide sky." if land else ""), built


def _medium(style: str) -> str:
    """The medium and line of the style, without its lighting or its world: a told moment may be from another age."""
    first = style.split(". ")[0].rstrip(".")
    return ", ".join(part for part in first.split(", ") if not _DARK.search(part)) + "."


_SCENERY_DETAIL = re.compile(
    r"(?:in the background, )?(?:the )?(?:walls?|floors?|ceilings?|roofs?|beams?|stones?|ground|sky|horizon)"
    r" (?:is|are) (?:bare|plain|dusty|rough|smooth|uneven|flat|dull|faded|weathered|mottled)[.;]?",
    re.I,
)


class _PromptTooLong(ValueError):
    pass


def compose(picture: dict, *args, **kwargs) -> dict:
    try:
        return _composed(picture, *args, **kwargs)
    except _PromptTooLong:
        sentences = _sentences(picture["picture"].strip())
        clauses = [re.split(r"(?<=;)\s+", sentence) for sentence in sentences]
        instant = _plain(picture.get("instant", ""))
        candidates: list[tuple[int, int, slice]] = []
        for i in range(len(sentences) - 1, 0, -1):
            sentence = sentences[i]
            plain = _plain(sentence)
            if not plain or (instant and (_named_in(instant, plain) or _named_in(plain, instant))):
                continue
            named = any(_named_in(name.casefold(), sentence.casefold()) for name in picture["who"])
            candidates.append((2 if named else 1, i, slice(None)))
            for j in reversed(range(len(clauses[i]))):
                clause = clauses[i][j]
                if _SCENERY_DETAIL.fullmatch(clause) and not any(_named_in(name.casefold(), clause.casefold()) for name in picture["who"]):
                    candidates.append((0, i, slice(j, j + 1)))

        steps = ("static scenery clauses", "sentences without named people", "other sentences outside the instant")
        dropped = []
        made = None
        needed = steps[0]
        shorter = picture
        for step, i, portion in sorted(candidates, key=lambda candidate: candidate[0]):
            parts = clauses[i]
            removed = " ".join(filter(None, parts[portion]))
            if not removed:
                continue
            needed = steps[step]
            dropped.append(removed)
            parts[portion] = [""] * len(parts[portion])
            text = " ".join(part for sentence_parts in clauses for part in sentence_parts if part).removesuffix(";")
            if text[-1] not in ".!?":
                text += "."
            shorter = {**picture, "picture": text}
            try:
                made = _composed(shorter, *args, **kwargs)
            except _PromptTooLong:
                continue
            break
        if dropped:
            record_interstage_loss("comic.compose", kind="dropped_clauses", dropped_clauses=dropped,
                                   reason=f"picture prompt token budget required dropping {needed}",
                                   context={"blocks": picture["blocks"]})
        if made is not None:
            return made
        if kwargs.get("world") and picture["view"] not in ("told", "thought"):
            return _composed(shorter, *args, **kwargs, allow_period_loss=True)
        raise


def _composed(picture: dict, scene: dict, blocks: dict[int, str], *, people: dict, groups: dict, facts: list[dict],
              style: str, world: str, count: Callable[[str], int], limit: int, lead: str = "", dress: str = "",
              buildings: str = "", allow_period_loss: bool = False) -> dict:
    """The one paragraph the image model reads. Group dress and place detail give way first; people, action and
    light never."""
    passage = " ".join(blocks[i] for i in picture["blocks"])
    view, text = picture["view"], picture["picture"]
    if view in ("told", "thought"):  # not here and not now: no period clause, present place or present light
        look, faded = (_medium(style), "") if view == "told" else (style, _FADED)
        prompt = " ".join(filter(None, (look, _VIEW_LINE[view], text, _period(style, passage) if view == "told" else "", faded)))
        if count(prompt) <= limit:
            return {"prompt": prompt, "named": []}
        raise _PromptTooLong(f"picture at block {picture['blocks'][0]} does not fit {limit} tokens")
    light = next(row for row in _LIGHT if re.search(row[0], scene["time_of_day"], re.I))[2 if scene["indoors"] else 1]
    room, built = _place(scene, blocks)
    style = style if built else unbuilt(style)
    if scene["indoors"]:  # a roof seen from outside puts the viewer in the yard
        style = re.sub(r" with (?:\w+ )?roofs?\b", "", style)
    if view == "eyes":  # Clothes and landscape cues widened the crop beyond the eyes.
        style, room, dress, buildings = undressed(unbuilt(style)), "", "", ""
    camera = picture.get("camera", "")
    dress = f"Typical dress: {dress.rstrip('.')}." if dress else ""
    buildings = f"Local architecture: {buildings.rstrip('.')}." if built and buildings else ""

    def fit(line, action, clothing, place, detail, named):
        # The period carries more context than dress or scenery, even in an empty frame.
        optional = [("dress", clothing), ("place detail", detail), ("place", place), ("camera", camera)]
        if allow_period_loss:
            optional.append(("period", world))
        dropped, labels = [], []
        for label, clause in [("", ""), *optional]:
            if clause:
                dropped.append(clause)
                labels.append(label)
            period = "" if "period" in labels else world
            prompt = " ".join(p.strip() for p in (
                style, period, line, "" if "camera" in labels else camera, action,
                "" if "dress" in labels else clothing, "" if "place" in labels else place,
                "" if "place detail" in labels else detail, light,
            ) if p.strip())
            if count(prompt) <= limit:
                if dropped:
                    record_interstage_loss("comic.compose", kind="dropped_clauses", dropped_clauses=dropped,
                                           reason=f"picture prompt token budget required dropping {', '.join(labels)}",
                                           context={"blocks": picture["blocks"]})
                return {"prompt": prompt, "named": named}
        raise _PromptTooLong(f"picture at block {picture['blocks'][0]} does not fit {limit} tokens")

    if view == "rows":  # rows with nothing named in front of them bowed to one another
        room = " ".join([room, *(f["clause"] for f in facts if f["first_block"] <= picture["blocks"][0] <= f["last_block"])])
    if picture.get("written"):  # the shot plan's own words: nothing to repair
        if view != "eyes" and not (picture["who"] or _onlooking(text, groups) or _SOMEBODY.search(text)):
            style, dress = undressed(style), ""
        faceless = view in ("ring", "charge", "impact", "quiet", "feet", "behind")
        named = [] if faceless else [n for n in picture["who"] if n in people][:2]
        return fit(_VIEW_LINE[view], text, dress, room, buildings, named)
    absent = [n for n in people if lead and n == lead and n not in picture["who"]]
    if absent:  # the plan left the lead out of this picture
        kept = [s for s in _sentences(text) if not any(_named_in(f, s) for f in (lead, lead.split()[-1]))]
        text = " ".join(kept) or f"{' and '.join(picture['who']) or 'The place and what the passage tells about'}."
    if view == "away":  # the director still wrote the main person in: keep only the sentences about everything else
        others = [s for s in _sentences(text) if not any(_named_in(f, s) for n in people for f in [n, n.split()[-1]])
                  and not re.match(r"(?:He|She|His|Her)\b", s)]
        text = re.sub(r"\b(?:Behind|Around|Before|Below|Beside) (?:him|her|them), (\w)", lambda m: m[1].upper(), " ".join(others))
        view = "away" if text.strip(" .") else "behind"
        text = text if view == "away" else picture["picture"]
    elif view == "detail":
        things = "|".join(["hands?", "fingers?", "palms?", "fists?", *(re.escape(t["words"]) for t in scene["things"])])
        text = " ".join(s for s in _sentences(text) if re.search(rf"\b(?:{things})\b", s, re.I)) or text
    if not _TOUCH_TOLD.search(passage):
        text = " ".join(s for s in _sentences(text) if not _TOUCH.search(s))
    # What was left of "Behind him, the crowd leans in, their faces blurred" was drawn as his own ghosts.
    text = " ".join(s for s in _sentences(text) if not re.match(r"(?:Behind|Around|Beside) (?:him|her|them), (?:his|her|their)\b", s)) or text
    text = " ".join(s for s in _sentences(text) if not re.fullmatch(r"(?:Behind|Around|Beside) (?:him|her|them)\W*", s)) or text
    if not re.search(r"\b(?:one|hands?|arms?|fists?|both)\b.*\bthe other\b", text, re.I):  # "the other clenched": a second man
        text = re.sub(r",\s*the other \w+ed\b[^.,;]*", "", text)
    if scene["indoors"] and not re.search(r"\b(?:wet|soaked|drench\w*|dripp\w*)\b", passage, re.I):  # the rain is outside
        text = re.sub(r",\s*(?:the )?rain (?:dripping|running|streaming)\b[^.,;]*", "", text)
    if len(people) == 1 and not groups:  # the director put a second person behind somebody alone in a room
        text = " ".join(s for s in _sentences(text) if not _COMPANY.match(s)) or text
    if scene["indoors"] and any(n in people for n in picture["who"]):  # a mountain view and a prayer hall in one picture
        text = " ".join(s for s in _sentences(text) if not re.match(r"(?:A|The) (?:\w+ )?view of\b", s)) or text
    text = re.sub(r"\bat the cent(?:er|re)\b", "to one side", text)
    crowd = ""
    if view in _CLOSE:  # a list of onlookers in a close view was drawn as rows of faces
        cut = re.sub(r"[,;]?\s*\b(?:while |as )?(?:behind|around|above|beside) (?:him|her|them)\b[^.]*", "", text, flags=re.I)
        cut = " ".join(s for s in _sentences(cut) if not _onlooking(s, groups))
        if view != "detail" and _onlooking(text, groups):
            crowd = "Blurred figures far behind."
        text = cut.strip(" ,")
    text = re.sub(r"\.(?:\s*\.)+", ".", text) if text.strip(" .") else f"{picture['instant'].rstrip('.')}."
    there = [] if view in _CLOSE or view == "away" else [g for g in groups if _shows(g, text)]
    if there:  # told once, in one sentence, without its faces: every further mention drew another row of them
        kept, told = [], False
        for sentence in _sentences(text):
            if any(_shows(g, sentence) for g in there) and not any(n in sentence for n in picture["who"] if n in people):
                if told:
                    continue
                sentence, told = re.sub(r",\s*(?:their )?(?:faces?|eyes|expressions)\b[^.,;]*", "", sentence), True
            kept.append(sentence)
        text = " ".join(kept)
    who = [] if view == "away" else picture["who"]
    text, shown = _put_looks(text, who, people, bare=view in ("detail", "eyes"))
    line, rules = _VIEW_LINE[view], []
    if view != "eyes" and not (who or there or crowd or _SOMEBODY.search(text)):
        style, dress, line = undressed(style), "", "Wide view of the place itself."
        rules.append("The place is empty and still, only buildings, land and weather.")
    if view == "detail":
        rules += [f"Sleeves of {people[n]['clothes']}." for n in picture["who"] if people.get(n, {}).get("clothes")][:1]
    if _WORSHIP.search(passage) or _WORSHIP.search(text):
        # Named with no posture, the one who led the prayer stood with his back to the altar.
        text = text.replace(" Also there: ", " Kneeling before it, turned away from us: ")
        rules.append("Everyone faces what they honour, seen from behind or in profile; nobody stands at the altar "
                     "and nobody faces another person.")
    elif len(picture["who"]) == 2 and view not in ("face", "detail") and not _TOUCH_TOLD.search(passage):
        rules.append("A clear gap of an arm's length is between them, each with their own hands busy.")
    onlookers = ""
    if there:
        focus = next((n for n in picture["who"] if n in people), "what is happening")
        onlookers = f"The onlookers are turned toward {focus}, seen at angles from the side and behind, none looking at the viewer."
    group_dress = " ".join(f"The {g} wear {groups[g]['garment']}." for g in there if groups[g]["garment"])
    shown_there = "" if view in ("face", "detail", "eyes") else " ".join(
        f["clause"] for f in facts if f["first_block"] <= picture["blocks"][0] <= f["last_block"])
    action = " ".join(p.strip() for p in (text, crowd, *rules, onlookers) if p.strip())
    detail = " ".join(filter(None, (buildings, shown_there)))
    return fit(line, action, f"{group_dress} {dress}".strip(), room, detail, shown)


def draw(requests: list[dict], folder: Path, render: Callable[[list[dict]], object], *, chunk: int = 8) -> dict[str, Path]:
    """Panel id -> picture. A finished one is reused only when its prompt, seed, size and faces are the same."""
    folder.mkdir(parents=True, exist_ok=True)
    images, missing = {}, []
    for request in requests:
        path = folder / f"{request['panel_id']}.png"
        key = _digest(request["prompt"], request["seed"], request["width"], request["height"],
                      [[a.get("sha256"), a.get("prompt")] for a in request.get("face_anchors", [])])
        images[request["panel_id"]] = path
        record = path.with_suffix(".key")
        if not (path.is_file() and record.is_file() and record.read_text() == key):
            path.unlink(missing_ok=True)
            missing.append((dict(request, output_path=str(path)), key))
    for start in range(0, len(missing), chunk):  # keys are written per chunk, so a stopped run keeps what it drew
        part = missing[start:start + chunk]
        render([request for request, _ in part])
        for request, key in part:
            path = Path(request["output_path"])
            if not path.is_file():
                raise RuntimeError(f"no picture for {request['panel_id']}")
            path.with_suffix(".key").write_text(key)
    return images


def big_moments(pictures: list[dict], blocks: dict[int, str]) -> set[int]:
    """The pictures that get a whole row: each scene's first, and its loudest other one."""
    out: set[int] = set()
    for scene in {p["scene"] for p in pictures}:
        mine = [i for i, p in enumerate(pictures) if p["scene"] == scene]
        out.add(mine[0])
        if mine[1:]:
            out.add(max(mine[1:], key=lambda i: (sum(blocks[b].count("!") for b in pictures[i]["blocks"]),
                                                  pictures[i]["view"] == "below", -i)))
    return out | {i for i, p in enumerate(pictures) if p.get("action")}


def hurt(name: str, scene: dict, blocks: dict[int, str], speakers: dict) -> bool:
    """Whether the scene's narration says this person is wounded: the wounds came and went between its pictures."""
    told = [blocks[i] for i in sorted(blocks) if scene["start"] <= i <= scene["end"] and str(i) not in speakers]
    return any(_named_in(name, text) and _HURT.search(s) and (_named_in(name, s) or re.search(r"\b(?:his|her|their|he|she)\b", s, re.I))
               for text in told for s in _sentences(text))


def pages(passages: list[str]) -> list[list[int]]:
    """Three to five pictures a page, turning early after a question or a shout."""
    out: list[list[int]] = [[]]
    for i, text in enumerate(passages):
        out[-1].append(i)
        if len(out[-1]) == 5 or (len(out[-1]) >= 3 and text.rstrip(' "”’\'').endswith(("?", "!"))):
            out.append([])
    if not out[-1]:
        out.pop()
    elif len(out) > 1 and len(out[-1]) < 3:
        rest = out[-2] + out.pop()
        out[-1:] = [rest] if len(rest) <= 5 else [rest[:-3], rest[-3:]]
    return out
