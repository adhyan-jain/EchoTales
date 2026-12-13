"""Balanced clause splitting preserves invented text and balloon constraints."""

import statistics

import pytest
from echotales.pipeline.pages.condense import condense_text


def test_balances_long_clause_and_avoids_function_word_endings() -> None:
    text = "The baker wasted an absurd amount of flour burning dozens of loaves before sunrise"
    pieces = condense_text(text)
    assert [len(piece.split()) for piece in pieces] == [6, 8]
    assert pieces[0].endswith("amount")
    assert " ".join(pieces) == text


def test_single_word_clause_merges_with_full_neighbour() -> None:
    text = "Bright copper kettles sparkle beneath seven painted wooden shelves today, Yes."
    pieces = condense_text(text, target=10, hard_cap=12)
    assert pieces == [text]


def test_single_word_clause_borrows_when_neighbour_is_at_cap() -> None:
    text = "Bright copper kettles sparkle beneath seven painted wooden shelves today, Yes."
    pieces = condense_text(text, target=10, hard_cap=10)
    assert [len(piece.split()) for piece in pieces] == [9, 2]
    assert " ".join(pieces) == text


@pytest.mark.parametrize("target,hard_cap", [(2, 2), (2, 3), (5, 7), (12, 20)])
def test_word_preservation_and_caps_for_varied_lengths(target: int, hard_cap: int) -> None:
    vocabulary = ["the", "baker", "saw", "an", "enormous", "cloud", "of", "purple", "flour", "drifting", "past", "his", "window"]
    for size in range(1, 101):
        words = [vocabulary[index % len(vocabulary)] for index in range(size)]
        pieces = condense_text(" ".join(words), target=target, hard_cap=hard_cap)
        assert " ".join(pieces).split() == words
        assert all(0 < len(piece.split()) <= hard_cap for piece in pieces)
        if size > 1 and not (hard_cap == 2 and size % 2):
            assert all(len(piece.split()) >= 2 for piece in pieces)


def test_default_balloon_median_stays_within_target() -> None:
    words = ["the", "baker", "saw", "an", "enormous", "cloud", "of", "purple", "flour", "drifting", "past", "his", "window"] * 8
    pieces = condense_text(" ".join(words))
    assert statistics.median(len(piece.split()) for piece in pieces) <= 12


def test_balloon_does_not_end_on_like() -> None:
    text = "But why does it still feel like a blunt knife is slicing through my brains"
    parts = condense_text(text)
    assert all(part.split()[-1].lower().strip(".,!?") != "like" for part in parts)
    assert " ".join(parts).split() == text.split()
