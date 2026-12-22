"""Synthetic source-to-Studio and Studio-to-store coverage for faction offices."""

import json

import pytest
from echotales.core.enums import AliasType, BlockType, TargetKind
from echotales.core.models import (
    AliasBinding,
    Block,
    Chapter,
    DiscoursePosition,
    FuzzyInterval,
    OfficeOccupancy,
    Self,
)
from echotales.core.store import Store

from scripts.review.annotation_studio.import_candidates import import_rows
from scripts.review.annotation_studio.server import apply_review, save_workspace_and_export

NOVEL = "invented"


@pytest.fixture
def store():
    with Store() as graph:
        graph.add_novel(NOVEL, "Invented", "invented.epub", "generic")
        for entity_id, name, kind in (
            ("reed", "Reed Guild", TargetKind.ORGANIZATION),
            ("flint", "Flint Abbey", TargetKind.ORGANIZATION),
            ("mira", "Mirabel", TargetKind.SELF),
            ("oren", "Oren", TargetKind.SELF),
        ):
            graph.add_self(
                Self(
                    id=entity_id,
                    novel_id=NOVEL,
                    canonical_label=name,
                    first_attested_pos=DiscoursePosition(chapter=1),
                    kind=kind,
                )
            )
        graph.add_alias_binding(
            NOVEL,
            AliasBinding(
                alias="Mira",
                alias_type=AliasType.RIGID_NAME,
                target_kind=TargetKind.SELF,
                target_id="mira",
                interval=FuzzyInterval.open_ended(1),
                learned_at_pos=DiscoursePosition(chapter=1),
                observer_id="READER",
            ),
        )
        yield graph


def _chapter(store, *texts, number=5):
    chapter = Chapter(
        novel_id=NOVEL,
        number=number,
        title="Arrival",
        source_href="arrival.html",
        blocks=[Block(index=i, block_type=BlockType.PROSE, text=s) for i, s in enumerate(texts)],
    )
    store.add_chapter(chapter)
    return chapter


def test_cli_exports_faction_scoped_candidates_with_exact_spans(store, tmp_path):
    from echotales.pipeline.resolve.office_proposals import main

    chapter = _chapter(
        store,
        "A bell rang.",
        "The Reed Guild’s elders arrived.",
        "The elders of Flint Abbey waited. The Reed Guild elders gathered.",
        "Mira, an elder of Reed Guild, arrived.",
        "Elder Oren of Flint Abbey greeted them.",
        "Elder Lio of Pine Lodge waved.",
    )
    _chapter(store, "The Flint Abbey elders left.", number=6)
    db = tmp_path / "story.db"
    # Commit the fixture before copying so the CLI can open a separate connection.
    store.conn.commit()
    with Store(db) as copy:
        store.conn.backup(copy.conn)
    output = tmp_path / "drafts.jsonl"
    assert (
        main(["--novel", NOVEL, "--db", str(db), "--chapters", "5-5", "--output", str(output)]) == 0
    )
    lines = output.read_text().splitlines()
    rows = [json.loads(line) for line in lines]
    assert [(r["org"], r.get("org_id"), r["holder"], r.get("holder_self_id")) for r in rows] == [
        ("Reed Guild", "reed", "", None),
        ("Flint Abbey", "flint", "", None),
        # The second "Reed Guild elders" in the chapter is the same office card, so it is not repeated.
        ("Reed Guild", "reed", "Mira", "mira"),
        ("Flint Abbey", "flint", "Oren", "oren"),
        ("Pine Lodge", None, "Lio", None),
    ]
    for row, block in zip(rows, [1, 2, 3, 4, 5], strict=True):
        assert row["chapter"] == 5 and row["block_index"] == block
        assert row["learned_at_pos"] == {"chapter": 5, "offset": block}
        assert row["truth_status"] == "machine_candidate" and row["single_holder"] is False
        assert (
            chapter.story_text[row["evidence_start"] : row["evidence_end"]] == row["evidence_quote"]
        )
        for field in ("title", "org", "holder"):
            if row[field]:
                start, end = row[f"{field}_span"]
                assert chapter.blocks[block].text[start:end] == row[field]
    report = import_rows(lines, NOVEL, tmp_path, lambda ch: chapter.story_text)
    assert report["evidence_ok_true"] == 5
    with Store(db) as copy:
        assert copy.list_offices(NOVEL) == []
        assert copy.get_office_occupancies_for_holder("mira") == []


