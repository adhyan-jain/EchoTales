"""What a chapter's pictures need besides scenes: the things in each room, and who stands in an unnamed group.

Both came from files written by hand for one chapter. Here the room comes from the chapter's scene read, and a group such as
"the clan elders" is cast from the people the whole novel names as elders of the clan the scene is in, with the looks
the novel gives them, however late it gives them.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
from types import SimpleNamespace

from echotales.core.models import DiscoursePosition
from echotales.core.state import StateResolver
from echotales.core.store import Store
from echotales.pipeline.bible.references import resolve_member_personas
from echotales.pipeline.knowledge.world_cards import _GROUPS, _plain, _standing, _title
from echotales.pipeline.persistence import atomic_write
from echotales.pipeline.render.factions import scene_faction
from echotales.pipeline.render.performer_portraits import (
    generate_performer_portraits,
    portrait_prompt,
)
from echotales.pipeline.render.performer_slots import PerformerSlot
from echotales.pipeline.storyboard.group_evidence import _matching_groups, extract_group_evidence

#: Faces and hair only: clothes come from the group, wounds and rank belong to one scene.
_FACE = ("age", "face", "hair", "eyes", "skin", "build")
_MAX_MEMBERS = 4
#: The cards store "white" as the value of `hair`; a portrait prompt needs the noun.
_NOUN = {"hair": ("hair", "beard", "brow", "bald", "sideburn", "head"), "eyes": ("eye", "gaze", "pupil"),
         "skin": ("skin", "complexion", "face", "pale")}
_SEX_NOUN = {"male": "man", "female": "woman"}
_BOTH = re.compile(r"\b(?:beard and hair|hair and beard)\b", re.I)
#: A quote that says the title is new: somebody promoted late in a novel is not in the group at its start.
_NEWLY = re.compile(r"\b(?:newly|became|become|promoted|advanced|appointed)\b|\bnew (?:\w+ )?(?:elder|head|leader|chief)\b",
                    re.I)
#: Felt, heard or smelt, so nothing a picture can show.
_UNSEEN = re.compile(r"\b(?:air|breeze|wind|smells?|scents?|fragrance|sounds?|noises?|voices?|silence|echo(?:es)?)\b", re.I)
#: A constant, not the renderer's digest: an approved face must not be redrawn because rendering code changed.
_PORTRAIT_DEPENDENCY = "cast-sheet-1"


def setting_rules(contract: dict) -> list[dict]:
    """One lasting sentence per scene naming what the text says is there, tied to the blocks that say it."""
    rules = []
    for number, scene in enumerate(contract["scenes"]):
        # One bare noun tells the picture nothing about this room.
        things = [t for t in scene["things"]
                  if len(t["words"].split()) <= 8 and not _UNSEEN.search(t["words"]) and len(re.sub(r"^(?:the|a|an) ", "", _plain(t["words"])).split()) > 1]
        if not things:
            continue
        words = list(dict.fromkeys(_plain(t["words"]) for t in things))
        evidence = sorted({t["block"] for t in things})
        rules.append({
            "name": f"room_{number}", "kind": "setting", "setting_scope": "indoor" if scene["indoors"] else "outdoor",
            "first_block": scene["start"], "last_block": scene["end"], "disclosed_from": evidence[-1],
            "evidence_blocks": evidence, "clause": f"The place shows {', '.join(words)}."})
    return rules


def _clan_name(group: str) -> frozenset[str]:
    """The name without its kind: "Salt clan" and "Salt Village" are one people."""
    return frozenset(w for w in _title(group) if not re.fullmatch(rf"(?:{_GROUPS})\w*", w))


def _belongs(card: dict, group: str, faction_at) -> bool:
    """Whether the card's person is of `group`: by a stated clan, else by the clan the title's own chapter is about."""
    stated = [_clan_name(clan) for f in card["facts"] if f["aspect"] in ("member_of", "office")
              if (clan := scene_faction(f["value"]))]
    if stated:
        return _clan_name(group) in stated
    return any(_clan_name(faction_at(e["chapter"])) == _clan_name(group)
               for f in card["facts"] for e in f["evidence"])


def _look(aspect: str, facts: list[dict]) -> str:
    value = _standing(facts)
    if (value and aspect == "hair" and not ("hair" in value and "beard" in value)
            and any(_BOTH.search(e["quote"]) for f in facts for e in f["evidence"])):
        return re.sub(r"\s*\b(?:hair|beard)$", "", value) + " hair and beard"
    if aspect == "eyes" and "eyes" in value:  # "deep black, narrow eyes" left the black to land on anything
        value = ", ".join(part if "eye" in part or len(part.split()) > 2 else f"{part} eyes" for part in value.split(", "))
    nouns = _NOUN.get(aspect)
    return value if not value or not nouns or any(n in value.casefold() for n in nouns) else f"{value} {nouns[0]}"


def _body_gender(store: Store, novel_id: str, entity_id: str, chapter: float, block: int) -> str:
    """The gender written to the body the person has there, read as the renderer reads a body's looks."""
    resolver = StateResolver(store, novel_id)
    position = chapter + block / len(store.get_chapter(novel_id, chapter).blocks)
    cutoff = DiscoursePosition(chapter=int(chapter), offset=block)
    bodies = resolve_member_personas(resolver, SimpleNamespace(entity_id=entity_id, persona_id=None), position, cutoff)
    if len(bodies) != 1:
        return ""
    attrs = resolver.resolve_admissible_attributes(next(iter(bodies)), position=position, knowledge_pos=cutoff)
    return next((a.value for a in attrs if a.key == "gender"), "")


