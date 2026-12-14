"""Semantic dispatch validation for a compiled renderer prompt."""
from __future__ import annotations

from .coverage import protected_coverage


def validate_prompt(prompt: str, protected: dict[str, str]) -> dict[str, bool]:
    if not isinstance(prompt, str) or not prompt.strip():
        raise ValueError('prompt must be a nonempty string')
    return protected_coverage(prompt, protected)
