"""Guide ControlNet memory release and fail-closed behaviour in LocalZImageWorker."""

from __future__ import annotations

import sys
import weakref
from contextlib import nullcontext
from types import SimpleNamespace

import pytest
from echotales.pipeline import workers_zimage
from echotales.pipeline.workers_contract import ImageWorkerRequest, _generate_solid_png_b64
from PIL import Image

TINY_PNG = _generate_solid_png_b64(8, 8)


class _FakeEmbed:
    def cuda(self):
        return self


class _FakeLatent:
    def to(self, _dtype):
        return self

    def __truediv__(self, _value):
        return self

    def __add__(self, _value):
        return self


class _FakeControlNet:
    pass


def _make_worker(monkeypatch, *, fail_on_call: int | None = None):
    state = {"load_calls": 0, "cnet_refs": [], "events": [], "plain_draws": 0, "vae_decodes": 0, "cp_calls": 0}

    def fake_load_controlnet():
        state["load_calls"] += 1
        cnet = _FakeControlNet()
        state["cnet_refs"].append(weakref.ref(cnet))
        return cnet

    def cnet_dead():
        return bool(state["cnet_refs"]) and all(ref() is None for ref in state["cnet_refs"])

    class FakeControlNetPipeline:
        def __init__(self, **kwargs):
            self.controlnet = kwargs["controlnet"]

        def __call__(self, **kwargs):
            state["cp_calls"] += 1
            if fail_on_call is not None and state["cp_calls"] == fail_on_call:
                raise ValueError("controlnet boom")
            return SimpleNamespace(images=_FakeLatent())

    class FakeVAE:
        dtype = object()
        config = SimpleNamespace(scaling_factor=1.0, shift_factor=0.0)

        def decode(self, _latent, return_dict=False):
            state["vae_decodes"] += 1
            state["events"].append(("vae_decode", cnet_dead()))
            return [object()]

    class FakePipe:
        scheduler = object()
        transformer = object()
        vae = FakeVAE()
        image_processor = SimpleNamespace(postprocess=lambda _img, output_type="pil": [Image.new("RGB", (8, 8))])

        def __call__(self, **kwargs):
            state["plain_draws"] += 1
            state["events"].append(("plain_draw", cnet_dead()))
            return SimpleNamespace(images=[Image.new("RGB", (8, 8))])

    fake_cuda = SimpleNamespace(
        reset_peak_memory_stats=lambda: None,
        max_memory_allocated=lambda: 0,
        empty_cache=lambda: None,
    )
    fake_torch = SimpleNamespace(
        cuda=fake_cuda,
        no_grad=nullcontext,
        Generator=lambda _dev: SimpleNamespace(manual_seed=lambda s: s),
    )
    monkeypatch.setitem(sys.modules, "torch", fake_torch)
    monkeypatch.setitem(sys.modules, "diffusers", SimpleNamespace(ZImageControlNetPipeline=FakeControlNetPipeline))
    monkeypatch.setattr(workers_zimage, "_verify_component", lambda _m, _n: None)
    monkeypatch.setattr(workers_zimage, "lora_args", lambda _env: None)

    worker = workers_zimage.LocalZImageWorker(root=".")
    monkeypatch.setattr(worker, "_check_gpu", lambda: None)
    monkeypatch.setattr(worker, "_encode", lambda reqs, _s=None: ([_FakeEmbed() for _ in reqs], [{"tokens": 1} for _ in reqs], [{} for _ in reqs]))
    monkeypatch.setattr(worker, "_ensure_pipe", lambda: FakePipe())
    monkeypatch.setattr(worker, "_load_controlnet", fake_load_controlnet)
    return worker, state


def _req(seed: int, guided: bool) -> ImageWorkerRequest:
    return ImageWorkerRequest(prompt="p", width=64, height=64, seed=seed, control_image_b64=TINY_PNG if guided else None)


def test_controlnet_freed_before_decode_and_plain_draw_and_preserves_order(monkeypatch):
    worker, state = _make_worker(monkeypatch)
    requests = [_req(10, guided=False), _req(20, guided=True), _req(30, guided=True)]

    responses = worker.generate_many(requests)

    assert state["load_calls"] == 1
    assert state["events"] == [("plain_draw", True), ("vae_decode", True), ("vae_decode", True)]
    assert [r.seed for r in responses] == [10, 20, 30]
    assert "controlnet" not in responses[0].conditioning_source
    assert "controlnet" in responses[1].conditioning_source
    assert "controlnet" in responses[2].conditioning_source


def test_controlnet_failure_raises_naming_seed_without_unguided_draw(monkeypatch):
    worker, state = _make_worker(monkeypatch, fail_on_call=1)
    requests = [_req(10, guided=False), _req(222, guided=True)]

    with pytest.raises(RuntimeError, match="222"):
        worker.generate_many(requests)

    assert state["plain_draws"] == 0
    assert state["vae_decodes"] == 0
    assert all(ref() is None for ref in state["cnet_refs"])


def test_batch_without_control_images_never_loads_controlnet(monkeypatch):
    worker, state = _make_worker(monkeypatch)
    responses = worker.generate_many([_req(1, guided=False), _req(2, guided=False)])

    assert state["load_calls"] == 0
    assert [r.seed for r in responses] == [1, 2]
