from types import SimpleNamespace

import pytest
from echotales.pipeline.storyboard import production


@pytest.mark.usefixtures("test_model_inventory")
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


@pytest.mark.parametrize('scale', [0, -0.5, 2, True, float('nan')])
def test_replan_scale_rejects_unsafe_budgets_before_source_access(scale):
    from echotales.pipeline.storyboard.director import build_storyboard

    with pytest.raises(ValueError, match='window_scale'):
        build_storyboard(None, None, 'original', 1, window_scale=scale)


def test_rejected_draft_is_saved_separately_from_accepted_storyboards(tmp_path, monkeypatch):
    import json

    from echotales.pipeline import paths
    from echotales.pipeline.storyboard.schema import Storyboard

    monkeypatch.setattr(paths, 'SCRATCH_DIR', tmp_path)
    board = Storyboard(novel_id='original', chapter=1)
    report = SimpleNamespace(as_dict=lambda: {'llm_calls': 1})
    diagnostic = production._save_failed_storyboard(
        board, report, ['missing source block coverage'], {'missing_blocks': [2]}, 1.0)
    saved = json.loads(diagnostic.read_text())
    assert saved['status'] == 'rejected'
    assert saved['source_diagnostics']['missing_blocks'] == [2]
    assert saved['board']['novel_id'] == 'original'
    assert not list(tmp_path.rglob('manifest.json'))
