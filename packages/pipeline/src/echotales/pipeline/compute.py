"""How heavy a run may be and where it runs: `ECHOTALES_COMPUTE`, and two provider switches under it.

    ECHOTALES_COMPUTE = local-low | local-high
        local-low   (default) a laptop. One model resident at a time, a memory check before a render, previews before
                    full chapters, a smaller director context.
        local-high  a workstation. The pipeline as it was built: full chapters, the director's own context, no extra
                    guards.

    ECHOTALES_LLM_PROVIDER   = ollama | stub
    ECHOTALES_IMAGE_PROVIDER = local | stub
        Each, when set, overrides what the compute preset would pick. Unset: ollama (or the existing
        ECHOTALES_MODEL_BACKEND) and the local diffusion engine.

Hosted providers were removed on 2026-12-05 (D71, owner rule: local models only, at runtime and in every gate): the
`cloud` preset, Anthropic, the OpenAI-compatible gateway, Gemini, OpenRouter and RunPod. `tests/test_no_api_clients.py`
fails if a hosted client or endpoint comes back.

Why compute is one value: the pieces only make sense together. A preview tier without the memory guard is just a smaller
crash.

Why `local-low` is the default: the development machine has an 8 GB GPU and ran out of memory mid-render (2026-10-02,
and again on 2026-10-18 with 20 GB of swap in use before the first panel). A safe default that can be loosened beats a
fast one that freezes the desktop. `ECHOTALES_COMPUTE=local-high` restores the original behaviour.

What `local-low` changes, and what it does not (measured 2026-10-18 unless stated):
  * **Sequential models.** The director (ollama) runs to completion and is unloaded before the image model loads,
    whatever `render.direction_first` says. Never both at once.
  * **Memory guard.** A local render is refused when available RAM is below `low_compute_min_free_ram_mb` or the GPU is
    busy, with the numbers, instead of starting and taking the desktop down.
  * **Tiers.** A render defaults to a preview (`preview_scenes`, 3 scenes, about ten images) unless the caller asks
    for the full chapter. Scenes, not images: `--max-panels` caps scenes and each gets one to three.
  * **Director context.** `low_compute_num_ctx` (4096): at the configured 8192 `gemma2:9b` was 9.5 GB and 2 GB spilled
    into system RAM; at 4096 it is 8.1 GB with 0.7 GB spilled. The longest director prompt measured for LotM chapter 1
    is about 3,400 tokens at a pessimistic 3 characters per token, so nothing is truncated.
  * **Not changed: the director's model.** The repo measured `qwen2.5:7b` ignoring the director's negative rules where
    `gemma2:9b` held them (EVOLUTION, RI ch1), so a smaller model is only used if `low_compute_director_model` is set.
  * **Not implemented: a faster few-step image model.** None is installed here and none was compared.

Nothing here reads or sends a key: no provider needs one.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from echotales.pipeline import gpu, runtime_policy
from echotales.pipeline.engines import registry as engine_registry
from echotales.pipeline.errors import ErrorCode, Refusal

LOCAL_LOW = "local-low"
LOCAL_HIGH = "local-high"
MODES = (LOCAL_LOW, LOCAL_HIGH)

# The engine lists below come from `engines/registry.py`: one entry per engine instead of a list per file.
LLM_PROVIDERS = engine_registry.llm_providers()
IMAGE_PROVIDERS = engine_registry.image_providers()

#: Engines that load a diffusion model onto the local GPU.
LOCAL_ENGINES = engine_registry.local_image_engines()
#: Video engines that load a model onto the local GPU. They share the card with nothing: the owner's rule is "under
#: about 500 MB in use", far stricter than the 1500 MB the image engines tolerate, because a 7.0 GB peak on an 8 GB
#: card leaves no room for another process (EVOLUTION 4.146 probe).
VIDEO_ENGINES = frozenset(engine_registry.names("video", surface="anime-video", where="gpu"))
VIDEO_GPU_BUSY_MB = 500
#: Available RAM needed to start one: the probe's T5 encode bottomed out at 4.0 GB available and loading peaks at 5-7 GB
#: of mapped file pages, on a machine with 4.4-5 GB free; the worker itself aborts under 2 GB.
VIDEO_MIN_FREE_RAM_MB = 3500

#: Images per scene as measured: 10 scenes of LotM chapter 1 produced 33 images (2026-10-18). A scene's budget is 1 to 3
#: (`render/scenes.py`), plus crowd cuts.
IMAGES_PER_SCENE = 3.3

#: Seconds per image on the development laptop (RTX 4060 Laptop 8 GB, NoobAI XL at 35 steps, ~1.1 s/step, 2026-10-18),
#: image generation only (the director adds a few minutes). A guide for the Studio's "about N minutes", not a promise; None where nothing was measured.
SECONDS_PER_PANEL: dict[str, float | None] = dict(engine_registry.seconds_per_image())


def _norm(value: str | None) -> str:
    return re.sub(r"[\s_]+", "-", (value or "").strip().lower())


def parse_mode(value: str | None) -> str:
    """Normalise whatever was typed into one of `MODES`; an unknown value is an error, not a quiet default."""
    raw = _norm(value)
    runtime_policy.require_local_compute_mode(raw)
    aliases = {"": LOCAL_LOW, "local": LOCAL_LOW, "low": LOCAL_LOW, "laptop": LOCAL_LOW, "high": LOCAL_HIGH,
               "workstation": LOCAL_HIGH}
    mode = aliases.get(raw, raw)
    if mode not in MODES:
        raise ValueError(f"ECHOTALES_COMPUTE={value!r} is not one of {', '.join(MODES)}")
    return mode


def _provider(
    value: str | None,
    allowed: tuple[str, ...],
    name: str,
    *,
    kind: str,
    settings: object | None = None,
) -> str:
    raw = _norm(value)
    runtime_policy.require_provider_allowed(kind, raw, env_var=name, settings=settings)
    if raw and raw not in allowed:
        raise ValueError(f"{name}={value!r} is not one of {', '.join(allowed)}")
    return raw


@dataclass(frozen=True, slots=True)
class ComputePolicy:
    mode: str
    llm_provider: str
    image_provider: str
    local_image_engine: str
    preview_scenes: int
    full_scenes: int
    low_num_ctx: int
    low_director_model: str
    min_free_ram_mb: int
    #: `render.director_model` (config.json): beats both the task profile and `low_director_model`.
    director_model_override: str = ""

    @property
    def low(self) -> bool:
        return self.mode == LOCAL_LOW

    @property
    def default_tier(self) -> str:
        return "preview" if self.low else "full"

    @property
    def force_sequential(self) -> bool:
        """Run the director to completion and unload it before the image model loads."""
        return self.low

    @property
    def default_engine(self) -> str:
        """The image engine this configuration uses unless a caller names one."""
        return self.local_image_engine if self.image_provider == "local" else self.image_provider

    def scenes_for(self, tier: str | None) -> int:
        """How many scenes a render of this tier covers (`render_panels(max_panels=...)` caps scenes, not images)."""
        return self.preview_scenes if (tier or self.default_tier) == "preview" else self.full_scenes

    def director_num_ctx(self, configured: int) -> int:
        """The context window for the director: capped in `local-low`, as configured otherwise."""
        return min(configured, self.low_num_ctx) if self.low else configured

    def director_model(self, profile_model: str) -> str:
        """The director's ollama model: `render.director_model` if set, else the profile's, unless `local-low` was given a smaller one."""
        if self.director_model_override:
            return self.director_model_override
        return (self.low_director_model or profile_model) if self.low else profile_model

    def http_engines(self) -> list[str]:
        """Image engines the Studio offers and the server accepts: the local list, or only the stub."""
        if self.image_provider == "local":
            return engine_registry.studio_local_engines()
        return ["stub"]

    def estimate_seconds(self, engine: str, scenes: int, density: str = "beat") -> float | None:
        per = SECONDS_PER_PANEL.get(engine)
        images = DENSITY_IMAGES_PER_SCENE.get(density, IMAGES_PER_SCENE)
        return None if per is None else round(per * images * scenes)


def policy(settings: object | None = None) -> ComputePolicy:
    from echotales.pipeline.config import get_settings

    s = settings or get_settings()
    mode = parse_mode(getattr(s, "compute", LOCAL_LOW))
    llm = _provider(getattr(s, "llm_provider", ""), LLM_PROVIDERS, "ECHOTALES_LLM_PROVIDER", kind="llm", settings=s)
    image = _provider(getattr(s, "image_provider", ""), IMAGE_PROVIDERS, "ECHOTALES_IMAGE_PROVIDER", kind="image", settings=s)
    if not llm:
        # An explicit choice wins; then the long-standing ECHOTALES_MODEL_BACKEND.
        llm = str(getattr(s.model_backend, "value", s.model_backend))
    if not image:
        image = "local"
    return ComputePolicy(
        director_model_override=str(getattr(s, "render_director_model", "") or ""),
        mode=mode, llm_provider=llm, image_provider=image,
        local_image_engine=_norm(getattr(s, "local_image_engine", "noobai")) or "noobai",
        preview_scenes=int(s.preview_scenes), full_scenes=int(s.full_scenes),
        low_num_ctx=int(s.low_compute_num_ctx), low_director_model=str(s.low_compute_director_model or ""),
        min_free_ram_mb=int(s.low_compute_min_free_ram_mb),
    )


def available_ram_mb() -> int | None:
    """MemAvailable from /proc/meminfo in MiB, or None where it cannot be read (not Linux)."""
    try:
        with open("/proc/meminfo", encoding="ascii") as fh:
            for line in fh:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) // 1024
    except (OSError, ValueError, IndexError):
        pass
    return None


def resource_refusal(engine: str, pol: ComputePolicy | None = None, *, http: bool = False) -> str | None:
    """Why a render with `engine` should not start now, or None. Used by the CLI and the server alike.

    `http=True` (the server) also refuses an engine this configuration did not select; the CLI keeps allowing any
    engine by name, as it always has, because the person at the keyboard is the opt-in.
    """
    pol = pol or policy()
    if engine == "stub":
        return None
    try:
        runtime_policy.require_no_cpu_offload(engine)
    except runtime_policy.RuntimePolicyError as exc:
        return Refusal(str(exc), ErrorCode.RESOURCE_REFUSED)
    if engine in VIDEO_ENGINES:
        return _video_refusal()
    if http and engine not in pol.http_engines():
        return Refusal(
            f"engine {engine!r} is not enabled on this server (ECHOTALES_IMAGE_PROVIDER={pol.image_provider}); "
            f"enabled: {', '.join(pol.http_engines())}",
            ErrorCode.RESOURCE_REFUSED,
        )
    if engine not in LOCAL_ENGINES:
        return None
    if pol.image_provider != "local":
        return Refusal(
            f"ECHOTALES_IMAGE_PROVIDER is {pol.image_provider}, so the local engine {engine!r} is off; "
            "set it to local (or ECHOTALES_COMPUTE=local-low) to use the GPU",
            ErrorCode.RESOURCE_REFUSED,
        )

    status = gpu.gpu_status()
    if status is None:
        return Refusal(
            f"engine {engine!r} needs an NVIDIA GPU, and none was found on the server", ErrorCode.RESOURCE_REFUSED
        )
    if not status.free:
        return Refusal(
            f"the GPU is busy ({status.describe()}); stop what is using it, or queue the stub engine",
            ErrorCode.GPU_BUSY,
        )
    if pol.low:
        free = available_ram_mb()
        if free is not None and free < pol.min_free_ram_mb:
            return Refusal(
                f"only {free} MiB of RAM is available (local-low needs {pol.min_free_ram_mb}); close other "
                "applications, or set ECHOTALES_COMPUTE=local-high to skip this check",
                ErrorCode.RESOURCE_REFUSED,
            )
    return None


def voice_refusal(engine: str) -> str | None:
    """Why a voice job with this TTS engine should not start now, or None.

    A local GPU engine (Chatterbox) loads its model onto the card, and an outside process holding it made the model
    crash mid-chapter (security review). The stub engine never touches the GPU, so they are not checked.
    """
    if engine not in engine_registry.names("tts", where="gpu"):
        return None
    status = gpu.gpu_status()
    why: str | None = None
    code = ErrorCode.RESOURCE_REFUSED
    if status is None:
        why = f"engine {engine!r} needs an NVIDIA GPU, and none was found on the server"
    elif not status.free:
        why = f"the GPU is busy ({status.describe()}); stop what is using it, or use the stub voice engine"
        code = ErrorCode.GPU_BUSY
    return Refusal(why, code) if why else None


def _video_refusal() -> str | None:
    """Why a local video run should not start now. Applies in every compute mode: the limits are the card's."""
    status = gpu.gpu_status()
    if status is None:
        return Refusal("the local video engine needs an NVIDIA GPU, and none was found", ErrorCode.RESOURCE_REFUSED)
    if status.used_mb > VIDEO_GPU_BUSY_MB:
        return Refusal(
            f"the GPU is busy ({status.describe()}; the video model needs it under {VIDEO_GPU_BUSY_MB} MiB); "
            "stop what is using it first",
            ErrorCode.GPU_BUSY,
        )
    free = available_ram_mb()
    if free is not None and free < VIDEO_MIN_FREE_RAM_MB:
        return Refusal(
            f"only {free} MiB of RAM is available (the video model needs {VIDEO_MIN_FREE_RAM_MB}); close other "
            "applications first",
            ErrorCode.RESOURCE_REFUSED,
        )
    return None


