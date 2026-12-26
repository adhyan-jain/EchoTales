"""Runtime configuration, read from the environment and `.env`.

The LLM mode is the switch that matters. Testing runs fully local against
ollama; production escalates hard cases to the API. Nothing structural changes
between them -- the router picks providers, and every stage sees the same
`LLMProvider` interface.
"""

from __future__ import annotations

import json
import os
from enum import StrEnum
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

#: Repo-root `config.json` -- plain JSON on purpose, for values a human
#: edits directly rather than through `.env`: the render
#: direction-first toggle and the other render/voice choices. Everything else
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
    for key in ("master_lufs", "true_peak_db", "exaggeration", "cfg_weight"):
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
    #: An injected escalation tier only. No hosted provider is built any more (D71), so this and HYBRID only work
    #: when a caller passes `LLMRouter(api=...)`, as the ladder's unit tests do; otherwise the escalation raises.
    API = "api"
    #: Local for bulk, the injected tier for the cases local defers on.
    HYBRID = "hybrid"


class ModelBackend(StrEnum):
    """Which backend `ModelClient` dispatches to: the stub or the local ollama server.

    Anthropic, the local OpenAI-compatible gateway, RunPod, OpenAI and Gemini were removed on 2026-12-05 (D71, owner
    rule: local models only). Per-task model choice lives in `llm/tasks.py`.
    """

    STUB = "stub"
    OLLAMA = "ollama"


