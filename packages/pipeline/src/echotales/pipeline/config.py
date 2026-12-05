"""Runtime configuration, read from the environment and `.env`.

The LLM mode is the switch that matters. Testing runs fully local against
ollama; production escalates hard cases to the API. Nothing structural changes
between them -- the router picks providers, and every stage sees the same
`LLMProvider` interface.
"""

from __future__ import annotations

import json
from enum import StrEnum
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

#: Repo-root `config.json` -- plain JSON on purpose, for values a human
#: edits directly rather than through `.env`: the local gateway's
#: host/model, and the render direction-first toggle. Everything else
#: stays in `.env`/environment variables as before; this is not a wholesale
#: migration, only for what actually benefits from being a checked-in,
#: directly-editable file instead of an environment variable.
_CONFIG_JSON = Path(__file__).resolve().parents[5] / "config.json"


#: The two looks a render can have (`render --look`, `render.look` in config.json, the Studio's `look` param) and the compiler
#: output mode each one is. `bw` is the black-and-white manga look (EVOLUTION 4.187); `colour` stays the default.
LOOKS: dict[str, str] = {"colour": "colour", "bw": "manga"}


def look_error(look: str | None) -> str | None:
    """None when `look` is a known look (or None, meaning the configured one), else the sentence to refuse it with."""
    if look is None or look in LOOKS:
        return None
    return f"look {look!r} is not one of {', '.join(LOOKS)}"


def _load_config_json() -> dict[str, object]:
    if not _CONFIG_JSON.exists():
        return {}
    try:
        raw = json.loads(_CONFIG_JSON.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}
    out: dict[str, object] = {}
    gateway = raw.get("gateway", {})
    if "host" in gateway:
        out["llm_gateway_host"] = gateway["host"]
    if "model" in gateway:
        out["llm_gateway_model"] = gateway["model"]
    render = raw.get("render", {})
    if "direction_first" in render:
        out["render_direction_first"] = render["direction_first"]
    if "storyboard" in render:
        out["render_storyboard"] = bool(render["storyboard"])
    for key in ("image_model", "panel_mode", "prompt_compiler", "director_model", "candidates", "vision_model"):
        if key in render:
            out[f"render_{key}"] = render[key]
    # `look` is the reader-facing name for `panel_mode` (bw = the compiler's manga mode) and wins when both are given.
    if render.get("look") in LOOKS:
        out["render_panel_mode"] = LOOKS[render["look"]]
    persona = raw.get("persona", {})
    if "prefix_causal" in persona:
        out["persona_prefix_causal"] = persona["prefix_causal"]
    voice = raw.get("voice", {})
    if "narrator" in voice:
        out["voice_narrator"] = voice["narrator"]
    for key in ("master_lufs", "true_peak_db"):
        if key in voice:
            out[f"voice_{key}"] = float(voice[key])
    if "model" in voice:
        out["voice_model"] = str(voice["model"])
    if "tone_dir" in voice:
        out["voice_tone_dir"] = str(voice["tone_dir"])
    mentions = raw.get("mentions", {})
    for key in ("detector", "gliner_model", "classifier_model", "tau_high", "tau_low"):
        if key in mentions:
            out[f"mentions_{key}"] = mentions[key]
    return out


