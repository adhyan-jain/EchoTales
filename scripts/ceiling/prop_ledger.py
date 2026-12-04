"""Prop ledger: when the viewpoint first perceives a prop, and the most the text lets a character do with it.

Why: the m15 LotM chapter drew the crimson moon in every panel (the text reveals it at block 26 after he "looked up
bit by bit") and drew Klein aiming a revolver he only ever looks at (the gun is a mystery clue, so a brandished gun
changes what the scene means). Both come from the planner seeing the whole scene at once. The ledger is built from
the chapter prose with no model call, so it is deterministic and unit-testable.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

#: weakest to strongest; a pose may not exceed the ledger's max for that prop.
INTERACTION_ORDER = ("present", "looked_at", "touched", "held", "used")
_RANK = {k: i for i, k in enumerate(INTERACTION_ORDER)}

_VERBS = {
    "used": r"fired|shot|wrote|writing|wielded|swung|swinging|drank|used|using|pulled the trigger|cocked",
    "held": r"held|holding|gripped|gripping|grasped|clutched|clutching|picked up|grabbed|aimed|aiming|pointed|pointing|raised|lifted|carried|carrying|wielding",
    "touched": r"touched|touching|brushed|stroked|rubbed|pressed|ran (?:his|her|their) fingers|reached",
    "looked_at": r"looked|looking|stared|staring|glanced|saw|noticed|gazed|gazing|watched|eyed|spotted|discovered",
}
_VERB_RE = {lvl: re.compile(rf"\b(?:{pat})\b", re.I) for lvl, pat in _VERBS.items()}
_NEGATION_RE = re.compile(r"\b(?:not|never|no|n't|nor|without|couldn't|wouldn't)\b", re.I)
_SENT_RE = re.compile(r"(?<=[.!?])\s+")
_PERCEIVE_RE = re.compile(r"\b(?:open(?:ed)? (?:his |her |their )?eyes|his vision|all he could see|came into view)\b", re.I)
_DARK_CUE_RE = re.compile(r"\b(?:darkness|dream|asleep|stupor|unconscious|eyes (?:closed|shut))\b", re.I)


#: A character's own body parts are always in frame; hiding "hand" before the line that names it would erase hands.
_BODY = frozenset(["hand", "hands", "head", "face", "eyes", "arm", "arms", "finger", "fingers", "body", "legs", "foot", "feet", "hair", "back", "neck", "chest"])


@dataclass(frozen=True)
class PropEntry:
    name: str
    head: str
    first_block: int
    max_interaction: str
    evidence: str


def head_noun(name: str) -> str:
    """Last long word of a prop name ("brass revolver" -> "revolver"); "" when none qualifies."""
    words = re.findall(r"[a-z]{4,}", name.lower())
    return words[-1] if words else ""


def build_prop_ledger(names: list[str], lines: list[str], *, skip: frozenset[int] = frozenset()) -> dict[str, PropEntry]:
    """One entry per prop that the prose names; props the prose never names are left out (nothing to hide or cap).

    `skip` is the block indexes to ignore (translator notes), so a footnote cannot count as a first sighting.
    """
    ledger: dict[str, PropEntry] = {}
    for name in names:
        head = head_noun(name)
        if not head or head in ledger or head in _BODY:
            continue
        word = re.compile(rf"\b{re.escape(head)}(?:s|light)?\b", re.I)
        first: int | None = None
        level, evidence = "present", ""
        for i, line in enumerate(lines):
            if i in skip or not word.search(line):
                continue
            if first is None:
                first = i
            for sent in _SENT_RE.split(line):
                m = word.search(sent)
                if not m:
                    continue
                before = sent[: m.start()]
                for lvl in ("used", "held", "touched", "looked_at"):
                    vm = _VERB_RE[lvl].search(before)
                    # a verb must sit shortly before the prop and not be negated ("never held it": the negation comes first)
                    if vm and len(before[vm.end():].split()) <= 8 and not _NEGATION_RE.search(before[max(0, vm.start() - 14):]):
                        if _RANK[lvl] > _RANK[level]:
                            level, evidence = lvl, sent.strip()[:160]
                        break
        if first is not None:
            ledger[head] = PropEntry(name=name, head=head, first_block=first, max_interaction=level, evidence=evidence)
    return ledger


def hidden_at(ledger: dict[str, PropEntry], block: int) -> list[PropEntry]:
    """Props the viewpoint has not perceived by `block`."""
    return [e for e in ledger.values() if e.first_block > block]


def first_perception_block(lines: list[str]) -> int | None:
    """Block where eyes open / vision starts, but only when the text before it is dark or dreamlike.

    Everything earlier is felt, not seen, so it is staged as darkness; a chapter that simply starts with a
    description returns None and nothing is darkened.
    """
    for i, line in enumerate(lines):
        if _PERCEIVE_RE.search(line):
            return i if any(_DARK_CUE_RE.search(x) for x in lines[:i]) else None
    return None


def strip_hidden(text: str, heads: list[str]) -> str:
    """Remove clauses naming a not-yet-perceived prop; "crimson moonlight" becomes "crimson light"."""
    if not heads:
        return text
    for h in heads:
        text = re.sub(rf"\b{re.escape(h)}light\b", "light", text, flags=re.I)
    pat = re.compile(rf"\b(?:{'|'.join(re.escape(h) for h in heads)})s?\b", re.I)
    kept = [c for c in re.split(r"(?<=[,;.])\s*", text) if c.strip() and not pat.search(c)]
    return re.sub(r"\s{2,}", " ", " ".join(kept)).strip()


def cap_pose(text: str, ledger: dict[str, PropEntry]) -> str:
    """Replace a clause that has a character doing more with a prop than the text allows."""
    out = []
    for clause in re.split(r"(?<=[,;])\s*", text):
        replaced = clause
        for e in ledger.values():
            if not re.search(rf"\b{re.escape(e.head)}s?\b", clause, re.I):
                continue
            cap = _RANK[e.max_interaction]
            if any(_RANK[lvl] > cap and _VERB_RE[lvl].search(clause) for lvl in ("used", "held", "touched")):
                replaced = f"the {e.name} resting in view"
                break
        out.append(replaced)
    return " ".join(c for c in out if c)
