"""Read device-wide memory through NVML without launching monitoring processes."""
import atexit
import ctypes
import os
from functools import lru_cache


class Memory(ctypes.Structure):
    _fields_ = [('version', ctypes.c_uint), ('total', ctypes.c_ulonglong),
                ('reserved', ctypes.c_ulonglong), ('free', ctypes.c_ulonglong), ('used', ctypes.c_ulonglong)]


def _check(code):
    if code:
        raise RuntimeError(f'NVML query failed with code {code}')


@lru_cache(maxsize=1)
def _device(pid):
    library = ctypes.CDLL('libnvidia-ml.so.1')
    _check(library.nvmlInit_v2())
    try:
        count = ctypes.c_uint()
        _check(library.nvmlDeviceGetCount_v2(ctypes.byref(count)))
        if count.value != 1:
            raise RuntimeError('exactly one GPU is required')
        handle = ctypes.c_void_p()
        _check(library.nvmlDeviceGetHandleByIndex_v2(ctypes.c_uint(0), ctypes.byref(handle)))
    except BaseException:
        library.nvmlShutdown()
        raise
    atexit.register(library.nvmlShutdown)
    return library, handle


def memory_mib():
    library, handle = _device(os.getpid())
    info = Memory()
    info.version = ctypes.sizeof(Memory) | (2 << 24)
    _check(library.nvmlDeviceGetMemoryInfo_v2(handle, ctypes.byref(info)))
    if not info.total or info.used > info.total:
        raise RuntimeError('invalid GPU memory values')
    return (info.used + 2**20 - 1) // 2**20, info.total // 2**20
