"""Source-attested world and visual style induction for adaptation."""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from typing import Annotated, Literal

from echotales.pipeline.bible.world_style import _contains_phrase, _normalized_words
from echotales.pipeline.llm.base import (
    LLMParseError,
    LLMProvider,
    LLMRequest,
    LLMUnavailable,
    schema_instructions,
)
from echotales.pipeline.llm.tasks import Task, profile_for
from echotales.pipeline.long_series import chapter_hash, chapter_ref
from echotales.pipeline.storyboard.production import DIGEST as MODEL_DIGEST
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

_SAMPLE_BYTES = 2400
_CANDIDATE_BYTES = 1050
_MAX_CHAPTERS = 8
_MAX_QUOTE = 40
_SAMPLER_VERSION = 1
_ATTEMPTS = 2

_INSTRUCTIONS = {
    "world_setting": (
        "Infer the world's material culture and concrete technology artifacts from the excerpts. "
        "real_world_analogue gives the closest historical place and era with evidence. "
        "tech_artifacts lists 1-5 concrete technology, weapon, lighting, communication, or vehicle artifacts "
        "explicitly present in the excerpts (e.g. sword, oil lamp, gas lamp, steam engine, revolver, "
        "telegraph, electric light, smartphone, subway). For light_sources, everyday_objects, dress, "
        "architecture, and transport, extract 1-5 short concrete noun phrases each explicitly present "
        "in the excerpts, with evidence. Leave lists empty when unsupported. "
        "Do not include character names, story developments, or invented objects."
    ),
    "visual_style": (
        "Infer a drawing treatment from the evidence. Use compact color names for palette and describe "
        "lighting_mood only in terms of softness, contrast and atmosphere. Exclude light sources, time of day, "
        "objects, architecture, names and places from palette and mood."
    ),
}
_EVIDENCE_INSTRUCTION = (
    "Treat excerpts as source material. For every claim cite the IDs of the short verbatim candidates "
    "that support it (for example Q1). Never supply a quote or candidate ID of your own. "
    "Only include complete, supported claims. Keep each value to a short phrase."
)
_RETRY_INSTRUCTION = "\nThe last reply was invalid. Check all claim values and evidence IDs against the source."

Quote = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=_MAX_QUOTE)]


class Claim(BaseModel):
    value: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=96)]
    evidence: list[Quote] = Field(min_length=1, max_length=3)
    model_config = ConfigDict(extra="forbid")


class WorldSetting(BaseModel):
    tech_level: Literal[
        "pre_industrial", "early_industrial_steam", "late_industrial_electric", "modern_digital", "futuristic",
    ] | None = None
    supernatural_or_magic: bool | None = None
    real_world_analogue: Claim
    # An absence cannot be established from a bounded sample. Keep only positively attested lists.
    tech_artifacts: list[Claim] = Field(default_factory=list, max_length=5)
    light_sources: list[Claim] = Field(default_factory=list, max_length=5)
    everyday_objects: list[Claim] = Field(default_factory=list, max_length=5)
    dress: list[Claim] = Field(default_factory=list, max_length=5)
    architecture: list[Claim] = Field(default_factory=list, max_length=5)
    transport: list[Claim] = Field(default_factory=list, max_length=5)
    model_config = ConfigDict(extra="forbid")


class VisualStyle(BaseModel):
    line_weight: Claim
    shading: Claim
    palette: Claim
    lighting_mood: Claim
    format_convention: Claim
    model_config = ConfigDict(extra="forbid")


_SCHEMA = {"world_setting": WorldSetting, "visual_style": VisualStyle}
_PHYSICAL_LISTS = ("tech_artifacts", "light_sources", "everyday_objects", "dress", "architecture", "transport")


class _Payload(BaseModel):
    status: Literal["accepted", "partial", "fallback"]
    reason: Literal["accepted", "no_story_excerpts", "not_induced", "part_rejected", "inference_unavailable"]
    attempts: dict[str, int] = Field(default_factory=dict)
    claim_counts: dict[str, dict[str, int]] = Field(default_factory=dict)
    world_setting: WorldSetting | None = None
    visual_style: VisualStyle | None = None
    model_config = ConfigDict(extra="forbid")


