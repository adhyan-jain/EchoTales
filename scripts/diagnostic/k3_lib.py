"""K3 pure helpers (no GPU, no LLM): source-text normalisation, genre registry, profile to style lead, leak attribution.

Why a separate module: the render/LLM driver (part_k3.py) cannot be unit tested, so everything that decides a number
(which source a leak came from, how a pass rate is counted, what a profile turns into) lives here. Nothing in this
file names a genre's vocabulary: leak terms and styles come from the induced GenreProfile only.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from scripts.diagnostic.genre_profile import GenreProfile

# Registry of the K2 genres by split. `held_out` ones are only opened by `part_k3 final`.
GENRES: dict[str, dict] = {
    "pnp": {"title": "Pride and Prejudice", "gold": "pride_prejudice_s1.json", "held_out": False},
    "sherlock": {"title": "Sherlock Holmes", "gold": "sherlock_s1.json", "held_out": False},
    "alice": {"title": "Alice in Wonderland", "gold": "alice_s1.json", "held_out": False},
    "dracula": {"title": "Dracula", "gold": "dracula_s1.json", "held_out": True},
    "wotw": {"title": "War of the Worlds", "gold": "wotw_s1.json", "held_out": True},
}

_QUOTE_MAP = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"'})


def normalize_source(text: str) -> str:
    """ASCII quotes and no Gutenberg illustration blocks, so a quote the model types matches the excerpt verbatim.

    Why: genre_profile._norm folds right single and double curly quotes but not the left single one, so a quote
    copied across a curly apostrophe pair would fail the verbatim check for a reason that is not fabrication.
    """
    text = re.sub(r"\[Illustration[^\]]*\]", "", text, flags=re.S)
    text = text.translate(_QUOTE_MAP).replace("_", "")
    text = re.sub(r"[ \t]+\n", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def join_paragraph_lines(text: str) -> str:
    """Gutenberg hard-wraps at ~70 columns; the profile prompt wants paragraphs, so single newlines become spaces."""
    paras = [re.sub(r"\s*\n\s*", " ", p).strip() for p in re.split(r"\n\s*\n", text)]
    return "\n\n".join(p for p in paras if p)


def style_lead_from_profile(p: GenreProfile) -> str:
    """The compiler's `WorldBible.style_lead` for a profile: four visual claims, nothing else, nothing hardcoded.

    Why these four: `format_convention` describes the page layout (strip vs page), not what one frame looks like, so
    it stays out of a single-image prompt.
    """
    vs = p.visual_style
    parts = [vs.line_weight.value, vs.shading.value, vs.palette.value, vs.lighting_mood.value]
    return " ".join(s.strip().rstrip(".") + "." for s in parts if s.strip())


def leak_terms(p: GenreProfile) -> tuple[str, ...]:
    return tuple(dict.fromkeys(t.term.strip().lower() for t in p.leak_list if t.term.strip()))


def _contains(hay: str, term: str) -> bool:
    words = [re.escape(w) for w in re.split(r"[\s\-]+", term.strip()) if w]
    return (
        bool(words)
        and re.search(r"\b" + r"[\s\-]+".join(words) + r"(?:s|es)?\b", hay, re.I) is not None
    )


def attribute_leak(term: str, parts: Mapping[str, str]) -> list[str]:
    """Names of every labelled prompt part (profile style lead, compiler constant, planner field...) that holds `term`.

    An empty list for a term seen in the image means the prompt never said it: a renderer prior, not a prompt leak.
    """
    return [name for name, text in parts.items() if _contains(text, term)]


def constants_in_prompt(
    prompt: str, constants: Mapping[str, str], min_words: int = 3
) -> dict[str, list[str]]:
    """Which hardcoded compiler constants reach a prompt, as the comma/period clauses of each constant found verbatim.

    Why clause level: the compiler rewrites and recombines, so whole-string equality would miss a constant that
    arrives as three of its four clauses. Clauses shorter than `min_words` are ignored as too generic to attribute.
    """
    hits: dict[str, list[str]] = {}
    low = prompt.lower()
    for name, text in constants.items():
        for clause in re.split(r"[,.;]", text):
            c = " ".join(clause.split())
            if len(c.split()) >= min_words and c.lower() in low:
                hits.setdefault(name, []).append(c)
    return hits


@dataclass(frozen=True)
class Rate:
    num: int
    den: int

    @property
    def text(self) -> str:
        return (
            "FAIL (0/0)"
            if self.den == 0
            else f"{self.num}/{self.den} ({round(100 * self.num / self.den)}%)"
        )


CHECKS = ("cast", "setting", "attire", "must_not_show", "leak", "style")


def pass_rates(judgments: Iterable[Mapping[str, object]]) -> dict[str, Rate]:
    """Per-check and overall pass counts. A check value of None means not applicable and is left out of its denominator.

    Overall passes only when every applicable check passed; an image with no applicable check is not counted
    (0 applicable images reports FAIL (0/0), never 100%).
    """
    num = {c: 0 for c in CHECKS}
    den = {c: 0 for c in CHECKS}
    all_n = all_d = 0
    for j in judgments:
        vals = [j.get(c) for c in CHECKS if j.get(c) is not None]
        for c in CHECKS:
            v = j.get(c)
            if v is None:
                continue
            den[c] += 1
            num[c] += bool(v)
        if vals:
            all_d += 1
            all_n += all(bool(v) for v in vals)
    out = {c: Rate(num[c], den[c]) for c in CHECKS}
    out["overall"] = Rate(all_n, all_d)
    return out


def validate_shot_meta(
    shots: Sequence[Mapping[str, object]], gold_ids: Iterable[str], n: int = 6
) -> list[str]:
    """Storyboard sanity: exactly n shots, every cast id is a gold participant or group, expected_people is an int >= -1."""
    errs: list[str] = []
    ids = set(gold_ids)
    if len(shots) != n:
        errs.append(f"expected {n} shots, got {len(shots)}")
    for i, s in enumerate(shots):
        ep = s.get("expected_people")
        if not isinstance(ep, int) or isinstance(ep, bool) or ep < -1:
            errs.append(f"shot {i}: expected_people must be an int >= -1 (-1 = crowd), got {ep!r}")
        cast = s.get("cast")
        if not isinstance(cast, list):
            errs.append(f"shot {i}: cast must be a list of gold entity ids")
            continue
        bad = [c for c in cast if str(c) not in ids]
        if bad:
            errs.append(f"shot {i}: cast ids not in gold: {bad}")
    return errs
