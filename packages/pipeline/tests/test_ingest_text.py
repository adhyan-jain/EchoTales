"""Tests for plain-text ingestion (`ingest_text` and `echotales ingest --text`)."""

from __future__ import annotations

import io
import sys
from pathlib import Path

import pytest
from echotales.core.enums import BlockType
from echotales.core.store import Store
from echotales.pipeline.cli import main
from echotales.pipeline.ingest import IngestReport, ingest_text


def _open_mem_store() -> Store:
    return Store(":memory:")


class TestIngestText:
    def test_multi_chapter_split_and_classification(self) -> None:
        sample = (
            "Chapter 1: The Lantern Gate\n"
            "Maren stepped onto the wet flagstones and checked her pocket watch.\n"
            "\n"
            "The bell tower chimed twice across the harbour.\n"
            "\n"
            "Ch. 2 - The Brass Ledger\n"
            "[System Alert: Rank updated]\n"
            "\n"
            "She opened the ledger and traced the faded ink.\n"
            "\n"
            "Author's Note: Thanks for reading this draft.\n"
            "\n"
            "More notes on the next update.\n"
        )
        store = _open_mem_store()
        try:
            report = ingest_text(store, "lantern-gate", "The Lantern Gate", sample)

            assert isinstance(report, IngestReport)
            assert report.novel_id == "lantern-gate"
            assert report.chapters == 2
            assert report.blocks == 6
            assert report.missing_chapters == []
            assert store.chapter_count("lantern-gate") == 2

            novel = store.get_novel("lantern-gate")
            assert novel is not None
            assert novel["title"] == "The Lantern Gate"
            assert novel["adapter"] == "text"

            ch1 = store.get_chapter("lantern-gate", 1.0)
            assert ch1 is not None
            assert ch1.title == "The Lantern Gate"
            assert [b.text for b in ch1.blocks] == [
                "Maren stepped onto the wet flagstones and checked her pocket watch.",
                "The bell tower chimed twice across the harbour.",
            ]
            assert all(b.block_type is BlockType.PROSE for b in ch1.blocks)

            ch2 = store.get_chapter("lantern-gate", 2.0)
            assert ch2 is not None
            assert ch2.title == "The Brass Ledger"
            assert [b.block_type for b in ch2.blocks] == [
                BlockType.SYSTEM_WINDOW,
                BlockType.PROSE,
                BlockType.AUTHOR_NOTE,
                BlockType.TRANSLATOR_NOTE,
            ]
        finally:
            store.close()

    def test_single_chapter_without_headings_defaults_to_one(self) -> None:
        sample = (
            "A cold wind rattled the shutters of the observatory.\n"
            "\n"
            "Tomas adjusted the brass dial and waited for dawn.\n"
        )
        store = _open_mem_store()
        try:
            report = ingest_text(store, "observatory", "Observatory", sample)

            assert report.chapters == 1
            assert report.blocks == 2
            ch = store.get_chapter("observatory", 1.0)
            assert ch is not None
            assert ch.number == 1.0
            assert len(ch.blocks) == 2
            assert ch.blocks[0].index == 0
            assert ch.blocks[1].index == 1
        finally:
            store.close()

    def test_single_chapter_without_headings_honours_explicit_chapter(self) -> None:
        sample = "Rowan folded the map and extinguished the candle."
        store = _open_mem_store()
        try:
            report = ingest_text(
                store, "observatory", "Observatory", sample, chapter=7
            )

            assert report.chapters == 1
            assert store.get_chapter("observatory", 1.0) is None
            ch7 = store.get_chapter("observatory", 7.0)
            assert ch7 is not None
            assert ch7.number == 7.0
            assert ch7.blocks[0].text == sample
        finally:
            store.close()

    def test_reingest_replaces_existing_chapter_without_duplication(self) -> None:
        first = (
            "Chapter 1: Departure\n"
            "Old opening paragraph.\n"
            "\n"
            "Old second paragraph.\n"
        )
        second = "Chapter 1: Departure\nRevised opening paragraph.\n"

        store = _open_mem_store()
        try:
            ingest_text(store, "voyage", "Voyage", first)
            assert store.chapter_count("voyage") == 1

            report = ingest_text(store, "voyage", "Voyage", second)
            assert report.chapters == 1
            assert report.blocks == 1
            assert store.chapter_count("voyage") == 1

            ch1 = store.get_chapter("voyage", 1.0)
            assert ch1 is not None
            assert [b.text for b in ch1.blocks] == ["Revised opening paragraph."]
        finally:
            store.close()


class TestCliIngestText:
    def test_cli_ingest_from_file(self, tmp_path: Path) -> None:
        txt_path = tmp_path / "draft.txt"
        txt_path.write_text(
            "Chapter 1: Harbor Fog\n"
            "Kaelen tied the skiff to the iron ring.\n"
            "\n"
            "No lights answered from the lighthouse.\n",
            encoding="utf-8",
        )
        db_path = tmp_path / "test.db"

        rc = main(
            [
                "--db",
                str(db_path),
                "ingest",
                "--text",
                str(txt_path),
                "--novel",
                "harbor-fog",
                "--title",
                "Harbor Fog",
            ]
        )
        assert rc == 0

        store = Store(db_path)
        try:
            novel = store.get_novel("harbor-fog")
            assert novel is not None
            assert novel["title"] == "Harbor Fog"
            assert novel["source_path"] == str(txt_path)
            ch1 = store.get_chapter("harbor-fog", 1.0)
            assert ch1 is not None
            assert len(ch1.blocks) == 2
        finally:
            store.close()

    def test_cli_ingest_from_stdin(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        db_path = tmp_path / "stdin.db"
        stdin_text = (
            "Sera placed the copper key on the counter.\n"
            "\n"
            "The shopkeeper nodded without looking up.\n"
        )
        monkeypatch.setattr(sys, "stdin", io.StringIO(stdin_text))

        rc = main(
            [
                "--db",
                str(db_path),
                "ingest",
                "--text",
                "-",
                "--novel",
                "copper-key",
                "--chapter",
                "3",
            ]
        )
        assert rc == 0

        store = Store(db_path)
        try:
            novel = store.get_novel("copper-key")
            assert novel is not None
            assert novel["title"] == "copper-key"
            assert novel["source_path"] == "<stdin>"
            ch3 = store.get_chapter("copper-key", 3.0)
            assert ch3 is not None
            assert len(ch3.blocks) == 2
        finally:
            store.close()