#: Panel density: how many story blocks (roughly paragraphs) share one picture. "beat" is what every render so far
#: used, a moment per image; "dense" draws every block. The audiobook is the whole text either way, so this only
#: decides how much of it is illustrated (decision of 2026-10-31: offer both in the frontend).
DENSITY_BLOCKS_PER_PANEL = {"beat": 4, "dense": 1}
DEFAULT_DENSITY = "beat"
#: Images per scene by density. Only "beat" was measured (3.3, LotM ch1); "dense" is the chunk-size ratio applied to
#: it and must be re-measured on a real dense render before the estimate is trusted.
DENSITY_IMAGES_PER_SCENE = {"beat": 3.3, "dense": 3.3 * 4}


def default_image_engine() -> str:
    """The image engine a request that names none gets: the configured real engine (NoobAI locally), never a flat
    placeholder. Every default used to say "stub", so the Studio, the reference sheets and a bare `render` drew solid
    colours unless the caller knew to name an engine (owner, 2026-10-31). The stub is still chosen explicitly, and is
    what the preset resolves to in `ECHOTALES_LLM_MODE=stub`, the deterministic CI mode."""
    return policy().default_engine


def density_error(density: str) -> str | None:
    """A message when `density` is not one of the known values, else None."""
    if density in DENSITY_BLOCKS_PER_PANEL:
        return None
    return f"unknown density {density!r}; use one of {sorted(DENSITY_BLOCKS_PER_PANEL)}"
