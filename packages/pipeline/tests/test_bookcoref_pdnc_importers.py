"""Tests for the BookCoref and PDNC importers and round-trip conversions."""

from __future__ import annotations

import json
from pathlib import Path

from echotales.core.enums import AliasType
from echotales.pipeline.eval.bookcoref import (
    classify_mention_type,
    load_bookcoref_record,
    score_bookcoref,
    split_into_chapters,
)
from echotales.pipeline.eval.bookcoref import (
    from_gold_set as bookcoref_from_gold_set,
)
from echotales.pipeline.eval.bookcoref import (
    to_gold_set as bookcoref_to_gold_set,
)
from echotales.pipeline.eval.pdnc import (
    PDNCCharacter,
    PDNCNovel,
    PDNCQuote,
    load_pdnc_novel,
    pdnc_from_gold_set,
    pdnc_to_gold_set,
)


def _synthetic_bookcoref(tmp_path: Path) -> tuple[Path, Path]:
    sentences = [
        ["CHAPTER", "I", "."],
        ["Alice", "met", "her", "sister", "Anna", "."],
        ["The", "young", "lady", "smiled", "at", "Bob", "."],
        ["CHAPTER", "II", "."],
        ["He", "answered", "Alice", "."],
    ]
    # Flat token offsets:
    # 0:CHAPTER 1:I 2:. 3:Alice 4:met 5:her 6:sister 7:Anna 8:.
    # 9:The 10:young 11:lady 12:smiled 13:at 14:Bob 15:.
    # 16:CHAPTER 17:II 18:. 19:He 20:answered 21:Alice 22:.
    gold_rec = {
        "doc_key": "demo_1",
        "gutenberg_key": "1",
        "characters": [
            {"name": "Alice", "mentions": [[3, 3], [5, 5], [9, 11], [21, 21]]},
            {"name": "Anna", "mentions": [[5, 6], [7, 7]]},
            {"name": "Bob", "mentions": [[14, 14], [19, 19]]},
        ],
        "clusters": [
            [[3, 3], [5, 5], [9, 11], [21, 21]],
            [[5, 6], [7, 7]],
            [[14, 14], [19, 19]],
        ],
    }
    sent_rec = {"doc_key": "demo_1", "sentences": sentences}
    gold_path = tmp_path / "test.jsonl"
    sent_path = tmp_path / "sent.jsonl"
    gold_path.write_text(json.dumps(gold_rec) + "\n", encoding="utf-8")
    sent_path.write_text(json.dumps(sent_rec) + "\n", encoding="utf-8")
    return gold_path, sent_path


def test_bookcoref_load_split_and_roundtrip(tmp_path: Path) -> None:
    gold_path, sent_path = _synthetic_bookcoref(tmp_path)
    doc = load_bookcoref_record(gold_path, doc_key="demo_1", sentences_jsonl=sent_path)
    assert doc.doc_key == "demo_1"
    assert len(doc.tokens) == 23
    chapters = split_into_chapters(doc.tokens)
    assert len(chapters) == 2
    assert chapters[0][0] == 1.0
    assert chapters[1][0] == 2.0

    gold, meta = bookcoref_to_gold_set(doc, novel_id="demo")
    assert len(gold.mentions) == 8
    assert all(m.confirmed for m in gold.mentions)

    # Verify span text matches chapter text at recorded offset
    ch_texts = {ch_num: text for ch_num, _tok_start, _tok_end, text, _tok_spans in chapters}
    for m in gold.mentions:
        assert ch_texts[m.chapter][m.offset : m.offset + len(m.surface)] == m.surface

    # Mention-type & alias-type classification
    mtypes = {m.surface: meta[m.key].mention_type for m in gold.mentions}
    assert mtypes["Alice"] == "PROP"
    assert mtypes["her"] == "PRON"
    assert mtypes["He"] == "PRON"
    assert mtypes["The young lady"] == "NOM"
    assert mtypes["her sister"] == "NOM"

    atypes = {m.surface: m.alias_type for m in gold.mentions}
    assert atypes["Alice"] is AliasType.RIGID_NAME
    assert atypes["her sister"] is AliasType.RELATIONAL_DEICTIC
    assert atypes["The young lady"] is AliasType.GENERIC_DESCRIPTOR

    # Round-trip back to BookCoref character clusters
    rebuilt = bookcoref_from_gold_set(gold, chapters)
    by_name = {c["name"]: c["mentions"] for c in rebuilt["characters"]}
    assert by_name["Alice"] == [[3, 3], [5, 5], [9, 11], [21, 21]]
    assert by_name["Anna"] == [[5, 6], [7, 7]]
    assert by_name["Bob"] == [[14, 14], [19, 19]]


