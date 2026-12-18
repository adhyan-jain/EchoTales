"""Durable, content-bound checkpoints for validated local directing calls.

Only an exact request/schema/model/source match can be reused. These are model
answers, not accepted storyboards; all source and production gates still run.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict
from pathlib import Path

from echotales.pipeline.llm.base import LLMResult
from echotales.pipeline.llm.tasks import profile_for
from echotales.pipeline.persistence import atomic_write


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


class CheckpointClient:
    def __init__(self, client, root: Path, *, source_key: str, model_digest: str):
        self.client = client
        self.root = root
        self.source_key = source_key
        self.model_digest = model_digest
        self.hits = 0
        self.live_calls = 0

    def __getattr__(self, name):
        return getattr(self.client, name)

    def complete(self, task, prompt, schema, **kwargs):
        request = {"version": 1, "task": task.value, "prompt": prompt,
                   "schema": schema.model_json_schema(), "kwargs": kwargs,
                   "profile": asdict(profile_for(task)), "model": self.client.model_for(task),
                   "model_digest": self.model_digest, "source_key": self.source_key}
        key = _digest(request)
        path = self.root / (key + ".json")
        try:
            entry = json.loads(path.read_text())
            answer = entry["answer"]
            if (entry["request_digest"] != key or entry["answer_digest"] != _digest(answer)
                    or answer["model"] != request["model"]):
                raise ValueError("invalid directing checkpoint")
            value = schema.model_validate(answer["value"])
            self.hits += 1
            # Zero current inference cost; original usage is retained on disk.
            return LLMResult(value=value, model=answer["model"], tier=answer["tier"], done_reason="checkpoint")
        except (OSError, ValueError, KeyError, TypeError):
            pass
        result = self.client.complete(task, prompt, schema, **kwargs)
        self.live_calls += 1
        if result.model != request["model"]:
            raise ValueError("director checkpoint model mismatch")
        if not result.truncated and not result.context_truncated:
            answer = {"value": result.value.model_dump(mode="json"), "model": result.model,
                      "tier": result.tier, "original_prompt_tokens": result.prompt_tokens,
                      "original_completion_tokens": result.completion_tokens,
                      "original_latency_ms": result.latency_ms}
            atomic_write(path, json.dumps({"request_digest": key, "answer_digest": _digest(answer),
                                         "answer": answer}, indent=2, ensure_ascii=False))
        return result
