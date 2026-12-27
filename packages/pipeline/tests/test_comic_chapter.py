"""The one-command chapter run on fakes: no server, model, GPU or novel text."""

import contextlib
import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest
from echotales.pipeline.storyboard.style_sheet import sheet_path

REPO = Path(__file__).resolve().parents[3]


@pytest.fixture
def comic(monkeypatch):
    monkeypatch.syspath_prepend(str(REPO / "scripts" / "eval"))
    spec = importlib.util.spec_from_file_location("comic_chapter_test", REPO / "scripts" / "comic_chapter.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "wait_gpu", lambda limit=0: None)
    return module


def _run(comic, monkeypatch, tmp_path, *extra, fail="", style=True):
    """Run main with every child process recorded instead of started."""
    calls = []

    @contextlib.contextmanager
    def server(log):
        yield {}

    def child(command, env):
        calls.append(command)
        return SimpleNamespace(returncode=3 if fail and any(a.endswith(fail) for a in command) else 0)

    monkeypatch.setattr(comic, "private_ollama", server)
    monkeypatch.setattr(comic.subprocess, "run", child)
    code = comic.main(["--novel", "invented", "--chapter", "2", "--root", str(tmp_path),
                       *(["--style-file", "style.txt"] if style else []),
                       "--out-suffix", "t", *extra])
    return code, calls


def _scripts(calls):
    return [Path(next(a for a in c if a.endswith(".py"))).name for c in calls]


def test_steps_run_in_order_and_only_guarded_ones_forbid_swap(comic, monkeypatch, tmp_path):
    code, calls = _run(comic, monkeypatch, tmp_path)
    assert code == 0
    assert _scripts(calls) == ["chapter_read_run.py", "chapter_setup_run.py", "comic_pictures_run.py"]
    assert ["MemorySwapMax=0" in c for c in calls] == [False, True, True]


def test_a_failing_step_stops_the_run_with_its_exit_code(comic, monkeypatch, tmp_path):
    code, calls = _run(comic, monkeypatch, tmp_path, fail="chapter_setup_run.py")
    assert code == 3
    assert _scripts(calls) == ["chapter_read_run.py", "chapter_setup_run.py"]


def test_an_existing_contract_is_not_read_again(comic, monkeypatch, tmp_path):
    contract = tmp_path / "story_contracts" / "invented" / "ch2.json"
    contract.parent.mkdir(parents=True)
    contract.write_text("{}")
    sheet = sheet_path(tmp_path, "invented")
    sheet.parent.mkdir(parents=True)
    sheet.write_text('{"period": "Bronze Age river delta"}')
    _, calls = _run(comic, monkeypatch, tmp_path, "--stop-after", "setup")
    assert _scripts(calls) == ["chapter_setup_run.py"]


def test_a_current_contract_only_needs_the_missing_sheet(comic, monkeypatch, tmp_path):
    contract = tmp_path / "story_contracts" / "invented" / "ch2.json"
    contract.parent.mkdir(parents=True)
    contract.write_text("{}")
    code, calls = _run(comic, monkeypatch, tmp_path, style=False)
    assert code == 0
    assert _scripts(calls) == ["chapter_read_run.py", "chapter_setup_run.py", "comic_pictures_run.py"]
    assert "--sheet-only" in calls[0]
    assert all("--style-file" not in call for call in calls)


def test_a_half_written_contract_is_read_again(comic, monkeypatch, tmp_path):
    contract = tmp_path / "story_contracts" / "invented" / "ch2.json"
    contract.parent.mkdir(parents=True)
    contract.write_text('{"scenes": [')
    _, calls = _run(comic, monkeypatch, tmp_path, "--stop-after", "read")
    assert _scripts(calls) == ["chapter_read_run.py"]


def test_the_server_is_stopped_after_a_failure(comic, monkeypatch, tmp_path):
    signals = []
    sock = SimpleNamespace(bind=lambda address: None, getsockname=lambda: ("127.0.0.1", 4243))
    monkeypatch.setattr(comic.socket, "socket", lambda: contextlib.nullcontext(sock))
    server = SimpleNamespace(pid=4242, poll=lambda: None, wait=lambda timeout=None: 0)
    monkeypatch.setattr(comic.subprocess, "Popen", lambda *a, **k: server)
    reply = contextlib.nullcontext()
    reply.close = lambda: None
    monkeypatch.setattr(comic.urllib.request, "urlopen", lambda *a, **k: reply)
    monkeypatch.setattr(comic.os, "killpg", lambda pid, sig: signals.append((pid, sig)))
    with pytest.raises(KeyboardInterrupt), comic.private_ollama(tmp_path / "server.log") as env:
        assert env["LLAMA_ARG_CACHE_RAM"] == "0"
        assert env["OLLAMA_HOST"] == env["ECHOTALES_LLM_LOCAL_HOST"] != "http://127.0.0.1:11434"
        raise KeyboardInterrupt
    assert signals == [(4242, comic.signal.SIGTERM)]
