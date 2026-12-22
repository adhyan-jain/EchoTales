"""The title-holder writer records when the reader learns who holds the office."""

from __future__ import annotations

from echotales.core.enums import BlockType
from echotales.core.models import Block, Chapter, DiscoursePosition, Self
from echotales.core.state import StateResolver
from echotales.core.store import Store
from echotales.pipeline.resolve.title_holders import link_title_holders


def test_backdated_title_holder_is_hidden_until_the_first_supporting_declaration() -> None:
    novel = "flint-abbey"
    holder = "corran"
    texts = {
        3: ["The bells rang at Flint Abbey."],
        20: ["The doors opened.", "Flint Abbey headmaster Abbot Corran greeted the visitors."],
        21: ["Flint Abbey headmaster Abbot Corran welcomed the novices."],
    }
    learned_at = DiscoursePosition(chapter=20, offset=1)
    before_reveal = DiscoursePosition(chapter=3)
    with Store() as store:
        store.add_novel(novel, "Flint Abbey", "flint-abbey.epub", "generic")
        for number, paragraphs in texts.items():
            store.add_chapter(
                Chapter(
                    novel_id=novel,
                    number=number,
                    title=f"Chapter {number}",
                    source_href=f"{number}.html",
                    blocks=[
                        Block(index=i, block_type=BlockType.PROSE, text=text)
                        for i, text in enumerate(paragraphs)
                    ],
                )
            )
        store.add_self(
            Self(
                id=holder, novel_id=novel, canonical_label="Abbot Corran", first_attested_pos=learned_at
            )
        )

        link_title_holders(store, novel)

        (office,) = store.list_offices(novel)
        resolver = StateResolver(store, novel)
        assert resolver.state_of(holder, position=3, knowledge_pos=before_reveal).office_occupancy == []
        assert store.get_office_holders(
            novel, office.id, position=3, knowledge_pos=before_reveal
        ) == []
        assert store.get_office_holders(
            novel, office.id, knowledge_pos=DiscoursePosition(chapter=20)
        ) == []
        (occupancy,) = store.get_office_holders(
            novel, office.id, position=3, knowledge_pos=learned_at
        )
        assert occupancy.holder_self_id == holder
        assert occupancy.valid_from == 1
        assert occupancy.learned_at_pos == learned_at
