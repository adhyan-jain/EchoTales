import os

import pytest
from echotales import worker_budget as budget
from echotales.pipeline.runtime import render_pool


@pytest.fixture(autouse=True)
def isolate_worker_budget(monkeypatch, tmp_path):
    real_open = os.open
    real_kib = budget._kib

    def isolated_open(path, flags, mode=0o777, **kwargs):
        text = str(path)
        if text.startswith('/tmp/echotales-') and '-worker-' in text:
            path = tmp_path / budget.Path(text).name
        return real_open(path, flags, mode, **kwargs)

    monkeypatch.setattr(os, 'open', isolated_open)
    monkeypatch.setattr(budget, '_kib', lambda path, key: 8 * 1024**2 if key == 'MemAvailable' else real_kib(path, key))
    monkeypatch.setattr(budget, '_stall', lambda: 0.0)


def _allow_worker(*_):
    pass


@pytest.mark.parametrize(("setting", "expected"), [(None, 2), ("1", 1), ("12", 3), ("0", 1)])
def test_limit(monkeypatch, setting, expected):
    monkeypatch.delenv("ECHOTALES_WORKERS", raising=False)
    if setting:
        monkeypatch.setenv("ECHOTALES_WORKERS", setting)
    assert budget.worker_count(14) == expected
    assert budget.worker_count(1) == 1


def test_admit_rechecks_ram_and_pressure(monkeypatch):
    samples = iter([100, budget.RAM_FLOOR_KIB, budget.RAM_FLOOR_KIB])
    pressure = iter([0, 12, 0])
    sleeps = []
    monkeypatch.setattr(budget, "_startup", lambda *_: None)
    monkeypatch.setattr(budget, "_kib", lambda *_: next(samples))
    monkeypatch.setattr(budget, "_stall", lambda: next(pressure))
    monkeypatch.setattr(budget.time, "sleep", sleeps.append)
    budget.admit()
    assert sleeps == [2, 2]


def test_pool_reuses_spawned_worker(monkeypatch):
    monkeypatch.setattr(budget, "admit", _allow_worker)
    monkeypatch.setenv("ECHOTALES_WORKERS", "1")
    with budget.cpu_pool(8) as pool:
        pid = pool.submit(os.getpid).result(timeout=20)
        assert pid != os.getpid()
        assert pool.submit(os.getpid).result(timeout=20) == pid


def test_render_stage_reuses_worker_and_releases_before_next_stage(monkeypatch):
    calls = []
    monkeypatch.setattr(render_pool, "admit", lambda: None)
    monkeypatch.setattr(render_pool.RenderPool, "exchange", lambda obj, job: calls.append((obj, job)))
    with render_pool.render_stage():
        render_pool.render([1], "klein")
        render_pool.render([2], "klein")
    with render_pool.render_stage():
        render_pool.render([3], "klein")
    assert calls[0][0] is calls[1][0] and calls[2][0] is not calls[0][0]


def test_no_nested_torch_compiler_pool():
    assert os.environ["TORCHINDUCTOR_COMPILE_THREADS"] == "1"


def test_linux_slots_do_not_overbook(monkeypatch):
    if not budget.sys.platform.startswith("linux"):
        pytest.skip("Linux file locks")
    monkeypatch.setenv("ECHOTALES_WORKERS", "1")
    monkeypatch.setattr(budget, "admit", lambda *_: None)

    def blocked(_seconds):
        raise TimeoutError("slot in use")

    monkeypatch.setattr(budget.time, "sleep", blocked)
    with budget.slots(), pytest.raises(TimeoutError, match="slot in use"), budget.slots():
        pytest.fail("second concurrent lease")
    with budget.slots():
        pass


def test_streamed_files_preserve_cbz(tmp_path):
    from echotales.pipeline.pages.export import export_pages
    from PIL import Image

    pages = [Image.new("RGB", (20, 40), color) for color in ("red", "green", "blue")]
    meta = dict(title="RI", series="RI", number="1", manga=False)
    *pngs, reference = export_pages(pages, tmp_path, "reference", ["png", "cbz"], **meta)
    actual, = export_pages(pngs, tmp_path, "streamed", ["cbz"], **meta)
    assert actual.read_bytes() == reference.read_bytes()


def test_resident_optional_stage_can_release_memory_after_bounded_wait(monkeypatch):
    monkeypatch.setattr(budget, '_startup', lambda *_: None)
    monkeypatch.setattr(budget, '_kib', lambda *_: 100)
    monkeypatch.setattr(budget, '_stall', lambda: 0)
    with pytest.raises(TimeoutError, match='release resident models'):
        budget.admit(timeout_seconds=0)