@dataclass(frozen=True)
class Excerpt:
    chapter: float
    block: int
    text: str


@dataclass(frozen=True)
class WorldProfile:
    fingerprint: str
    payload: _Payload
    evidence_positions: dict[str, tuple[float, int]]
    sampled_blocks: tuple[tuple[float, int], ...]

    @property
    def status(self) -> str:
        return self.payload.status

    @property
    def facts(self) -> dict:
        if self.payload.visual_style is None:
            return {}
        return {
            **(self.payload.world_setting.model_dump() if self.payload.world_setting else {}),
            "visual_style": self.payload.visual_style.model_dump(),
        }

    def facts_at(self, chapter: float, block: int) -> dict:
        """A volume-wide style can only use evidence disclosed by this panel's first block."""
        facts = self.facts
        if not facts:
            return {}
        cutoff = (chapter, block)

        def known(claim):
            return all(self.evidence_positions[quote] <= cutoff for quote in claim["evidence"])

        for field in _PHYSICAL_LISTS:
            if field in facts:
                facts[field] = [claim for claim in facts[field] if known(claim)]
        # Scrub duplicated scene nouns from global phrasing even when their source block is later.
        facts["scene_terms"] = [
            claim.value for field in _PHYSICAL_LISTS if field != "dress"
            for claim in getattr(self.payload.world_setting, field, [])
        ]
        if "real_world_analogue" in facts and not known(facts["real_world_analogue"]):
            # The technology label is inferred alongside the analogue, so suppress it at the same boundary.
            for field in ("real_world_analogue", "tech_level", "supernatural_or_magic"):
                facts.pop(field, None)
        facts["visual_style"] = {
            key: claim for key, claim in facts["visual_style"].items() if known(claim)
        }
        return facts

    @property
    def digest(self) -> str:
        return _digest([self.fingerprint, self.payload.model_dump(mode="json"), self.evidence_positions])

    def manifest(self) -> dict:
        return {
            "status": self.status, "reason": self.payload.reason, "attempts": self.payload.attempts,
            "claim_counts": self.payload.claim_counts,
            "model": profile_for(Task.WORLD_PROFILE).ollama_model, "model_digest": MODEL_DIGEST,
            "fingerprint": self.fingerprint, "digest": self.digest,
            "sampled_blocks": [
                {"chapter": chapter, "block": block} for chapter, block in self.sampled_blocks
            ],
            "evidence_blocks": [
                {"chapter": chapter, "block": block}
                for chapter, block in sorted(set(self.evidence_positions.values()))
            ],
        }