@pytest.mark.parametrize(
    "text",
    [
        "The Reed Guild elders did not arrive.",
        "The steward denied that Mira was an elder of Reed Guild.",
        "Mira, an elder of Reed Guild, would have arrived.",
        "If the elders of Reed Guild arrived, the doors opened.",
        "The elders of Reed Guild and Flint Abbey gathered.",
        "Elder Mira arrived at Reed Guild.",
    ],
)
def test_ambiguous_or_unasserted_office_is_not_proposed(store, text):
    from echotales.pipeline.resolve.office_proposals import propose_offices

    _chapter(store, text)
    assert list(propose_offices(store, NOVEL)) == []


def test_reviewed_studio_export_promotes_once_and_keeps_factions_separate(store, tmp_path):
    from echotales.pipeline.eval.annotation_records import read_candidates
    from echotales.pipeline.resolve.office_promotion import promote_offices
    from echotales.pipeline.resolve.office_proposals import propose_offices

    chapter = _chapter(
        store,
        "A bell rang.",
        "Mira, an elder of Reed Guild, arrived.",
        "Elder Oren of Flint Abbey arrived.",
        "Elder Oren of Reed Guild spoke.",
    )
    lines = [json.dumps(row) for row in propose_offices(store, NOVEL)]
    import_rows(lines, NOVEL, tmp_path, lambda ch: chapter.story_text)
    for row in read_candidates(tmp_path, NOVEL):
        apply_review(
            tmp_path,
            store,
            NOVEL,
            {
                "cand_id": row["cand_id"],
                "action": "approve",
                "reviewer": "Editor",
            },
        )
    export = tmp_path / f"{NOVEL}-offices.jsonl"
    promote_offices(store, NOVEL, export)
    promote_offices(store, NOVEL, export)

    offices = {office.faction_id: office for office in store.list_offices(NOVEL)}
    assert set(offices) == {"reed", "flint"}
    assert all(
        not office.single_holder and office.name_norm == "elder" for office in offices.values()
    )
    reed_holders = store.get_office_holders(NOVEL, offices["reed"].id, position=5)
    assert sorted(tenure.holder_self_id for tenure in reed_holders) == ["mira", "oren"]
    mira = next(tenure for tenure in reed_holders if tenure.holder_self_id == "mira")
    assert mira.valid_from == 5
    assert mira.learned_at_pos == DiscoursePosition(chapter=5, offset=1)
    assert mira.valid_until is None
    (flint,) = store.get_office_holders(NOVEL, offices["flint"].id)
    assert flint.holder_self_id == "oren"


def test_rejected_candidate_never_writes_offices(store, tmp_path):
    from echotales.pipeline.resolve.office_promotion import promote_offices

    path = tmp_path / "offices.jsonl"
    path.write_text(
        json.dumps(
            {
                "status": "rejected_machine",
                "title": "elder",
                "org": "Reed Guild",
                "holder": "Mira",
                "evidence_quote": "Mira, an elder of Reed Guild, arrived.",
                "learned_at_pos": {"chapter": 5, "offset": 1},
            }
        )
        + "\n"
    )
    promote_offices(store, NOVEL, path)
    assert store.list_offices(NOVEL) == []
    assert store.get_office_occupancies_for_holder("mira") == []


