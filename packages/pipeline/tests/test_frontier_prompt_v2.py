"""Offline tests use invented chapter text exclusively."""
import json

import pytest

from scripts.eval import frontier_prompt_v2 as v2


@pytest.fixture
def index():
    return {"blocks": [{"index": 0, "text": 'Mira said, "The moon is blue."'}]}


def test_verification_and_retry(index):
    assert v2.verify_verbatim_quotes(index, ["The moon is blue."])["passed"]
    result = v2.verify_verbatim_quotes(index, ["The moon is blue.", "The moon looks blue."])
    assert not result["passed"]
    assert result["failures"] == [{"number": 2, "quote": "The moon looks blue."}]
    prompt = v2.retry_prompt(result["failures"])
    assert "numbers 2" in prompt and "looks blue" not in prompt


def test_locked_script_and_prompts():
    locked = v2.LockedScript("Page 1, panel 1", ("The moon is blue.",), ("The moon is blue.",))
    assert v2.LockedScript.deserialize(locked.serialize()).content_hash() == locked.content_hash()
    envelope = json.loads(locked.serialize())
    envelope["payload"]["script"] = "changed"
    with pytest.raises(ValueError, match="hash"):
        v2.LockedScript.deserialize(json.dumps(envelope))
    assert "manifest" in v2.drawing_prompt("chapter 1 page 1", locked, "native")
    assert "blank bubbles" in v2.drawing_prompt("chapter 1 page 1", locked, "art-only")
    bad = v2.LockedScript("panel", ("invented",), ("The moon is blue.",))
    with pytest.raises(ValueError, match="unverified"):
        v2.drawing_prompt("chapter 1", bad, "native")
    assert "invented chapter" in v2.extraction_prompt("invented chapter")
    assert "accepted" in v2.script_prompt("accepted evidence")


def test_atomic_stage_failure_preserves_old_file(tmp_path, monkeypatch):
    path = tmp_path / "script.json"
    path.write_text("old", encoding="utf-8")

    def fail_replace(*args):
        raise OSError("simulated crash before rename")

    monkeypatch.setattr(v2.os, "replace", fail_replace)
    with pytest.raises(OSError):
        v2.atomic_stage(path, "new")
    assert path.read_text(encoding="utf-8") == "old"
    assert list(tmp_path.iterdir()) == [path]
