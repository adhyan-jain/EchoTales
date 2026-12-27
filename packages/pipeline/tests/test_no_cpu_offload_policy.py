"""Synthetic/mock tests enforcing the hard no-CPU-offload & no-swap hardware ceiling.

Covers every affected factory and entrypoint in production and research profiles,
verifying zero model loader or network calls occur on refusal.
"""

from __future__ import annotations

import base64
import builtins
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from echotales.pipeline import compute
from echotales.pipeline.errors import ErrorCode
from echotales.pipeline.render import compiled_route
from echotales.pipeline.render import engine as render_engine
from echotales.pipeline.render import motion as render_motion
from echotales.pipeline.render import panels as render_panels
from echotales.pipeline.runtime_policy import RuntimePolicyError
from echotales.pipeline.video import get_video_engine
from echotales.pipeline.workers_contract import ImageWorkerRequest, ImageWorkerResponse


def _block_model_loaders_and_network(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    calls: list[str] = []

    def _net_boom(*args: object, **kwargs: object) -> None:
        calls.append("network")
        raise AssertionError("network call must not run on offload refusal")

    monkeypatch.setattr(httpx, "get", _net_boom)
    monkeypatch.setattr(httpx, "post", _net_boom)

    real_import = builtins.__import__

    def _guarded_import(name: str, globals=None, locals=None, fromlist=(), level=0):  # type: ignore[no-untyped-def]
        if name == "diffusers" or name.startswith("diffusers."):
            calls.append(f"import:{name}")
            raise AssertionError(f"model loader import {name!r} must not run on offload refusal")
        return real_import(name, globals, locals, fromlist, level)

    monkeypatch.setattr(builtins, "__import__", _guarded_import)
    return calls


@pytest.mark.parametrize("profile", ["production", "research"])
@pytest.mark.parametrize("engine_name", ["sdxl", "illustrious", "refined", "svd"])
def test_legacy_offload_engines_refuse_before_model_load_in_all_profiles(
    profile: str,
    engine_name: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ECHOTALES_RUNTIME_PROFILE", profile)
    calls = _block_model_loaders_and_network(monkeypatch)

    if engine_name == "svd":
        eng = render_motion.get_engine("svd")
        with pytest.raises(RuntimePolicyError, match="enable_model_cpu_offload"):
            eng._ensure_pipe()
        req = render_motion.MotionClipRequest(
            tag="t",
            prompt="drifting mist",
            out_dir=tmp_path / "motion",
            seed_image=tmp_path / "seed.png",
        )
        with pytest.raises(RuntimePolicyError, match="ltx-local"):
            eng.generate(req)
    else:
        eng = render_panels.get_engine(engine_name)
        with pytest.raises(RuntimePolicyError, match="enable_model_cpu_offload"):
            eng._ensure_pipe()
        if hasattr(eng, "_ensure_img2img_pipe"):
            with pytest.raises(RuntimePolicyError, match="enable_model_cpu_offload"):
                eng._ensure_img2img_pipe()
        req = render_panels.PanelImageRequest(
            prompt="a lone cultivator on a misty cliff",
            out_path=tmp_path / "panel.png",
            seed=1,
        )
        with pytest.raises(RuntimePolicyError, match="enable_model_cpu_offload"):
            eng.generate(req)

    assert calls == []


def test_noobai_txt2img_routes_to_no_offload_worker_and_refuses_offload_modes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("ECHOTALES_RUNTIME_PROFILE", raising=False)
    calls = _block_model_loaders_and_network(monkeypatch)

    seen_requests: list[ImageWorkerRequest] = []
    seen_sections: list[list[tuple[str, str]]] = []

    class _MockNoobAIWorker:
        def generate_many(self, requests, sections=None, *, greyscale=False):  # type: ignore[no-untyped-def]
            seen_requests.extend(requests)
            seen_sections.extend(sections or [])
            png_bytes = b"\x89PNG\r\n\x1a\nfake"
            return [
                ImageWorkerResponse(
                    image_b64=base64.b64encode(png_bytes).decode("ascii"),
                    seed=requests[0].seed,
                    duration_s=0.01,
                )
            ]

    compiled_route.set_worker("noobai-xl-1.1", _MockNoobAIWorker())
    try:
        eng = render_panels.get_engine("noobai")
        out_path = tmp_path / "out.png"
        result = eng.generate(
            render_panels.PanelImageRequest(
                prompt="ink wash mountain",
                negative_prompt="blurry",
                out_path=out_path,
                width=512,
                height=512,
                seed=7,
            )
        )
        assert result == out_path
        assert out_path.read_bytes() == b"\x89PNG\r\n\x1a\nfake"
        assert len(seen_requests) == 1
        from echotales.pipeline.workers_local import DEFAULT_NEGATIVE

        worker_request = seen_requests[0]
        assert worker_request.prompt == "ink wash mountain"
        assert "ink wash mountain" in seen_sections[0][1][1]
        assert "blurry" in worker_request.negative_prompt
        assert "animal ears, cat ears, kemonomimi" in worker_request.negative_prompt
        assert DEFAULT_NEGATIVE in worker_request.negative_prompt
        assert seen_sections == [[("quality", eng.quality_prefix), ("panel", "ink wash mountain")]]
        assert calls == []

        # Direct legacy offload methods must still fail closed before model load.
        with pytest.raises(RuntimePolicyError, match="LocalNoobAIWorker"):
            eng._ensure_pipe()
        with pytest.raises(RuntimePolicyError, match="enable_model_cpu_offload"):
            eng._ensure_img2img_pipe()

        # img2img / IP-Adapter on NoobAIEngine must refuse before worker dispatch
        # for both existing and nonexistent paths.
        seen_requests.clear()
        seed_img = tmp_path / "seed.png"
        seed_img.write_bytes(b"seed")
        missing_img = tmp_path / "missing.png"

        for init_path in (seed_img, missing_img):
            with pytest.raises(RuntimePolicyError, match="img2img"):
                eng.generate(
                    render_panels.PanelImageRequest(
                        prompt="ink wash mountain",
                        out_path=tmp_path / "i2i.png",
                        init_image=init_path,
                    )
                )
        for ref_path in (seed_img, missing_img):
            with pytest.raises(RuntimePolicyError, match="IP-Adapter"):
                eng.generate(
                    render_panels.PanelImageRequest(
                        prompt="ink wash mountain",
                        out_path=tmp_path / "ip.png",
                        reference_images=[ref_path],
                    )
                )
        assert seen_requests == []
    finally:
        compiled_route.set_worker("noobai-xl-1.1", None)


@pytest.mark.parametrize("engine_name", ["sdxl", "illustrious", "refined", "svd"])
def test_compute_resource_refusal_blocks_offload_engines_before_gpu_probe(
    engine_name: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ECHOTALES_RUNTIME_PROFILE", "research")
    refusal = compute.resource_refusal(engine_name)
    assert refusal is not None
    assert refusal.code is ErrorCode.RESOURCE_REFUSED
    assert "enable_model_cpu_offload" in str(refusal)


@pytest.mark.usefixtures("test_model_inventory")
def test_no_offload_and_cpu_native_paths_remain_allowed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ECHOTALES_RUNTIME_PROFILE", raising=False)
    assert render_panels.get_engine("stub") is not None
    assert render_motion.get_engine("stub") is not None
    assert get_video_engine("stub") is not None
    assert render_engine.renderer_spec("stub")["identity_status"] == "no_model"
    assert render_engine.renderer_spec("zimage")["backend"] == "zimage"
    assert render_engine.renderer_spec("klein")["backend"] == "klein"
    assert compute.resource_refusal("stub") is None

    # Stub render_batch works without touching GPU or network.
    assert render_engine.render_batch([], backend="stub") == []
    assert render_engine.render_batch([], backend="zimage") == []
    assert render_engine.render_batch([], backend="klein") == []


def test_render_engine_blocks_legacy_offload_backends() -> None:
    for backend in ("sdxl", "illustrious", "refined"):
        with pytest.raises(ValueError):
            render_engine.renderer_spec(backend)
        with pytest.raises(ValueError):
            render_engine.render_batch([], backend=backend)


def test_llm_preflight_refuses_oversized_model_that_would_cpu_offload(monkeypatch: pytest.MonkeyPatch) -> None:
    from echotales.pipeline.config import ModelBackend, Settings
    from echotales.pipeline.llm import client as llm_client

    monkeypatch.setattr(llm_client, "detect_vram_bytes", lambda: 8 * 1024**3)
    monkeypatch.setattr(
        httpx,
        "get",
        lambda *a, **kw: SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {"models": [{"name": "gemma2:9b", "size": 7 * 1024**3}]},
        ),
    )
    client = llm_client.ModelClient(settings=Settings(model_backend=ModelBackend.OLLAMA, llm_provider="ollama"))
    res = client.preflight()
    assert not res.available
    assert len(res.oversized) == 1
    assert "partially offload to CPU" in res.instructions()
