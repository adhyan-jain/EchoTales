"""Unit tests for K1 split runner retry options (no GPU, no network)."""

from __future__ import annotations

import io
import json
import urllib.error

from scripts.diagnostic import part_k1_split as k1


def test_build_chat_options_default_and_repeat_retry():
    default_opts = k1.build_chat_options(repeat_retry=False)
    assert default_opts["temperature"] == 0.1
    assert default_opts["num_ctx"] == 8192
    assert default_opts["num_predict"] == k1.NUM_PREDICT
    assert "repeat_penalty" not in default_opts

    retry_opts = k1.build_chat_options(repeat_retry=True)
    assert retry_opts["temperature"] == 0.2
    assert retry_opts["repeat_penalty"] == 1.15
    assert retry_opts["num_ctx"] == 8192
    assert retry_opts["num_predict"] < k1.NUM_PREDICT


def test_call_ollama_retries_500_repeat_limit_with_penalty_and_lower_predict(monkeypatch):
    seen_payloads: list[dict] = []

    class FakeResp:
        def __init__(self, body: dict):
            self._data = json.dumps(body).encode()

        def read(self) -> bytes:
            return self._data

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def fake_urlopen(req, timeout=900):
        payload = json.loads(req.data.decode())
        seen_payloads.append(payload)
        if len(seen_payloads) == 1:
            raise urllib.error.HTTPError(
                req.full_url,
                500,
                "Internal Server Error",
                hdrs=None,
                fp=io.BytesIO(b'{"error":"prediction aborted, token repeat limit reached"}'),
            )
        return FakeResp({
            "message": {"content": '{"ok": true}'},
            "prompt_eval_count": 100,
            "eval_count": 20,
            "done_reason": "stop",
        })

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(k1.time, "sleep", lambda _: None)

    errors: list[dict] = []
    out, meta = k1.call_ollama(
        "ministral-3:8b",
        "PART: voice_music\n...",
        part="voice_music",
        errors=errors,
    )
    assert out == '{"ok": true}'
    assert len(seen_payloads) == 2
    assert seen_payloads[0]["options"]["temperature"] == 0.1
    assert seen_payloads[0]["options"]["num_predict"] == k1.NUM_PREDICT
    assert seen_payloads[1]["options"]["temperature"] == 0.2
    assert seen_payloads[1]["options"]["repeat_penalty"] == 1.15
    assert seen_payloads[1]["options"]["num_predict"] < k1.NUM_PREDICT
    assert len(errors) == 1 and errors[0]["http"] == 500
    assert meta["done_reason"] == "stop"


def test_sample_across_chapters_spreads_across_volume():
    chapters = [
        (ch, [f"Chapter {ch} block {i} with some world text." for i in range(20)])
        for ch in range(1, 11)
    ]
    texts, idx = k1.sample_across_chapters(chapters, budget=1200, max_chapters=5)
    assert sum(len(t) for t in texts) <= 1200
    assert len(texts) == len(idx) and len(texts) > 0
    joined = " ".join(texts)
    assert "Chapter 1 " in joined
    assert "Chapter 10 " in joined
    assert any(f"Chapter {c} " in joined for c in (4, 5, 6, 7))
