"""Central, fail-closed runtime compliance gate for EchoTales/Phantasia.

Non-negotiable product rule:
  - Production novel adaptation runs locally only (local GPU, Ollama, local Diffusers,
    lightweight native CPU tools, and deterministic test stubs).
  - Hosted/frontier providers and cloud compute are blocked in production before any
    client or network call.
  - Frontier/hosted evaluation baselines are permitted only when the developer
    explicitly selects the research/evaluation profile (`ECHOTALES_RUNTIME_PROFILE=research`).
"""

from __future__ import annotations

import os
import re
from urllib.parse import urlparse

PRODUCTION_PROFILE = "production"
RESEARCH_PROFILE = "research"
RUNTIME_PROFILES = (PRODUCTION_PROFILE, RESEARCH_PROFILE)
RUNTIME_PROFILE_ENV = "ECHOTALES_RUNTIME_PROFILE"

_LOCAL_HOSTNAMES = frozenset({"localhost", "127.0.0.1", "::1"})

#: Explicit allowlists of local/stub providers permitted in production runtime.
#: Any provider outside these sets is blocked fail-closed in production mode.
LOCAL_LLM_PROVIDERS = frozenset({"ollama", "stub"})
LOCAL_LLM_TIERS = frozenset({"local", "stub"})
LOCAL_IMAGE_PROVIDERS = frozenset(
    {
        "local",
        "stub",
        "noobai",
        "illustrious",
        "sdxl",
        "manga",
        "refined",
        "zimage",
        "klein",
        "z-image-turbo",
        "anima",
        "noobai-xl-1.1",
        "illustrious-xl-0.1",
    }
)
LOCAL_AUDIO_PROVIDERS = frozenset({"stub", "chatterbox", "pocket"})
LOCAL_VIDEO_PROVIDERS = frozenset({"stub", "stills", "ltx-local", "wan", "ltx", "svd"})

_ALLOWED_BY_KIND: dict[str, frozenset[str]] = {
    "llm": LOCAL_LLM_PROVIDERS,
    "image": LOCAL_IMAGE_PROVIDERS,
    "audio": LOCAL_AUDIO_PROVIDERS,
    "tts": LOCAL_AUDIO_PROVIDERS,
    "video": LOCAL_VIDEO_PROVIDERS,
    "motion": LOCAL_VIDEO_PROVIDERS,
}

HOSTED_PROVIDERS = frozenset(
    {
        "anthropic",
        "openai",
        "gemini",
        "openrouter",
        "runpod",
        "gateway",
        "groq",
        "together",
        "fireworks",
        "mistral",
        "cohere",
        "azure",
        "vertex",
        "fal",
        "replicate",
        "stability",
        "midjourney",
        "dalle",
        "elevenlabs",
        "polly",
        "cartesia",
        "playht",
        "google",
        "wan-cloud",
        "runway",
        "kling",
        "pika",
        "sora",
        "luma",
        "veo",
    }
)
HOSTED_COMPUTE_MODES = frozenset({"cloud", "runpod", "remote"})

#: Reachable legacy engines whose implementation depends on `enable_model_cpu_offload()`
#: and has no no-offload equivalent. Blocked fail-closed in all profiles (including
#: `research`): research mode preserves provenance/provider overrides, never hardware offload.
CPU_OFFLOAD_ENGINES: dict[str, str] = {
    "sdxl": (
        "SDXLEngine requires CPU/system-RAM model weight offloading (enable_model_cpu_offload), "
        "which is forbidden on this hardware. Use an integrated no-offload path instead "
        "('z-image-turbo', 'klein', or 'noobai' via the compiled route)."
    ),
    "illustrious": (
        "IllustriousEngine requires CPU/system-RAM model weight offloading (enable_model_cpu_offload), "
        "which is forbidden on this hardware. Use an integrated no-offload path instead "
        "('z-image-turbo', 'klein', or 'noobai' via the compiled route)."
    ),
    "refined": (
        "RefinedEngine requires CPU/system-RAM model weight offloading (enable_model_cpu_offload), "
        "which is forbidden on this hardware. Use an integrated no-offload path instead "
        "('z-image-turbo', 'klein', or 'noobai' via the compiled route)."
    ),
    "svd": (
        "SVDEngine requires CPU/system-RAM model weight offloading (enable_model_cpu_offload), "
        "which is forbidden on this hardware. Use an integrated no-offload video path instead "
        "('ltx-local' or 'stills')."
    ),
}



class RuntimePolicyError(ValueError):
    """Raised when a hosted provider, cloud preset, or remote service is requested in production."""


def _norm(value: str | None) -> str:
    return re.sub(r"[\s_]+", "-", (value or "").strip().lower())


def parse_runtime_profile(value: str | None) -> str:
    """Validate `ECHOTALES_RUNTIME_PROFILE`; empty/unset defaults fail-closed to `production`."""
    raw = _norm(value)
    if not raw:
        return PRODUCTION_PROFILE
    if raw not in RUNTIME_PROFILES:
        raise RuntimePolicyError(
            f"{RUNTIME_PROFILE_ENV}={value!r} is not one of {', '.join(RUNTIME_PROFILES)}"
        )
    return raw