def _with_sex(store: Store, novel_id: str, card: dict, age: str, chapter: float, block: int) -> str:
    """The age with "man" or "woman" on it: a portrait prompt with neither leaves the sex to chance."""
    if re.search(r"\b(?:man|woman|boy|girl|lady)\b", age, re.I):
        return age
    facts = [f for f in card["facts"] if f["aspect"] == "gender"]
    sex = _standing(facts).casefold() if facts else ""
    if not facts and card["entity_id"]:
        sex = _body_gender(store, novel_id, card["entity_id"], chapter, block)
    return f"{age} {_SEX_NOUN.get(sex, '')}".strip()


def group_members(store: Store, novel_id: str, role: str, group: str, cards: list[dict], elsewhere: set[str],
                  chapter: float, block: int) -> list[dict]:
    """People of the novel who hold the role's title in `group` and whose face the novel describes."""
    singular = {re.sub(r"s$", "", w) for w in _title(role) if w.endswith("s")}
    texts: dict[float, str] = {}

    def faction_at(chapter: float) -> str:
        if chapter not in texts:
            texts[chapter] = scene_faction("\n".join(b.text for b in store.get_chapter(novel_id, chapter).blocks))
        return texts[chapter]

    out = []
    for card in cards:
        # A title nobody is named for is still one person with one face.
        titles = [_title(f["value"]) for f in card["facts"] if f["aspect"] == "office"]
        titles += [] if card["entity_id"] else [_title(card["name"])]
        since = min((e["chapter"] for f in card["facts"] if f["aspect"] == "office" and singular & _title(f["value"])
                     for e in f["evidence"] if _NEWLY.search(e["quote"])), default=chapter)
        if (card["kind"] != "person" or card["name"] in elsewhere or not any(singular & t for t in titles)
                or since > chapter or not _belongs(card, group, faction_at)):
            continue
        looks = {a: [f for f in card["facts"] if f["aspect"] == a and f["lasting"]] for a in _FACE}
        if not (looks["hair"] or looks["face"]):
            continue
        used = [f for facts in looks.values() for f in facts]
        out.append({
            "id": re.sub(r"\W+", "-", card["name"].casefold()).strip("-"), "age": _with_sex(store, novel_id, card, _standing(looks["age"]), chapter, block),
            "look": ", ".join(filter(None, (_look(a, looks[a]) for a in _FACE[1:]))),
            "evidence": [f"{e['chapter']:g}:{e['block']}" for f in used for e in f["evidence"]][:8]})
    return sorted(out, key=lambda m: -len(m["evidence"]))[:_MAX_MEMBERS]


def group_garment(contract: dict, role: str, blocks: dict[int, str]) -> str:
    """The clothes the chapter gives a group, in its own words."""
    for scene in contract["scenes"]:
        if role in scene["present_names"]:
            here = {b: t for b, t in blocks.items() if scene["start"] <= b <= scene["end"]}
            # The head word only: a role as an owner would not match the text's longer wording with the clan's name.
            worn = [span.text for row in _matching_groups(role.split()[-1], extract_group_evidence(here)) for span in row.clothing]
            if worn:
                return ", ".join(dict.fromkeys(worn))
    return ""


