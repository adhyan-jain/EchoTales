"""Synthetic tests for porting the genre-neutral v3 world style lead, tech negatives,
STYLE_ANCHOR-first ordering, and ri_reviewed_render CLI options (Finish 15)."""

from __future__ import annotations

import ast
import hashlib
import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest
from echotales.pipeline import adaptation
from echotales.pipeline.adaptation import adapt_board
from echotales.pipeline.bible import design, references
from echotales.pipeline.render.engine import render_batch
from echotales.pipeline.runtime import admission, model_lock
from echotales.pipeline.storyboard.schema import (
    Layer,
    Panel,
    Purpose,
    Segment,
    Shot,
    Storyboard,
)


def _synthetic_board() -> Storyboard:
    return Storyboard(
        novel_id="synthetic-v3",
        chapter=1,
        segments=[
            Segment(
                segment_id="s1",
                chapter=1,
                block_from=0,
                block_to=2,
                layer=Layer.PRESENT,
                place="wooden harbor hall",
            )
        ],
        panels=[
            Panel(
                panel_id="p1",
                segment_id="s1",
                layer=Layer.PRESENT,
                purpose=Purpose.BEAT,
                shot=Shot.MEDIUM,
                visual="Mira waits beside the table",
                source_blocks=[1],
            )
        ],
    )


def test_v3_world_style_lead_and_negatives_pre_industrial():
    from echotales.pipeline.bible.world_style import (
        NEUTRAL_STYLE_ANCHOR,
        V3_DETAIL_TAIL,
        build_tech_negative_prompt,
        build_world_style_lead,
        derive_novel_style_anchor,
    )

    ws = {
        "tech_level": "pre_industrial",
        "real_world_analogue": "medieval harbor town",
        "palette": "warm tallow amber and charcoal",
        "architecture": [{"value": "timber-framed stone wharf"}],
        "dress": [{"value": "coarse linen tunic"}],
        "everyday_objects": [{"value": "clay oil lamp"}],
        "absent_things": ["neon billboard"],
    }

    lead = derive_novel_style_anchor(ws)
    assert lead != NEUTRAL_STYLE_ANCHOR
    assert lead == build_world_style_lead(ws)
    assert lead.startswith(V3_DETAIL_TAIL)
    assert "warm tallow amber and charcoal" in lead
    assert "medieval harbor town" in lead
    assert "timber-framed stone wharf" in lead
    assert "coarse linen tunic" in lead
    # Rule C: do not print "pre-industrial" into the positive prompt.
    assert "pre-industrial" not in lead.lower()
    assert "pre_industrial" not in lead.lower()

    neg = build_tech_negative_prompt(ws)
    for term in ("steam engine", "electric light", "smartphone", "hologram", "clockwork gears", "neon billboard"):
        assert term in neg

    ws_clockwork = {**ws, "everyday_objects": [{"value": "brass clockwork astrolabe"}]}
    neg_cw = build_tech_negative_prompt(ws_clockwork)
    assert "clockwork gears" not in neg_cw
    assert "smartphone" in neg_cw