def test_bookcoref_gold_against_itself_scores_100(tmp_path: Path) -> None:
    gold_path, sent_path = _synthetic_bookcoref(tmp_path)
    doc = load_bookcoref_record(gold_path, doc_key="demo_1", sentences_jsonl=sent_path)
    gold, meta = bookcoref_to_gold_set(doc, novel_id="demo")
    sys_mentions = [
        (m.chapter, m.offset, m.offset + len(m.surface), m.identity)
        for m in gold.mentions
    ]
    res = score_bookcoref(gold, meta, sys_mentions, mention_types=None, key_restricted=False)
    assert res["CoNLL_F1"] == 100.0
    assert res["LEA_F1"] == 100.0


def test_classify_mention_type_edge_cases() -> None:
    assert classify_mention_type("Mr. Bennet") == "PROP"
    assert classify_mention_type("Lady Catherine de Bourgh") == "PROP"
    assert classify_mention_type("My dear Mr. Darcy") == "PROP"
    assert classify_mention_type("his wife") == "NOM"
    assert classify_mention_type("the young man") == "NOM"
    assert classify_mention_type("she") == "PRON"
    assert classify_mention_type("himself") == "PRON"


def test_pdnc_load_and_roundtrip(tmp_path: Path) -> None:
    d = tmp_path / "DemoNovel"
    d.mkdir()
    text = 'CHAPTER I.\n"Alice," said Bob, "ask her sister."\n'
    (d / "novel_text.txt").write_text(text, encoding="utf-8")
    (d / "character_info.csv").write_text(
        "Character ID,Main Name,Aliases,Gender,Category\n"
        "0,Alice,\"{'Alice', 'Miss A'}\",F,major\n"
        "1,Bob,\"{'Bob'}\",M,major\n"
        "2,Anna,\"{'Anna', 'her sister'}\",F,minor\n",
        encoding="utf-8",
    )
    q1_start = text.index("Alice,")
    q1_end = q1_start + len("Alice,")
    q2_start = text.index("ask her sister.")
    q2_end = q2_start + len("ask her sister.")
    her_sis_start = text.index("her sister")
    her_sis_end = her_sis_start + len("her sister")
    (d / "quotation_info.csv").write_text(
        "quoteID,quoteText,subQuotationList,quoteByteSpans,speaker,addressees,quoteType,"
        "referringExpression,mentionTextsList,mentionSpansList,mentionEntitiesList\n"
        f"Q0,\"Alice, ask her sister.\",\"['Alice,', 'ask her sister.']\","
        f"\"[[{q1_start}, {q1_end}], [{q2_start}, {q2_end}]]\",Bob,\"['Alice']\",Explicit,"
        f"said Bob,\"[['Alice'], ['her sister']]\","
        f"\"[[[{q1_start}, {q1_start + 5}]], [[{her_sis_start}, {her_sis_end}]]]\",\"[[['Alice']], [['Anna']]]\"\n",
        encoding="utf-8",
    )
    novel = load_pdnc_novel(d, name="DemoNovel")
    assert isinstance(novel, PDNCNovel)
    assert len(novel.characters) == 3
    assert isinstance(novel.characters["Alice"], PDNCCharacter)
    assert set(novel.characters["Alice"].aliases) == {"Alice", "Miss A"}
    assert len(novel.quotes) == 1
    assert isinstance(novel.quotes[0], PDNCQuote)
    assert novel.quotes[0].speaker == "Bob"

    gold = pdnc_to_gold_set(novel, novel_id="demo")
    assert len(gold.mentions) == 2
    assert gold.mentions[0].surface == "Alice"
    assert gold.mentions[0].identity == "Alice"
    assert gold.mentions[1].surface == "her sister"
    assert gold.mentions[1].identity == "Anna"

    # Round-trip back to PDNC mention triples
    rt = pdnc_from_gold_set(gold, novel)
    assert len(rt) == 1
    assert rt[0]["quoteID"] == "Q0"
    assert rt[0]["speaker"] == "Bob"
    assert rt[0]["mentions"] == [("Alice", "Alice"), ("her sister", "Anna")]
