"""Track A prompts are byte-identical after the capability seam (plan "Model x architecture", Step 0.3).

The hash below was computed BEFORE `ModelCapabilities` was wired into claims / speakers_pass / adjudicate /
storyboard windows. A provider with no `capabilities` (every Track A provider) must reproduce it exactly; a larger
`ModelCapabilities` must only ever grow the caps, never shrink them.
"""

from __future__ import annotations

import contextlib
import hashlib
import importlib
import json
from types import SimpleNamespace

from echotales.core.models import DiscoursePosition, Prominence, Self
from echotales.core.store import Store
from echotales.pipeline.knowledge import claims
from echotales.pipeline.llm.base import (
    LLMProvider,
    ModelCapabilities,
    capability_scale,
    clear_provider_override,
    register_provider_override,
)
from echotales.pipeline.reader import speakers_pass as sp
from echotales.pipeline.storyboard import inputs as sbi

adj = importlib.import_module("echotales.pipeline.resolve.adjudicate")  # the package re-exports the function under this name

GOLDEN_SHA256 = "86ea8c55ac6b9ad0d4048a451ed3743059a371ddf7870047abca7199e01cdd2c"


def _blocks(n: int) -> list[SimpleNamespace]:
    return [SimpleNamespace(index=i, block_type=SimpleNamespace(is_story_content=True), text=f"Block {i} " + ("word " * 120) + '"Hello," said Person00.') for i in range(n)]


def _prompts() -> dict[str, object]:
    out: dict[str, object] = {}
    wins = claims._windows_for_chapter(_blocks(40))
    out["claims_windows"] = [w[0] for w in wins]
    out["claims_prompt"] = claims._prompt_window([f"Ent{i:02d}" for i in range(60)], wins[0][0])

    store = Store(":memory:")
    store.add_novel("n", "N", "x", "epub")
    names = [f"Person{i:02d}" for i in range(20)]
    for i, name in enumerate(names):
        store.add_self(Self(id=f"n:self:{i}", novel_id="n", canonical_label=name,
                            first_attested_pos=DiscoursePosition(chapter=1, offset=0), prominence=Prominence.RECURRING))
    cast = sp.build_cast(store, "n", " ".join(names), 1.0)
    out["speaker_cast"] = [e.name for e in cast]
    chapter = SimpleNamespace(blocks=_blocks(12))
    out["speaker_windows"] = sp.windows(chapter, tagged=False)

    captured: list[str] = []

    class _Router:
        def complete(self, request, schema, **kw):  # type: ignore[no-untyped-def]
            captured.append(request.prompt)
            raise RuntimeError("stop after the prompt is built")

    req = adj.AdjudicationRequest(group_id="g", surface="Bob", context="c" * 3000, chapter=3.0, candidates=[])
    with contextlib.suppress(RuntimeError):
        adj.adjudicate(req, _Router(), {}, None, novel_id="n")  # type: ignore[arg-type]
    out["adjudicate_prompt"] = captured[0]

    inp = SimpleNamespace(block_ids=list(range(60)), blocks={i: "w " * 30 for i in range(60)})
    scene = SimpleNamespace(block_from=0, block_to=59)
    out["storyboard_windows"] = sbi.windows(inp, scene)  # type: ignore[arg-type]
    return out


def _sha(obj: object) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()


def test_default_provider_prompts_are_byte_identical() -> None:
    clear_provider_override()
    assert _sha(_prompts()) == GOLDEN_SHA256


class _Big(LLMProvider):
    tier = "api"
    track = "B"
    capabilities = ModelCapabilities(context_tokens=200_000, max_output_tokens=8192)
    model = "big"  # type: ignore[assignment]

    def complete(self, request, schema):  # type: ignore[no-untyped-def]
        raise NotImplementedError


def test_larger_capabilities_only_grow_the_caps() -> None:
    base = _prompts()
    register_provider_override(_Big())
    try:
        assert capability_scale() > 1.0
        big = _prompts()
    finally:
        clear_provider_override()
    assert len(big["speaker_cast"]) > len(base["speaker_cast"])  # type: ignore[arg-type]
    assert len(big["claims_windows"]) < len(base["claims_windows"])  # type: ignore[arg-type]
    assert len(big["adjudicate_prompt"]) > len(base["adjudicate_prompt"])  # type: ignore[arg-type]
    assert len(big["storyboard_windows"]) < len(base["storyboard_windows"])  # type: ignore[arg-type]
    assert "at most 5 relations and 7 claims" in base["claims_prompt"]  # type: ignore[operator]
    assert "at most 5 relations and 7 claims" not in big["claims_prompt"]  # type: ignore[operator]
    assert len(big["claims_prompt"]) > len(base["claims_prompt"])  # type: ignore[arg-type]
