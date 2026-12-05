"""ECHOTALES_COMPUTE and the provider switches (pipeline/compute.py). Local models only (D71).

Everything here is offline: settings are built with `_env_file=None` so the developer's real `.env` cannot leak into a
result. The hosted engines and providers this file used to test were removed on 2026-12-05.
"""

from __future__ import annotations

import pytest
from echotales.pipeline import compute
from echotales.pipeline.compute import ComputePolicy, parse_mode, policy, resource_refusal
from echotales.pipeline.config import ModelBackend, Settings
from echotales.pipeline.llm.client import ModelClient
from echotales.pipeline.llm.tasks import Task


def _s(**kw) -> Settings:
    return Settings(_env_file=None, **kw)


def _p(**kw) -> ComputePolicy:
    return policy(_s(**kw))


def test_the_default_is_the_laptop_safe_local_profile() -> None:
    p = _p()
    assert (p.mode, p.llm_provider, p.image_provider, p.default_tier) == ("local-low", "stub", "local", "preview")
    assert p.scenes_for(None) == 3 and p.scenes_for("full") == 70 and p.force_sequential


def test_the_two_modes_and_the_provider_overrides() -> None:
    assert (_p(compute="local-high").default_tier, _p(compute="local-high").scenes_for(None)) == ("full", 70)
    assert _p(image_provider="local").default_engine == "noobai"
    assert _p(llm_provider="Ollama").llm_provider == "ollama"  # case and spacing are forgiven
    for hosted in ("runpod", "openai", "gemini"):  # D71: a hosted provider is an error, not a quiet default
        with pytest.raises(ValueError, match="ECHOTALES_LLM_PROVIDER"):
            _p(llm_provider=hosted)


def test_aliases_and_a_typo_is_an_error_not_a_quiet_default() -> None:
    assert [parse_mode(v) for v in ("", "local", "Low", "laptop", "HIGH", "local_high")] == [
        "local-low", "local-low", "local-low", "local-low", "local-high", "local-high",
    ]
    with pytest.raises(ValueError, match="not one of"):
        parse_mode("turbo")
    with pytest.raises(ValueError, match="not one of"):
        parse_mode("RunPod")
    with pytest.raises(ValueError, match="ECHOTALES_LLM_PROVIDER"):
        _p(llm_provider="skynet")
    with pytest.raises(ValueError, match="ECHOTALES_IMAGE_PROVIDER"):
        _p(image_provider="dalle")


def test_low_compute_rules_apply_only_in_local_low() -> None:
    low, high = _p(), _p(compute="local-high")
    assert (low.director_num_ctx(8192), high.director_num_ctx(8192)) == (4096, 8192)
    assert low.director_num_ctx(2048) == 2048  # a cap, never a raise
    assert (low.director_model("gemma2:9b"), high.director_model("gemma2:9b")) == ("gemma2:9b", "gemma2:9b")
    assert _p(low_compute_director_model="qwen2.5:7b").director_model("gemma2:9b") == "qwen2.5:7b"
    assert not high.force_sequential


