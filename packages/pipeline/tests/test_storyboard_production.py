from types import SimpleNamespace

import pytest
from echotales.pipeline.storyboard import production


def test_generation_timeout_terminates_worker_and_isolated_server(monkeypatch):
    class Receiver:
        def __init__(self):
            self.poll_calls = 0

        def poll(self, _timeout):
            self.poll_calls += 1
            return self.poll_calls == 1

        def recv(self):
            return ("server_pid", 99999999)

        def close(self):
            pass

    class Sender:
        def close(self):
            pass

    class Worker:
        def __init__(self):
            self.alive = False
            self.terminated = False
            self.killed = False
            self.exitcode = None
            self.join_timeouts = []

        def start(self):
            self.alive = True

        def is_alive(self):
            return self.alive

        def terminate(self):
            self.terminated = True
            self.alive = False
            self.exitcode = -15

        def join(self, timeout=None):
            self.join_timeouts.append(timeout)

        def kill(self):
            self.killed = True
            self.alive = False
            self.exitcode = -9

    receiver, worker = Receiver(), Worker()

    class Context:
        def Pipe(self, duplex=False):
            assert duplex is False
            return receiver, Sender()

        def Process(self, **kwargs):
            return worker

    monkeypatch.setattr(production.multiprocessing, "get_context", lambda _kind: Context())
    with pytest.raises(RuntimeError, match="storyboard generation timed out"):
        production.generate_board(SimpleNamespace(path="synthetic.db"), "synthetic", 1, timeout_seconds=0.01)
    assert worker.terminated


def test_worker_cleanup_escalates_with_only_bounded_joins():
    class StuckWorker:
        exitcode = None

        def __init__(self):
            self.alive = True
            self.join_timeouts = []
            self.terminated = False
            self.killed = False

        def is_alive(self):
            return self.alive

        def join(self, timeout=None):
            self.join_timeouts.append(timeout)

        def terminate(self):
            self.terminated = True

        def kill(self):
            self.killed = True
            self.alive = False

    worker = StuckWorker()
    production._stop_worker(worker, None)
    assert worker.terminated and worker.killed
    assert worker.join_timeouts == [
        production.WORKER_CLEANUP_TIMEOUT_SECONDS,
        production.PROCESS_TERMINATE_TIMEOUT_SECONDS,
        production.PROCESS_TERMINATE_TIMEOUT_SECONDS,
    ]


def test_ollama_group_shutdown_waits_then_escalates(monkeypatch):
    signals = []
    exists = iter([True, True, False, False])
    monkeypatch.setattr(production, "_ollama_group_alive", lambda _pid: True)
    monkeypatch.setattr(production, "_process_group_exists", lambda _pid: next(exists))
    monkeypatch.setattr(production, "OLLAMA_TERMINATE_TIMEOUT_SECONDS", 1)
    monkeypatch.setattr(production.time, "monotonic", lambda: 0)
    monkeypatch.setattr(production.time, "sleep", lambda _delay: None)
    monkeypatch.setattr(production.os, "killpg", lambda _pid, sig: signals.append(sig))
    production._terminate_ollama_group(4242)
    assert signals == [production.signal.SIGTERM]


def test_ollama_group_shutdown_escalates_after_deadline(monkeypatch):
    signals = []
    monkeypatch.setattr(production, "_ollama_group_alive", lambda _pid: True)
    monkeypatch.setattr(production, "_process_group_exists", lambda _pid: True)
    monkeypatch.setattr(production, "OLLAMA_TERMINATE_TIMEOUT_SECONDS", 0)
    monkeypatch.setattr(production.os, "killpg", lambda _pid, sig: signals.append(sig))
    production._terminate_ollama_group(4242)
    assert signals == [production.signal.SIGTERM, production.signal.SIGKILL]


@pytest.mark.parametrize("timeout", [0, -1, True, "fast"])
def test_generation_timeout_must_be_positive_number(timeout):
    with pytest.raises(ValueError, match="timeout_seconds must be positive"):
        production.generate_board(object(), "synthetic", 1, timeout_seconds=timeout)
