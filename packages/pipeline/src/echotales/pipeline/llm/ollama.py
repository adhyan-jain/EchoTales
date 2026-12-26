"""Local provider backed by ollama.

The bulk tier. Runs a quantized 7-8B model on the development GPU, which is
enough for the high-volume, low-ambiguity passes (span classification, mention
sweeps) but not for adjudicating a genuinely hard identity decision -- that is
what the escalation ladder is for.

Two accommodations for small models, both deliberate:

- ollama's ``format`` parameter takes a JSON Schema and constrains decoding,
  which removes most malformed-JSON failures at the source.
- The schema is *also* rendered into the prompt. Constrained decoding fixes
  syntax, not comprehension; showing the field names materially improves
  whether the values mean anything.
"""

from __future__ import annotations

import contextlib
import os
import re
import time
from dataclasses import replace

import httpx
from echotales.core.loss_audit import record_interstage_loss
from echotales.pipeline.llm.base import (
    LLMError,
    LLMProvider,
    LLMRequest,
    LLMResult,
    LLMUnavailable,
    SchemaT,
    parse_into,
    schema_instructions,
)

DEFAULT_HOST = "http://localhost:11434"
DEFAULT_MODEL = "qwen2.5:7b-instruct"

_THINK_BLOCK = re.compile(r"<think>.*?(?:</think>|\Z)", re.DOTALL)


def split_think(text: str) -> tuple[str, str]:
    """(reasoning trace, final answer) of a model reply that carries its trace inline as <think>...</think>.

    Scene segmentation v5 lets the model reason before the JSON; a trace can contain braces and half-formed
    JSON, so `extract_json` must only ever see what follows it. An unterminated trace (the token cap hit mid-thought)
    leaves an empty answer, which the caller treats as a failed call rather than guessing a cut out of the thoughts.
    """
    trace = "".join(m.group(0) for m in _THINK_BLOCK.finditer(text))
    return trace, _THINK_BLOCK.sub("", text).strip()


