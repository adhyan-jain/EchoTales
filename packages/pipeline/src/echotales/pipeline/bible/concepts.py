"""Small, deterministic and explicitly fictional visual design choices."""

from __future__ import annotations

import hashlib

from echotales.core.design_brief import (
    DesignBrief,
    check_design_against_brief,
    distinctness_report,
)

# Abstract art direction, not invented wardrobe, objects, anatomy, or story facts.
_OPTIONS = (
    {"silhouette": "tall tapered outline", "palette": "blue silver charcoal", "posture": "upright"},
    {"silhouette": "wide angular outline", "palette": "red gold brown", "posture": "grounded"},
    {"silhouette": "rounded compact outline", "palette": "green white grey", "posture": "relaxed"},
    {"silhouette": "long flowing outline", "palette": "purple black pink", "posture": "poised"},
)


def choose_completion(brief: DesignBrief, peers: list[DesignBrief]) -> dict[str, str]:
    """Choose the least overlapping safe candidate from a bounded set."""
    start = int(hashlib.sha256(brief.character_id.encode()).hexdigest(), 16) % len(_OPTIONS)
    choices = []
    for i in range(len(_OPTIONS)):
        option = _OPTIONS[(start + i) % len(_OPTIONS)]
        design = {k: v for k, v in option.items() if k in brief.gaps}
        if check_design_against_brief(brief, design):
            continue
        candidate = DesignBrief(brief.character_id, brief.position, brief.traits, brief.gaps, design)
        choices.append((len(distinctness_report([*peers, candidate])) - len(distinctness_report(peers)), i, design))
    return min(choices, key=lambda x: (x[0], x[1]))[2] if choices else {}
