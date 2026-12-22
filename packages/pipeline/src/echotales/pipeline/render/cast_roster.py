"""People already cast for a group or an office, so they keep one face and one dress for the whole chapter.

RI ch1's clan elders were dealt new invented faces while the novel describes several of them later (red hair, a long
white beard, an old woman with sharp eyes), and the owner read the result as beggars (2026-12-22: "they dont match
their description that comes in laters"). The roster lives beside the novel's reviewed facts, never in code. Each
person carries the blocks that describe them and who decided the casting: standing in this scene is an inference
whenever the text says only "the elders". Names stay out of every prompt, so a face can be shown before the text
names its owner.
"""

import hashlib
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field


class Person(BaseModel):
    id: str = Field(min_length=1)
    age: str = ""
    look: str = Field(min_length=1)  # face and hair only
    portrait: str
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    evidence: list[str] = Field(min_length=1)  # "chapter:block" positions of the description
    model_config = ConfigDict(extra="forbid")


class Role(BaseModel):
    garment: str = ""  # richer wording of clothing the text gives the whole role
    members: list[Person] = Field(min_length=1)
    model_config = ConfigDict(extra="forbid")


class Roster(BaseModel):
    source_key: str
    decided_by: str = Field(min_length=1)
    roles: dict[str, Role]
    model_config = ConfigDict(extra="forbid")


def load_cast_roster(path: Path, source_key: str) -> tuple[dict[str, Role], str]:
    """Return the roles and one hash over the file and its portraits; a stale or edited roster is an error."""
    if not path.is_file():
        return {}, ""
    raw = path.read_bytes()
    roster = Roster.model_validate_json(raw)
    if roster.source_key != source_key:
        raise ValueError("cast roster was made for another version of this chapter")
    for role in roster.roles.values():
        for person in role.members:
            portrait = (path.parent / person.portrait).resolve()
            if not portrait.is_file() or hashlib.sha256(portrait.read_bytes()).hexdigest() != person.sha256:
                raise ValueError(f"cast roster portrait is missing or changed: {person.id}")
            person.portrait = str(portrait)
    return roster.roles, hashlib.sha256(raw).hexdigest()