def test_correction_promotes_the_reviewed_export_instead_of_the_original_draft(store, tmp_path):
    from echotales.pipeline.eval.annotation_records import read_candidates
    from echotales.pipeline.resolve.office_promotion import promote_offices
    from echotales.pipeline.resolve.office_proposals import propose_offices

    chapter = _chapter(store, "Elder Mira of Flint Abbey delivered Reed Guild's reply.")
    (draft,) = propose_offices(store, NOVEL)
    import_rows([json.dumps(draft)], NOVEL, tmp_path, lambda ch: chapter.story_text)
    (candidate,) = read_candidates(tmp_path, NOVEL)
    apply_review(
        tmp_path,
        store,
        NOVEL,
        {
            "cand_id": candidate["cand_id"],
            "action": "correct",
            "edited": {"org": "Reed Guild", "valid_from": 3},
        },
    )
    promote_offices(store, NOVEL, tmp_path / f"{NOVEL}-candidates.jsonl")
    assert store.list_offices(NOVEL) == []

    promote_offices(store, NOVEL, tmp_path / f"{NOVEL}-offices.jsonl")
    (office,) = store.list_offices(NOVEL)
    (tenure,) = store.get_office_holders(NOVEL, office.id)
    assert office.faction_id == "reed"
    assert tenure.valid_from == 3 and tenure.learned_at_pos == DiscoursePosition(chapter=5)


def test_independent_review_closes_only_an_evidenced_predecessor_it_promoted(store, tmp_path):
    from echotales.pipeline.resolve.office_promotion import promote_offices

    first = "Mira was provost of Reed Guild for three years."
    succession = "Oren succeeded Mira as provost of Reed Guild."
    _chapter(store, "A bell rang.", first)
    _chapter(store, succession, number=6)
    base = {"title": "Provost", "org": "Reed Guild", "status": "human_independent"}
    original = {**base, "id": "old", "holder": "Mira", "valid_from": 2, "evidence_quote": first}
    successor = {**base, "id": "new", "holder": "Oren", "evidence_quote": succession}
    path = tmp_path / f"{NOVEL}-offices.jsonl"
    save_workspace_and_export(tmp_path, store, NOVEL, {"offices": [original, successor]})
    promote_offices(store, NOVEL, path)
    (office,) = store.list_offices(NOVEL)
    original_tenure, new_tenure = store.get_office_holders(NOVEL, office.id)
    assert office.single_holder and original_tenure.valid_until is None
    assert original_tenure.valid_from == 2
    assert original_tenure.learned_at_pos == DiscoursePosition(chapter=5, offset=1)
    assert new_tenure.valid_from == 6
    external_tenure = OfficeOccupancy(
        id="external",
        novel_id=NOVEL,
        office_id=office.id,
        holder_self_id="mira",
        valid_from=1,
    )
    store.add_office_occupancy(external_tenure)

    save_workspace_and_export(
        tmp_path, store, NOVEL, {"offices": [original, {**successor, "succeeds": "Mira"}]}
    )
    promote_offices(store, NOVEL, path)
    promote_offices(store, NOVEL, path)
    external, former, current = store.get_office_holders(NOVEL, office.id)
    assert external == external_tenure
    assert former.valid_until == 6 and current == new_tenure


def test_quoted_vocative_and_bare_kind_rules(store):
    # RI ch1-20: the only proposal was a vocative inside speech ("Sir elder"), and "the clan's elders" was
    # missed because "the clan" is a bare kind. Invented text below.
    from echotales.pipeline.resolve.office_proposals import propose_offices

    _chapter(
        store,
        "The head of the Ashford clan knelt at the altar.",
        "Behind him knelt the clan’s elders in saffron garments.",
        "He said, “Sir elder, you are mistaken.”",
        "The clan’s elders bowed again.",
        number=7,
    )
    rows = list(propose_offices(store, NOVEL, [7]))
    assert [(r["title"], r["org"], r["block_index"]) for r in rows] == [("elders", "Ashford clan", 1)]
