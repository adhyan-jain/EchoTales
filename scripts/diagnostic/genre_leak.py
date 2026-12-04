"""K3 prep: out-of-genre leak metric at text level (prompts) and image level (VLM yes/no questions).

Why: a prompt that names a term the world forbids (a katana in a gaslit city) is a leak the renderer will draw.
The leak list comes only from a GenreProfile (K1), never from this module. Every rate carries its denominator and
0 prompts is reported FAIL, not 0%. A negated mention ("no smartphone") is counted apart, because a prompt that
states what to avoid is not itself a leak, but it is still a prompt-side risk worth reporting.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

from scripts.diagnostic.genre_profile import GenreProfile

_NEG = re.compile(r"\b(?:no|not|never|without|zero|avoid|avoiding|nor)\b(?:\W+\w+){0,3}?\W*$", re.I)


def _terms(profile_or_terms: GenreProfile | Iterable[str]) -> list[str]:
    if isinstance(profile_or_terms, GenreProfile):
        return [t.term for t in profile_or_terms.leak_list]
    return [t for t in profile_or_terms if t.strip()]


def _pattern(term: str) -> re.Pattern[str]:
    # plural and hyphen/space variants, word-bounded so "pistol" does not hit "pistols'" inside other words wrongly
    words = [re.escape(w) for w in re.split(r"[\s\-]+", term.strip()) if w]
    return re.compile(r"\b" + r"[\s\-]+".join(words) + r"(?:s|es)?\b", re.I)


@dataclass
class LeakReport:
    hits: dict[str, int] = field(default_factory=dict)  # affirmative mentions
    negated: dict[str, int] = field(default_factory=dict)  # "no X" style mentions

    @property
    def count(self) -> int:
        return sum(self.hits.values())

    @property
    def leaked(self) -> bool:
        return self.count > 0


def count_leaks(prompt: str, profile_or_terms: GenreProfile | Iterable[str]) -> LeakReport:
    rep = LeakReport()
    for term in _terms(profile_or_terms):
        for m in _pattern(term).finditer(prompt):
            bucket = (
                rep.negated if _NEG.search(prompt[max(0, m.start() - 40) : m.start()]) else rep.hits
            )
            bucket[term] = bucket.get(term, 0) + 1
    return rep


def aggregate_text(prompts: Sequence[str], profile_or_terms: GenreProfile | Iterable[str]) -> dict:
    reps = [count_leaks(p, profile_or_terms) for p in prompts]
    n = len(prompts)
    leaked = sum(r.leaked for r in reps)
    return {
        "denominator_prompts": n,
        "prompts_with_leak": leaked,
        "leak_rate": (leaked / n) if n else None,
        "total_hits": sum(r.count for r in reps),
        "negated_mentions": sum(sum(r.negated.values()) for r in reps),
        "status": "FAIL (0/0)" if n == 0 else ("PASS" if leaked == 0 else "LEAK"),
    }


def vlm_questions(profile: GenreProfile) -> list[dict]:
    """One yes/no question per leak term. The expected answer for a clean image is always `no`."""
    out = []
    for lt in profile.leak_list:
        out.append(
            {
                "term": lt.term,
                "question": (
                    f"Does this image show or clearly imply a {lt.term}? Answer with exactly one word, yes or no."
                ),
                "context": lt.reason,
                "expected_clean": "no",
            }
        )
    return out


def parse_yes_no(answer: str) -> bool | None:
    """True for yes, False for no, None when the answer is neither (counted as unparsed, never as clean)."""
    w = re.match(r"\W*(yes|no)\b", answer.strip(), re.I)
    return None if not w else w.group(1).lower() == "yes"


def aggregate_images(answers: dict[str, dict[str, str]]) -> dict:
    """answers[image_id][term] = raw VLM reply. An image leaks if any term is answered yes."""
    n = len(answers)
    leaked, unparsed = 0, 0
    per_term: dict[str, int] = {}
    for per in answers.values():
        hit = False
        for term, raw in per.items():
            v = parse_yes_no(raw)
            if v is None:
                unparsed += 1
            elif v:
                hit = True
                per_term[term] = per_term.get(term, 0) + 1
        leaked += hit
    return {
        "denominator_images": n,
        "images_with_leak": leaked,
        "leak_rate": (leaked / n) if n else None,
        "unparsed_answers": unparsed,
        "per_term": per_term,
        "status": "FAIL (0/0)"
        if n == 0
        else ("PASS" if leaked == 0 and unparsed == 0 else "LEAK" if leaked else "UNPARSED"),
    }