def test_v3_world_style_lead_and_negatives_modern_digital():
    from echotales.pipeline.bible.world_style import (
        build_tech_negative_prompt,
        derive_novel_style_anchor,
        scene_style,
    )

    modern_ws = {
        "medium": "clean cel-shaded digital comic art",
        "tech_level": "modern_digital",
        "era": "contemporary 2020s city",
        "palette": "cool fluorescent teal and asphalt grey",
        "architecture": ["concrete subway station", "glass office tower"],
        "dress": ["denim jacket and sneakers"],
        "everyday_objects": ["smartphone", "subway turnstile"],
        "transport": ["commuter train"],
        "setting": "tiled concourse, bright fluorescent tubes",
    }

    lead = derive_novel_style_anchor(modern_ws)
    assert lead.startswith("clean cel-shaded digital comic art")
    assert "cool fluorescent teal and asphalt grey" in lead
    assert "contemporary 2020s city" in lead
    assert "modern digital" in lead
    assert "concrete subway station" in lead
    assert "denim jacket and sneakers" in lead
    for forbidden in ("xianxia", "cultivation", "guofeng", "hanfu", "korean", "dark-fantasy", "crimson-and-ink"):
        assert forbidden not in lead.lower()

    neg = build_tech_negative_prompt(modern_ws)
    neg_terms = {t.strip() for t in neg.split(",")}
    for allowed_modern in ("smartphone", "car", "automobile", "electric light", "fluorescent tube", "skyscraper", "computer"):
        assert allowed_modern not in neg_terms
    for future_term in ("hologram", "spaceship", "hovercar", "laser weapon"):
        assert future_term in neg_terms

    seg = Segment(segment_id="s", chapter=1, block_from=0, block_to=1, layer=Layer.PRESENT, place="subway station")
    panel = Panel(panel_id="p", segment_id="s", layer=Layer.PRESENT, purpose=Purpose.BEAT, visual="Commuter checks phone", source_blocks=[0])
    style = scene_style(seg, panel, extracted_facts=modern_ws)
    # Ticket 18 spec §3: scene_style separates global dress out of the lead so attire
    # and ambiguous accessories are scoped per eligible actor instead of leaking globally.
    assert style["lead"] == lead.replace("concrete subway station, ", "").replace(", denim jacket and sneakers", "")
    assert style["wardrobe_defaults"] == ["denim jacket"]
    assert style["accessory_defaults"] == ["sneakers"]
    assert style["negative"] == neg


