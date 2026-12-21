import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from echotales.core.models import Chapter
from echotales.core.store import Store
from echotales.pipeline import adaptation
from test_finish_16_prompt import capture_requests as capture_requests
from test_finish_16_prompt import make_board, render

STORY = "Copper green tiles. Wool coats gather. Soft shadows fall. A paper lantern glows."


def add_chapter(store, number, *texts):
    with store.transaction():
        store.add_chapter(Chapter.model_validate({
            "novel_id": "invented", "number": number, "title": "", "source_href": "",
            "blocks": [{"index": i, "text": text, "block_type": "PROSE"} for i, text in enumerate(texts)],
        }))


@pytest.fixture
def story_store(tmp_path):
    with Store(tmp_path / "story.db") as store:
        store.add_novel("invented", "Invented", "synthetic", "generic")
        add_chapter(store, 1, STORY, "A footstep echoes.")
        add_chapter(store, 2, "Rain strikes a stone bridge.")
        yield store


class FakeLLM:
    def __init__(self, *, failure=None, events=None):
        self.failure = failure
        self.events = events if events is not None else []
        self.calls = []

    def complete(self, task, prompt, schema, **kwargs):
        self.calls.append(task.value)
        self.events.append("complete")
        candidate_ids = {quote: key for key, quote in re.findall(r"^(Q\d+): (.+)$", prompt, re.M)}

        def claim(value, quote):
            return {"value": value, "evidence": [candidate_ids[quote]]}

        if "tech_level" in schema.model_fields:
            garment = "gold helmets" if self.failure == "unsupported" else "wool coats"
            payload = {
                "tech_level": "pre_industrial", "supernatural_or_magic": False,
                "real_world_analogue": claim("early maritime era", "Wool coats gather."),
                "dress": [claim(garment, "Wool coats gather.")],
                "light_sources": [claim("paper lantern", "A paper lantern glows.")],
            }
            if self.failure == "abstract":
                payload["dress"] = [claim("ceremonial garments", "Wool coats gather.")]
                payload["light_sources"] = []
            if self.failure == "bad_id":
                payload["dress"].append({"value": "coats", "evidence": ["Q999"]})
            if self.failure == "invalid_world":
                payload["real_world_analogue"]["evidence"] = ["Q999"]
        else:
            if self.failure == "transient":
                from echotales.pipeline.llm.base import LLMUnavailable

                raise LLMUnavailable("private contents should never reach the manifest")
            payload = {
                "palette": claim("copper green", "Copper green tiles."),
                "line_weight": claim("crisp lines", "Copper green tiles."),
                "shading": claim("soft shadows", "Soft shadows fall."),
                "lighting_mood": claim("soft shadows", "Soft shadows fall."),
                "format_convention": claim("paged", "Copper green tiles."),
            }
            if self.failure == "fabricated":
                payload["palette"]["evidence"] = ["Q999"]
        return SimpleNamespace(
            value=schema.model_validate(payload), truncated=self.failure == "truncated",
            context_truncated=False,
        )

    def unload(self):
        self.events.append("unload")


def test_two_parts_cache_and_invalidate_for_source_or_model(story_store, monkeypatch):
    from echotales.pipeline.bible import world_profile

    fake = FakeLLM()
    load = world_profile.load_or_induce_world_profile
    initial = load(story_store, "invented", client=fake)
    assert initial.status == "accepted"
    assert fake.calls == ["world_profile", "world_profile"]
    assert initial.facts["visual_style"]["palette"]["evidence"] == ["Copper green tiles."]
    assert initial.facts["dress"][0]["evidence"] == ["Wool coats gather."]
    assert load(story_store, "invented").digest == initial.digest
    add_chapter(story_store, 2, "Rain strikes a wooden bridge.")
    updated = load(story_store, "invented", client=fake)
    assert updated.status == "accepted" and updated.digest != initial.digest
    assert len(fake.calls) == 4
    monkeypatch.setattr(world_profile, "MODEL_DIGEST", "another-pin")
    new_model = load(story_store, "invented", client=fake)
    assert new_model.status == "accepted" and new_model.digest != updated.digest
    assert len(fake.calls) == 6


@pytest.mark.parametrize("failure", ["fabricated", "truncated", "transient"])
def test_invalid_part_discards_both_and_records_sanitized_fallback(
    story_store, tmp_path, capture_requests, failure,
):
    fake = FakeLLM(failure=failure)
    result = render(tmp_path, backend="zimage", store=story_store, world_profile_client=fake)
    manifest = json.loads(Path(result["manifest"]).read_text())
    profile = manifest["world_profile"]
    assert profile["status"] == "fallback"
    assert profile["fingerprint"] and profile["model"] == "qwen3:8b"
    assert max(profile["attempts"].values()) == 2
    assert "private contents" not in json.dumps(profile)
    request = capture_requests[0]
    assert "copper green" not in request["prompt"] and "early maritime era" not in request["prompt"]
    assert request["prompt"].startswith("painterly webtoon artwork")
    second = FakeLLM(failure=failure)
    render(tmp_path, backend="zimage", store=story_store, world_profile_client=second)
    assert bool(second.calls) is (failure == "transient")


