"""Run one engine in its own venv as a long-lived worker so the repo .venv never needs the engine's dependencies.

Why a subprocess: IndexTTS wants torch 2.8 / py3.11, CosyVoice torch 2.3.1 / py3.10, Chatterbox torch 2.6; none may be
installed into the repo .venv. Each engine module is both the adapter (imported by the harness, stdlib only) and the worker
(run with the engine venv's python as `python <module>.py --worker`), which loads the model once and answers JSON lines.
Importing an adapter module never imports torch and never touches the GPU.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
ENV = ROOT / "data" / "scratch" / "diagnostic" / "tts_env"

try:  # imported as scripts.diagnostic.tts_adapters.<engine> by the harness, or run as a plain script by the worker
    from scripts.diagnostic.tts_bakeoff import NotInstalled, TestLine, prompt_for  # noqa: F401
except ImportError:  # worker venv has no repo on sys.path
    class NotInstalled(RuntimeError):  # type: ignore[no-redef]
        pass


class ProcAdapter:
    def __init__(self, name: str, supports_tags: bool, module_file: str, weights_marker: str, tag_map: dict[str, str] | None = None):
        self.name, self.supports_tags = name, supports_tags
        self.module_file, self.tag_map = module_file, tag_map or {}
        self.py = ENV / name / "bin" / "python"
        self.weights = ENV / "weights" / name
        self.marker = self.weights / weights_marker
        self._proc: subprocess.Popen | None = None

    def _check(self) -> None:
        if not self.py.exists():
            raise NotInstalled(f"{self.name}: venv missing at {self.py} (run tts_adapters/install_envs.sh)")
        if not self.marker.exists():
            raise NotInstalled(f"{self.name}: weights incomplete, {self.marker.name} not found in {self.weights}")

    def _text(self, line, ref_audio) -> str:
        """Map the harness tag vocabulary to the engine's; an unmapped tag is dropped, never spoken aloud."""
        if not line.nonverbal_tag:
            return line.text
        mapped = self.tag_map.get(line.nonverbal_tag)
        return f"{mapped} {line.text}" if mapped else line.text

    def synthesize(self, line, ref_audio: Path | None, out_path: Path) -> Path:
        self._check()
        if self._proc is None:
            # -I would also drop PYTHONPATH the worker needs for the engine's own repo, so it is set explicitly there
            self._proc = subprocess.Popen(
                [str(self.py), self.module_file, "--worker"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1
            )
        req = {"text": self._text(line, ref_audio), "tone": line.breakdown_tone, "ref": str(ref_audio) if ref_audio else None, "out": str(out_path)}
        assert self._proc.stdin and self._proc.stdout
        self._proc.stdin.write(json.dumps(req) + "\n")
        self._proc.stdin.flush()
        reply = json.loads(self._proc.stdout.readline() or '{"ok": false, "error": "worker exited"}')
        if not reply.get("ok"):
            raise RuntimeError(reply.get("error", "worker failure"))
        return out_path

    def close(self) -> None:
        if self._proc is not None:
            self._proc.terminate()
            self._proc = None


def worker_loop(load) -> None:
    """`load()` returns synth(text, tone, ref, out). Peak VRAM is printed to stderr per reply for the run log."""
    proto_out = sys.stdout
    sys.stdout = sys.stderr
    synth = load()
    for raw in sys.stdin:
        req = json.loads(raw)
        try:
            synth(req["text"], req.get("tone"), req.get("ref"), req["out"])
            msg: dict = {"ok": True}
        except Exception as exc:  # reported to the harness as an `error` row, then the loop continues
            msg = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        proto_out.write(json.dumps(msg) + "\n")
        proto_out.flush()
