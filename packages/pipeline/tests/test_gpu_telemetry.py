import ctypes

import pytest
from echotales.pipeline.runtime import gpu_telemetry as telemetry


def test_v2_excludes_reserved_memory_and_rounds_used_up(monkeypatch):
    class Library:
        def nvmlDeviceGetMemoryInfo_v2(self, handle, pointer):
            info = ctypes.cast(pointer, ctypes.POINTER(telemetry.Memory)).contents
            assert info.version == ctypes.sizeof(telemetry.Memory) | (2 << 24)
            info.total = 8188 * 2**20
            info.reserved = 300 * 2**20
            info.used = 14 * 2**20 + 1
            info.free = info.total - info.reserved - info.used
            return 0

    monkeypatch.setattr(telemetry, '_device', lambda _: (Library(), ctypes.c_void_p(1)))
    assert telemetry.memory_mib() == (15, 8188)


def test_nvml_failure_is_explicit(monkeypatch):
    class Library:
        def nvmlDeviceGetMemoryInfo_v2(self, *args):
            return 999

    monkeypatch.setattr(telemetry, '_device', lambda _: (Library(), ctypes.c_void_p(1)))
    with pytest.raises(RuntimeError, match='999'):
        telemetry.memory_mib()
