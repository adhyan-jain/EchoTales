from __future__ import annotations

import io
import json
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest
from echotales.pipeline.render import compiled_route
from echotales.pipeline.render.panels import PanelImageRequest
from echotales.pipeline.runtime import gpu_worker
from echotales.pipeline.runtime.admission import AdmissionError


def test_production_compiled_route_uses_admitted_worker_and_records_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    request = PanelImageRequest(prompt="misty harbor", out_path=tmp_path / "p.png")
    key = "z-image-turbo"
    monkeypatch.setattr(compiled_route, "_INJECTED_WORKERS", set())
    monkeypatch.setattr(
        gpu_worker,
        "run_compiled_batch",
        lambda *args, **kwargs: (
            [0],
            [{"seed": 12, "gpu_session_peak_vram_mib": 7100, "zero_swap_cgroup": True}],
            [{"last_conditioned": True, "last_conditioning_source": "character-reference"}],
            [{"peak_vram_mib": 7100}],
        ),
    )
    worker = SimpleNamespace(stats=[])
    monkeypatch.setattr(compiled_route, "worker_for", lambda model_key: worker)
    monkeypatch.setattr(compiled_route, "_DEFAULT_WORKER_FACTORY", compiled_route.worker_for)

    failed = compiled_route.generate_compiled_batch(
        [request], [[("panel", "misty harbor")]], key, greyscale=False
    )

    assert failed == [request]
    assert worker.stats == [
        {"seed": 12, "gpu_session_peak_vram_mib": 7100, "zero_swap_cgroup": True}
    ]
    assert request.last_conditioned is True
    assert request.last_conditioning_source == "character-reference"


def test_gpu_worker_requires_zero_swap_scope_before_launch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    request = PanelImageRequest(prompt="private local prompt", out_path=tmp_path / "p.png")
    monkeypatch.setattr(gpu_worker, "zero_swap_active", lambda: False)
    monkeypatch.setattr(gpu_worker.shutil, "which", lambda _: None)

    with pytest.raises(AdmissionError, match="systemd-run is unavailable"):
        gpu_worker.run_compiled_batch(
            [request], [[("panel", request.prompt)]], "z-image-turbo", greyscale=False
        )


def test_gpu_worker_launches_only_a_zero_swap_scoped_child(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    request = PanelImageRequest(prompt="local story content", out_path=tmp_path / "p.png")
    captured: dict[str, object] = {}
    response = {
        "ok": True,
        "failed_indexes": [],
        "stats": [],
        "request_metadata": [{"last_conditioned": False, "last_conditioning_source": ""}],
        "gpu_sessions": [{"peak_vram_mib": 6300}],
    }

    monkeypatch.setattr(gpu_worker, "zero_swap_active", lambda: False)
    monkeypatch.setattr(gpu_worker.shutil, "which", lambda _: "/usr/bin/systemd-run")

    def fake_run(command, **kwargs):  # type: ignore[no-untyped-def]
        captured["command"] = command
        captured["payload"] = json.loads(kwargs["input"])
        return SimpleNamespace(returncode=0, stdout=json.dumps(response), stderr="")

    monkeypatch.setattr(gpu_worker.subprocess, "run", fake_run)

    failed, stats, metadata, measurements = gpu_worker.run_compiled_batch(
        [request], [[("panel", "local story content")]], "z-image-turbo", greyscale=False
    )

    command = captured["command"]
    assert command[:5] == ["/usr/bin/systemd-run", "--user", "--scope", "-p", "MemorySwapMax=0"]
    assert command[-2:] == ["-m", "echotales.pipeline.runtime.gpu_worker"]
    assert captured["payload"]["requests"][0]["prompt"] == "local story content"
    assert failed == [] and stats == [] and metadata[0]["last_conditioned"] is False
    assert measurements == [{"peak_vram_mib": 6300}]


def test_gpu_child_returns_session_measurements_and_panel_failures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    request = PanelImageRequest(prompt="a remembered place", out_path=tmp_path / "p.png")
    request.last_conditioned = True
    request.last_conditioning_source = "location-plate"
    payload = {
        "requests": [gpu_worker._json_value(request)],
        "sections": [[("panel", "a remembered place")]],
        "model_key": "z-image-turbo",
        "greyscale": False,
    }
    stdout = io.StringIO()
    worker = SimpleNamespace(stats=[])

    @contextmanager
    def fake_session():  # type: ignore[no-untyped-def]
        yield {"peak_vram_mib": 7020, "baseline_vram_mib": 80, "total_vram_mib": 8188}

    def fake_generate(requests, sections, model_key, *, greyscale):  # type: ignore[no-untyped-def]
        worker.stats.append({"seed": requests[0].seed, "seconds": 1.2})
        return requests

    monkeypatch.setattr(gpu_worker.sys, "stdin", io.StringIO(json.dumps(payload)))
    monkeypatch.setattr(gpu_worker.sys, "stdout", stdout)
    monkeypatch.setattr("echotales.pipeline.runtime.admission.gpu_session", fake_session)
    monkeypatch.setattr("echotales.pipeline.render.compiled_route.worker_for", lambda _: worker)
    monkeypatch.setattr(
        "echotales.pipeline.render.compiled_route._generate_compiled_batch_inline", fake_generate
    )

    assert gpu_worker._child_main() == 0
    result = json.loads(stdout.getvalue())
    assert result["failed_indexes"] == [0]
    assert result["stats"][0]["gpu_session_peak_vram_mib"] == 7020
    assert result["stats"][0]["zero_swap_cgroup"] is True
    assert result["request_metadata"] == [
        {"last_conditioned": True, "last_conditioning_source": "location-plate"}
    ]
    assert result["gpu_sessions"] == [
        {"peak_vram_mib": 7020, "baseline_vram_mib": 80, "total_vram_mib": 8188}
    ]
