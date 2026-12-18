import json

import pytest
from echotales.pipeline.llm.base import LLMResult
from echotales.pipeline.llm.tasks import Task
from echotales.pipeline.storyboard.checkpoints import CheckpointClient
from pydantic import BaseModel


class Answer(BaseModel):
    number: int


class Client:
    def __init__(self):
        self.calls = 0
        self.truncated = False

    def model_for(self, task):
        return "local-8b"

    def complete(self, task, prompt, schema, **kwargs):
        self.calls += 1
        return LLMResult(value=Answer(number=7), model="local-8b", tier="local",
                         prompt_tokens=20, completion_tokens=5, latency_ms=30,
                         truncated=self.truncated)


def test_restart_reuses_only_exact_validated_calls(tmp_path):
    provider = Client()
    first = CheckpointClient(provider, tmp_path, source_key="source-a", model_digest="weights-a")
    result = first.complete(Task.STORYBOARD, "same scene", Answer, system="director")
    assert result.prompt_tokens == 20 and provider.calls == 1
    second = CheckpointClient(provider, tmp_path, source_key="source-a", model_digest="weights-a")
    cached = second.complete(Task.STORYBOARD, "same scene", Answer, system="director")
    assert cached.value == result.value
    assert cached.prompt_tokens == cached.completion_tokens == cached.latency_ms == 0
    assert provider.calls == 1 and second.hits == 1 and second.live_calls == 0
    second.complete(Task.STORYBOARD, "different scene", Answer, system="director")
    assert provider.calls == 2


@pytest.mark.parametrize("change", ["source", "weights", "system", "schema", "corrupt"])
def test_changed_inputs_or_damaged_checkpoints_do_not_reuse(tmp_path, change):
    provider = Client()
    cache = CheckpointClient(provider, tmp_path, source_key="a", model_digest="b")
    cache.complete(Task.STORYBOARD, "scene", Answer, system="director")
    if change == "corrupt":
        path = next(tmp_path.glob("*.json"))
        entry = json.loads(path.read_text())
        entry["answer"]["value"]["number"] = 999
        path.write_text(json.dumps(entry))
    source = "different" if change == "source" else "a"
    weights = "different" if change == "weights" else "b"
    system = "different" if change == "system" else "director"

    class OtherAnswer(Answer):
        note: str = ""

    cache = CheckpointClient(provider, tmp_path, source_key=source, model_digest=weights)
    cache.complete(Task.STORYBOARD, "scene", OtherAnswer if change == "schema" else Answer, system=system)
    assert provider.calls == 2 and cache.hits == 0


def test_truncated_answers_are_not_checkpointed(tmp_path):
    provider = Client()
    provider.truncated = True
    cache = CheckpointClient(provider, tmp_path, source_key="a", model_digest="b")
    cache.complete(Task.STORYBOARD, "scene", Answer)
    assert list(tmp_path.iterdir()) == []