def test_profile_unloads_before_render_and_changes_resume_digest(
    story_store, tmp_path, capture_requests, monkeypatch,
):
    events = []
    fake = FakeLLM(events=events)
    original = adaptation._render

    def checked_render(requests, backend):
        events.append("render")
        assert events[:4] == ["release", "complete", "complete", "unload"]
        return original(requests, backend)

    monkeypatch.setattr(adaptation, "_render", checked_render)
    monkeypatch.setattr(adaptation, "release_render", lambda: events.append("release"))
    opts = dict(backend="zimage", store=story_store, world_profile_client=fake)
    first = render(tmp_path, **opts)
    # Ticket 18 spec §2-3: block 0's lantern triggers a grounded grade, which suppresses
    # the global induced palette ("copper green") while keeping era and dress defaults.
    assert "Dim warm lantern glow" in capture_requests[0]["prompt"]
    assert "early maritime era" in capture_requests[0]["prompt"]
    assert "Mira wears wool coats" in capture_requests[0]["prompt"]
    assert "copper green" not in capture_requests[0]["prompt"]
    restored = render(tmp_path, **opts, resume=True)
    assert first["out_dir"] == restored["out_dir"] and len(capture_requests) == 1
    next_chapter = render(tmp_path, make_board(chapter=2), **opts, plan_only=True)
    other = json.loads(Path(next_chapter["manifest"]).read_text())
    original_manifest = json.loads(Path(first["manifest"]).read_text())
    assert other["world_profile"]["digest"] == original_manifest["world_profile"]["digest"]
    assert len(fake.calls) == 2
    add_chapter(story_store, 2, "The river freezes.")
    newer = render(tmp_path, **opts, resume=True)
    new_manifest = json.loads(Path(newer["manifest"]).read_text())
    assert newer["out_dir"] != first["out_dir"]
    assert new_manifest["digest"] != original_manifest["digest"]
    assert new_manifest["panels"]["p"]["request_digest"] != original_manifest["panels"]["p"]["request_digest"]
    assert capture_requests[0]["prompt"] == capture_requests[-1]["prompt"]


def test_cli_plan_resume_uses_the_same_cached_profile_digest(
    story_store, tmp_path, capture_requests, monkeypatch, capsys,
):
    from echotales.pipeline.bible.world_profile import load_or_induce_world_profile
    from echotales.pipeline.commands import cmd_adapt
    from echotales.pipeline.storyboard import production

    load_or_induce_world_profile(story_store, "invented", client=FakeLLM())
    monkeypatch.setattr(adaptation, "automatic_cache_rejection", lambda *a: None)
    first = render(
        tmp_path, backend="zimage", store=story_store, plan_only=True, out_suffix="synthetic",
    )

    def unexpected_generation(*args, **kwargs):
        pytest.fail("CLI regenerated a storyboard for a matching named plan")

    monkeypatch.setattr(production, "generate_board", unexpected_generation)
    assert cmd_adapt(SimpleNamespace(
        db=str(story_store.path), novel="invented", chapters="1", storyboard=None,
        data_root=tmp_path, resume=True, backend="zimage", quality="standard",
        format="comic", plan_only=True, corrections=tmp_path / "reviews.jsonl",
    )) == 0
    assert json.loads(capsys.readouterr().out)["out_dir"] == first["out_dir"]
    assert not capture_requests


def test_local_mode_routes_uncached_profile_to_the_pinned_worker(story_store, monkeypatch):
    from echotales.pipeline import config
    from echotales.pipeline.bible import world_profile
    from echotales.pipeline.storyboard import production

    settings = config.Settings(llm_mode=config.LLMMode.LOCAL)
    monkeypatch.setattr(config, "get_settings", lambda: settings)
    # An earlier suite test leaves ECHOTALES_LLM_MODE=stub in os.environ, which
    # disabled induction here only in full-suite runs (4436 passed, this 1 failed).
    monkeypatch.delenv("ECHOTALES_LLM_MODE", raising=False)
    fake = FakeLLM()

    def run_worker(target, args, *, stage, timeout_seconds):
        excerpts, novel_id, model_digest = args
        assert stage == "world profile" and target is world_profile._worker
        assert model_digest == production.DIGEST
        result = world_profile._induce(excerpts, novel_id, fake.complete)
        return result.model_dump(mode="json"), None

    monkeypatch.setattr(production, "run_isolated_qwen_worker", run_worker)
    result = world_profile.load_or_induce_world_profile(story_store, "invented", allow_inference=True)
    assert result.status == "accepted"
    assert fake.calls == ["world_profile", "world_profile"]


def test_abstract_physical_claims_are_dropped(story_store):
    from echotales.pipeline.bible.world_profile import load_or_induce_world_profile

    profile = load_or_induce_world_profile(story_store, "invented", client=FakeLLM(failure="abstract"))
    assert profile.status == "partial"
    assert profile.payload.world_setting is None
    assert profile.payload.claim_counts["world_setting"] == {"kept": 1, "dropped": 1}


def test_bad_candidate_drops_only_its_list_claim(story_store):
    from echotales.pipeline.bible.world_profile import load_or_induce_world_profile

    profile = load_or_induce_world_profile(story_store, "invented", client=FakeLLM(failure="bad_id"))
    assert profile.status == "accepted"
    assert [claim.value for claim in profile.payload.world_setting.dress] == ["wool coats"]
    assert profile.payload.claim_counts["world_setting"] == {"kept": 3, "dropped": 1}


def test_rejected_world_keeps_visual_palette_in_lead(story_store, tmp_path, capture_requests):
    # Ticket 18 spec §2-3: block 0's lantern grade suppresses the global palette, so render
    # block 1 (no light cue, blank story_time) to keep verifying partial-profile palette retention.
    board = make_board()
    board.segments[0].story_time = ""
    board.panels[0].source_blocks = [1]
    result = render(tmp_path, board, backend="zimage", store=story_store,
                    world_profile_client=FakeLLM(failure="invalid_world"))
    profile = json.loads(Path(result["manifest"]).read_text())["world_profile"]
    assert profile["status"] == "partial"
    assert profile["claim_counts"]["world_setting"]["dropped"] == 1
    assert "copper green" in capture_requests[0]["prompt"]
