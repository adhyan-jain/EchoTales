"""Ticket 06: wire captions, narrated-in-place story positions, scorecard display_text, and --captions CLI flag."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from echotales.core.enums import BlockType
from echotales.core.models import Block, Chapter, DiscoursePosition, Self
from echotales.core.store import Store
from echotales.pipeline import adaptation
from echotales.pipeline.llm.base import LLMError, LLMResult
from echotales.pipeline.llm.stub import StubProvider
from echotales.pipeline.llm.tasks import Task
from echotales.pipeline.storyboard.captions import CaptionAnswers
from echotales.pipeline.storyboard.production import extractive_board
from echotales.pipeline.storyboard.schema import (
    CastMember,
    Layer,
    Letter,
    LetterKind,
    Panel,
    Purpose,
    Segment,
    Storyboard,
)
from echotales.pipeline.storyboard.source_validation import source_link_failures
from echotales.pipeline.storyboard.story_contract import check as check_story_contract


def _narration_board(*, display_text: str | None = None, layer: Layer = Layer.PRESENT) -> Storyboard:
    return Storyboard(
        novel_id="synthetic-t06",
        chapter=1,
        segments=[
            Segment(
                segment_id="s1",
                chapter=1,
                block_from=0,
                block_to=1,
                layer=layer,
                place="Courtyard",
            )
        ],
        panels=[
            Panel(
                panel_id="p0",
                segment_id="s1",
                layer=layer,
                purpose=Purpose.ESTABLISHING,
                visual="A stone courtyard in cold morning mist.",
                source_blocks=[0],
                cast=[CastMember(entity_id="e1", name="Lin Fan")],
                letters=[
                    Letter(
                        kind=LetterKind.NARRATION,
                        text="The old gate stood open while Lin Fan walked slowly through the cold morning mist.",
                        display_text=display_text,
                        source_span_id="sp0",
                    ),
                    Letter(
                        kind=LetterKind.SPEECH,
                        text="Wait.",
                        speaker_id="e1",
                        source_span_id="sp1",
                    ),
                ],
            ),
            Panel(
                panel_id="p1",
                segment_id="s1",
                layer=layer,
                purpose=Purpose.BEAT,
                visual="Rain falls on dark rooftops.",
                source_blocks=[1],
                letters=[
                    Letter(
                        kind=LetterKind.NARRATION,
                        text="Rain fell on the grey rooftops.",
                        source_span_id="sp2",
                    )
                ],
            ),
        ],
    )


def _store_with_chapters(tmp_path: Path, n_blocks: int = 10, *, extra_name: str = "Zhao Wei") -> Store:
    store = Store(tmp_path / "t06.db")
    store.add_novel("synthetic-t06", "Synthetic T06", "", "generic")
    store.add_chapter(
        Chapter(
            novel_id="synthetic-t06",
            number=1,
            title="One",
            source_href="1",
            blocks=[Block(index=i, block_type=BlockType.PROSE, text=f"Line {i}.") for i in range(n_blocks)],
        )
    )
    pos = DiscoursePosition(chapter=1, offset=0)
    store.add_self(Self(id="e1", novel_id="synthetic-t06", canonical_label="Lin Fan", first_attested_pos=pos))
    store.add_self(Self(id="e2", novel_id="synthetic-t06", canonical_label=extra_name, first_attested_pos=pos))
    store.conn.commit()
    return store


def _load_scorecard():
    path = Path(__file__).resolve().parents[3] / "scripts" / "eval" / "production_scorecard.py"
    spec = importlib.util.spec_from_file_location("production_scorecard_t06", path)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def _load_ri_reviewed_render(monkeypatch):
    path = Path(__file__).resolve().parents[3] / "scripts" / "eval" / "ri_reviewed_render.py"
    monkeypatch.syspath_prepend(str(path.parent))
    spec = importlib.util.spec_from_file_location("ri_reviewed_render_t06", path)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def test_captions_runs_before_render_unloads_writes_receipts_and_keeps_evidence(tmp_path, monkeypatch):
    events: list[str] = []
    seen_known_names: list[set[str]] = []
    real_write_captions = adaptation.write_captions if hasattr(adaptation, "write_captions") else None

    class SpyClient:
        def __init__(self, store=None, **kw):
            self.store = store
            self.calls = 0

        def model_for(self, task):
            return "stub"

        def complete(self, task, prompt, schema, **kw):
            events.append(f"llm:{task.value}")
            if task is Task.STAGING and "inserts" not in schema.model_fields:
                return LLMResult(value=schema(), model="stub", tier="stub")
            if task is Task.STAGING:
                quoted = prompt.split("passage: ")[1].split("\n")[0]
                word = max(quoted.split(), key=len).strip(".")
                return LLMResult(value=schema.model_validate({"inserts": [
                    {"panel_id": "p0", "quote": quoted, "visual": f"a detail of the {word.lower()}"}]}),
                    model="stub", tier="stub")
            assert task is Task.CAPTION
            self.calls += 1
            payload = CaptionAnswers.model_validate(
                {
                    "items": [
                        {
                            "panel_id": "p0",
                            "letter_index": 0,
                            "action": "caption",
                            "display_text": "Lin Fan and Zhao Wei see the open gate.",
                        },
                        {
                            "panel_id": "p1",
                            "letter_index": 0,
                            "action": "omit",
                            "display_text": "",
                        },
                    ]
                }
            )
            return LLMResult(value=payload, model="stub", tier="stub")

        def unload(self):
            events.append("llm:unload")

    real_render = adaptation._render

    def spy_render(requests, backend):
        events.append("render")
        return real_render(requests, backend)

    from echotales.pipeline.storyboard import captions as captions_mod

    orig_write = captions_mod.write_captions

    def spy_write(board, llm, *, known_names):
        seen_known_names.append(set(known_names))
        return orig_write(board, llm, known_names=known_names)

    monkeypatch.setattr("echotales.pipeline.llm.client.ModelClient", SpyClient)
    monkeypatch.setattr(captions_mod, "write_captions", spy_write)
    monkeypatch.setattr(adaptation, "_render", spy_render)
    monkeypatch.setattr(adaptation, "verify_source", lambda *a: "source-key-0123")
    _ = real_write_captions

    store = _store_with_chapters(tmp_path, n_blocks=10, extra_name="Zhao Wei")
    try:
        board = _narration_board()
        result = adaptation.adapt_board(
            board,
            data_root=tmp_path,
            store=store,
            source_metadata={"model": ""},
            backend="stub",
            quality="preview",
            fmt="comic",
            captions=True,
        )
        first_run = list(events)
        # 2026-12-22: an answer that changes between runs changes the digest and redraws a one-hour chapter.
        for _ in range(2):
            staged = adaptation.adapt_board(
                board, data_root=tmp_path, store=store, source_metadata={"model": ""}, backend="stub",
                quality="preview", fmt="comic", captions=True, staging=True, resume=True,
            )
    finally:
        store.close()

    assert events.count("llm:staging") == 1 and events.count("llm:caption") == 1
    staged_ids = [p["panel_id"] for p in json.loads((Path(staged["out_dir"]) / "storyboard.json").read_text())["panels"]]
    assert "p0i" in staged_ids
    assert json.loads((Path(staged["out_dir"]) / "staging.json").read_text())[0]["action"] == "insert"
    events[:] = first_run

    # LLM must run and unload strictly before any image render starts.
    assert events.index("llm:caption") < events.index("llm:unload") < events.index("render")
    # Zhao Wei came from store.all_selves; without it grounding would reject the caption.
    assert {"Lin Fan", "Zhao Wei"} <= seen_known_names[0]
    # Caller board was never mutated.
    assert board.panels[0].letters[0].display_text is None
    assert board.panels[1].letters[0].display_omit is False

    out = Path(result["out_dir"])
    receipts_path = out / "captions.json"
    assert receipts_path.is_file()
    receipts = json.loads(receipts_path.read_text(encoding="utf-8"))
    by_key = {(r["panel_id"], r["letter_index"]): r for r in receipts}
    assert by_key[("p0", 0)]["action"] == "caption"
    assert by_key[("p1", 0)]["action"] == "omit"

    saved_board = json.loads((out / "storyboard.json").read_text(encoding="utf-8"))
    assert saved_board["panels"][0]["letters"][0]["text"] == board.panels[0].letters[0].text
    assert saved_board["panels"][0]["letters"][0]["display_text"] == "Lin Fan and Zhao Wei see the open gate."
    assert saved_board["panels"][1]["letters"][0]["display_omit"] is True
    assert saved_board["panels"][0]["letters"][1]["display_text"] is None

    manifest = json.loads(Path(result["manifest"]).read_text(encoding="utf-8"))
    assert manifest["captions"] == "captions.json"
    assert manifest["captions_digest"] == adaptation._digest(receipts)

    lettering = json.loads((out / "lettering_receipts.json").read_text(encoding="utf-8"))
    assert lettering[0]["accepted"] is True
    assert lettering[0]["lettered_span_ids"] == ["sp0", "sp1"]
    assert lettering[0]["display_text"][0] == {
        "index": 0,
        "kind": "narration",
        "display_text": "Lin Fan and Zhao Wei see the open gate.",
        "omitted": False,
    }
    assert lettering[1]["display_text"][0]["omitted"] is True


def test_captions_unloads_even_when_caption_pass_raises(tmp_path, monkeypatch):
    unloaded = []

    class FailingClient:
        def __init__(self, store=None, **kw):
            pass

        def complete(self, *a, **kw):
            raise LLMError("boom")

        def unload(self):
            unloaded.append(True)

    from echotales.pipeline.storyboard import captions as captions_mod

    monkeypatch.setattr("echotales.pipeline.llm.client.ModelClient", FailingClient)
    monkeypatch.setattr(
        captions_mod,
        "write_captions",
        lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("unexpected caption crash")),
    )
    with pytest.raises(RuntimeError, match="unexpected caption crash"):
        adaptation.adapt_board(
            _narration_board(),
            data_root=tmp_path,
            backend="stub",
            quality="preview",
            fmt="comic",
            captions=True,
        )
    assert unloaded == [True]


def test_captions_skipped_when_narration_already_has_display_text(tmp_path, monkeypatch):
    called = []

    class ForbiddenClient:
        def __init__(self, *a, **kw):
            called.append(True)
            raise AssertionError("ModelClient must not be created when display_text is already set")

    monkeypatch.setattr("echotales.pipeline.llm.client.ModelClient", ForbiddenClient)
    board = _narration_board(display_text="Lin Fan sees the open gate.")
    res = adaptation.adapt_board(
        board,
        data_root=tmp_path,
        backend="stub",
        quality="preview",
        fmt="comic",
        captions=True,
    )
    assert called == []
    assert not (Path(res["out_dir"]) / "captions.json").exists()
    saved = json.loads((Path(res["out_dir"]) / "storyboard.json").read_text(encoding="utf-8"))
    assert saved["panels"][0]["letters"][0]["display_text"] == "Lin Fan sees the open gate."


def test_resume_does_not_mix_captioned_and_uncaptioned_stub_runs(tmp_path, monkeypatch):
    monkeypatch.setenv("ECHOTALES_LLM_MODE", "stub")
    board = _narration_board()
    uncaptioned = adaptation.adapt_board(
        board, data_root=tmp_path, backend="stub", quality="preview", fmt="comic", captions=False
    )
    captioned = adaptation.adapt_board(
        board, data_root=tmp_path, backend="stub", quality="preview", fmt="comic", resume=True, captions=True
    )
    # StubProvider leaves display_text unset (kept_exact), yet digests must still differ.
    assert captioned["out_dir"] != uncaptioned["out_dir"]
    assert not (Path(uncaptioned["out_dir"]) / "captions.json").exists()
    assert (Path(captioned["out_dir"]) / "captions.json").is_file()
    m1 = json.loads(Path(uncaptioned["manifest"]).read_text(encoding="utf-8"))
    m2 = json.loads(Path(captioned["manifest"]).read_text(encoding="utf-8"))
    assert m1["digest"] != m2["digest"]

    resumed_captioned = adaptation.adapt_board(
        board, data_root=tmp_path, backend="stub", quality="preview", fmt="comic", resume=True, captions=True
    )
    assert resumed_captioned["out_dir"] == captioned["out_dir"]


def test_assign_narrated_in_place_runs_before_design_and_affects_digest(tmp_path, monkeypatch):
    from echotales.pipeline.bible import design as design_mod

    seen_story_pos: list[tuple[float | None, str | None]] = []
    real_build_design = design_mod.build_design_plan

    def spy_design(store, board, **kw):
        seg = board.segments[0]
        seen_story_pos.append((seg.story_pos, seg.story_pos_source))
        return real_build_design(store, board, **kw)

    monkeypatch.setattr(design_mod, "build_design_plan", spy_design)
    monkeypatch.setattr(adaptation, "verify_source", lambda *a: "source-key-past")

    board = _narration_board(layer=Layer.PAST)
    board.segments[0].block_from = 2
    board.segments[0].block_to = 4
    board.panels[0].source_blocks = [2]
    board.panels[1].source_blocks = [3]

    store10 = _store_with_chapters(tmp_path / "db10", n_blocks=10)
    store20 = _store_with_chapters(tmp_path / "db20", n_blocks=20)
    try:
        r10 = adaptation.adapt_board(
            board, data_root=tmp_path / "out", store=store10, source_metadata={"model": ""},
            backend="stub", quality="preview", fmt="comic",
        )
        r20 = adaptation.adapt_board(
            board, data_root=tmp_path / "out", store=store20, source_metadata={"model": ""},
            backend="stub", quality="preview", fmt="comic", resume=True,
        )
    finally:
        store10.close()
        store20.close()

    assert seen_story_pos[0] == (1 + 2 / 10, "narrated_in_place")
    assert seen_story_pos[1] == (1 + 2 / 20, "narrated_in_place")
    # Caller board not mutated.
    assert board.segments[0].story_pos is None
    # Different chapter lengths yield different digests and separate run directories.
    assert r10["out_dir"] != r20["out_dir"]
    m10 = json.loads(Path(r10["manifest"]).read_text(encoding="utf-8"))
    m20 = json.loads(Path(r20["manifest"]).read_text(encoding="utf-8"))
    assert m10["digest"] != m20["digest"]
    assert m10["story_pos_assignments"]["s1"]["story_pos_source"] == "narrated_in_place"


def test_source_checks_ignore_display_text_and_still_reject_modified_evidence(tmp_path):
    store = Store(tmp_path / "verify.db")
    store.add_novel("synthetic-verify", "Synthetic Verify", "", "generic")
    store.add_chapter(
        Chapter(
            novel_id="synthetic-verify",
            number=1,
            title="One",
            source_href="1",
            blocks=[Block(index=0, block_type=BlockType.PROSE, text="Rain fell softly across the courtyard.")],
        )
    )
    store.conn.commit()
    try:
        board, meta = extractive_board(store, "synthetic-verify", 1)
        board.panels[0].letters[0].display_text = "Rain falls softly."
        adaptation.verify_source(board, store, tmp_path, meta)

        # Contract check stays happy with display_text set.
        contract = {
            "story_start": 0,
            "story_end": 0,
            "scenes": [{"start": 0, "end": 0, "absent_names": []}],
            "source_lines": {},
        }
        assert check_story_contract(board.model_dump(mode="json"), contract)["status"] == "passed"

        # Mutating evidence text still fails even when display_text matches original.
        from echotales.pipeline.storyboard.inputs import load_chapter

        board.panels[0].letters[0].display_text = "Rain fell softly across the courtyard."
        board.panels[0].letters[0].text = "Snow fell."
        assert source_link_failures(board, load_chapter(store, "synthetic-verify", 1))
        with pytest.raises(ValueError, match="source verification failed"):
            adaptation.verify_source(board, store, tmp_path, meta)
    finally:
        store.close()


def test_scorecard_compares_evidence_text_and_reports_display_text_separately(tmp_path):
    sc = _load_scorecard()
    board = {
        "model_id": "synthetic-model",
        "panels": [
            {
                "panel_id": "p0",
                "shape": "standard",
                "letters": [
                    {
                        "kind": "narration",
                        "text": "The old gate stood open in the mist.",
                        "display_text": "Open gate in mist.",
                    },
                    {
                        "kind": "narration",
                        "text": "Rain fell on rooftops.",
                        "display_omit": True,
                    },
                ],
            }
        ],
    }
    exports = {
        "formats": {"comic": {"layout": [{"panel_id": "p0"}], "paths": []}, "webtoon": {"layout": [{"panel_id": "p0"}], "paths": []}},
        "letters": [
            {
                "panel_id": "p0",
                "index": 0,
                "kind": "narration",
                "text": "The old gate stood open in the mist.",
                "display_text": "Open gate in mist.",
            },
            {
                "panel_id": "p0",
                "index": 1,
                "kind": "narration",
                "text": "Rain fell on rooftops.",
                "display_text": "Rain fell on rooftops.",
                "omitted": True,
            },
        ],
    }
    (tmp_path / "manifest.json").write_text(
        json.dumps({"status": "complete", "backend": "stub", "panels": {}, "exports": exports}),
        encoding="utf-8",
    )
    (tmp_path / "sequence.json").write_text(json.dumps({"panels": [{"panel_id": "p0"}]}), encoding="utf-8")
    (tmp_path / "storyboard.json").write_text(json.dumps(board), encoding="utf-8")
    (tmp_path / "storyboard.meta.json").write_text(json.dumps({"model": "synthetic-model"}), encoding="utf-8")

    result = sc.scorecard(tmp_path)
    assert result["lettering_complete"] is True
    assert "lettering_coverage_incomplete" not in result["flags"]
    assert result["display_text"] == [
        {
            "panel_id": "p0",
            "index": 0,
            "kind": "narration",
            "display_text": "Open gate in mist.",
            "omitted": False,
        },
        {
            "panel_id": "p0",
            "index": 1,
            "kind": "narration",
            "display_text": "Rain fell on rooftops.",
            "omitted": True,
        },
    ]

    # Altering evidence text still trips lettering_coverage_incomplete even with matching display_text.
    exports["letters"][0]["text"] = "Altered evidence."
    (tmp_path / "manifest.json").write_text(
        json.dumps({"status": "complete", "backend": "stub", "panels": {}, "exports": exports}),
        encoding="utf-8",
    )
    bad = sc.scorecard(tmp_path)
    assert bad["lettering_complete"] is False
    assert "lettering_coverage_incomplete" in bad["flags"]


def test_ri_reviewed_render_captions_flag_passed_through(tmp_path, monkeypatch):
    mod = _load_ri_reviewed_render(monkeypatch)
    parser = mod.build_parser()
    assert parser.parse_args([]).captions is True
    assert parser.parse_args(["--no-captions"]).captions is False

    root = tmp_path / "ri_root"
    root.mkdir()
    board = _narration_board()
    (root / "storyboard.json").write_text(board.model_dump_json(), encoding="utf-8")
    (root / "storyboard.meta.json").write_text(json.dumps({"model": ""}), encoding="utf-8")
    (root / "reverend-insanity-ch1.db").write_bytes(b"")

    captured = {}

    class DummyStore:
        def __init__(self, path):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def fake_adapt(b, **kw):
        captured.update(kw)
        return {"exports": {"formats": {"comic": {"paths": []}}}}

    monkeypatch.setattr(mod, "ROOT", root)
    monkeypatch.setattr(mod, "admit", lambda: None)
    monkeypatch.setattr(mod, "enforce_story_contract", lambda *a: None)
    monkeypatch.setattr(mod, "Store", DummyStore)
    monkeypatch.setattr(mod, "verify_source", lambda *a: None)
    monkeypatch.setattr(mod, "adapt_board", fake_adapt)
    monkeypatch.setattr(mod, "export_pages", lambda *a, **kw: [])

    mod.main([])
    assert captured["captions"] is True
    mod.main(["--no-captions"])
    assert captured["captions"] is False
    assert captured["data_root"] == root


def test_the_chapter_runner_keeps_each_novel_in_its_own_folder(tmp_path, monkeypatch):
    mod = _load_ri_reviewed_render(monkeypatch)
    paths = [mod.chapter_paths(code, tmp_path) for code in mod.NOVELS]
    assert paths[0] == (tmp_path, "reverend-insanity", tmp_path / "reverend-insanity-ch1.db")
    assert len({root for root, _, _ in paths}) == len({novel for _, novel, _ in paths}) == len(mod.NOVELS)
    assert all(db == root / f"{novel}-ch1.db" for root, novel, db in paths)


def test_model_client_unload_calls_ollama_keep_alive_zero(monkeypatch):
    from echotales.pipeline.llm.client import ModelClient
    from echotales.pipeline.llm.ollama import OllamaProvider

    posted = []
    provider = OllamaProvider(model="gemma2:9b", host="http://127.0.0.1:11434")
    monkeypatch.setattr(
        provider._client,
        "post",
        lambda url, json=None, timeout=None: posted.append((url, json)),
    )
    client = ModelClient(settings=SimpleNamespace(model_backend="stub", compute="local-low", llm_provider="stub", image_provider="stub", local_image_engine="noobai", preview_scenes=3, full_scenes=10, low_compute_num_ctx=4096, low_compute_director_model="", low_compute_min_free_ram_mb=1024, render_director_model=""))
    client._providers["gemma2:9b@4096"] = provider
    client.unload()
    assert posted == [("http://127.0.0.1:11434/api/generate", {"model": "gemma2:9b", "keep_alive": 0})]
    assert client._providers == {}
    # Stub provider without unload is safe.
    stub_client = ModelClient(provider_override=StubProvider())
    stub_client.unload()
