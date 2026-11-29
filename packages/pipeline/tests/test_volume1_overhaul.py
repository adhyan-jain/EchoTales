"""Tests for Murim visual FX, epoch-safe cards, exhaustive location extraction, and incremental volumes."""

from __future__ import annotations

import types
from pathlib import Path
from unittest.mock import patch

from echotales.core.enums import BlockType, Prominence, TargetKind
from echotales.core.models import Block, Chapter, DiscoursePosition, Self
from echotales.core.store import Store
from echotales.pipeline.assets.location import generate_novel_location_plates
from echotales.pipeline.ingest.volumes import add_volume, list_volumes
from echotales.pipeline.knowledge.location_extract import (
    LocationItemOut,
    LocationWindowOut,
    extract_volume_locations,
)
from echotales.pipeline.pages import drama_fx
from echotales.pipeline.pages.storyboard_art import _parse_appearance
from echotales.pipeline.render.drama import drama_spec
from echotales.pipeline.storyboard.schema import CastMember, Layer, Panel, Purpose, Shape, Shot
from PIL import Image


def test_parse_appearance_multiword_keys() -> None:
    parsed = _parse_appearance("hair color black; hair style short; eye color dark; typical attire plum hanfu")
    assert parsed["hair_color"] == "black"
    assert parsed["hair_style"] == "short"
    assert parsed["eye_color"] == "dark"
    assert parsed["typical_attire"] == "plum hanfu"


def test_drama_and_drama_fx_emotion_wiring() -> None:
    p = Panel(
        panel_id="p_dread",
        segment_id="s1",
        layer=Layer.PRESENT,
        purpose=Purpose.REACTION,
        shape=Shape.STANDARD,
        shot=Shot.CLOSE,
        cast=[CastMember(entity_id="fy", name="Fang Yuan")],
        visual="Fang Yuan stares coldly in the dark.",
        emotion="dread",
    )
    spec = drama_spec(p)
    joined = " ".join(spec.drama_sentences).lower()
    assert "cold sweat" in joined
    assert "slate-indigo" in joined

    img = Image.new("RGB", (200, 200), (140, 140, 140))
    out = drama_fx.apply_panel_fx(img, p, seed=42)
    assert out.size == (200, 200)
    assert out.mode == "RGB"


def test_extract_volume_locations_and_generate_plates(tmp_path: Path) -> None:
    db = tmp_path / "test.db"
    store = Store(db)
    store.add_novel("n1", "Test Novel", "book.epub", "calibre")
    store.add_chapter(
        Chapter(
            novel_id="n1",
            number=1.0,
            title="Cave",
            source_href="ch1.html",
            blocks=[
                Block(
                    index=0,
                    block_type=BlockType.PROSE,
                    text="He stepped inside the Flower Wine Monk's secret cave beneath Qing Mao Mountain.",
                ),
            ],
        )
    )
    store.conn.commit()

    fake_out = LocationWindowOut(
        locations=[
            LocationItemOut(
                name="Flower Wine Monk's Secret Cave",
                scale="chamber_or_cave",
                parent_location="Qing Mao Mountain",
                description="Damp stone cavern with glowing lichen and a stone table",
                lighting="dim subterranean glow",
                quote="Flower Wine Monk's secret cave beneath Qing Mao Mountain",
            )
        ]
    )
    fake_client = types.SimpleNamespace(
        model_id="qwen3:8b",
        complete=lambda *a, **kw: types.SimpleNamespace(value=fake_out),
    )

    rep = extract_volume_locations(store, fake_client, "n1", [1.0])
    assert rep.new_locations == 1
    assert rep.accepted == 1

    plates = generate_novel_location_plates(store, "n1", tmp_path / "locs", engine="stub")
    assert len(plates) == 1
    assert Path(plates[0].master_plate_path).exists()
    assert len(store.list_location_plates("n1")) == 1
    assert len(store.list_ref_image_candidates("n1", plates[0].location_id, role="location")) == 1
    store.close()


def test_list_and_add_volume_preserves_existing_entities(tmp_path: Path) -> None:
    db = tmp_path / "vol.db"
    store = Store(db)
    store.add_novel("n1", "Test Novel", "book.epub", "calibre")
    store.add_chapter(
        Chapter(novel_id="n1", number=1.0, title="Ch1", source_href="ch1.html", blocks=[Block(index=0, block_type=BlockType.PROSE, text="Ch1 text")])
    )
    store.add_self(
        Self(
            id="n1:self:hero",
            novel_id="n1",
            canonical_label="Hero",
            first_attested_pos=DiscoursePosition(chapter=1, offset=0.0),
            prominence=Prominence.PRINCIPAL,
            kind=TargetKind.SELF,
        )
    )
    store.conn.commit()

    summary = list_volumes(store, "n1")
    assert summary["chapter_count"] == 1
    assert summary["characters"] == 1

    fake_epub_path = tmp_path / "book.epub"
    fake_epub_path.write_bytes(b"")

    class FakeAdapter:
        def __init__(self, epub, novel_id):
            self.novel_id = novel_id

        def chapters(self, wanted):
            yield Chapter(novel_id=self.novel_id, number=1.0, title="Ch1", source_href="ch1.html", blocks=[Block(index=0, block_type=BlockType.PROSE, text="Ch1 text")])
            yield Chapter(novel_id=self.novel_id, number=200.0, title="Ch200", source_href="ch200.html", blocks=[Block(index=0, block_type=BlockType.PROSE, text="Hero walked into Vol2.")])

    class FakeEpub:
        def __init__(self, p):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return None

    with (
        patch("echotales.pipeline.ingest.volumes.Epub", FakeEpub),
        patch("echotales.pipeline.ingest.volumes.get_adapter", return_value=FakeAdapter),
    ):
        vrep = add_volume(
            store, "n1", "1-200", source_path=fake_epub_path, adapter_name="calibre", run_knowledge=False
        )

    assert vrep.chapters_skipped == [1.0]
    assert vrep.chapters_added == [200.0]
    assert store.get_self("n1:self:hero") is not None
    assert sorted(store.chapter_numbers("n1")) == [1.0, 200.0]
    store.close()