def current_runtime_profile(settings: object | None = None) -> str:
    """Resolve the active runtime profile from settings or environment (default: `production`)."""
    raw = getattr(settings, "runtime_profile", None) if settings is not None else None
    if raw is None or raw == "":
        raw = os.environ.get(RUNTIME_PROFILE_ENV, "")
    return parse_runtime_profile(str(raw) if raw is not None else None)


def is_research_profile(settings: object | None = None) -> bool:
    """True only when the developer explicitly opted into the research/evaluation profile."""
    return current_runtime_profile(settings) == RESEARCH_PROFILE


def is_local_host(host: str | None) -> bool:
    """True if `host` is a local loopback HTTP/HTTPS endpoint."""
    if not host or not host.strip():
        return True
    parsed = urlparse(host.strip())
    if parsed.scheme not in ("http", "https"):
        return False
    hostname = (parsed.hostname or "").lower()
    return hostname in _LOCAL_HOSTNAMES


def require_local_compute_mode(mode: str | None, *, settings: object | None = None) -> None:
    """Block cloud/remote compute modes in production."""
    raw = _norm(mode)
    if not raw:
        return
    if raw in HOSTED_COMPUTE_MODES and not is_research_profile(settings):
        raise RuntimePolicyError(
            f"Compute mode {mode!r} is not one of local-low, local-high and is blocked in production runtime "
            f"(local-only policy). Select {RUNTIME_PROFILE_ENV}={RESEARCH_PROFILE} for evaluation baselines."
        )


def require_provider_allowed(
    kind: str,
    provider: str | None,
    *,
    env_var: str = "",
    block_unknown: bool = True,
    settings: object | None = None,
) -> None:
    """Fail-closed check: block non-local/non-stub providers in production before any client/network call."""
    if not provider or not provider.strip():
        return
    if is_research_profile(settings):
        return
    norm_kind = kind.strip().lower()
    allowed = _ALLOWED_BY_KIND.get(norm_kind)
    raw = _norm(provider)
    if raw in HOSTED_PROVIDERS or (block_unknown and (allowed is None or raw not in allowed)):
        prefix = f"{env_var}={provider!r}" if env_var else f"Provider {provider!r} for {kind}"
        raise RuntimePolicyError(
            f"{prefix} is blocked in production runtime (local-only policy). "
            f"Only local/stub providers are permitted; set {RUNTIME_PROFILE_ENV}={RESEARCH_PROFILE} "
            f"for explicit developer evaluation baselines."
        )


def require_local_host(
    host: str | None,
    *,
    surface: str = "ollama",
    settings: object | None = None,
) -> None:
    """Block remote model-service URLs in production."""
    if not host or not host.strip():
        return
    if is_research_profile(settings):
        return
    if not is_local_host(host):
        raise RuntimePolicyError(
            f"Remote {surface} host {host!r} is blocked in production runtime (local-only policy). "
            f"Set {RUNTIME_PROFILE_ENV}={RESEARCH_PROFILE} for explicit developer evaluation baselines."
        )


def require_llm_provider_instance(provider: object, *, settings: object | None = None) -> None:
    """Fail-closed check: allow only explicit local/stub Track-A LLM provider instances in production."""
    if is_research_profile(settings):
        return
    tier = str(getattr(provider, "tier", "") or "").strip().lower()
    track = str(getattr(provider, "track", "") or "").strip().upper()
    model = str(getattr(provider, "model", "") or "")
    if tier not in LOCAL_LLM_TIERS or track != "A":
        raise RuntimePolicyError(
            f"Non-local LLM provider (tier={tier!r}, track={track!r}, model={model!r}) is blocked "
            f"in production runtime (local-only policy). Only tier in ('local', 'stub') with track 'A' "
            f"is permitted; set {RUNTIME_PROFILE_ENV}={RESEARCH_PROFILE} "
            f"for explicit developer evaluation baselines."
        )


def require_llm_mode_allowed(mode: object, *, settings: object | None = None) -> None:
    """Block API/HYBRID escalation modes in production."""
    val = str(getattr(mode, "value", mode) or "").strip().lower()
    if val in ("api", "hybrid") and not is_research_profile(settings):
        raise RuntimePolicyError(
            f"LLMMode {val!r} is blocked in production runtime (local-only policy). "
            f"Set {RUNTIME_PROFILE_ENV}={RESEARCH_PROFILE} for explicit developer evaluation baselines."
        )


def require_no_cpu_offload(engine_name: str | None, *, kind: str = "image", reason: str = "") -> None:
    """Hard hardware ceiling: refuse CPU/system-RAM weight offloading before model load.

    Applies in ALL runtime profiles (including `research`): research mode preserves
    evaluation provenance, never bypassing the hardware no-offload ceiling.
    """
    if reason:
        raise RuntimePolicyError(reason)
    raw = _norm(engine_name)
    if raw in CPU_OFFLOAD_ENGINES:
        raise RuntimePolicyError(CPU_OFFLOAD_ENGINES[raw])