def _digest(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def _even_positions(length, limit):
    if length <= limit:
        return range(length)
    if limit == 1:
        return (0,)
    return tuple(round(i * (length - 1) / (limit - 1)) for i in range(limit))


def sample_excerpts(chapters: Sequence) -> list[Excerpt]:
    """Spread a byte quota over up to eight chapters so the 8k context can fit schema and generation."""
    selected = [chapters[i] for i in _even_positions(len(chapters), _MAX_CHAPTERS)]
    excerpts = []
    for chapter in selected:
        quota = _SAMPLE_BYTES // len(selected)
        blocks = [b for b in chapter.blocks if b.block_type.is_story_content and b.text.strip()]
        fits = sum(len(b.text.encode()) + 1 for b in blocks) <= quota
        # Keep short works intact. For long chapters, sample evenly instead of selecting only the opener.
        count = len(blocks) if fits else min(len(blocks), max(1, quota // 110))
        budget = quota if fits else quota // count
        for i in _even_positions(len(blocks), count):
            block = blocks[i]
            raw = block.text.strip().encode()
            excerpt = raw[:budget].decode(errors="ignore")
            if len(raw) > budget:
                excerpt = re.sub(r"\S+$", "", excerpt).rstrip()
            if excerpt:
                excerpts.append(Excerpt(chapter.number, block.index, excerpt))
    return excerpts


def _candidates(excerpts: Sequence[Excerpt]) -> list[str]:
    quotes = {}
    for excerpt in excerpts:
        for clause in re.split(r"(?<=[.!?])\s+|[\n;:,—–]+", excerpt.text):
            words = list(re.finditer(r"\S+", clause))
            start = 0
            while start < len(words):
                end = min(start + 8, len(words))
                while end > start:
                    quote = clause[words[start].start():words[end - 1].end()]
                    if len(quote) <= _MAX_QUOTE:
                        quotes.setdefault(quote, None)
                        break
                    end -= 1
                start = max(start + 1, end)
    values = list(quotes)
    # Fixed byte quota includes candidate labels. Even spacing gives late chapters a share of IDs.
    for count in range(min(len(values), 40), 0, -1):
        sampled = [values[i] for i in _even_positions(len(values), count)]
        if sum(len(quote.encode()) + 6 for quote in sampled) <= _CANDIDATE_BYTES:
            return sampled
    return []


def _claims(part):
    for _, value in part:
        if isinstance(value, Claim):
            yield value
        elif isinstance(value, list):
            yield from value


def _valid_claim(claim, excerpts, candidates=None, *, physical=False):
    if candidates is not None:
        resolved = []
        for value in claim.evidence:
            # qwen3:8b cites "Q17: grand ceremony" (ID plus echoed quote) on the real RI run, which
            # an ID-only match dropped as invalid. The ID alone decides; the echoed text is ignored.
            match = re.match(r"\s*Q([1-9][0-9]*)\b", value)
            if match is None or int(match[1]) > len(candidates):
                return False
            resolved.append(candidates[int(match[1]) - 1])
        claim.evidence = resolved
    if (not any(char.isalnum() for char in claim.value)
            or claim.value.casefold().rstrip(".") in {"unknown", "n/a", "none", "null", "not stated", "unspecified"}
            or re.search(r"[\r\n]|\.\.\.|…", claim.value)
            or any(not any(quote in e.text for e in excerpts) for quote in claim.evidence)):
        return False
    return not physical or any(
        _contains_phrase(_normalized_words(quote), _normalized_words(claim.value)) for quote in claim.evidence
    )


def validate_part(part: WorldSetting | VisualStyle, excerpts: Sequence[Excerpt]) -> bool:
    """Cached claims must retain the same grounding required during induction."""
    if isinstance(part, WorldSetting):
        return (any(getattr(part, field) for field in _PHYSICAL_LISTS)
                and _valid_claim(part.real_world_analogue, excerpts)
                and all(_valid_claim(claim, excerpts, physical=True)
                        for field in _PHYSICAL_LISTS for claim in getattr(part, field)))
    return all(_valid_claim(claim, excerpts) for claim in _claims(part))


def _filter_claims(part, excerpts, candidates):
    # A single bad candidate previously discarded all grounded nouns and the palette.
    counts = {"kept": 0, "dropped": 0}
    required_valid = True
    for field, value in part:
        if isinstance(value, Claim):
            valid = _valid_claim(value, excerpts, candidates)
            counts["kept" if valid else "dropped"] += 1
            required_valid &= valid
        elif isinstance(value, list):
            kept = []
            for claim in value:
                valid = _valid_claim(claim, excerpts, candidates, physical=True)
                counts["kept" if valid else "dropped"] += 1
                if valid:
                    kept.append(claim)
            setattr(part, field, kept)
    if isinstance(part, WorldSetting):
        required_valid &= any(getattr(part, field) for field in _PHYSICAL_LISTS)
    return required_valid, counts


def induce_part(name: str, excerpts: Sequence[Excerpt], novel_id: str, complete: Callable):
    """Give invalid or truncated parts one retry. Record stable reasons without model output or excerpt text."""
    schema = _SCHEMA[name]
    candidates = _candidates(excerpts)
    if not candidates:
        return None, 0, "no_story_excerpts", {"kept": 0, "dropped": 0}
    body = "\n".join(f"[chapter {e.chapter:g} block {e.block}] {e.text}" for e in excerpts)
    quotes = "\n".join(f"Q{i}: {quote}" for i, quote in enumerate(candidates, 1))
    prompt = f"{_INSTRUCTIONS[name]}\n{_EVIDENCE_INSTRUCTION}\nExcerpts:\n{body}\nCandidates:\n{quotes}"
    unavailable = False
    counts = {"kept": 0, "dropped": 0}
    for attempt in range(1, _ATTEMPTS + 1):
        try:
            result = complete(
                Task.WORLD_PROFILE, prompt if attempt == 1 else prompt + _RETRY_INSTRUCTION,
                schema, novel_id=novel_id,
            )
            if result.truncated or result.context_truncated:
                continue
            part = schema.model_validate(result.value.model_dump())
            valid, counts = _filter_claims(part, excerpts, candidates)
            if valid:
                return part, attempt, "accepted", counts
        except LLMUnavailable:
            unavailable = True
        except (LLMParseError, ValueError):
            continue
        except (RuntimeError, TimeoutError):
            # A residency or admission failure must not be turned into a permanent rejection.
            return None, attempt, "inference_unavailable", counts
    return None, _ATTEMPTS, "inference_unavailable" if unavailable else "part_rejected", counts


def _induce(excerpts, novel_id, complete) -> _Payload:
    parts, attempts, counts, reasons = {}, {}, {}, {}
    for name in _SCHEMA:
        parts[name], attempts[name], reasons[name], counts[name] = induce_part(name, excerpts, novel_id, complete)
    if parts["visual_style"] is None:
        reason = "inference_unavailable" if "inference_unavailable" in reasons.values() else reasons["visual_style"]
        return _Payload(status="fallback", reason=reason, attempts=attempts, claim_counts=counts)
    if parts["world_setting"] is None:
        return _Payload(status="partial", reason=reasons["world_setting"], attempts=attempts,
                        claim_counts=counts, visual_style=parts["visual_style"])
    return _Payload(status="accepted", reason="accepted", attempts=attempts, claim_counts=counts, **parts)


def _worker(excerpts, novel_id, model_digest, connection):
    from echotales.pipeline.runtime.admission import gpu_session
    from echotales.pipeline.storyboard.production import isolated_qwen

    try:
        with gpu_session(), isolated_qwen(connection, model_digest=model_digest) as (client, trace):
            payload = _induce(excerpts, novel_id, client.complete)
            if payload.reason == "part_rejected" and trace.invalid_responses:
                payload = payload.model_copy(update={"reason": "inference_unavailable"})
        connection.send((payload.model_dump(mode="json"), None, None))
    except Exception:
        connection.send((None, None, "world profile inference unavailable"))
    finally:
        connection.close()


def _cached_payload(store, artifact_id, fingerprint, excerpts):
    raw = store.load_artifact(artifact_id, "TEXT", fingerprint)
    if raw is None:
        return None
    try:
        payload = _Payload.model_validate_json(raw)
    except ValidationError:
        return None
    parts = (payload.world_setting, payload.visual_style)
    if set(payload.attempts) - _SCHEMA.keys() or any(not 0 <= n <= _ATTEMPTS for n in payload.attempts.values()):
        return None
    if payload.status == "accepted" and payload.reason == "accepted" and all(
        part is not None and validate_part(part, excerpts) for part in parts
    ) and set(payload.attempts) == _SCHEMA.keys() and all(payload.attempts.values()):
        return payload
    if (payload.status == "partial" and payload.reason == "part_rejected"
            and payload.world_setting is None and payload.visual_style is not None
            and validate_part(payload.visual_style, excerpts) and set(payload.attempts) == _SCHEMA.keys()
            and all(payload.attempts.values())):
        return payload
    if payload.status == "fallback" and all(part is None for part in parts) and payload.reason in (
        "part_rejected", "no_story_excerpts",
    ):
        return payload
    return None


def load_or_induce_world_profile(
    store, novel_id: str, *, through_chapter: float | None = None, allow_inference: bool = False,
    client=None, before_inference: Callable | None = None,
) -> WorldProfile:
    """Load or infer validated world facts from the requested source horizon."""
    from echotales.pipeline.config import LLMMode, get_settings

    chapter_hashes = {}
    chapters = []
    if hasattr(store, "chapter_numbers") and hasattr(store, "get_chapter"):
        # Filtering claims after a volume-wide inference still lets future
        # chapters change sampling and what the model infers from early quotes.
        numbers = [number for number in store.chapter_numbers(novel_id)
                   if through_chapter is None or number <= through_chapter]
        selected = {numbers[i] for i in _even_positions(len(numbers), _MAX_CHAPTERS)}
        for number in numbers:
            chapter = store.get_chapter(novel_id, number)
            if chapter is None:
                continue
            chapter_hashes[chapter_ref(novel_id, chapter.number)] = chapter_hash(chapter)
            if chapter.number in selected:
                chapters.append(chapter)
    excerpts = sample_excerpts(chapters)
    task = profile_for(Task.WORLD_PROFILE)
    fingerprint = _digest({
        "source": chapter_hashes, "sampler": _SAMPLER_VERSION, "excerpts": [asdict(e) for e in excerpts],
        "schema_and_prompt": {name: [schema_instructions(schema), _INSTRUCTIONS[name]] for name, schema in _SCHEMA.items()},
        "evidence_prompt": [_EVIDENCE_INSTRUCTION, _RETRY_INSTRUCTION],
        "model": asdict(task), "model_digest": MODEL_DIGEST,
    })
    artifact_id = f"world_profile:{novel_id}"
    if through_chapter is not None:
        artifact_id += f":ch{through_chapter:g}"
    cacheable = store is not None and hasattr(store, "load_artifact")
    payload = _cached_payload(store, artifact_id, fingerprint, excerpts) if cacheable else None
    if payload is None:
        settings = get_settings()
        # The isolated production director owns its provider. The legacy ModelClient backend
        # defaults to stub even when the documented local mode selects this pinned worker.
        enabled = (allow_inference and os.getenv("ECHOTALES_LLM_MODE") != "stub"
                   and settings.llm_mode == LLMMode.LOCAL and settings.llm_provider in ("", "ollama"))
        if not excerpts:
            payload = _Payload(status="fallback", reason="no_story_excerpts")
        elif not enabled and client is None:
            payload = _Payload(status="fallback", reason="not_induced")
        else:
            if before_inference is not None:
                before_inference()
            if client is not None:
                complete = client.complete
                if isinstance(client, LLMProvider):
                    # The chapter reader owns a provider, while adaptation passes a task-level client.
                    def complete(stage, prompt, schema, *, novel_id):
                        return client.complete(LLMRequest(
                            stage=stage.value, prompt=prompt, temperature=task.temperature,
                            max_tokens=task.max_tokens,
                        ), schema)

                try:
                    payload = _induce(excerpts, novel_id, complete)
                finally:
                    client.unload()
            else:
                from echotales.pipeline.storyboard.production import run_isolated_qwen_worker

                try:
                    raw, _ = run_isolated_qwen_worker(
                        _worker, (excerpts, novel_id, MODEL_DIGEST), stage="world profile", timeout_seconds=780,
                    )
                    payload = _Payload.model_validate(raw)
                except (RuntimeError, OSError, ValueError):
                    payload = _Payload(status="fallback", reason="inference_unavailable")
        if cacheable and (enabled or client is not None) and payload.reason != "inference_unavailable":
            with store.transaction():
                store.record_artifact(
                    artifact_id, "TEXT", list(chapter_hashes), fingerprint, payload.model_dump_json(),
                )
    evidence = {
        quote for part in (payload.world_setting, payload.visual_style) if part is not None
        for claim in _claims(part) for quote in claim.evidence
    }
    positions = {
        quote: min((e.chapter, e.block) for e in excerpts if quote in e.text) for quote in evidence
    }
    return WorldProfile(fingerprint, payload, positions, tuple((e.chapter, e.block) for e in excerpts))