class OllamaProvider(LLMProvider):
    tier = "local"

    def __init__(
        self,
        model: str = DEFAULT_MODEL,
        host: str | None = None,
        *,
        timeout: float = 180.0,
        num_ctx: int = 8192,
    ) -> None:
        self._model = model
        self.host = (host or os.environ.get("OLLAMA_HOST") or DEFAULT_HOST).rstrip("/")
        from echotales.pipeline import runtime_policy

        runtime_policy.require_local_host(self.host, surface="ollama")
        # Long default timeout: an 8B model on a laptop GPU running an 8k
        # context is slow, and a spurious timeout mid-run would escalate a
        # perfectly answerable case to the paid tier and skew the report.
        self.timeout = timeout
        self.num_ctx = num_ctx
        self._client = httpx.Client(timeout=timeout)

    @property
    def model(self) -> str:
        return self._model

    def available(self) -> bool:
        try:
            resp = self._client.get(f"{self.host}/api/tags", timeout=3.0)
            resp.raise_for_status()
            models = {m.get("name", "") for m in resp.json().get("models", [])}
        except Exception:
            return False
        # ollama reports "qwen2.5:7b-instruct"; accept a bare family name too.
        return any(m == self._model or m.startswith(f"{self._model}:") for m in models)

    def complete(self, request: LLMRequest, schema: type[SchemaT]) -> LLMResult[SchemaT]:
        prompt = f"{request.prompt}\n\n{schema_instructions(schema)}"
        body = {
            "model": self._model,
            "prompt": prompt,
            "system": request.system,
            "stream": False,
            "format": schema.model_json_schema(),
            "options": {
                "temperature": request.temperature,
                "num_ctx": self.num_ctx,
                "num_predict": request.max_tokens,
                **request.extra.get("options", {}),
            },
        }
        if self._model.startswith("qwen3"):
            # qwen3 thinks by default; a reasoning trace under a schema `format` and a 1500-token cap either
            # truncates the JSON or leaks into it. Only this family gets the flag so every other model's request
            # stays identical to the recorded reader runs.
            body["think"] = False
        if request.extra.get("think") is True:
            # Per-request opt-in (segment v5: one whole-chapter call). Never a provider-wide switch: every other
            # stage keeps the forced think=False above, so recorded runs of those stages do not change.
            body["think"] = True
            # Measured on qwen3:8b (v5): with a schema `format` ollama constrains decoding from the first token and the
            # model skips its reasoning entirely (7 tokens, empty trace). So a thinking request goes out without
            # `format`; the schema is still rendered into the prompt and the JSON is parsed after the trace.
            body.pop("format", None)
        started = time.perf_counter()
        try:
            resp = self._client.post(f"{self.host}/api/generate", json=body)
            resp.raise_for_status()
        except httpx.HTTPError as exc:
            raise LLMUnavailable(f"ollama request failed: {exc}") from exc

        data = resp.json()
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        prompt_tokens = int(data.get("prompt_eval_count", 0))
        completion_tokens = int(data.get("eval_count", 0))
        done_reason = str(data.get("done_reason", "") or "")
        hit_length = done_reason == "length"
        hit_ctx = self.num_ctx > 0 and prompt_tokens >= self.num_ctx
        if hit_length or hit_ctx:
            # Ollama stops on num_predict (done_reason="length") or silently slides/drops early prompt tokens at num_ctx.
            dropped: list[str] = []
            if hit_length:
                dropped.append("completion")
            if hit_ctx:
                dropped.append("prompt_context")
            record_interstage_loss(
                "llm.ollama",
                dropped_fields=dropped,
                dropped_clauses=[schema.__name__],
                reason=f"done_reason={done_reason!r} prompt_tokens={prompt_tokens} num_ctx={self.num_ctx}",
                kind="truncation",
                context={
                    "model": self._model,
                    "schema": schema.__name__,
                    "done_reason": done_reason,
                    "prompt_tokens": prompt_tokens,
                    "completion_tokens": completion_tokens,
                    "num_ctx": self.num_ctx,
                    "max_tokens": request.max_tokens,
                },
            )
        # With think=true ollama returns the trace in a separate `thinking` field; some builds leave it inline.
        _trace, answer = split_think(data.get("response", ""))
        value = parse_into(schema, answer)
        return LLMResult(
            value=value,
            model=self._model,
            tier=self.tier,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            latency_ms=elapsed_ms,
            truncated=hit_length,
            context_truncated=hit_ctx,
            done_reason=done_reason,
        )

    def unload(self) -> None:
        """Evict the model from GPU VRAM (keep_alive=0) so diffusion never shares the 8 GB card."""
        with contextlib.suppress(httpx.HTTPError):
            self._client.post(
                f"{self.host}/api/generate",
                json={"model": self._model, "keep_alive": 0},
                timeout=15.0,
            )

    def close(self) -> None:
        self._client.close()


class PatientOllama(OllamaProvider):
    """For runs nobody watches: a failed or cut-off answer is asked again, differently and with more room.

    At temperature 0 or a fixed seed the same request fails the same way on every rerun, so one bad answer would stop a
    chapter for good. All layers go to the card (`num_gpu`): when it is too full the call fails and is tried again,
    where ollama's default would put the rest in system RAM without saying so.
    """

    tries = 3
    wait = 20.0

    def complete(self, request: LLMRequest, schema: type[SchemaT]) -> LLMResult[SchemaT]:
        options = {"num_gpu": 999, **request.extra.get("options", {})}
        for k in range(self.tries):
            if k:
                options = {**options, "seed": int(options.get("seed", 0)) + 100 * k,
                           "temperature": max(float(options.get("temperature", request.temperature)), 0.3)}
            asked = replace(request, max_tokens=request.max_tokens * (k + 1), extra={**request.extra, "options": options})
            try:
                return super().complete(asked, schema)
            except LLMError as exc:
                if k == self.tries - 1:
                    raise
                print(f"{request.stage}: asked again after {type(exc).__name__}: {str(exc)[:200]}", flush=True)
                if isinstance(exc, LLMUnavailable):
                    time.sleep(self.wait)
        raise AssertionError("unreachable")