def test_engine_gating_matrix(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(compute.gpu, "gpu_status", lambda: compute.gpu.GpuStatus("RTX", 15, 8188))
    monkeypatch.setattr(compute, "available_ram_mb", lambda: 6000)
    low = _p()
    assert resource_refusal("stub", low) is None and resource_refusal("noobai", low) is None

    # A request cannot name an engine this configuration did not select.
    assert "not enabled on this server" in resource_refusal("gemini", low, http=True)
    assert low.http_engines() == ["stub", "noobai", "illustrious", "sdxl"]
    assert _p(image_provider="stub").http_engines() == ["stub"]


def test_local_low_refuses_on_a_busy_gpu_or_short_memory_and_local_high_skips_the_memory_check(monkeypatch) -> None:
    monkeypatch.setattr(compute.gpu, "gpu_status", lambda: compute.gpu.GpuStatus("RTX", 5200, 8188))
    assert "GPU is busy" in resource_refusal("noobai", _p()) and "5200 of 8188" in resource_refusal("noobai", _p())

    monkeypatch.setattr(compute.gpu, "gpu_status", lambda: compute.gpu.GpuStatus("RTX", 15, 8188))
    monkeypatch.setattr(compute, "available_ram_mb", lambda: 1500)
    why = resource_refusal("noobai", _p())
    assert "1500 MiB of RAM" in why and "local-high" in why
    assert resource_refusal("noobai", _p(compute="local-high")) is None
    assert resource_refusal("noobai", _p(low_compute_min_free_ram_mb=1000)) is None

    monkeypatch.setattr(compute.gpu, "gpu_status", lambda: None)
    assert "NVIDIA GPU" in resource_refusal("noobai", _p())


# --- the language-model backend ---------------------------------------------------------------------------------


def test_the_backend_follows_the_provider_then_the_old_setting() -> None:
    assert ModelClient(settings=_s(model_backend=ModelBackend.OLLAMA)).backend is ModelBackend.OLLAMA
    assert ModelClient(settings=_s(model_backend=ModelBackend.STUB)).backend is ModelBackend.STUB
    both = _s(llm_provider="stub", model_backend=ModelBackend.OLLAMA)
    assert ModelClient(settings=both).backend is ModelBackend.STUB


def test_local_low_caps_the_directors_context_and_leaves_every_other_task_alone() -> None:
    from echotales.pipeline.llm.tasks import profile_for

    low = ModelClient(settings=_s(model_backend=ModelBackend.OLLAMA, llm_local_num_ctx=8192))
    director = low._provider_for(profile_for(Task.PANEL_DIRECTION), Task.PANEL_DIRECTION)
    other = low._provider_for(profile_for(Task.ADJUDICATION), Task.ADJUDICATION)
    assert director.num_ctx == 4096 and other.num_ctx == 8192
    high = ModelClient(settings=_s(compute="local-high", model_backend=ModelBackend.OLLAMA, llm_local_num_ctx=8192))
    assert high._provider_for(profile_for(Task.PANEL_DIRECTION), Task.PANEL_DIRECTION).num_ctx == 8192


# --- the CLI ------------------------------------------------------------------------------------------------------


def test_the_render_cli_refuses_a_local_engine_when_memory_is_short_and_says_why(tmp_path, monkeypatch, capsys) -> None:
    from echotales.pipeline.cli import main
    from test_render_runner import _seeded_store

    _seeded_store(tmp_path).close()
    monkeypatch.setattr(compute.gpu, "gpu_status", lambda: compute.gpu.GpuStatus("RTX", 15, 8188))
    monkeypatch.setattr(compute, "available_ram_mb", lambda: 400)
    code = main(["--db", str(tmp_path / "t.db"), "render", "--novel", "t", "--image-engine", "noobai",
                 "--skip-motion", "--skip-compose", "--panel-dir", str(tmp_path / "p")])
    err = capsys.readouterr().err
    assert code == 2 and "400 MiB of RAM" in err and "--ignore-resource-guard" in err
    assert not (tmp_path / "p").exists()  # nothing was loaded or written


def test_a_render_renders_the_tiers_scene_count(tmp_path, monkeypatch, capsys) -> None:
    from echotales.pipeline.cli import main
    from test_render_runner import _seeded_store

    _seeded_store(tmp_path).close()
    monkeypatch.setattr(compute, "policy", lambda settings=None: _p())
    out = tmp_path / "out"
    # The stub is named: a bare render now uses the configured real engine (owner, 2026-10-31), so this test of the
    # scene count would otherwise try to load the image model.
    code = main(["--db", str(tmp_path / "t.db"), "render", "--novel", "t", "--image-engine", "stub", "--no-director",
                 "--skip-motion", "--skip-compose", "--panel-dir", str(out / "p"), "--motion-dir", str(out / "m"),
                 "--voice-dir", str(out / "a"), "--out", str(out / "v"), "--version-suffix", "tier test"])
    text = capsys.readouterr().out
    assert code == 0
    assert "compute: local-low; images: stub; language: stub; scenes per chapter: 3" in text
    assert "output version: v1_tier-test" in text


def test_a_request_that_names_no_engine_gets_the_real_one_never_the_flat_placeholder(monkeypatch) -> None:
    """Every default used to say "stub", so the Studio, reference sheets and a bare render drew solid colours."""
    monkeypatch.setattr(compute, "policy", lambda settings=None: _p())
    assert compute.default_image_engine() == _p().default_engine
    assert compute.default_image_engine() != "stub"


def test_render_director_model_overrides_the_director_in_every_compute_mode_and_reaches_the_client() -> None:
    # `render.director_model` in config.json: until now only `local-low` could swap the director's model, and only via
    # a .env variable, so a non-low run could not try a different director without editing tasks.py.
    for mode in ("local-low", "local-high"):
        assert _p(compute=mode, render_director_model="qwen2.5:7b").director_model("gemma2:9b") == "qwen2.5:7b"
    assert _p().director_model("gemma2:9b") == "gemma2:9b"
    client = ModelClient(settings=_s(compute="local-high", model_backend=ModelBackend.OLLAMA, render_director_model="llama3.1:8b"))
    assert client.model_for(Task.PANEL_DIRECTION) == "llama3.1:8b"
    assert client.model_for(Task.NER) == "qwen2.5:7b"  # other tasks keep their own profile