def group_casts(store: Store, contract: dict, cards: list[dict]) -> dict[str, dict]:
    """Role id -> garment and members, for every unnamed titled group of the chapter that the novel can fill."""
    novel_id, chapter = contract["novel_id"], contract["chapter"]
    blocks = {b.index: b.text for b in store.get_chapter(novel_id, chapter).blocks}
    casts = {}
    for role in contract["anonymous_roles"]:
        scenes = [s for s in contract["scenes"] if role in s["present_names"]]
        # The scene's own words name its clan; a chapter whose scene does not falls back to the whole chapter.
        near = "\n".join(t for s in scenes for b, t in blocks.items() if s["start"] <= b <= s["end"])
        group = scene_faction(near) or scene_faction("\n".join(blocks.values()))
        # Somebody the people of the scene talk about is not among them.
        elsewhere = {name for s in scenes for name in (*s["present_names"], *s["absent_names"])}
        members = group_members(store, novel_id, role, group, cards, elsewhere, chapter,
                                contract["story_start"]) if group else []
        if members:
            casts[f"{novel_id}:anon:reviewed:{role.casefold().replace(' ', '_')}"] = {
                "garment": group_garment(contract, role, blocks), "members": members}
    return casts


_ALIKE = 0.955  # between different people (mostly under 0.95) and one person drawn twice (0.95 to 0.98)


def draw_casts(casts: dict[str, dict], *, novel_id: str, style: str, folder: Path, render, receipt_matches,
               token_counter, limit: int) -> dict[str, dict]:
    """The casts with one portrait per person for the whole novel; who gets no usable face is left out."""
    folder = folder.resolve()
    record = folder / "faces.json"
    faces = json.loads(record.read_text()) if record.is_file() else {}
    # The portrait cache alone is not enough: it redraws when a card gains a detail, and its lookalike screen depends
    # on who else is in the chapter, so an approved face is written down and never asked for again.
    faces = {k: v for k, v in faces.items()
             if (folder / v["path"]).is_file() and hashlib.sha256((folder / v["path"]).read_bytes()).hexdigest() == v["sha256"]}
    jobs = {(novel_id, 0, "cast", m["id"]): portrait_prompt(
                style, PerformerSlot("", "cast", "", 0, "", m["age"], m["look"]), token_counter=token_counter, limit=limit)
            for role in casts.values() for m in role["members"] if m["id"] not in faces}
    if jobs:
        portraits, _ = generate_performer_portraits(jobs, out=folder, rendering_dependency=_PORTRAIT_DEPENDENCY,
                                                    render=render, receipt_matches=receipt_matches, alike=_ALIKE,
                                                    known=[folder / v["path"] for v in faces.values()])
        faces.update({row["identity"]["source_span_id"]: {"path": os.path.relpath(row["path"], folder),
                                                          "sha256": row["sha256"]}
                      for row in portraits.values() if row["status"] == "ready"})
        folder.mkdir(parents=True, exist_ok=True)
        atomic_write(record, json.dumps(faces, ensure_ascii=False, indent=1))
    drawn = {}
    for role_id, role in casts.items():
        members = [dict(m, portrait=str(folder / faces[m["id"]]["path"]), sha256=faces[m["id"]]["sha256"])
                   for m in role["members"] if m["id"] in faces]
        if members:
            drawn[role_id] = dict(role, members=members)
    return drawn


def write_casts(casts: dict[str, dict], contract: dict, source_key: str, folder: Path) -> Path | None:
    """The drawn casts in the form `render/cast_roster.py` reads."""
    path = folder / f"ch{contract['chapter']:g}.cast.json"
    if not casts:
        # A file left from before was made for another reading of the chapter and would stop the render.
        path.unlink(missing_ok=True)
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    roles = {role_id: dict(role, members=[dict(m, portrait=os.path.relpath(m["portrait"], folder.resolve()))
                                          for m in role["members"]])
             for role_id, role in casts.items()}
    path.write_text(json.dumps({"source_key": source_key, "decided_by": f"read by {contract['read_by']}",
                                "roles": roles}, ensure_ascii=False, indent=1))
    return path


def write_setting(contract: dict, source_key: str, folder: Path) -> Path:
    """The chapter's room facts in the form `render/facts.py` reads."""
    path = folder / f"ch{contract['chapter']:g}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"source_key": source_key, "reviewer": f"read by {contract['read_by']}",
                                "single_frame": True, "rules": setting_rules(contract)}, ensure_ascii=False, indent=1))
    return path