def set_voice_narrator(voice_id: str, path: Path | None = None) -> None:
    """Write `voice.narrator` in config.json and nothing else in it, then re-read the settings so the running
    server's next voice job uses it. The file is hand-edited, so every other key and section is kept as found; the
    write goes through a temporary file so a crash never leaves a half-written config for the next start to ignore."""
    target = path or _CONFIG_JSON
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raw = {}
    if not isinstance(raw, dict):
        raise ValueError(f"{target.name} is not a JSON object; not overwriting it")
    voice = raw.get("voice")
    raw["voice"] = {**(voice if isinstance(voice, dict) else {}), "narrator": voice_id}
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_text(json.dumps(raw, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(target)
    get_settings(reload=True)


class LLMMode(StrEnum):
    #: Deterministic canned responses. No GPU, no network. The CI default.
    STUB = "stub"
    #: ollama only.
    LOCAL = "local"
    #: Anthropic only.
    API = "api"
    #: Local for bulk, API for the cases local defers on.
    HYBRID = "hybrid"


class ModelBackend(StrEnum):
    """Which backend `ModelClient` dispatches to.

    Separate from `LLMMode`, which governs *escalation*. This governs *which
    provider hosts the models*: ollama for development, Anthropic for
    production. Switching is one value, and no call site names a model.
    """

    STUB = "stub"
    OLLAMA = "ollama"
    ANTHROPIC = "anthropic"
    #: The author's local multi-provider key-rotation proxy
    #: (`llm/gateway.py`), OpenAI-compatible. Free-tier only, no GPU
    #: contention with a local image/TTS engine -- see that module's
    #: docstring for why this exists as a distinct backend from `ollama`.
    GATEWAY = "gateway"
    #: OpenAI-chat-compatible hosted providers, all served by `llm/gateway.py`'s client with their own base URL, key and
    #: model (`pipeline/compute.py`). Selected by `ECHOTALES_LLM_PROVIDER` or the `cloud` compute preset, not
    #: by `ECHOTALES_MODEL_BACKEND`, which keeps meaning the local choice (stub, ollama, anthropic, gateway).
    RUNPOD = "runpod"
    OPENAI = "openai"
    GEMINI = "gemini"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="ECHOTALES_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    llm_mode: LLMMode = LLMMode.STUB

    #: Which provider hosts the models. `ollama` for development, `anthropic`
    #: for production. Per-task model choice lives in `llm/tasks.py`, so this
    #: is the only value that changes between the two.
    model_backend: ModelBackend = ModelBackend.STUB

    # ollama's `qwen2.5:7b` tag is already the instruct variant. Pinned to the
    # bare tag because that is what is installed locally; the `-instruct`
    # suffix is a separate tag that must be pulled explicitly.
    llm_local_model: str = "qwen2.5:7b"
    llm_local_host: str = "http://localhost:11434"
    llm_local_timeout: float = 180.0
    llm_local_num_ctx: int = 8192

    llm_api_model: str = "claude-sonnet-4-5"
    llm_api_timeout: float = 120.0

    #: The local gateway (`llm/gateway.py`), sourced from `config.json`, not
    #: `.env` -- see that file's own comment for why this pair specifically
    #: lives there.
    llm_gateway_host: str = "http://127.0.0.1:11435/v1"
    llm_gateway_model: str = "coding-best"

    #: True: direct every panel first (one pass, gateway/API only, no local
    #: GPU needed), cache the results, then generate images in a second
    #: pass. False: direct and generate interleaved, one panel at a time
    #: (the original behaviour) -- only safe when direction doesn't need
    #: the local GPU (gateway/API backends), never with `ollama` alongside
    #: a local image engine (`docs/EVOLUTION.md` section 9's measured OOM).
    render_direction_first: bool = True

    #: `render.storyboard` (config.json): when on, the render stages read `storyboard/` output instead of one panel per
    #: text block. Off by default: the page composer that consumes it is built separately, so this only gates wiring.
    render_storyboard: bool = False

    #: Stage A panel rework (2026-11-15). `render.image_model` (config.json) / `ECHOTALES_RENDER_IMAGE_MODEL` picks a
    #: profile in `render/compiler.py::PROFILES` (`noobai-xl-1.1`, `anima`, `z-image-turbo`), so two checkpoints compare on the same panels.
    #: Z-Image Turbo since 2026-11-19: the owner judged the NoobAI panels unusable next to the Z-Image ones (D58), and
    #: NoobAI's licence kept it off a public default anyway. NoobAI stays selectable for comparison.
    render_image_model: str = "z-image-turbo"
    #: `colour` (the default since 2026-11-19: the video product is colour) or `manga` (monochrome). Only the compiler path and the local worker read it; the legacy
    #: engines keep `--palette`.
    render_panel_mode: str = "colour"
    #: On since 2026-11-19 with Z-Image the default: Z-Image reads the compiler's plain-sentence brief, not tags. Off is the
    #: legacy inline tag prompt, kept for the NoobAI comparison.
    render_prompt_compiler: bool = True
    #: The panel director's ollama model (`render.director_model` in config.json). Empty follows `llm/tasks.py` (gemma2:9b)
    #: or, in `local-low`, `low_compute_director_model`; set, it wins in every compute mode so a different director can
    #: be tried without editing the task table.
    render_director_model: str = ""
    #: Candidates drawn per panel for the vision check (`render/vision_pass.py`). 0: two when a local vision model is
    #: installed, one when not; 1: never check; N: N. Each extra candidate is one more image per panel.
    render_candidates: int = 0
    #: The ollama vision model for the check (`render.vision_model` in config.json). Empty: the best-ranked installed one
    #: (`keyframes/qa.py::VISION_MODELS`); if none is installed the check is off and says so.
    render_vision_model: str = ""

    #: True: persona traits are written as revisions stamped by the chapter their evidence reaches
    #: (`build_personas(prefix_causal=True)`), so a reader-position query serves only what the reader could know.
    #: The default build stamped each trait at first sighting but computed it from up to twelve later chapters: 23
    #: of 289 gender values served at a cut came from chapters not yet read, and 47 depended on them
    #: (docs/research/PAPER/READER_FAITHFULNESS.md 5.2, 5.4). Whole-novel readers (voice casting, reference sheets,
    #: the dashboard) read the final revision and were byte-for-byte unchanged on three serials
    #: (scripts/prefix_audit/product_parity.py). Costs about 9% more attribute rows and ~50% more persona-stage time.
    persona_prefix_causal: bool = True
    #: Bank speaker id that reads the narration, chosen by ear (`config.json` voice.narrator). The narrator reads
    #: most of every chapter (184 of 245 lines on RI), so it is a taste decision, not something to pick by id order.
    #: Empty: `voice/runner.py::_narrator_voice`'s deterministic choice.
    voice_narrator: str = ""
    #: Chapter master (`voice/export.py::normalise_chapter_track`): integrated loudness and true-peak ceiling in dB
    #: (`voice.master_lufs`, `voice.true_peak_db` in config.json). Measured before the master ran by default: assembled
    #: chapters ranged -21.7 to -16.1 LUFS and 148 of 237 audio labels were loudness or clip risk
    #: (data/diagnostic/G_audio_results.md, J_root_causes_and_plan.md A1).
    voice_master_lufs: float = -16.0
    #: Chatterbox model: "turbo" (default) or "original" (`voice.model` in config.json). Turbo measured RTF 0.30 vs 0.67,
    #: WER 0.032 vs 0.050 and 0/30 clipped lines vs 3/30 on 30 frozen lines, but 10 LU quieter (-26.2 vs -19.9 LUFS), so
    #: per-line loudness (`voice/levels.py`) and the chapter master are what make it usable
    #: (data/diagnostic/G_audio_results.md). Turbo ignores exaggeration/cfg_weight and takes style and non-verbal tags.
    voice_model: str = "turbo"
    #: Optional local directory holding the Turbo weights (`ECHOTALES_VOICE_TURBO_DIR` in .env; machine-specific, so
    #: not config.json). Empty: `ChatterboxTurboTTS.from_pretrained` (Hugging Face cache or download).
    voice_turbo_dir: str = ""
    #: Directory of scene breakdown JSONs whose `utterances[].tone` fill the lines the reader left neutral
    #: (`voice.tone_dir` in config.json). The breakdown stage does not persist to the database, so the voice stage reads
    #: the files; empty or missing means no tone is used.
    voice_tone_dir: str = "data/gold/breakdowns"
    voice_true_peak_db: float = -1.5

    #: Layer-1 mention detector (`mentions.detector` in config.json, `--ner` on `run`). "llm": the Qwen vocabulary pass,
    #: the legacy path. "hybrid": GLiNER + spaCy + gazetteer votes with the LLM only as tie-breaker
    #: (`mentions/hybrid.py`), best measured quality (boundary F1 0.903). "fast": GLiNER-medium alone at 0.4, no LLM,
    #: same precision, about 4 points less recall (0.881), roughly 8x less compute. "heuristic": the capitalisation
    #: regex, even when a model is available. Empty (absent from config.json) = follow `ECHOTALES_COMPUTE`: local-low
    #: "fast", local-high and cloud "hybrid"; a stub run, or one without the `ml` extra, stays on the legacy path
    #: (`mentions/runner.py::resolve_detector_mode`). Hybrid and fast need the `ml` extra and are ignored in stub mode.
    mentions_detector: str = ""
    #: A HF repo id or a local directory (GLiNER.from_pretrained takes either), so an offline box can pin a revision.
    mentions_gliner_model: str = "urchade/gliner_medium-v2.1"
    #: Ollama model for the hybrid context classifier (`Task.NER_CLASSIFY`); qwen3:8b won the D69 bake-off. It only
    #: replaces the task profile's model on the ollama backend.
    mentions_classifier_model: str = "qwen3:8b"
    #: Provisional until the D69 bake-off: a GLiNER score at or above `tau_high` is accepted alone; a single source
    #: below `tau_low` is rejected; everything between goes to the classifier.
    mentions_tau_high: float = 0.7
    mentions_tau_low: float = 0.3

    #: Below this confidence a local answer is escalated in hybrid mode.
    escalation_confidence_threshold: float = 0.75

    #: Hard ceiling on escalated calls per run. Guards against a
    #: misconfiguration turning a 600-chapter job into an unbounded API bill.
    max_escalations_per_run: int = 5000

    db_path: Path = Path("data/db/reverend-insanity.db")
    sources_path: Path = Path("data/sources.toml")
    gold_path: Path = Path("data/gold")
    lexicon_path: Path = Path("data/lexicons")

    #: Chapters per LLM processing window (docs/design/plans.md Section 6).
    window_size: int = 40

    #: Conformal target error rate for the LINK decision.
    conformal_alpha: float = 0.05

    anthropic_api_key: str = Field(default="", alias="ANTHROPIC_API_KEY")

    # --- compute and providers (pipeline/compute.py) -------------------------------------------------------------
    #: local-low | local-high | cloud. The default is the laptop-safe one; see compute.py for what each changes.
    compute: str = "local-low"
    #: Optional overrides of what the preset picks. Empty means "follow the preset".
    llm_provider: str = ""
    image_provider: str = ""
    #: The local diffusion engine when the image provider is `local`.
    local_image_engine: str = "noobai"
    #: Scenes rendered in a preview and in a full chapter. `--max-panels` is a cap on SCENES, and a scene gets one to
    #: three images: 10 scenes produced 33 images on LotM chapter 1 (2026-10-18), so a preview is 3 scenes, about
    #: ten images. `echotales render --max-panels` still wins.
    preview_scenes: int = 3
    full_scenes: int = 70
    #: `local-low` only: the director's context window, and an optional smaller ollama model for it.
    low_compute_num_ctx: int = 4096
    low_compute_director_model: str = ""
    #: `local-low` only: a local render is refused below this much available RAM.
    low_compute_min_free_ram_mb: int = 3000
    #: Hosted providers. Namespaced ECHOTALES_* and empty by default; nothing is read from anywhere else.
    runpod_api_key: str = ""
    runpod_llm_base_url: str = ""
    runpod_llm_model: str = ""
    #: Context length the served RunPod model really accepts (tokens), and the most the reader's input windows may
    #: grow relative to the local ones. The scale actually used is capped by `runpod_llm_context // llm_local_num_ctx`.
    runpod_llm_context: int = 32768
    cloud_context_scale: int = 4
    runpod_image_endpoint: str = ""
    #: Optional cloud engines (`cloud_ledger.py`, EVOLUTION 4.174). Every one is empty/off by default; mock-tested only.
    runpod_video_endpoint: str = ""
    runpod_edit_endpoint: str = ""
    runpod_lora_endpoint: str = ""
    #: Hard stop for the cloud spend ledger: a submit that would pass it is refused before it is sent.
    cloud_budget_usd: float = 9.0
    #: ASSUMPTION, not a measurement: used to estimate a RunPod job from seconds. Set the real rate of your GPU.
    cloud_gpu_usd_per_hour: float = 0.8
    #: The user's OWN ElevenLabs key and a voice id from their library or their own upload; never a real person's clone.
    elevenlabs_api_key: str = ""
    elevenlabs_voice_id: str = ""
    openai_api_key: str = ""
    openai_model: str = ""
    gemini_api_key: str = ""
    gemini_model: str = ""

    #: Stage toggles, for iterating on one half of the render pipeline
    #: without paying for the other. Both real backends are expensive and
    #: independent -- panel generation is 40-70s/image on this hardware,
    #: real TTS is ~5-10s/line -- so tuning prompts for one while the other
    #: keeps generating for real wastes exactly the GPU time being iterated
    #: to save. `False` forces that stage to its stub engine regardless of
    #: what `--image-engine`/`--engine` asked for, rather than requiring the
    #: caller to remember to pass `stub` by hand every time; the CLI prints
    #: a note when a toggle overrides an explicit real-engine request, so
    #: the override is never silent.
    enable_image_gen: bool = True
    enable_tts: bool = True

    #: v68 Stage A baseline toggles — ALL OFF by default so heuristic fallbacks and untrusted artifacts
    #: never alter story identity, location cards, or rendering silently.
    storyboard_forward_cast_completion: bool = False
    storyboard_ledger_attire_injection: bool = False
    storyboard_location_hint_keywords: bool = False
    render_use_untrusted_loras: bool = False


_settings: Settings | None = None


def get_settings(reload: bool = False) -> Settings:
    global _settings
    if _settings is None or reload:
        settings = Settings()
        # config.json fills in only fields an env var/`.env` didn't already
        # set -- pydantic-settings gives init kwargs the *highest*
        # precedence, so passing these as constructor args would make
        # config.json always win over an explicit env var, backwards from
        # what a human editing a checked-in file next to `.env` expects.
        # Applied after construction instead, and only where the field
        # still holds its hardcoded default.
        for key, value in _load_config_json().items():
            if getattr(settings, key) == Settings.model_fields[key].default:
                setattr(settings, key, value)
        _settings = settings
    return _settings