def test_world_style_empty_facts_and_no_scripts_import_or_genre_words():
    from echotales.pipeline.bible import world_style as ws_mod
    from echotales.pipeline.bible.world_style import (
        NEUTRAL_STYLE_ANCHOR,
        V3_DETAIL_TAIL,
        build_tech_negative_prompt,
        scene_style,
    )

    assert build_tech_negative_prompt(None) == ""
    assert build_tech_negative_prompt({}) == ""
    assert build_tech_negative_prompt({"palette": "slate grey"}) == ""

    seg = Segment(segment_id="s", chapter=1, block_from=0, block_to=0, layer=Layer.PRESENT, place="room")
    panel = Panel(panel_id="p", segment_id="s", layer=Layer.PRESENT, purpose=Purpose.BEAT, source_blocks=[0])
    style = scene_style(seg, panel)
    assert style["lead"] == NEUTRAL_STYLE_ANCHOR
    assert style["negative"] == ""

    src_path = Path(ws_mod.__file__)
    tree = ast.parse(src_path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert not alias.name.startswith("scripts")
        elif isinstance(node, ast.ImportFrom):
            assert not (node.module or "").startswith("scripts")

    forbidden = ("xianxia", "cultivation", "guofeng", "hanfu", "gu master", "fang yuan", "qing mao", "korean", "dark-fantasy")
    combined = " ".join([NEUTRAL_STYLE_ANCHOR, V3_DETAIL_TAIL]).lower()
    for term in forbidden:
        assert term not in combined


def test_adaptation_puts_world_lead_first_and_threads_negative_prompt_zimage(tmp_path, monkeypatch):
    from echotales.pipeline import review_gate

    board = _synthetic_board()
    world_lead = "painterly webtoon artwork, cool slate palette, 2020s concrete subway station (modern digital)"
    world_neg = "hologram, laser weapon, spaceship"
    info = {
        "references": [],
        "reference_hashes": {},
        "provenance": [],
        "design_clauses": {},
        "rejected": [],
        "world_style": {
            "lead": world_lead,
            "negative": world_neg,
            "scope": "indoor",
            "setting": "",
            "wardrobe": "",
            "props": [],
        },
    }
    monkeypatch.setattr(design, "build_design_plan", lambda *a, **k: {"panels": {"p1": info}, "concepts": []})
    monkeypatch.setattr(references, "load_manifests", lambda *a: [])
    monkeypatch.setattr(adaptation, "verify_source", lambda *a: "source")
    monkeypatch.setattr(review_gate, "staleness_reason", lambda *a: None)
    monkeypatch.setattr(review_gate, "unlocked_reason", lambda *a: None)
    monkeypatch.setattr(model_lock, "require_model_lock", lambda *a: None)
    monkeypatch.setattr(admission, "verify_models", lambda: {"models": {"z-image-turbo": {"ok": True}}})
    monkeypatch.setattr(adaptation, "_zimage_token_counter", lambda *a: lambda text: len(text.split()))
    monkeypatch.setattr(adaptation, "_run_factual_visual_audit", lambda _items: {"status": "skipped", "reason": "test"})
    monkeypatch.setattr(adaptation, "_embed", lambda _paths: ([], None, "missing"))

    requests_seen = []

    def fake_render(requests, backend):
        requests_seen.extend(requests)
        receipts = render_batch(requests, backend="stub")
        from echotales.pipeline.render.engine import renderer_spec

        for receipt in receipts:
            receipt["renderer"] = renderer_spec(backend)
        return receipts, None

    monkeypatch.setattr(adaptation, "_render", fake_render)

    adapt_board(
        board,
        data_root=tmp_path,
        store=SimpleNamespace(path=tmp_path / "stub.db"),
        source_metadata={"source_key": "source"},
        backend="zimage",
        quality="high",
        fmt="comic",
        corrections_path=tmp_path / "corrections.jsonl",
    )

    assert len(requests_seen) == 1
    req = requests_seen[0]
    assert req["prompt"].startswith(world_lead), f"Expected prompt to start with style lead, got: {req['prompt']!r}"
    assert req["negative_prompt"] == world_neg


def test_render_batch_forwards_negative_prompt_to_zimage_worker(tmp_path, monkeypatch):
    from echotales.pipeline import workers_zimage
    from echotales.pipeline.render import engine
    from echotales.pipeline.workers_contract import ImageWorkerResponse, _generate_solid_png_b64

    captured = []

    class FakeZImageWorker:
        def __init__(self):
            self.stats = [{"load_encode_s": 0.1, "load_pipe_s": 0.1}]

        def generate_many(self, requests):
            captured.extend(requests)
            b64 = _generate_solid_png_b64(requests[0].width, requests[0].height)
            return [ImageWorkerResponse(image_b64=b64, seed=requests[0].seed, duration_s=0.1)]

        def close(self):
            pass

    monkeypatch.setattr(model_lock, "require_model_lock", lambda *a: None)
    monkeypatch.setattr(workers_zimage, "LocalZImageWorker", FakeZImageWorker)

    out_png = tmp_path / "panel.png"
    engine.render_batch(
        [
            {
                "panel_id": "p1",
                "prompt": "clean art, medium shot",
                "negative_prompt": "hologram, spaceship",
                "protected": {},
                "output_path": str(out_png),
                "width": 512,
                "height": 512,
                "seed": 7,
                "references": [],
                "anchor": False,
            }
        ],
        backend="zimage",
    )

    assert len(captured) == 1
    assert captured[0].negative_prompt == "hologram, spaceship"
    assert hashlib.sha256(out_png.read_bytes()).hexdigest()


def test_adaptation_out_suffix_and_ri_reviewed_render_cli(tmp_path, monkeypatch):
    board = _synthetic_board()
    result = adapt_board(board, data_root=tmp_path, backend="stub", quality="preview", fmt="comic", out_suffix="v3-recipe")
    assert Path(result["out_dir"]).name == "v1_v3-recipe"

    resumed = adapt_board(board, data_root=tmp_path, backend="stub", quality="preview", fmt="comic", resume=True, out_suffix="v3-recipe")
    assert resumed["out_dir"] == result["out_dir"]

    with pytest.raises(ValueError, match="out_suffix"):
        adapt_board(board, data_root=tmp_path, backend="stub", quality="preview", fmt="comic", out_suffix="../escape")

    script_path = Path(__file__).resolve().parents[3] / "scripts" / "eval" / "ri_reviewed_render.py"
    monkeypatch.syspath_prepend(str(script_path.parent))
    spec = importlib.util.spec_from_file_location("ri_reviewed_render_test", script_path)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)

    parser = mod.build_parser()
    defaults = parser.parse_args([])
    assert defaults.backend == "zimage"
    assert defaults.quality == "high"
    assert defaults.out_suffix == ""

    custom = parser.parse_args(["--backend", "klein", "--quality", "preview", "--out-suffix", "smoke"])
    assert custom.backend == "klein"
    assert custom.quality == "preview"
    assert custom.out_suffix == "smoke"

    with pytest.raises(SystemExit):
        parser.parse_args(["--backend", "unknown"])