def _ollama_host() -> str:
    """OLLAMA_HOST as a URL (ollama also accepts a bare host:port), else the default port."""
    host = os.environ.get("OLLAMA_HOST") or "http://localhost:11434"
    return host if "://" in host else f"http://{host}"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="ECHOTALES_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    llm_mode: LLMMode = LLMMode.STUB

    #: Which provider hosts the models: `ollama` or the `stub`. Per-task model choice lives in `llm/tasks.py`.
    model_backend: ModelBackend = ModelBackend.STUB

    # ollama's `qwen2.5:7b` tag is already the instruct variant. Pinned to the
    # bare tag because that is what is installed locally; the `-instruct`
    # suffix is a separate tag that must be pulled explicitly.
    llm_local_model: str = "qwen2.5:7b"
    # A private server is named by OLLAMA_HOST; a fixed port here sent the caption pass past it to the shared one.
    llm_local_host: str = Field(default_factory=_ollama_host)
    llm_local_timeout: float = 180.0
    llm_local_num_ctx: int = 8192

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

    #: Q1 is opt-in: the measured defect was 21% verbatim dumps/clipped balloons, but defaults stay byte-compatible.
    lettering_condense: bool = False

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
    #: Bank speaker id that reads the narration, chosen by ear (`config.json` voice.narrator). Default `p360` is the
    #: VCTK p360 reference (`hf://kyutai/tts-voices/vctk/p360_023_enhanced.wav`, CC BY 4.0) selected in the 2026-12-08
    #: emotion trial (`ex11`).
    voice_narrator: str = "p360"
    #: Chapter master (`voice/export.py::normalise_chapter_track`): integrated loudness and true-peak ceiling in dB
    #: (`voice.master_lufs`, `voice.true_peak_db` in config.json). Measured before the master ran by default: assembled
    #: chapters ranged -21.7 to -16.1 LUFS and 148 of 237 audio labels were loudness or clip risk
    #: (data/diagnostic/G_audio_results.md, J_root_causes_and_plan.md A1).
    voice_master_lufs: float = -16.0
    #: Chatterbox model: "original" (default from 2026-12-08 ex11 narrator decision) or "turbo" (`voice.model` in
    #: config.json). Turbo ignores exaggeration/cfg_weight and takes style and non-verbal tags.
    voice_model: str = "original"
    #: Default Chatterbox original exaggeration and cfg_weight (`voice.exaggeration`, `voice.cfg_weight` in config.json).
    voice_exaggeration: float = 1.1
    voice_cfg_weight: float = 0.5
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
    #: Attach still-unresolved pronouns to an existing Self from dialogue speaker/addressee and discourse salience
    #: (`anaphora/discourse.py`). Off by default: on P&P dev it lifts LEA F1 15.8 -> 34.3 but individual links are only
    #: ~55-75% accurate (`data/eval/pronoun_discourse_ablation_dev.json`), so non-negotiable 9 keeps it opt-in until the
    #: gold-calibrated threshold exists. Evidence-only and reversible (`retract_discourse_links`).
    discourse_pronouns: bool = False
    #: Cue-based narrative-frame segmentation (`segment/frames.py`, replan Phase D / R039): runs inside the segment
    #: stage, i.e. before mentions and fact projection. Off until the synthetic frame gate (precision >= 0.9,
    #: `scripts/eval/frame_suite.py`) is met; it splits segments, so enabling it changes segment ids.
    frame_segmentation: bool = False
    #: After resolve: fill `alias_binding.designation_type` for untyped bindings (`resolve/designations.py`) and write
    #: PROPOSED `continuity_edge` rows (`resolve/continuity.py`). Both are additive and never merge or retarget anything,
    #: but neither has a measured gate yet, so both stay off.
    designation_typing: bool = False
    continuity_proposals: bool = False
    #: Hybrid pronoun linking (`anaphora/proposal_checker.py`): f-coref clusters + discourse as checked, scored proposals,
    #: linked with `ResolutionMethod.PRONOUN_PROPOSAL`. Off by default and not wired into any job: enabling it needs the
    #: frozen-test gate in data/eval/replan/NARRATIVE_RND_PROGRESS.md (rows B checker / G scorer) to be met.
    hybrid_pronoun_proposals: bool = False
    #: Checker-filtered f-coref chains that map to no existing Self become provisional chapter-scoped Selves
    #: (`anaphora/provisional_chains.py`, `ResolutionMethod.PROPOSAL_CHAIN`). Off by default; gate in
    #: data/eval/replan/NARRATIVE_RND_PROGRESS.md (WP5 rows).
    provisional_chain_entities: bool = False
    #: Nominal/description mentions inside a proposal chain already mapped to a Self attach to it through the checker
    #: (`anaphora/chain_attach.py`, WP11; `ResolutionMethod.PROPOSAL_CHAIN`). Off by default; gate in
    #: data/eval/replan/NARRATIVE_RND_PROGRESS.md (WP11 rows).
    chain_nominal_attach: bool = False
    #: Phase G (WP13): replace the fixed logistic pronoun scorer with a calibrated logistic or GBDT over the structured
    #: packet (`anaphora/learned_scorer.py`): "off" | "logistic" | "gbdt". Off by default; gate in
    #: data/eval/replan/scorer_comparison.json and NARRATIVE_RND_PROGRESS.md (WP13 rows). Not wired into any job.
    learned_pronoun_scorer: str = "off"
    #: Phase H (WP13): joint decoding of interacting pronoun proposals in components of <= 20 nodes
    #: (`anaphora/collective.py`): "off" | "greedy" | "beam". Off by default; measured in
    #: data/eval/replan/collective_inference_ablation.json. Not wired into any job.
    collective_inference: str = "off"
    #: A HF repo id or a local directory (GLiNER.from_pretrained takes either), so an offline box can pin a revision.
    mentions_gliner_model: str = "urchade/gliner_medium-v2.1"
    #: Ollama model for the hybrid context classifier (`Task.NER_CLASSIFY`); qwen3:8b won the D69 bake-off. It only
    #: replaces the task profile's model on the ollama backend.
    mentions_classifier_model: str = "qwen3:8b"
    #: Provisional until the D69 bake-off: a GLiNER score at or above `tau_high` is accepted alone; a single source
    #: below `tau_low` is rejected; everything between goes to the classifier.
    mentions_tau_high: float = 0.7
    mentions_tau_low: float = 0.3
    #: NOT IMPLEMENTED (plan "Model x architecture", Step 0.4): would let the hybrid classifier add names it finds in
    #: the sentence that no detector proposed (`mentions/hybrid.py` `_route`/`detect_candidates` only ever judge
    #: candidates, so the NER list is closed). It needs a new classifier prompt and schema, which would change the
    #: Track A prompt; the flag is reserved and has no effect while False or True.
    mentions_llm_may_propose: bool = False

    #: Gate-ablation knobs (plan "Model x architecture", Step 0.4). Every default equals the constant it replaced, so
    #: Track A behaviour is unchanged; a stronger model can run with the gates relaxed to test whether the fixed
    #: gates clip it (`resolve/gate.py` FALLBACK_*, `resolve/score.py` floors, `speakers/contextual.py`).
    resolve_link_threshold: float = 0.80
    resolve_new_threshold: float = 0.35
    resolve_surface_similarity_floor: float = 0.80
    resolve_name_containment_floor: float = 0.86
    #: Contextual speaker answers are capped at 0.65 and dropped below 0.5; with `use_model_confidence` the model's own
    #: confidence is used uncapped (the floor still applies).
    speaker_contextual_cap: float = 0.65
    speaker_contextual_floor: float = 0.5
    speaker_use_model_confidence: bool = False
    #: Confidence stamped on a reader-pass fact (`reader/facts_pass.py`). `facts_use_model_confidence` is NOT
    #: IMPLEMENTED: the facts schemas carry no confidence field and adding one changes the Track A prompt.
    facts_confidence: float = 0.8
    facts_use_model_confidence: bool = False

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

    # --- compute and providers (pipeline/compute.py) -------------------------------------------------------------
    #: production (default, local-only) | research (explicit developer evaluation/research opt-in).
    runtime_profile: str = "production"
    #: local-low | local-high. The default is the laptop-safe one; see compute.py for what each changes.
    compute: str = "local-low"

    @field_validator("runtime_profile")
    @classmethod
    def _validate_runtime_profile(cls, value: str) -> str:
        from echotales.pipeline.runtime_policy import parse_runtime_profile

        return parse_runtime_profile(value)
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
    #: WP12: a narrator reveal also writes a ClaimObservation (frame, reliability from the enclosing segment) and repairs
    #: through `apply_revelation`, so the weak-clue gate is reached in production. OFF until measured on real volumes.
    reveal_ledger_repair: bool = False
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
