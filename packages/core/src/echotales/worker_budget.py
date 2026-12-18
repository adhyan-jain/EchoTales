"""Shared local work budget. No ML imports in the scheduler."""
import multiprocessing
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from functools import lru_cache
from pathlib import Path

RAM_FLOOR_KIB = 2 * 1024**2


def worker_count(requested=3):
    try:
        limit = int(os.environ.get("ECHOTALES_WORKERS", "2"))
    except ValueError as exc:
        raise ValueError("ECHOTALES_WORKERS must be an integer") from exc
    return max(1, min(3, limit, requested))


def _kib(path, key):
    try:
        for line in Path(path).read_text().splitlines():
            if line.startswith(key + ":"):
                return int(line.split()[1])
    except (OSError, ValueError, IndexError):
        pass
    return None


@lru_cache(maxsize=8)
def _startup(pid, count):
    rss = _kib("/proc/self/status", "VmRSS")
    print(f"EchoTales pid={pid} workers={count} limit={worker_count()} "
          f"RSS={rss // 1024 if rss is not None else '?'} MiB", file=sys.stderr, flush=True)


def _stall():
    try:
        line = Path("/proc/pressure/memory").read_text().splitlines()[0]
        return float(line.split()[1].split("=")[1])
    except (OSError, IndexError, ValueError):
        return 0.0


def admit(count=1, *, timeout_seconds=None):
    started = time.monotonic()
    _startup(os.getpid(), count)
    paused = False
    while True:
        available = _kib("/proc/meminfo", "MemAvailable")
        pressure = _stall()
        if (available is None or available >= RAM_FLOOR_KIB) and pressure < 10:
            return
        if not paused:
            print(f"EchoTales paused, available KiB={available}, memory PSI avg10={pressure}%",
                  file=sys.stderr, flush=True)
            paused = True
        if timeout_seconds is not None and time.monotonic() - started >= timeout_seconds:
            raise TimeoutError("RAM admission timed out; release resident models before retrying")
        time.sleep(2)


@contextmanager
def slots(count=1):
    """Reserve a whole pool before launch. No waiting while holding partial slots."""
    if sys.platform == "linux":
        import fcntl
        while True:
            with ExitStack() as locks:
                reserved = 0
                for i in range(worker_count()):
                    path = f"/tmp/echotales-{os.getuid()}-worker-{i}.lock"
                    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
                    locks.callback(os.close, fd)
                    try:
                        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    except BlockingIOError:
                        continue
                    reserved += 1
                    if reserved == count:
                        admit(count)
                        yield
                        return
            time.sleep(.5)
    else:
        admit(count)
        yield


@contextmanager
def io_pool(max_workers):
    count = worker_count(max_workers)
    with slots(count), ThreadPoolExecutor(max_workers=count, initializer=admit) as executor:
        yield executor


@contextmanager
def cpu_pool(max_workers):
    count = worker_count(max_workers)
    with slots(count), ProcessPoolExecutor(
        max_workers=count, mp_context=multiprocessing.get_context("spawn"), initializer=admit
    ) as executor:
        yield executor
