"""Panel image generation: `PanelCast` -> one cached image per block.

DEPRECATED: Legacy illustrated-audiobook panel generator.
Superseded by `echotales.pipeline.keyframes.engine` in Path 1 / Path 2 modernization.
Retained for backward compatibility.

Same shape as `voice/engine.py` (`Protocol`, stub, lazy-loaded real backend)
and for the same reason: naming a capability rather than a vendor means
swapping SDXL for another local model later is a config change, not a
rewrite. SDXL is the default because it is the one image backend that is
genuinely free to run locally -- no API key, no per-render cost -- which
matters for a dev phase with no generation budget.

**Cached by `(chapter, block_index)`, generated at most once.** A 199-chapter
novel has thousands of blocks; re-generating an already-rendered panel on
every run would make iteration on `director.py`/`compose.py` prohibitively
slow even before cost is a factor. `render_panels` skips any block whose
output file already exists.

**Only story-bearing blocks get a panel.** A heading or translator's note has
nothing to draw -- mirrors `BlockType.is_story_content`, the same filter
identity processing already applies upstream.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any, Protocol

from echotales.core.enums import OBSERVER_READER, ReferenceMode, SpanType
from echotales.core.loss_audit import record_interstage_loss
from echotales.core.models import Chapter, DiscoursePosition, Mention, Span
from echotales.core.state import GenerationState, StateResolver
from echotales.core.store import Store
from echotales.pipeline import paths
from echotales.pipeline.persona.attire import (
    hostile_confrontation_modifier,
    scene_locale,
    setting_first,
    world_context,
    world_setting,
)
from echotales.pipeline.persona.forms import detect_form
from echotales.pipeline.persona.prompt import (
    _USABLE_TOKENS,
    STYLE_CLOSEUP,
    STYLE_ESTABLISHING,
    STYLE_SCENE,
    build_image_prompt,
    cast_tags,
    count_tokens,
    fit_tiers_to_budget,
    fit_to_budget,
    gender_negative,
    genre_mismatch_negative,
    negative_for,
)
from echotales.pipeline.persona.runner import get_panel_cast
from echotales.pipeline.render._png import write_solid_png
from echotales.pipeline.render.cache_key import compute_render_cache_key
from echotales.pipeline.render.contract import (
    GenerationAttempt,
    GenerationRequest,
    RenderArtifact,
    RenderBackendCapabilities,
)
from echotales.pipeline.render.direction import direct_beat, sanitize_prompt
from echotales.pipeline.render.factions import qualify_role, scene_faction
from echotales.pipeline.render.framing import (
    FramingState,
    apply_framing,
    crowd_in_scene,
    plan_framing,
    staging_set,
)
from echotales.pipeline.render.palette import Palette, PaletteSpec, apply_palette
from echotales.pipeline.render.plan import (
    PANEL_PLAN_FILE,
    CachedPrompt,
    PanelPlan,
    PlanCastMember,
    append_panel_plan,
    dropped_clauses,
    dump_prompt_cache,
    load_prompt_cache,
)
from echotales.pipeline.render.plan_builder import build_render_plan, compile_render_state
from echotales.pipeline.render.scene_refs import (
    curated_character_reference,
    match_scene_references,
)
from echotales.pipeline.render.scene_state import get_or_derive_scene_state
from echotales.pipeline.render.scenes import carry_locales, group_scenes
from echotales.pipeline.render.speech import speaker_ids, spoken_lines
from echotales.pipeline.spans.scene import detect_mobs
from echotales.pipeline.world.context import story_context
from echotales.pipeline.world.lexicon import build_lexicon

log = logging.getLogger(__name__)

#: How many consecutive story blocks one panel may cover.
#:
#: The audio reads every block; the picture changes only when a new panel
#: starts, so this number *is* how long a viewer looks at one image while
#: the narration moves on. Four is roughly a paragraph of story -- close
#: enough that the image still describes what is being read. Measured
#: before this existed: single panels covered 12 and 16 blocks of RI ch1.
_MAX_BLOCKS_PER_PANEL = 4

#: Slot ids are `chunk * _SLOTS_PER_CHUNK + base`, where base is
#: 0=establishing, 1=close-up, 2=scene, 3=crowd cut.
_SLOTS_PER_CHUNK = 4


def _cached_snapshot(model_id: str) -> str | None:
    """The local snapshot directory for a hub model, if one is usable.

    **`local_files_only=True` is not the fallback it looks like.** It routes
    through the hub's snapshot-completeness check, which fails when the repo
    carries files this pipeline never needs -- Animagine ships a
    single-file `.safetensors` variant and a README alongside the diffusers
    folder layout, and their absence raises `IncompleteSnapshotError` even
    though every weight required to build the pipeline is present. Passing
    the directory path instead skips hub resolution entirely, which is what
    "use what is on disk" actually means.
    """
    org, _, name = model_id.partition("/")
    root = (
        Path.home()
        / ".cache/huggingface/hub"
        / f"models--{org}--{name}".replace("/", "--")
        / "snapshots"
    )
    if not root.is_dir():
        return None
    for snapshot in sorted(root.iterdir(), reverse=True):
        if (snapshot / "model_index.json").exists():
            return str(snapshot)
    return None


def _stats_worker(model_key: str) -> Any:
    """The compiled-route worker for `model_key` (the same instance the batch uses), or None if it cannot be built."""
    try:
        from echotales.pipeline.render.compiled_route import worker_for

        return worker_for(model_key)
    except Exception:  # noqa: BLE001 - stats are a sidecar; never fail a render for them
        return None


def write_run_stats(
    dirs: Any, image_stats: list[dict[str, Any]], *, model: str, render_wall_s: float, image_wall_s: float
) -> None:
    """Write `run_stats.json` (per-image seconds, peak VRAM, model, totals) into each panel version dir.

    Why: `LocalZImageWorker.stats` lived only in memory, so the 2026-11-22 e2e run had to read VRAM peaks off nvidia-smi
    by hand (data/eval/e2e_20261122/README.md). `non_image_wall_s` is the render's wall time outside the image batch:
    director/LLM calls plus prompt assembly and the vision check, the cheapest honest split of the LLM phase.
    """
    images = [
        {
            "seed": r.get("seed"), "seconds": r.get("seconds"), "denoise_peak_gib": r.get("denoise_peak_gib"),
            "encode_peak_gib": r.get("encode_peak_gib"), "width": r.get("width"), "height": r.get("height"),
        }
        for r in image_stats
    ]
    secs = [i["seconds"] for i in images if isinstance(i["seconds"], (int, float))]
    peaks = [i["denoise_peak_gib"] for i in images if isinstance(i["denoise_peak_gib"], (int, float))]
    doc = {
        "model": model,
        "images": images,
        "totals": {
            "image_count": len(images),
            "image_seconds": round(sum(secs), 2),
            "peak_vram_gib": max(peaks, default=None),
            "image_batch_wall_s": round(image_wall_s, 2),
            "render_wall_s": round(render_wall_s, 2),
            "non_image_wall_s": round(max(render_wall_s - image_wall_s, 0.0), 2),
        },
    }
    for d in dirs:
        Path(d).mkdir(parents=True, exist_ok=True)
        (Path(d) / "run_stats.json").write_text(json.dumps(doc, indent=2), encoding="utf-8")


def _vision_skipped(reason: str) -> list[dict[str, Any]]:
    """The one row that says the check did not run, for `vision_check.jsonl` (EVOLUTION 4.187): without it the file was
    missing and `audit` could not tell "not checked" from "passed"."""
    log.info("vision check skipped: %s", reason)
    return [{"panel": "", "skipped": True, "unchecked": True, "reason": reason}]


def _vision_check(
    pending_batch: list[Any], pending_expect: dict[Any, Any], failed: list[Any], panel_mode: str | None = None,
) -> list[dict[str, Any]]:
    """The vision pass over a chapter's freshly drawn panels (`render/vision_pass.py`).

    When it is off (a single candidate was asked for, no vision model is installed, a stub run) the result is one
    `skipped` row naming why, never `[]`, so the file records "not checked"; `[]` only when there was nothing to ask."""
    if not pending_expect:
        return []
    from echotales.pipeline.config import ModelBackend, get_settings
    from echotales.pipeline.keyframes import qa
    from echotales.pipeline.render import vision_pass

    settings = get_settings()
    # A stub run (CI, no GPU, no network) never reaches for a model that happens to be installed: only an explicit
    # `render.candidates` turns the check on there.
    if settings.model_backend is ModelBackend.STUB and settings.render_candidates == 0:
        return _vision_skipped("stub run: the vision check runs only when render.candidates is set")
    vlm = vision_pass.choose_vlm(vision_model=settings.render_vision_model, candidates=settings.render_candidates)
    if vlm is None:
        if settings.render_candidates == 1:
            return _vision_skipped("render.candidates is 1: a single candidate per panel, nothing to choose between")
        return _vision_skipped(qa.NO_VLM_MESSAGE)
    n = vision_pass.candidates_for(settings.render_candidates, vlm)
    if n < 2:
        return _vision_skipped("fewer than two candidates per panel: nothing to choose between")
    drawn = {f.out_path for f in failed}
    items = [(req, secs) for req, secs in pending_batch if req.out_path not in drawn]
    checked: list[dict[str, Any]] = vision_pass.run(
        [r for r, _ in items], [s for _, s in items], pending_expect, vlm=vlm, candidates=n,
        model_key=settings.render_image_model, greyscale=(panel_mode or settings.render_panel_mode) == "manga",
    )
    return checked


@dataclass(slots=True)
class PanelImageRequest:
    """One panel to render."""

    prompt: str
    out_path: Path
    negative_prompt: str = ""
    width: int = 1024
    height: int = 1024
    seed: int = 0
    #: Optional worker sampling overrides. Defaults preserve each model's tuned recipe.
    steps: int = 25
    guidance_scale: float = 6.0
    #: Reference sheets for the characters in frame
    #: (`persona/reference_gen.py`), used as IP-Adapter conditioning so the
    #: same character keeps the same face between panels. Empty means
    #: prompt-only generation, which every engine must still support --
    #: incidental characters never get a sheet.
    reference_images: list[Path] = field(default_factory=list)
    #: IP-Adapter scale. 0.6-0.7 is the working range: strong enough to
    #: carry identity, loose enough to let the prompt choose the pose. At
    #: 1.0 every panel reproduces the reference sheet's neutral front view.
    reference_weight: float = 0.65
    #: **Experimental, gated, opt-in only** -- see
    #: `persona/reference_gen.py`'s `reference_transition_mode`. When set,
    #: an engine that supports it runs img2img/inpainting *from* this image
    #: instead of a fresh txt2img draw, so a body-state's reference is a
    #: guided transform of the body-state before it rather than an
    #: independent generation. Not IP-Adapter conditioning (which stays
    #: permanently removed from the SDXL-family engines per HANDOFF 4.47)
    #: and not wired into any default path -- an engine that does not
    #: implement it simply ignores it and falls back to plain txt2img,
    #: which keeps every existing call site byte-for-byte unaffected.
    init_image: Path | None = None
    #: img2img denoise strength for `init_image`. Same dial as
    #: `RefinedEngine.strength`: low enough to keep the base identity
    #: (face, hair, silhouette), high enough to actually apply the
    #: state-transition delta (e.g. "younger" for a regression). Body-state
    #: transitions want more change than `RefinedEngine`'s style restyle
    #: (0.35), since the request is an actual physical change, not a
    #: reskin -- tuned per-call by `reference_gen.py`, not fixed here.
    transition_strength: float = 0.45
    #: Epoch-keyed character/style LoRA adapters `[(alias, safetensors_path, weight), ...]`.
    lora_adapters: list[tuple[str, Path, float]] = field(default_factory=list)
    #: Phase 4/7 optional location backdrop plate & 3D blocking ControlNet pose/depth guide.
    location_plate: Path | None = None
    location_strength: float = 0.78
    control_image: Path | None = None
    control_scale: float = 0.65
    #: Runtime output metadata set cleanly by `compiled_route` after worker completion.
    last_conditioned: bool = False
    last_conditioning_source: str = ""


class PanelImageEngine(Protocol):
    """What the pipeline needs from an image backend."""

    name: str

    def generate(self, request: PanelImageRequest) -> Path:
        """Render one panel to `request.out_path` and return it."""
        ...

    @property
    def capabilities(self) -> RenderBackendCapabilities:
        """What this backend can actually do (Visual Rendering Track Phase
        1a) -- generalizes the one hardcoded `hasattr` capability check that
        existed before this (`persona/reference_gen.py::
        _supports_img2img_subprocess`) into a declared attribute set every
        concrete engine below provides.
        """
        ...


@dataclass(slots=True)
class StubImageEngine:
    """Writes a real, small solid-colour PNG -- no Pillow, no GPU.

    Deliberately not a no-op, mirroring `voice/engine.py::StubEngine`'s
    reasoning: downstream code (`director.py`, `compose.py`) opens these
    files and reads their dimensions, so a stub that wrote nothing would
    leave that path untested. The colour is derived from the prompt so two
    different panels are visibly distinguishable in a stub-rendered run.
    """

    name: str = "stub"

    def generate(self, request: PanelImageRequest) -> Path:
        request.out_path.parent.mkdir(parents=True, exist_ok=True)
        # **Img2img mode still has to be visibly distinguishable in a stub
        # run**, or the `--reference-transition-mode=img2img` wiring can
        # only ever be checked against a real GPU render. Mixing the
        # `init_image` path into the colour hash (rather than only the
        # prompt) means a stub-mode transition produces a different,
        # deterministic colour than a stub-mode fresh generation of the
        # same prompt -- enough to assert "this call actually took the
        # img2img branch" in a test with no GPU involved.
        key = request.prompt
        if request.init_image is not None:
            key = f"{key}::init={request.init_image}::s={request.transition_strength}"
        colour = (
            hash(key) % 200 + 30,
            (hash(key) // 200) % 200 + 30,
            (hash(key) // 40000) % 200 + 30,
        )
        write_solid_png(request.out_path, request.width, request.height, colour)
        return request.out_path

    @property
    def capabilities(self) -> RenderBackendCapabilities:
        # Stub honors init_image in its colour hash (see generate() above)
        # but does no real image conditioning -- declared True only for
        # supports_img2img since that's the one thing tests rely on the stub
        # visibly distinguishing.
        return RenderBackendCapabilities(
            supports_multi_reference=False,
            max_references=0,
            supports_img2img=True,
            supports_lora=False,
            supports_negative_prompt=True,
            is_hosted=False,
            model_family="stub",
        )


@dataclass(slots=True)
class SDXLEngine:
    """Stable Diffusion XL, loaded lazily.

    Import and model load happen on first use, never at construction --
    same discipline as `voice/engine.py::ChatterboxEngine` -- so merely
    selecting this backend does not pull several GB of weights onto the GPU
    during an unrelated pipeline stage.
    """

    name: str = "sdxl"
    model_id: str = "stabilityai/stable-diffusion-xl-base-1.0"
    device: str = "cuda"
    steps: int = 30
    guidance_scale: float = 7.0
    _pipe: object | None = None

    def _ensure_pipe(self) -> object:
        from echotales.pipeline import runtime_policy

        runtime_policy.require_no_cpu_offload(self.name, kind="image")
        if self._pipe is None:
            import torch
            from diffusers import StableDiffusionXLPipeline

            self._pipe = StableDiffusionXLPipeline.from_pretrained(
                self.model_id, torch_dtype=torch.float16
            )
            # This 8 GB card OOMs inside vae.decode with the pipeline fully
            # resident on GPU (`.to(self.device)`), even with vae/attention
            # slicing enabled -- slicing only helps a batch >1, and every
            # call here is batch=1, so it did nothing (confirmed: still
            # OOM'd at ~7.5/7.65 GiB, same crash site, after adding it).
            # `enable_model_cpu_offload` keeps only the submodule actually
            # running on GPU at any moment and shuttles the rest to CPU --
            # slower per image, but this is the option that actually fits
            # the card. Do not call `.to(self.device)` first: offload
            # manages device placement itself.
            self._pipe.enable_vae_slicing()
            self._pipe.enable_vae_tiling()
            self._pipe.enable_model_cpu_offload()
        return self._pipe

    def generate(self, request: PanelImageRequest) -> Path:
        import torch

        pipe = self._ensure_pipe()
        generator = torch.Generator(device=self.device).manual_seed(request.seed)
        image = pipe(  # type: ignore[operator]
            prompt=request.prompt,
            negative_prompt=request.negative_prompt or None,
            width=request.width,
            height=request.height,
            num_inference_steps=self.steps,
            guidance_scale=self.guidance_scale,
            generator=generator,
        ).images[0]
        request.out_path.parent.mkdir(parents=True, exist_ok=True)
        image.save(request.out_path)
        return request.out_path

    @property
    def capabilities(self) -> RenderBackendCapabilities:
        return RenderBackendCapabilities(
            supports_multi_reference=False,
            max_references=0,
            supports_img2img=False,
            supports_lora=False,
            supports_negative_prompt=True,
            is_hosted=False,
            model_family="sdxl",
        )


@dataclass(slots=True)
class MangaDiffusersEngine:
    """Manga-style panels with IP-Adapter reference conditioning.

    **The checkpoint carries the style, not the prompt.** SDXL base and
    SD1.5 base both produce photorealistic or semi-realistic output however
    hard a prompt argues otherwise, so the default here is an anime/manga
    finetune. If output comes back photorealistic, the checkpoint is wrong
    and swapping it is the fix -- rewording the prompt is not.

    **IP-Adapter is what makes a character survive between panels.** Each
    present character's reference sheet (`persona/reference_gen.py`) is fed
    as image conditioning at `reference_weight`. When no sheet exists -- an
    incidental character, or a run before `generate_references` -- the call
    degrades to prompt-only rather than failing: a panel with a
    less-consistent face is worth having, a crashed render is not. Every
    such degradation is logged, because silently losing conditioning looks
    identical to having it.

    Multi-character panels are capped at `max_references`: IP-Adapter
    blends the images it is given, and past two the blend stops resembling
    any of them. The rest of the cast stays in the prompt as background
    figures, which is the same principal/background split
    `docs/design/plans.md` Phase 10 specifies for 3+ character panels.
    """

    name: str = "manga"
    #: **GuoFeng3, a Chinese antique-style checkpoint -- not a general anime
    #: one.** The first real chapter was generated with MeinaMix, a cute
    #: anime finetune, and the result read as soft manhwa: round friendly
    #: faces, cherry blossoms, decorative birds, none of it xianxia. That is
    #: the checkpoint's training distribution asserting itself, and no
    #: prompt wording overrides it -- the same lesson as the colour output.
    #: GuoFeng3 is trained on Chinese antique/xianxia character art and
    #: ships male antique characters and scene elements specifically, which
    #: is exactly this corpus. Still SD1.5-based, so the SD1.5 IP-Adapter
    #: keeps working unchanged.
    model_id: str = "xiaolxl/GuoFeng3"
    ip_adapter_repo: str = "h94/IP-Adapter"
    ip_adapter_weight: str = "ip-adapter_sd15.bin"
    device: str = "cuda"
    # Fewer panels means each one can afford more steps. At ~14 panels a
    # chapter instead of 89, 40 steps costs less total GPU time than 28 did.
    steps: int = 40
    guidance_scale: float = 7.5
    max_references: int = 2
    #: Convert the result to greyscale after generation.
    #:
    #: The prompt asks for monochrome and the negative prompt rejects
    #: colour, and the checkpoint produces colour anyway -- it is an anime
    #: *colour* model, and that is what it knows. Measured on the first real
    #: generation: green robes, brown eyes, full saturation, against a
    #: negative prompt containing "color, colored". Rather than fight the
    #: checkpoint with prompt wording that demonstrably does not work, the
    #: conversion is done deterministically here, where it cannot fail. The
    #: checkpoint still earns its place: it supplies the anatomy, the
    #: linework and the xianxia costume vocabulary that a photorealistic
    #: base cannot.
    #: **Colour, not ink.** Monochrome was the original brief, and it is
    #: the right look *only* at a quality level this checkpoint does not
    #: reach -- flat greyscale hides nothing and makes weak linework read as
    #: unfinished. Colour gives the same output something to stand on, and
    #: xianxia is a genre with a strong palette (jade, cinnabar, ink-black
    #: hair, blood). Left switchable rather than deleted: a better
    #: checkpoint or a manga-specific LoRA would make the ink look viable
    #: again.
    monochrome: bool = False
    #: Colour restraint, applied after generation where it cannot fail --
    #: see `render/palette.py`. `monochrome=True` is kept as a shorthand for
    #: `Palette.INK` so existing callers and configs keep working.
    palette: str = "colour"
    #: Hue preserved under the `accent` palette, in degrees. Cinnabar red
    #: (0) is xianxia's signature; jade green (140) and gold (45) are the
    #: other two the genre reaches for.
    accent_hue: float = 0.0
    _pipe: object | None = None
    _ip_loaded: bool = False

    def _ensure_pipe(self, want_ip: bool) -> object:
        if self._pipe is None:
            import torch
            from diffusers import StableDiffusionPipeline

            self._pipe = StableDiffusionPipeline.from_pretrained(
                self.model_id, torch_dtype=torch.float16, safety_checker=None
            ).to(self.device)
            if hasattr(self._pipe, "enable_vae_tiling"):
                self._pipe.enable_vae_tiling()

        if want_ip and not self._ip_loaded:
            try:
                self._pipe.load_ip_adapter(  # type: ignore[attr-defined]
                    self.ip_adapter_repo,
                    subfolder="models",
                    weight_name=self.ip_adapter_weight,
                )
                self._ip_loaded = True
            except Exception as exc:
                log.warning(
                    "IP-Adapter unavailable (%s); panels will be prompt-only "
                    "and character identity will drift between panels",
                    exc,
                )
        return self._pipe

    def generate(self, request: PanelImageRequest) -> Path:
        from echotales.pipeline import runtime_policy

        runtime_policy.require_no_cpu_offload(self.name, kind="image")
        import torch
        from diffusers.utils import load_image

        refs = [p for p in request.reference_images if Path(p).exists()][
            : self.max_references
        ]
        if request.reference_images and not refs:
            log.warning(
                "no reference sheet found on disk for %s; prompt-only fallback",
                request.out_path.name,
            )

        pipe = self._ensure_pipe(want_ip=bool(refs))
        kwargs: dict[str, object] = {}

        if self._ip_loaded:
            # **Once the adapter is loaded it can never be skipped.** Loading
            # it rewrites the UNet's attention processors, and they read
            # `added_cond_kwargs["image_embeds"]` unconditionally -- a call
            # without `ip_adapter_image` passes None straight into
            # `process_encoder_hidden_states` and raises. Panels alternate
            # between having a reference and not (most blocks name nobody
            # with a sheet), so this is the common path, not an edge case:
            # the real run crashed on the first unconditioned panel after
            # the first conditioned one.
            #
            # Rather than unload and reload per panel -- seconds of GPU
            # churn on every block -- an unconditioned panel passes a blank
            # image at scale 0.0, which is arithmetically the same as no
            # conditioning at all.
            if refs:
                pipe.set_ip_adapter_scale(request.reference_weight)  # type: ignore[attr-defined]
                # **Nested, and that nesting is the API contract, not a
                # style choice.** diffusers reads the outer list as "one
                # entry per loaded IP-Adapter" and the inner list as the
                # images for that adapter. A flat list of two images against
                # one adapter raises `must have same length as the number of
                # IP Adapters` -- which is exactly what killed a full
                # chapter run 54 panels in, on the first panel that had both
                # a curated composition reference and a character sheet.
                kwargs["ip_adapter_image"] = [[load_image(str(p)) for p in refs]]
            else:
                from PIL import Image

                pipe.set_ip_adapter_scale(0.0)  # type: ignore[attr-defined]
                kwargs["ip_adapter_image"] = [
                    Image.new("RGB", (224, 224), (255, 255, 255))
                ]

        generator = torch.Generator(device=self.device).manual_seed(request.seed)
        image = pipe(  # type: ignore[operator]
            prompt=request.prompt,
            negative_prompt=request.negative_prompt or None,
            width=request.width,
            height=request.height,
            num_inference_steps=self.steps,
            guidance_scale=self.guidance_scale,
            generator=generator,
            **kwargs,
        ).images[0]

        # A near-uniform panel is a failed generation, not a stylistic
        # choice: it reads as a dropped frame mid-chapter. Retried once with
        # a shifted seed rather than accepted or crashed on. A *deliberate*
        # black frame is a transition and belongs to `director.py`, which
        # would insert it knowingly -- this guard only catches the accident.
        if _is_flat(image):
            log.warning(
                "flat panel for %s; retrying once with a shifted seed",
                request.out_path.name,
            )
            generator = torch.Generator(device=self.device).manual_seed(
                request.seed + 9973
            )
            image = pipe(  # type: ignore[operator]
                prompt=request.prompt,
                negative_prompt=request.negative_prompt or None,
                width=request.width,
                height=request.height,
                num_inference_steps=self.steps,
                guidance_scale=self.guidance_scale,
                generator=generator,
                **kwargs,
            ).images[0]

        treatment = Palette.INK if self.monochrome else Palette(self.palette)
        image = apply_palette(
            image, PaletteSpec(palette=treatment, accent_hue=self.accent_hue)
        )

        request.out_path.parent.mkdir(parents=True, exist_ok=True)
        image.save(request.out_path)
        return request.out_path

    @property
    def capabilities(self) -> RenderBackendCapabilities:
        return RenderBackendCapabilities(
            supports_multi_reference=self.max_references > 1,
            max_references=self.max_references,
            supports_img2img=False,
            supports_lora=False,
            supports_negative_prompt=True,
            is_hosted=False,
            model_family="guofeng3",
        )


@dataclass(slots=True)
class IllustriousEngine:
    """Illustrious XL -- an SDXL anime finetune, for scenes SD1.5 cannot hold.

    `MangaDiffusersEngine`'s GuoFeng3 is SD1.5-based, and nine rounds of
    prompt work established a hard ceiling on it: it renders a hero, and it
    renders a crowd, but never both, and pulling a crowd closer than
    landscape distance collapses into gore or poster collage. Multi-subject
    composition is the specific thing SDXL improves over SD1.5, which makes
    the checkpoint -- not the prompt -- the next thing to change.

    Loaded with `enable_model_cpu_offload` for the same reason `SDXLEngine`
    is: this card OOMs in `vae.decode` with an SDXL pipeline fully resident,
    and slicing does nothing at batch=1.

    The SDXL IP-Adapter is wired (`_load_ip_adapter`, attached at first load
    when a request carries reference images), but nothing reaches it today:
    `render_panels` sends every request with `reference_images=[]`, so this
    engine runs prompt-only in practice. The docstring used to say "No
    IP-Adapter here yet", which sent a reader looking for missing code when
    the missing piece is the caller (HANDOFF open defect 34).
    """

    name: str = "illustrious"
    model_id: str = "OnomaAIResearch/Illustrious-xl-early-release-v0"
    device: str = "cuda"
    steps: int = 30
    guidance_scale: float = 6.0
    #: **Danbooru quality tags are not decoration on this checkpoint.**
    #: Illustrious is trained with them and drifts hard toward its raw
    #: training prior without them: a first render came back as grotesque
    #: uncanny faces and a partially undressed figure. GuoFeng3 needs no such
    #: preamble, which is why this is engine-level rather than in the shared
    #: prompt builder.
    #: **Genre has to lead on every prompt, not just the crowd cut.**
    #: GuoFeng3 carries ancient-China style in its weights; this checkpoint
    #: is a general anime model and reverts to that prior the moment the
    #: prompt lets it -- test renders came back with cat ears, modern
    #: clothing and a European cathedral. Anchoring per-panel in the shared
    #: prompt builder would spend tokens GuoFeng3 does not need, so it lives
    #: here, on the engine that needs it.
    quality_prefix: str = (
        "masterpiece, best quality, very aesthetic, absurdres, "
        "ancient china, xianxia, wuxia, hanfu, chinese clothes, "
        "manhwa style, webtoon art"
    )
    #: SDXL takes different adapter weights than SD1.5 -- the SD1.5 file
    #: `MangaDiffusersEngine` loads will not load here at all.
    ip_adapter_repo: str = "h94/IP-Adapter"
    ip_adapter_subfolder: str = "sdxl_models"
    #: The ViT-H variant, not the default `ip-adapter_sdxl.bin`. They are
    #: equivalent in quality, but the plain one wants the ViT-bigG image
    #: encoder (3.7 GB) while this one reuses the ViT-H encoder already on
    #: disk for `MangaDiffusersEngine` -- which, on this connection, is the
    #: difference between a 700 MB download and a 4.4 GB one.
    ip_adapter_weight: str = "ip-adapter_sdxl_vit-h.safetensors"
    #: Where that shared encoder lives *in its own repo*. It cannot be
    #: reached as `../models/image_encoder` from `sdxl_models`: `huggingface_
    #: _hub` rejects any path containing `..` outright, so the encoder is
    #: loaded by hand and handed to the pipeline instead.
    ip_adapter_image_encoder: str = "models/image_encoder"
    max_references: int = 2
    _pipe: object | None = None
    _ip_loaded: bool = False
    #: **Experimental img2img body-state-transition path, gated by the
    #: caller.** `persona/reference_gen.py`'s `reference_transition_mode`
    #: is the only thing that ever sets `request.init_image` -- ordinary
    #: panel and reference-sheet generation never does, so this attribute
    #: stays `None` and this whole branch is dead code on every existing
    #: call path. Built with `StableDiffusionXLImg2ImgPipeline.from_pipe`,
    #: which shares the already-loaded UNet/VAE/text-encoders rather than
    #: loading a second multi-GB checkpoint -- the same reason `RefinedEngine`
    #: reuses `get_engine(self.base_engine)` instead of a parallel model.
    _img2img_pipe: object | None = None

    def _ensure_img2img_pipe(self, want_ip: bool = False) -> object:
        from echotales.pipeline import runtime_policy

        runtime_policy.require_no_cpu_offload(
            self.name,
            kind="image",
            reason=(
                ""
                if self.name != "noobai"
                else "NoobAIEngine img2img requires CPU/system-RAM model weight offloading (enable_model_cpu_offload), "
                "which is forbidden on this hardware. Use txt2img via NoobAI/Z-Image/Klein instead."
            ),
        )
        from diffusers import StableDiffusionXLImg2ImgPipeline

        base = self._ensure_pipe(want_ip=want_ip)
        if self._img2img_pipe is None:
            # **`from_pipe` on an already-offloaded base does not compose
            # with `enable_model_cpu_offload` -- this was the actual host-
            # memory leak (EVOLUTION 4.54), not ordinary SDXL pressure.**
            # `base` already carries accelerate's per-module offload hooks
            # (`module._hf_hook`) from its own `enable_model_cpu_offload()`
            # call. `from_pipe` shares those same `nn.Module` objects with
            # the new img2img pipeline rather than copying them, so the two
            # pipelines' components are identical objects. Measured: never
            # re-arming offload on the wrapped pipe left the *old* hook
            # chain (built against the base pipeline's `execution_device`
            # bookkeeping, not the img2img pipeline's) in charge, which
            # this hardware ran as "never offload back to CPU as the
            # sequential chain expects" -- RSS climbed unbounded (6.8 GB ->
            # 9.2 GB+, swap to 14 GB) with near-zero GPU utilisation while
            # the process sat in D-state, and the run had to be killed
            # before a single 17-step denoise finished. Accelerate's own
            # fix for re-wrapping an offloaded pipeline is to strip the
            # existing hooks before attaching a fresh, correctly-scoped
            # chain for the *new* pipeline object -- not to skip
            # re-arming offload altogether (that leaves everything
            # GPU-resident and this 8 GB card OOMs instead, per
            # `SDXLEngine`'s own comment on the same card).
            from accelerate.hooks import remove_hook_from_module

            for component in base.components.values():  # type: ignore[attr-defined]
                if hasattr(component, "to"):
                    remove_hook_from_module(component, recurse=True)
            self._img2img_pipe = StableDiffusionXLImg2ImgPipeline.from_pipe(base)
            self._img2img_pipe.enable_vae_slicing()
            self._img2img_pipe.enable_vae_tiling()
            self._img2img_pipe.enable_model_cpu_offload()
        return self._img2img_pipe

    def _ensure_pipe(self, want_ip: bool = False) -> object:
        from echotales.pipeline import runtime_policy

        runtime_policy.require_no_cpu_offload(
            self.name,
            kind="image",
            reason=(
                ""
                if self.name != "noobai"
                else "NoobAIEngine legacy diffusers pipeline requires CPU/system-RAM model weight offloading "
                "(enable_model_cpu_offload), which is forbidden on this hardware. Use LocalNoobAIWorker instead."
            ),
        )
        if self._pipe is None:
            import torch
            from diffusers import StableDiffusionXLPipeline

            # **A flaky network must not kill a multi-hour render.** The
            # weights are fully cached, but a transient "Connection reset by
            # peer" while fetching metadata makes diffusers fall through to
            # "model is not cached locally" and raise -- it took down a
            # ch1+ch2 run twice. Retry pinned to the local cache.
            try:
                pipe = StableDiffusionXLPipeline.from_pretrained(
                    self.model_id, torch_dtype=torch.float16, use_safetensors=True
                )
            except OSError as exc:
                log.warning("hub unreachable (%s); loading from local cache", exc)
                pipe = StableDiffusionXLPipeline.from_pretrained(
                    _cached_snapshot(self.model_id) or self.model_id,
                    torch_dtype=torch.float16,
                    use_safetensors=True,
                )
            # **The adapter has to be attached before offloading, not after.**
            # `enable_model_cpu_offload` installs hooks on the modules present
            # at the time it runs; an image encoder assigned afterwards has no
            # hook, stays on CPU, and the first conditioned panel dies on a
            # device mismatch. So the decision to condition is made here, at
            # first load, from the first panel that asks for it.
            if want_ip:
                self._load_ip_adapter(pipe, torch)
            pipe.enable_vae_slicing()
            pipe.enable_vae_tiling()
            pipe.enable_model_cpu_offload()
            self._pipe = pipe
        elif want_ip and not self._ip_loaded:
            import torch

            self._load_ip_adapter(self._pipe, torch)
        return self._pipe

    def _load_ip_adapter(self, pipe: object, torch: object) -> None:
        try:
            from transformers import CLIPVisionModelWithProjection

            pipe.image_encoder = CLIPVisionModelWithProjection.from_pretrained(  # type: ignore[attr-defined]
                self.ip_adapter_repo,
                subfolder=self.ip_adapter_image_encoder,
                torch_dtype=torch.float16,  # type: ignore[attr-defined]
            ).to(self.device)
            pipe.load_ip_adapter(  # type: ignore[attr-defined]
                self.ip_adapter_repo,
                subfolder=self.ip_adapter_subfolder,
                weight_name=self.ip_adapter_weight,
                # None means "use the encoder already on the pipeline".
                image_encoder_folder=None,
            )
            self._ip_loaded = True
        except Exception as exc:
            log.warning(
                "SDXL IP-Adapter unavailable (%s); panels will be "
                "prompt-only and curated references will not apply",
                exc,
            )

    def generate(self, request: PanelImageRequest) -> Path:
        from echotales.pipeline import runtime_policy

        runtime_policy.require_no_cpu_offload(self.name, kind="image")
        import torch
        from diffusers.utils import load_image

        refs = [p for p in request.reference_images if Path(p).exists()][
            : self.max_references
        ]
        use_img2img = request.init_image is not None and Path(request.init_image).exists()
        pipe = (
            self._ensure_img2img_pipe(want_ip=bool(refs))
            if use_img2img
            else self._ensure_pipe(want_ip=bool(refs))
        )
        if use_img2img:
            # **The card has no headroom left for fragmentation, only for
            # exactly one live pipeline's worth of offloaded weights.**
            # `_ensure_img2img_pipe` strips and re-arms offload hooks (see
            # its own comment, EVOLUTION 4.54), which fixed the host-RAM
            # leak -- but the *first* CUDA OOM after that fix still landed
            # here: a prior txt2img call on `base` (body 1, same run) had
            # already allocated and cached CUDA blocks under the old hook
            # chain's device-placement bookkeeping, and PyTorch's caching
            # allocator does not hand those blocks back across a hook swap
            # on its own. `empty_cache` + `gc.collect` right before the
            # transform call is the difference between "7.62/7.65 GiB in
            # use, OOM on a 50 MiB alloc" and completing -- confirmed by
            # running body1 (txt2img) then body2 (img2img) back-to-back in
            # one process, the actual call pattern `generate_references`
            # uses.
            import gc

            gc.collect()
            torch.cuda.empty_cache()
        kwargs: dict[str, object] = {}
        if use_img2img:
            kwargs["image"] = load_image(str(request.init_image))
            kwargs["strength"] = request.transition_strength
        if self._ip_loaded:
            # Same "never skip once loaded" constraint as
            # `MangaDiffusersEngine` -- loading rewrites the UNet's attention
            # processors, and a call without an image raises rather than
            # falling back. A blank image at scale 0.0 is the no-op.
            if refs:
                pipe.set_ip_adapter_scale(request.reference_weight)  # type: ignore[attr-defined]
                # **Nested, and that nesting is the API contract, not a
                # style choice.** diffusers reads the outer list as "one
                # entry per loaded IP-Adapter" and the inner list as the
                # images for that adapter. A flat list of two images against
                # one adapter raises `must have same length as the number of
                # IP Adapters` -- which is exactly what killed a full
                # chapter run 54 panels in, on the first panel that had both
                # a curated composition reference and a character sheet.
                kwargs["ip_adapter_image"] = [[load_image(str(p)) for p in refs]]
            else:
                from PIL import Image

                pipe.set_ip_adapter_scale(0.0)  # type: ignore[attr-defined]
                kwargs["ip_adapter_image"] = [
                    Image.new("RGB", (224, 224), (255, 255, 255))
                ]

        generator = torch.Generator(device="cpu").manual_seed(request.seed)
        image = pipe(  # type: ignore[operator]
            # **The prefix is prepended here, not in the shared prompt
            # builder.** GuoFeng3 needs none of it, so `render_panels`
            # reserves `count_tokens(quality_prefix)` off its own budget
            # before building `request.prompt` -- see its `_prompt_limit`.
            # That means the two concatenate straight, with no truncation
            # needed here at all.
            #
            # **This used to re-run `fit_to_budget` on `[quality_prefix,
            # *request.prompt.split(", ")]`, and that was the actual bug,**
            # not a defence against one: it put `quality_prefix` (47 tokens
            # for NoobAI) at *top* priority in a second, uncoordinated
            # budget fit this module has no visibility into, silently
            # overruling every ordering decision `render_panels` made --
            # identity before condition, condition before mood, action
            # before locale. Measured: two RI ch1 panels differing only in
            # their trailing mood tag rendered byte-identical images,
            # because that second fit pushed both prompts' one point of
            # difference past its own cutoff, every time, regardless of
            # what `render_panels` had prioritised. Splitting on `", "`
            # compounded it by shattering compound clauses (an identity
            # parenthetical's internal commas) into independently-droppable
            # fragments that were never meant to separate. If a caller
            # somehow arrives here without having reserved the budget, the
            # tokenizer's own truncation (max_length=77 inside `pipe()`)
            # is the correct fallback -- it drops the tail in the order the
            # caller actually wrote it, not by a second priority reshuffle.
            prompt=f"{self.quality_prefix}, {request.prompt}",
            negative_prompt=(
                (request.negative_prompt or "")
                # This family's anime prior specifically: without these it
                # puts cat ears, kemonomimi and modern dress in a xianxia
                # scene, and once put a European cathedral behind it.
                + ", animal ears, cat ears, kemonomimi, fantasy armor, "
                "modern clothing, school uniform, elf"
            ),
            width=request.width,
            height=request.height,
            num_inference_steps=self.steps,
            guidance_scale=self.guidance_scale,
            generator=generator,
            **kwargs,
        ).images[0]
        request.out_path.parent.mkdir(parents=True, exist_ok=True)
        image.save(request.out_path)
        return request.out_path

    @property
    def capabilities(self) -> RenderBackendCapabilities:
        return RenderBackendCapabilities(
            supports_multi_reference=self.max_references > 1,
            max_references=self.max_references,
            # This class builds `_ensure_img2img_pipe` (above) -- genuinely
            # supported, though only exercised via `persona/reference_gen.py`'s
            # experimental reference_transition_mode, never ordinary panels.
            supports_img2img=True,
            supports_lora=False,
            supports_negative_prompt=True,
            is_hosted=False,
            model_family="illustrious",
        )


@dataclass(slots=True)
class RefinedEngine:
    """One checkpoint composes the frame, a second repaints it.

    The measured split between the two backends is clean: SDXL checkpoints
    place several people in a frame and SD1.5 cannot, while GuoFeng3 carries
    ancient-China style in its weights that no amount of prompt tokens buys
    on a general anime checkpoint. Neither is fixable by prompting, so this
    runs both -- `base` for layout, then GuoFeng3 img2img over its output at
    a denoise strength low enough to keep that layout.

    **This is not compositing.** Nothing is pasted; the refiner repaints
    every pixel of the frame and inherits only where the shapes are. The
    earlier attempt to cut a hero out of one render and drop it into another
    is what produced seams, and this shares none of that mechanism.

    `strength` is the whole dial. Below ~0.25 the restyle barely lands;
    above ~0.5 SD1.5 starts re-deciding the composition and the crowd
    collapses the same way it does when it generates one from scratch.
    """

    name: str = "refined"
    #: Which SDXL backend lays the frame out. Named rather than injected so
    #: `--image-engine refined` stays a one-flag choice on the CLI.
    base_engine: str = "noobai"
    refiner_model_id: str = "xiaolxl/GuoFeng3"
    device: str = "cuda"
    strength: float = 0.35
    steps: int = 30
    guidance_scale: float = 7.0
    #: Keep the intermediate next to the final panel. It costs one file per
    #: panel and it is the only way to tell "the base composed badly" apart
    #: from "the refiner destroyed a good composition" after the fact.
    keep_base: bool = True
    _base: object | None = None
    _pipe: object | None = None

    def _ensure_base(self) -> PanelImageEngine:
        if self._base is None:
            self._base = get_engine(self.base_engine)
        return self._base  # type: ignore[return-value]

    def _ensure_pipe(self) -> object:
        from echotales.pipeline import runtime_policy

        runtime_policy.require_no_cpu_offload(self.name, kind="image")
        if self._pipe is None:
            import torch
            from diffusers import StableDiffusionImg2ImgPipeline

            try:
                self._pipe = StableDiffusionImg2ImgPipeline.from_pretrained(
                    self.refiner_model_id, torch_dtype=torch.float16, safety_checker=None
                )
            except OSError as exc:  # same transient-network case as the base
                log.warning("hub unreachable (%s); loading from local cache", exc)
                self._pipe = StableDiffusionImg2ImgPipeline.from_pretrained(
                    _cached_snapshot(self.refiner_model_id) or self.refiner_model_id,
                    torch_dtype=torch.float16,
                    safety_checker=None,
                )
            # Both checkpoints are resident across a panel, so neither one
            # gets to sit on the card -- offload, unlike `MangaDiffusersEngine`
            # which is alone on the GPU and can afford `.to(device)`.
            if hasattr(self._pipe, "enable_vae_tiling"):
                self._pipe.enable_vae_tiling()
            self._pipe.enable_vae_slicing()
            self._pipe.enable_model_cpu_offload()
        return self._pipe

    def generate(self, request: PanelImageRequest) -> Path:
        from echotales.pipeline import runtime_policy

        runtime_policy.require_no_cpu_offload(self.name, kind="image")
        import torch
        from diffusers.utils import load_image

        base_path = request.out_path.with_name(
            request.out_path.stem + ".base" + request.out_path.suffix
        )
        base_request = replace(request, out_path=base_path)
        self._ensure_base().generate(base_request)

        pipe = self._ensure_pipe()
        generator = torch.Generator(device="cpu").manual_seed(request.seed)
        image = pipe(  # type: ignore[operator]
            prompt=request.prompt,
            negative_prompt=request.negative_prompt or None,
            image=load_image(str(base_path)),
            strength=self.strength,
            num_inference_steps=self.steps,
            guidance_scale=self.guidance_scale,
            generator=generator,
        ).images[0]

        request.out_path.parent.mkdir(parents=True, exist_ok=True)
        image.save(request.out_path)
        if not self.keep_base:
            base_path.unlink(missing_ok=True)
        return request.out_path

    @property
    def capabilities(self) -> RenderBackendCapabilities:
        base_caps = self._ensure_base().capabilities
        return RenderBackendCapabilities(
            supports_multi_reference=base_caps.supports_multi_reference,
            max_references=base_caps.max_references,
            # The refiner pass is itself an img2img restyle of the base's
            # output, always -- distinct from the opt-in transition path
            # `supports_img2img` means elsewhere, but real nonetheless.
            supports_img2img=True,
            supports_lora=False,
            supports_negative_prompt=True,
            is_hosted=False,
            model_family=f"refined({base_caps.model_family}+guofeng3)",
        )


@dataclass(slots=True)
class NoobAIEngine(IllustriousEngine):
    """NoobAI-XL v1.1 -- an Illustrious continuation trained far longer.

    NoobAI diverges from Illustrious's tag vocabulary: it was trained on
    Danbooru aesthetic *score* tags (score_9 / score_8_up / …) rather than
    the older masterpiece/best-quality taxonomy. Feeding it the Illustrious
    prefix puts unknown tags at the front of its attention budget and pulls
    it back toward its raw aesthetic prior instead of the intended content.

    Steps raised from 30→35 and guidance_scale from 6.0→7.0 for this
    checkpoint: NoobAI's longer training lets it use more steps productively,
    and the higher CFG is needed to hold character-specific prompt terms
    (gender, clothing, hair) against its very strong default composition bias.
    """

    name: str = "noobai"
    model_id: str = "Laxhar/noobai-XL-1.1"
    steps: int = 35
    guidance_scale: float = 7.0
    # **Trimmed from 47 to ~8 tokens.** The old value duplicated
    # STYLE_ANCHOR's "guofeng illustration, chinese ink painting, xianxia"
    # (ancient china, xianxia, wuxia, hanfu, chinese clothes) and asserted
    # "manhwa style, webtoon art" -- a Korean webtoon/comic line-and-colour
    # aesthetic with no documented reason to coexist with the ink-painting
    # anchor, found nowhere in docs/HANDOFF.md or docs/EVOLUTION.md. At 47 tokens,
    # `render_panels`'s own budget reservation (`_prompt_limit = 75 - 47 =
    # 28`) left no room for scene content once the always-present
    # boilerplate (headcount tag, style anchor, framing, character name)
    # was accounted for -- measured directly on RI ch1 block 25's actual
    # delivered prompt, which contained nothing past "Fang Yuan, solo".
    # **`masterpiece` removed, Visual Rendering Track Phase 1 (2026-09-21).**
    # This class's own prior docstring caveat already flagged it as "worth
    # re-measuring" whether this specific pre-score-tag-era token pulls
    # NoobAI toward its raw prior the same way the rest of Illustrious's
    # taxonomy does -- NoobAI was trained on score_9/score_8_up tags
    # specifically (see class docstring), not the older masterpiece/
    # best-quality vocabulary, so keeping it was an untested carry-over
    # rather than a measured choice. Score tags only, until a benchmark
    # (Phase 2/3) shows otherwise.
    quality_prefix: str = "score_9, score_8_up"

    def generate(self, request: PanelImageRequest) -> Path:
        """Route txt2img to the no-offload `LocalNoobAIWorker`; refuse offload-only img2img/IP-Adapter."""
        from echotales.pipeline import runtime_policy

        if request.init_image is not None:
            runtime_policy.require_no_cpu_offload(
                self.name,
                kind="image",
                reason="NoobAIEngine img2img requires CPU/system-RAM model weight offloading "
                "(enable_model_cpu_offload), which is forbidden on this hardware. "
                "Use txt2img via NoobAI/Z-Image/Klein instead.",
            )
        if request.reference_images:
            runtime_policy.require_no_cpu_offload(
                self.name,
                kind="image",
                reason="NoobAIEngine IP-Adapter conditioning requires CPU/system-RAM model weight offloading "
                "(enable_model_cpu_offload), which is forbidden on this hardware. "
                "Use prompt-based identity or Z-Image/Klein anchor conditioning instead.",
            )

        from echotales.pipeline.render.compiled_route import generate_compiled_batch
        from echotales.pipeline.workers_local import DEFAULT_NEGATIVE

        request.negative_prompt = ", ".join(
            part
            for part in (
                request.negative_prompt,
                "animal ears, cat ears, kemonomimi, fantasy armor, modern clothing, school uniform, elf",
                DEFAULT_NEGATIVE,
            )
            if part
        )
        source_prompt = request.prompt
        request.steps = self.steps
        request.guidance_scale = self.guidance_scale
        # Keep the engine's measured quality prefix and sampling settings while
        # routing through the admitted compiled worker used by production renders.
        failed = generate_compiled_batch(
            [request],
            [[("quality", self.quality_prefix), ("panel", source_prompt)]],
            "noobai-xl-1.1",
            greyscale=False,
        )
        if failed:
            raise RuntimeError(f"NoobAI worker failed to render {request.out_path}")
        return request.out_path

    @property
    def capabilities(self) -> RenderBackendCapabilities:
        # Explicit two-arg super(): `@dataclass(slots=True)` rebuilds the
        # class object to add `__slots__`, which leaves the zero-arg form's
        # implicit `__class__` cell pointing at the pre-rebuild class and
        # raises "obj must be an instance or subtype of type" here.
        base_caps = super(NoobAIEngine, self).capabilities
        base_caps.model_family = "noobai"
        return base_caps


def get_engine(name: str = "stub", **kwargs: object) -> PanelImageEngine:
    """Construct a backend by name.

    Unknown names raise rather than silently falling back to the stub --
    same reasoning as `voice/engine.py::get_engine`: a typo that quietly
    produced placeholder panels would look like a successful render until
    someone opened the images.
    """
    from echotales.pipeline import runtime_policy

    runtime_policy.require_provider_allowed("image", name, block_unknown=False)
    if name == "stub":
        return StubImageEngine(**kwargs)  # type: ignore[arg-type]
    if name == "sdxl":
        return SDXLEngine(**kwargs)  # type: ignore[arg-type]
    if name == "illustrious":
        return IllustriousEngine(**kwargs)  # type: ignore[arg-type]
    if name == "refined":
        return RefinedEngine(**kwargs)  # type: ignore[arg-type]
    if name == "noobai":
        return NoobAIEngine(**kwargs)  # type: ignore[arg-type]
    if name == "manga":
        return MangaDiffusersEngine(**kwargs)  # type: ignore[arg-type]
    raise ValueError(
        f"unknown image engine {name!r}; expected 'stub', 'sdxl', 'manga', 'illustrious', 'noobai' or 'refined'"
    )


@dataclass(slots=True)
class PanelImage:
    """One rendered panel, and the prompt that produced it."""

    chapter: float
    block_index: int
    prompt: str
    image_path: str
    #: Entity labels whose reference sheet conditioned this panel. Empty
    #: means prompt-only -- recorded per panel so a drifting face can be
    #: traced to a missing sheet rather than guessed at.
    conditioned_on: list[str] = field(default_factory=list)
    #: Logged for debugging -- the negative prompt sent to the engine.
    #: Without this, "why did a female figure appear?" cannot be answered
    #: after the fact: the positive prompt and the image are both visible,
    #: but the negative that was (or was not) applied is not.
    negative_prompt: str = ""
    #: `render/cache_key.py::compute_render_cache_key`'s output for this
    #: panel -- the provenance link `RenderArtifact.cache_key`
    #: (`contract.py`) was designed to carry. Empty for manifests written
    #: before Visual Rendering Track Phase 1b/1c wired the real cache
    #: decision to it.
    cache_key: str = ""


def _is_flat(image: object, *, threshold: float = 6.0) -> bool:
    """Whether an image is a near-uniform block of one colour.

    Measured as the mean absolute deviation from the image's own mean
    brightness -- cheap, and it does not care *which* colour, so it catches
    a blank white panel and a blank grey one alike. The threshold is set low
    enough that a legitimately sparse panel (a figure against open sky)
    survives; only genuinely featureless output trips it.
    """
    try:
        from PIL import ImageStat

        stat = ImageStat.Stat(image.convert("L"))  # type: ignore[attr-defined]
        return float(stat.stddev[0]) < threshold
    except Exception:
        return False


def beat_text(spans: list[Span], block_indices: list[int], fallback: str) -> str:
    """The composition cue for one panel: what it should *depict*.

    Narration only. A dialogue block's text is the line being spoken, and a
    spoken line is a terrible thing to hand a diffusion model -- measured on
    RI ch1, where using raw block text made the prompt for block 0
    "Fang Yuan, quietly hand over the Spring Autumn Cicada and I'll give you
    a quick death!", which describes nothing visible. The words are carried
    by the audio track; the picture needs the stage direction.

    **Pools narration across every block in `block_indices`, not just the
    panel's lead.** A single narrative beat routinely spans several
    consecutive blocks that got split apart by ingestion/segmentation, and
    whichever block happens to be the panel's `lead` (an artifact of slot
    assignment, not narrative meaning) used to be the only one whose own
    narration counted -- confirmed on RI ch1 blocks 9-12, one panel led by
    block 9, where "his expression did not change, it was calm" is block
    10's own sentence and was silently invisible to the beat this panel
    was supposedly depicting. The caller is responsible for passing exactly
    this panel's own blocks (`_slot_blocks`, not the wider `_chunk_blocks`
    a chunk-group can span) -- see the call site for why that distinction
    matters for a slot-splitting chunk like RI ch1 blocks 25-28.

    Falls back to the raw block when the whole set has no narration at all
    (a pure dialogue exchange), since some beats have none -- and the cast
    and style clauses still carry that panel.
    """
    wanted = set(block_indices)
    # Sorted by (block_index, start): pooling several blocks means reading
    # order is no longer "whatever order `spans` happens to list them in".
    matches = sorted(
        (
            s
            for s in spans
            if s.block_index in wanted
            and s.span_type
            in (
                SpanType.NARRATION_ACTION,
                SpanType.NARRATION_DESCRIPTION,
            )
            and s.text.strip()
        ),
        key=lambda s: (s.block_index, s.start),
    )
    narration = [s.text.strip() for s in matches]
    return " ".join(narration) if narration else fallback


def present_beat_entities(mentions: list[Mention], blocks: list[int]) -> list[str]:
    """Resolved entities present anywhere in a beat.

    A beat spans several blocks, and the character the moment is about is
    frequently named in one of them rather than all -- looking only at the
    lead block loses the cast for most beats.
    """
    wanted = set(blocks)
    out: list[str] = []
    for mention in mentions:
        if mention.block_index not in wanted:
            continue
        if mention.reference_mode is not ReferenceMode.PRESENT:
            continue
        if mention.target_id and mention.target_id not in out:
            out.append(mention.target_id)
    return out


def addressed_scene_cast(mentions: list[Mention], beat_blocks: list[int], scene_blocks: list[int]) -> list[str]:
    """Entities this beat names in any mode who are PRESENT somewhere in its scene.

    Why: RI ch1 blocks 0-3 are the sect fighters shouting at Fang Yuan; the text only names him (a dialogue reference), the
    narration that places him comes at block 5, so a beat-local PRESENT scan left CAST empty and the 2026-11-16 render drew
    the crowd panels with no Fang Yuan in them. Requiring both conditions keeps the earlier rule that one incidental mention
    must not cast the protagonist in a scene he is not in."""
    in_scene = set(scene_blocks)
    present = {
        m.target_id for m in mentions
        if m.target_id and m.block_index in in_scene and m.reference_mode is ReferenceMode.PRESENT
    }
    in_beat = set(beat_blocks)
    out: list[str] = []
    for m in mentions:
        if m.block_index in in_beat and m.target_id in present and m.target_id not in out:
            out.append(m.target_id)
    return out


def present_beat_entities_with_reveals(
    mentions: list[Mention],
    blocks: list[int],
    *,
    store: Store | None,
    novel_id: str,
    chapter_number: float,
) -> list[str]:
    """`present_beat_entities`, plus anyone the narrator reveals in this beat.

    `persona/runner.py::get_panel_cast` has carried this exact resolution
    since it was added, but only the mechanical fallback path
    (`build_image_prompt`) ever consumed `get_panel_cast`'s output -- the
    LLM-director path builds its cast from `present_beat_entities` alone,
    which has no notion of a reveal at all. A block whose only mention is a
    placeholder ("the stranger") but which the narrator reveals in the same
    block ("this was none other than X") reached every real render with X
    absent from CAST, because the director path never asked. Checked
    per-block, not once for the whole beat, for the same reason
    `get_panel_cast` checks a single `block_index`: a reveal is a specific
    sentence, not a beat-wide fact.
    """
    out = present_beat_entities(mentions, blocks)
    if store is None:
        return out
    from echotales.pipeline.resolve.detect_reveals import reveal_target_for_block

    seen = set(out)
    for block_index in blocks:
        revealed_id = reveal_target_for_block(store, novel_id, chapter_number, block_index)
        if revealed_id is not None and revealed_id not in seen:
            seen.add(revealed_id)
            out.append(revealed_id)
    return out


#: `SceneState.default_severity` -> the condition tag it stands in for when
#: a beat's own local text has nothing to say. Mirrors
#: `render/scene_state.py::_SEVERITY_TIERS`'s vocabulary -- this is the one
#: place that vocabulary gets turned into an actual prompt clause.
_SEVERITY_FLOOR_TAGS: dict[str, str] = {
    "roughed_up": "torn_clothes",
    "wounded": "wounded",
    "gravely_wounded": "blood, wounded",
}


def apply_transient_overrides(
    appearance: dict[str, str], beat_text: str, *, floor_severity: str = ""
) -> dict[str, str]:
    """Check if the beat_text contains transient physical-state signals.

    If present, these override or append to the canon clause's attire/condition.
    `floor_severity` (a `SceneState.default_severity` tag) is the scene-wide
    floor: when this beat's own text has no local override, fall back to it
    instead of silently keeping whatever canon condition was already there --
    `SceneState.default_severity` is read here, never written; the stored
    row is the query-time floor, this call site is the query.
    """
    if not beat_text:
        if floor_severity and floor_severity != "unharmed":
            local_appearance = dict(appearance)
            local_appearance["current_condition"] = _SEVERITY_FLOOR_TAGS.get(
                floor_severity, floor_severity
            )
            return local_appearance
        return appearance

    import re
    local_appearance = dict(appearance)
    text_lower = beat_text.lower()

    # 1. Hair condition: disheveled hair. Recorded into `current_condition`
    # below, not `hair_style` -- hair_style is part of the identity clause,
    # which `character_looks` keeps out of the droppable attire/condition
    # sub-clause on purpose (see its docstring). Overwriting hair_style here
    # inflated the identity clause and made it the one that got dropped
    # under budget pressure -- the opposite of the fix's intent.
    has_disheveled_hair = any(
        w in text_lower
        for w in ("disheveled", "dishevelled", "messy", "tangled", "matted", "unkempt")
    )

    # 2. Attire color/type override: e.g. "deep green robes"
    attire_match = re.search(
        r"\b(deep\s+)?(green|white|black|blue|red|purple|golden|grey|gray|azure)\s+(robes?|hanfu|gown|dress|clothing|garment|clothes)\b",
        text_lower
    )
    if attire_match:
        start, end = attire_match.span()
        local_appearance["typical_attire"] = beat_text[start:end]

    # 3. Clothing damage/torn signal. Recorded as its own tag below rather
    # than mutated into typical_attire ("torn deep green robes"): the
    # controlled tag-vs-narrative experiment (this session) hand-wrote
    # attire and damage as separate tags -- "torn_clothes, deep green
    # robes" -- and that is what actually rendered visible tears and
    # blood, where a single merged prose phrase describing the same
    # content did not.
    has_torn_clothing = any(
        w in text_lower
        for w in ("torn", "shredded", "tattered", "ragged", "ripped", "shreds", "damaged")
    )

    # 4. Body condition (blood / injury / exhaustion), as single Danbooru-
    # style tags -- matching the vocabulary the director's own system
    # prompt is now told to use, so canon-fallback and beat-override
    # conditions read the same way to the image model.
    conditions = []
    if any(
        w in text_lower
        for w in ("blood", "bloodied", "bloody", "bleeding")
    ):
        conditions.append("blood")

    if "wounded" in text_lower or "injured" in text_lower or "wound" in text_lower or "injury" in text_lower:
        conditions.append("wounded")

    if "exhausted" in text_lower or "exhaustion" in text_lower or "tired" in text_lower or "fatigued" in text_lower:
        conditions.append("exhausted")

    # Combine local condition overrides
    local_conds = []
    if has_disheveled_hair:
        local_conds.append("disheveled")
    if has_torn_clothing:
        local_conds.append("torn_clothes")
    if conditions:
        local_conds.extend(conditions)

    if local_conds:
        # If we have local signals, they completely override the canon condition
        local_appearance["current_condition"] = ", ".join(local_conds)
    elif floor_severity and floor_severity != "unharmed":
        # No local override in this beat's own text -- fall back to the
        # scene-wide floor rather than silently keeping whatever canon
        # condition was already present (the gap this parameter closes).
        local_appearance["current_condition"] = _SEVERITY_FLOOR_TAGS.get(
            floor_severity, floor_severity
        )
    elif "current_condition" in local_appearance:
        # Keep the canon condition if there are no local signals and no
        # scene-wide floor either.
        pass

    return local_appearance


def character_looks(
    store: Store,
    entity_id: str,
    *,
    novel_id: str = "",
    chapter: float | None = None,
    crowd: bool = False,
    beat_text: str = "",
    floor_severity: str = "",
    resolver: StateResolver | None = None,
    gen_state: GenerationState | None = None,
) -> tuple[str, str, Path | None, str, str] | None:
    """`(label, appearance clause, reference sheet, gender, condition)` for one entity.

    `condition` (attire + any transient state this beat's narration implies)
    is returned separately from the identity clause on purpose: folding a
    beat's torn/bloodied override into the same string as hair/eyes/build
    produced one oversized part that `fit_to_budget` skipped wholesale --
    the whole identity going with it -- instead of just losing the transient
    detail under token pressure. Keeping it separate lets the two halves
    survive independently; `Direction.to_image_prompt_parts` appends them as
    two list entries for exactly this reason.

    `chapter` selects which *body* to draw, and **must be the fractional
    story position** `persona/split.py::write_epochs` uses for its own body
    boundaries (`chapter + block_index / n_blocks_in_chapter`), not a bare
    chapter number. A body change can land mid-chapter -- RI's Fang Yuan is
    reborn partway through chapter 1 itself -- and a bare integer chapter
    number is indistinguishable from "the very start of the chapter" to
    `persona_at`'s interval lookup, so every panel in that chapter resolved
    to the pre-rebirth body regardless of which half of the chapter it was
    actually depicting. `render_panels` computes this the same way
    `split.py` does; see its call site. None means "their latest body",
    which is the right answer for a cast list and the wrong one for a
    panel -- so panel rendering always passes a real position.

    `resolver`, when given, is the same `StateResolver` instance
    `plan_builder.py::build_render_plan` uses to compute this panel's
    `state_digest` -- passing it makes both the cache key and the rendered
    content provably derived from one `state_of()` call, closing the
    resolver-disagreement risk `contract.py`'s own `resolver` field exists
    to make auditable (Core Pipeline Hardening #8.2). `resolver=None` keeps
    the direct `persona_at` lookup for any caller not yet passing one.

    `gen_state`, when it covers `entity_id`, is the compiled state the persona
    and the position-scoped appearance are read from -- the same object
    `build_render_plan` hashes into the cache key, so the drawn body and the
    key cannot come from two different `state_of()` calls at two different
    positions. Without it (or without this entity in it) the direct
    `resolver`/`persona_at` path below is unchanged.

    Returns None for a non-person entity -- Section 10 item 5's typing again: a
    location resolves like a name but has no face to draw. The clause and
    the sheet are independent: a character can have extracted appearance but
    no generated sheet yet (references not run), which is exactly the
    prompt-only fallback path.
    """
    entity = store.get_self(entity_id)
    if entity is None or not entity.kind.is_person:
        return None

    from echotales.pipeline.persona.attire import resolve_appearance
    from echotales.pipeline.persona.canon import apply_canon
    from echotales.pipeline.persona.reference_gen import (
        _demographics,
        appearance_of,
        build_reference_prompt,
        reference_path_for,
    )
    from echotales.pipeline.persona.split import persona_at

    compiled_appearance: dict[str, str] | None = None
    if gen_state is not None and gen_state.covers([entity_id]):
        persona_id = gen_state.persona_for(entity_id)
        if persona_id is None:
            return None
        compiled_appearance = gen_state.appearance_for(persona_id)
    elif resolver is not None:
        state = resolver.state_of(entity_id, position=chapter)
        if not state.persona_ids:
            return None
        # Concurrent bindings (clones, disguises) are legitimate; take the
        # first, matching `plan_builder.py::build_render_plan`'s identical
        # choice exactly -- this is what keeps the two in agreement.
        persona_id = state.persona_ids[0]
    else:
        persona_id = persona_at(store, entity_id, chapter)
    # Position-scoped: an attribute the text only reveals later (a scar
    # disclosed at chapter 100) must not appear on a chapter 5 panel just
    # because it is now known to be true. `None` (a cast list, not a panel)
    # keeps the old flattened behaviour -- see `appearance_of`.
    appearance = (
        compiled_appearance
        if compiled_appearance is not None
        else appearance_of(store, persona_id, position=chapter, standing_only=False)
    )
    # Canon, then genre defaults -- the same chain `reference_gen` applies.
    # Without it here the panels were running on raw extraction only: Fang
    # Yuan has no extracted hair colour, so the image model invented one and
    # gave the canonically black-haired protagonist white hair.
    if novel_id:
        appearance = apply_canon(
            novel_id, entity.canonical_label, appearance, persona_id
        )
        appearance = resolve_appearance(novel_id, appearance)
    if beat_text or floor_severity:
        appearance = apply_transient_overrides(
            appearance, beat_text, floor_severity=floor_severity
        )
    gender, _age = _demographics(
        store, persona_id, novel_id=novel_id, entity_id=entity_id, position=chapter
    )
    clause = ""
    condition = ""
    if appearance:
        # Attire and transient condition are pulled out of the appearance
        # dict and phrased as their own clause below, rather than through
        # this call -- see the docstring's note on why they must be a
        # separate prompt part, not merged into the identity string.
        identity_appearance = {
            k: v
            for k, v in appearance.items()
            if k not in ("typical_attire", "current_condition")
        }
        # Reuse the reference sheet's own phrasing so the panel prompt and
        # the image conditioning it are describing the same person in the
        # same words; strip the style suffix, which the panel adds itself.
        # Pass the resolved gender and omit the style suffix outright --
        # splitting on a style substring silently stopped working the
        # moment the style text changed, and the omitted gender made the
        # protagonist render as "androgynous person" despite a clean
        # 120/131 male-pronoun verdict.
        # **`detailed=False` for panels, and it is the difference between a
        # panel that shows the scene and one that shows a portrait.** CLIP
        # truncates at 77 tokens, this clause leads the prompt, and the full
        # version spends ~50 of them on one face -- so the scene, the mob and
        # the locale, all of which come *after* it, were silently cut off the
        # end of every panel prompt that had a resolved character in it.
        # Measured on RI ch1: block 0 (long clause) rendered a lone figure on
        # a blank grey background while its prompt asked for a mountain
        # stronghold and encroaching warlords; block 1, whose speaker never
        # resolved and so carried no clause at all, rendered the full misty
        # peaks-and-timber-halls scene from the same run. The short form keeps
        # the identity cues that actually survive at panel scale (hair,
        # attire, gender); the face is carried by the IP-Adapter reference
        # sheet, which is what that conditioning is for.
        clause = build_reference_prompt(
            entity.canonical_label,
            identity_appearance,
            gender=gender,
            age_band=_age,
            with_style=False,
            solo=False,
            detailed=False,
            crowd=crowd,
        )
        attire = appearance.get("typical_attire")
        current = appearance.get("current_condition")
        current_tags = [c.strip() for c in current.split(",") if c.strip()] if current else []
        # **Tag-density, not "wearing <phrase>".** Attire and "torn" used to
        # sit in two separate fragments ("wearing torn deep green robes"
        # plus a standalone "torn_clothes" tag) -- redundant restatement of
        # the same fact, costing tokens tier 1's own hard cap
        # (`Direction.to_image_prompt_parts`) then has to spend on
        # something else. One combined tag ("torn_green_robes") says the
        # same thing for less: dropping "deep" (a modifier the checkpoint
        # does not need) and "wearing" (implied by every other attire tag
        # in this pipeline, e.g. `cast_tags`'s own vocabulary).
        has_torn = "torn_clothes" in current_tags
        condition_parts = []
        if attire:
            attire_words = [w for w in attire.lower().split() if w != "deep"]
            condition_parts.append(
                "_".join((["torn"] if has_torn else []) + attire_words)
            )
            if has_torn:
                current_tags = [c for c in current_tags if c != "torn_clothes"]
        condition_parts.extend(current_tags)
        condition = ", ".join(condition_parts)
    return (
        entity.canonical_label,
        clause,
        reference_path_for(store, persona_id),
        gender,
        condition,
    )


@dataclass(slots=True)
class PanelReport:
    novel_id: str
    panels: int = 0
    chapters: int = 0
    #: The output *image file* already existed on disk -- an idempotent
    #: re-run, not a prompt-cache event. See `prompt_cache_hits` for that.
    skipped_cached: int = 0
    #: The *prompt text* was reused verbatim from `prompt_cache_path`
    #: (phase 1 -> phase 2 decoupling, or a genuinely unchanged beat on a
    #: re-run). Tracked separately from `skipped_cached` because the two
    #: used to be indistinguishable in this summary -- a run could silently
    #: serve a stale cached prompt (see the cache-key fingerprint comment
    #: above) while reporting "reused from cache: 0", since that counter
    #: only ever checked whether the image file existed.
    prompt_cache_hits: int = 0
    skipped_non_story: int = 0
    #: Panels generated this run with at least one reference sheet vs none.
    #: Cached panels count toward neither -- they were not generated now.
    conditioned_panels: int = 0
    prompt_only_panels: int = 0
    #: Blocks whose final prompt was byte-identical to one already generated
    #: this run, and were copied from that file instead of paying for a
    #: second diffusion pass. See `render_panels`'s note on why this is
    #: exact-match only, not similarity-based.
    deduped_panels: int = 0
    #: Panels the worker could not draw (and the dedupe copies of them): they stay in `manifest.jsonl` and
    #: `panel_plan.jsonl` with no file. The CLI render returned 0 over such holes (EVOLUTION 4.181, 4.187).
    failed: int = 0
    engine: str = "stub"

    @property
    def status(self) -> str:
        """`ok`, `partial` (some panels have no picture) or `failed` (none was drawn), as the job runner's PARTIAL."""
        if not self.failed:
            return "ok"
        return "failed" if self.failed >= self.panels else "partial"

    def summary(self) -> str:
        verdict = {
            "ok": "",
            "partial": f"PARTIAL: {self.failed:,} of {self.panels:,} panels were not drawn; the rest are on disk\n",
            "failed": f"FAILED: none of the {self.panels:,} panels was drawn\n",
        }[self.status]
        return (
            f"{verdict}{self.novel_id}: {self.panels:,} panels over {self.chapters} chapters "
            f"({self.engine})\n"
            f"  reused from cache: {self.skipped_cached:,}; "
            f"deduped against another block this run: {self.deduped_panels:,}\n"
            f"  generated with reference conditioning: {self.conditioned_panels:,}; "
            f"prompt-only: {self.prompt_only_panels:,}\n"
            f"  prompt reused from cache: {self.prompt_cache_hits:,}\n"
            f"  skipped (non-story block): {self.skipped_non_story:,}"
        )


def story_position_of(chapter_number: float, block_index: int, chapter_block_count: int) -> float:
    """Where a block sits on the story axis: the chapter number plus its fraction of the whole chapter."""
    return chapter_number + block_index / max(chapter_block_count, 1)


def _speaker_label(span: Span, store: Store) -> str:
    """Who says this line, in words a director can use.

    An anonymous slot is deliberately rendered as "someone" rather than as
    its slot id: the id is a voice-casting handle, and putting
    `ri:anon:1:s0:2` in a prompt would have the image model draw the
    string.
    """
    return _speaker_name(span, store) or "Someone"


def _speaker_name(span: Span, store: Store) -> str:
    """The speaker's canonical label, or "" when the line has no resolved speaker."""
    speaker = span.speaker_self_id or ""
    if not speaker or ":anon:" in speaker:
        return ""
    entity = store.get_self(speaker)
    return entity.canonical_label if entity is not None else ""


def render_panels(
    novel_id: str,
    store: Store,
    *,
    out_dir: str | Path | None = None,
    engine: PanelImageEngine | None = None,
    chapters: list[float] | None = None,
    seed: int = 0,
    width: int = 1024,
    height: int = 1024,
    client: object | None = None,
    max_panels: int = 14,
    block_range: tuple[int, int] | None = None,
    prompt_cache_path: str | Path | None = None,
    #: Version directory for this run, placed *inside* the chapter so a
    #: multi-chapter run keeps each chapter's history browsable and no
    #: run ever overwrites a previous one.
    version: str | None = None,
    #: The image engine whose `quality_prefix` budget must be reserved when
    #: building prompts, even when `engine` (above) is a stub for *this*
    #: call. Phase 1 of a two-phase render (`commands.py`) directs every
    #: beat through a stub engine to avoid GPU cost, but the prompt it
    #: writes to `prompt_cache_path` is reused verbatim by phase 2's real
    #: engine -- reserving against the stub's (nonexistent) `quality_prefix`
    #: reserved nothing, so phase 1's prompts still ran to the full 75-token
    #: budget and phase 2's real prefix silently ate into them anyway.
    #: Defaults to `engine` itself, which is correct for a single-phase run.
    target_engine: PanelImageEngine | None = None,
    #: Whose knowledge the panels depict. `READER` (the default) is the
    #: omniscient-to-the-page view every render before 2026-09-23 produced.
    #: A character id renders the scene *as that character believes it* --
    #: a concealed identity they never witnessed is not drawn under its true
    #: name, because `state_of` will not return it for them. This is
    #: `docs/design/architecture.md`'s headline acceptance test made reachable from the
    #: generation side (EVOLUTION 4.80); it is carried on the shared
    #: `StateResolver` rather than threaded per call, so no `state_of` site
    #: below can silently fall back to READER and reintroduce the spoiler.
    observer_id: str = OBSERVER_READER,
    #: "beat" (a picture per four blocks) or "dense" (a picture per block); see `compute.DENSITY_BLOCKS_PER_PANEL`.
    density: str = "beat",
    #: `bw` draws black-and-white manga panels (the compiler's manga mode: ink lead, mono light grade, greyscale worker pass);
    #: `colour` forces colour; None follows `render.look` / `render.panel_mode` (colour by default). EVOLUTION 4.187.
    look: str | None = None,
) -> PanelReport:
    """Render one cached panel image per story-bearing block.

    `engine=None` uses the stub, matching `voice/runner.py::render_novel`'s
    default -- a manifest without a GPU is how a run gets reviewed before
    spending render time on it.

    **`prompt_cache_path`, when given, decouples direction from image
    generation.** Every beat's final prompt (LLM-directed or mechanically
    assembled) is written to this JSON file keyed by `"{chapter:g}:
    {block_index}"`; on a later call with the same path, a beat whose key is
    already cached skips the director call (and the mechanical fallback)
    entirely and reuses the cached prompt. This is what lets a "direction
    first" run (`client` set, a cheap/no-GPU image engine such as `stub`)
    populate the cache with every beat's LLM-authored prompt using a
    gateway/API backend that doesn't touch the local GPU, followed by a
    separate "image" run (`client=None`, the real local diffusion engine)
    that generates every image from the cache with zero further LLM calls
    -- avoiding the VRAM conflict a resident ollama model and a local
    diffusion pipeline have in the same process (`docs/EVOLUTION.md` section 9).
    Config: `render_direction_first` in `config.json`/`Settings`;
    `commands.py::cmd_render` is what actually runs the two passes.

    **`block_range` restricts every requested chapter to `[lo, hi]`
    inclusive, for testing.** Panel generation costs 40-70s/image on this
    hardware and its cost is set by `max_panels`, not by chapter length --
    a short chapter is exactly as expensive to render as a long one, since
    both get merged down to the same panel count. `max_panels` alone already
    controls that count; `block_range` is for the different, real need of
    iterating on a *specific* portion of a chapter (the opening, a
    confrontation) rather than a sample scattered across the whole thing,
    without having to first classify where one "scene" starts and ends --
    a block range is cheap to pick by eye and good enough for tuning.

    **Deduplicates on the exact prompt string, across the whole run.** Two
    blocks with identical cast, environment, framing and (after truncation)
    beat text produce a byte-identical prompt -- and with one fixed `seed`
    per run, a byte-identical prompt is a byte-identical image, so a second
    diffusion pass for it is pure GPU time spent to reproduce a file already
    on disk. Deliberately exact-match only, not similarity-based: two
    *different* prompts might describe a similar-looking panel, but judging
    "similar enough to reuse" is a real editorial call this function has no
    basis to make silently, and a wrong merge would show the wrong picture
    under a caption that doesn't match it. `image_path.exists()` (below)
    already covers the cross-run case; this covers the within-run one.
    """
    import hashlib
    import shutil

    engine = engine or get_engine("stub")
    from echotales.pipeline.config import LOOKS, look_error
    from echotales.pipeline.config import get_settings as _settings_now

    if (bad_look := look_error(look)) is not None:
        raise ValueError(bad_look)
    _panel_mode = LOOKS[look] if look else _settings_now().render_panel_mode
    # **Reserve the engine's own quality-prefix cost up front.** NoobAI/
    # Illustrious engines prepend a `quality_prefix` ahead of everything at
    # generation time (`IllustriousEngine.generate`), inside a *second*,
    # uncoordinated `fit_to_budget` call this function has no visibility
    # into. Without reserving room for it here, every priority decision
    # this function makes (identity before condition, condition before
    # mood, ...) is silently overruled by that second pass, which just
    # keeps whatever survives after 47 tokens (NoobAI's prefix) are spent
    # first. Measured: two RI ch1 panels differing only in a trailing mood
    # tag rendered byte-identical images, because that second pass pushed
    # both prompts' only point of difference past its own cutoff. Reserving
    # the cost here means *this* function's ordering is what actually
    # survives, and the engine-level fit becomes a no-op in the normal case.
    _budget_engine = target_engine if target_engine is not None else engine
    _reserved_tokens = count_tokens(getattr(_budget_engine, "quality_prefix", "") or "")
    _prompt_limit = max(_USABLE_TOKENS - _reserved_tokens, 1)
    # No novel level here: `paths.novel_root` already scopes the output
    # root to this novel (`data/novels/RI/panels`), so repeating the id below it
    # only buried the chapters one directory deeper.
    out_dir = Path(out_dir) if out_dir is not None else paths.asset_dir(novel_id, "panels")
    report = PanelReport(novel_id=novel_id, engine=engine.name)
    _render_t0 = time.time()
    _image_stats: list[dict[str, Any]] = []
    _image_wall_s = 0.0
    from echotales.pipeline.compute import DENSITY_BLOCKS_PER_PANEL, density_error

    if (bad_density := density_error(density)) is not None:
        raise ValueError(bad_density)
    blocks_per_panel = DENSITY_BLOCKS_PER_PANEL[density]
    # The style tables are looked up by novel id alone; register this project's genre (stored, tuned or detected)
    # first, or an unlisted novel falls through to the neutral profile instead of its own (persona/genre.py).
    from echotales.pipeline.persona.genre import desk_objects, use_store_genre

    use_store_genre(store, novel_id)
    generated_by_digest: dict[str, Path] = {}
    # **Real cache identity, Visual Rendering Track Phase 1b/1c.** Keyed
    # per output directory (a versioned `chapter_dir`, never shared across
    # versions -- `out_dir`/`version` already isolate one run's directory
    # from another's, and a cache key crossing that boundary would silently
    # defeat the "every version gets its own directory" convention). One
    # shared `StateResolver` avoids repeating its voided-timeline pre-pass
    # once per panel.
    cache_indexes: dict[Path, dict[str, str]] = {}
    # Core Pipeline Hardening #15/provenance: `RenderArtifact` (contract.py)
    # was fully typed but never instantiated -- provenance existed only as
    # a `cache_key` string plus manifest fields, recoverable only by
    # recomputing the hash. One entry per panel (cached, deduped, or freshly
    # generated -- all three are real provenance, not just the generate
    # branch), written to `render_artifact.jsonl` alongside `manifest.jsonl`
    # so seed/checkpoint/persona-id/plan_digest are independently queryable.
    render_artifacts: list[RenderArtifact] = []
    _state_resolver = StateResolver(store, novel_id, default_observer=observer_id)

    prompt_cache: dict[str, CachedPrompt] = {}
    cache_path = Path(prompt_cache_path) if prompt_cache_path is not None else None
    if cache_path is not None and cache_path.exists():
        prompt_cache = load_prompt_cache(cache_path)
    # Each version dir's `panel_plan.jsonl` is truncated by this run's first row
    # and appended to after, so a rerun into the same dir cannot double its rows.
    _plan_started: set[Path] = set()
    _rendered_chapters: set[float] = set()

    # **Cache keys carry a DB fingerprint so a promoted/changed database
    # can never silently serve a stale prompt.** Measured directly: after
    # promoting a more-complete `reverend-insanity.db` (real persona/
    # attribute data, corrected entity `kind` classification) over a
    # stale one, a same-numbered version's leftover `prompt_cache_vN.json`
    # -- from an earlier, aborted run against the *old* DB -- still had
    # entries for the same `chapter:lead:beat_digest` keys, because that
    # key is a hash of beat *text* only and beat text does not change
    # when the DB's entity typing does. The stale entries served verbatim
    # ("Qing Mao Mountain" and a since-renamed "Daoist Gu" entity, both
    # cast as if they were people) with zero indication in this run's own
    # stats, because `skipped_cached` below only checks whether the
    # *image file* exists, never whether the *prompt text* came from an
    # old cache hit. Mixing the DB's mtime+size into the key means an old
    # entry simply cannot match a new key format after the DB changes --
    # it falls out of use the same way a changed beat already does,
    # rather than needing an explicit invalidation step someone has to
    # remember to run.
    _db_fingerprint = ""
    if store.path != ":memory:":
        try:
            _st = Path(store.path).stat()
            _db_fingerprint = hashlib.sha256(
                f"{_st.st_mtime_ns}:{_st.st_size}".encode()
            ).hexdigest()[:8]
        except OSError:
            pass

    manifest: list[PanelImage] = []
    wanted = chapters if chapters is not None else store.chapter_numbers(novel_id)

    # **Built from the whole volume, not from the chapters being rendered.**
    # A word's sense is a property of the book; deriving "demon means a man
    # here" from a two-chapter slice would give a thinner answer for the
    # same panels. Reveals stay contained because the lexicon only ever
    # says what a *word* denotes -- never who anyone turns out to be.
    _lexicon = build_lexicon(store, novel_id)
    _lexicon_note = _lexicon.director_note()
    _lexicon_negatives = (
        f", {_lexicon.negative_terms()}" if _lexicon.negative_terms() else ""
    )
    if _lexicon.people_called:
        log.info(
            "world lexicon: %s",
            ", ".join(
                f"{w}={labels[0]}" for w, labels in sorted(_lexicon.people_called.items())
            ),
        )

    for chapter_number in wanted:
        chapter: Chapter | None = store.get_chapter(novel_id, chapter_number)
        if chapter is None:
            continue
        report.chapters += 1
        _rendered_chapters.add(chapter_number)
        # Panel number within the chapter, in play order. Reset per chapter
        # so a filename is meaningful without knowing the whole run.
        _panel_seq = 0
        pending_batch: list[tuple[PanelImageRequest, list[tuple[str, str]]]] = []
        #: What the vision check should find in each queued panel, by image path (`keyframes/qa.py`).
        pending_expect: dict[Path, object] = {}
        pending_copies: list[tuple[Path, Path]] = []

        mentions = store.get_mentions(novel_id, chapter_number)
        segments = store.get_segments(novel_id, chapter_number)
        spans = store.get_spans(novel_id, chapter_number)

        # The story position of a block is its place in the WHOLE chapter; a `block_range` slice must not change it. A sliced
        # block count put block 29 of 92 at 29/31 and drew RI ch1's self-detonation as the reborn 15-year-old (body 2 starts at
        # block 82), only ever when previewing a range.
        _chapter_block_count = len(chapter.blocks)
        if block_range is not None:
            lo, hi = block_range
            chapter = chapter.model_copy(
                update={"blocks": [b for b in chapter.blocks if lo <= b.index <= hi]}
            )
            mentions = [m for m in mentions if lo <= m.block_index <= hi]
            spans = [s for s in spans if lo <= s.block_index <= hi]

        # One (or a few) unique images per *scene*, not per block or per
        # beat. See `render/scenes.py`: a scene is a contiguous stretch
        # sharing cast, place and timeline, and its length in blocks sets
        # a hard image budget (1/2/3) rather than one image per drawable
        # moment -- a 15-block conversation in one courtyard needs 1-3
        # pictures held across it with Ken Burns, not 15 near-duplicates.
        by_index = {b.index: b for b in chapter.blocks}
        scenes = group_scenes(novel_id, chapter, mentions, segments, spans)
        by_block_spans: dict[int, list[Span]] = {}
        for span in spans:
            by_block_spans.setdefault(span.block_index, []).append(span)

        _chapter_locale = (
            scene_locale(
                novel_id,
                " ".join(sp.text for sp in spans if sp.span_type is not SpanType.DIALOGUE),
                strict=True,
            )
            if setting_first(novel_id)
            else ""
        )
        _last_panel_direction = None
        #: Shot sizes of the panels already directed, newest last, shown to the director so it varies the shot itself
        #: (a flipped `shot` field would no longer match the camera its paragraph describes).
        _recent_shots: list[str] = []
        #: Framing decided from each passage (`render/framing.py`); rebuilt from the same inputs by both phases.
        _framing_state = FramingState()
        _prev_panel_set = ""
        _carried_locales = carry_locales([
            scene_locale(novel_id, " ".join(by_index[b].text for b in sc.blocks if b in by_index), strict=True)
            for sc in scenes
        ])
        _prev_staging_text = ""
        # The last scene's carry-forward cast (below), kept so a scene of the same segment that names nobody can start from it.
        _prev_scene_cast: tuple[Any, ...] | None = None
        _prev_scene_segment = ""
        for _scene_i, scene in enumerate(scenes[:max_panels]):
            story_scene_blocks = [
                b for b in scene.blocks
                if (blk := by_index.get(b)) is not None
                and blk.text.strip()
                # A scene-break block ("......") has nothing to depict, and
                # the director invents a whole scene when handed one --
                # RI ch1 block 4 is a bare ellipsis and became "Fang Yuan
                # stands at the edge of a stone courtyard, gazing up at
                # mist-covered peaks", none of which is in the novel.
                and any(ch.isalnum() for ch in blk.text)
                and blk.block_type.is_story_content
            ]
            if not story_scene_blocks:
                report.skipped_non_story += len(scene.blocks)
                continue

            # Where and when the whole scene is set, found once from its own text and shown to the director with every
            # beat: it used to see only the beat's passage, so one bedroom scene was drawn as grass, a study and a
            # mirror (`direction.scene_setting_note`; 2026-10-18 LotM render review).
            from echotales.pipeline.render.direction import scene_setting_note

            _scene_setting = scene_setting_note([
                span.text
                for b in scene.blocks
                for span in by_block_spans.get(b, [])
                if span.span_type is not SpanType.DIALOGUE
            ])

            # **Carry-forward state for the empty-cast fallback, below.**
            # Reset per scene: a scene boundary is a place/cast/timeline
            # change (`render/scenes.py`), so a cast from the previous scene
            # has no business surviving into this one. Populated the first
            # time a beat's own PRESENT-mode pass finds someone, then reused
            # by any later beat in this scene whose own pass comes up empty.
            #
            # A scene whose segment continues the previous scene's starts from that scene's cast instead of from nobody:
            # the scene splitter cuts on cue words, so RI ch1's one cliff fight is six scenes, and the beats "Looking at the
            # setting sun, he lightly laughed" (block 26) and "The spring rain quietly rained down" (block 31) name no
            # one. With no cast they drew an unnamed figure in whatever clothes the model liked (a purple robe, a white
            # robe) beside panels of the same man in torn green (M1.5 render, EVOLUTION 4.169). The body-transition check
            # at the reuse site still re-resolves a carried person whose body changed.
            _carry_in = _prev_scene_cast if (_prev_scene_cast and scene.segment_id and scene.segment_id == _prev_scene_segment) else None
            _scene_last_present: dict[str, str] = dict(_carry_in[0]) if _carry_in else {}
            _scene_last_present_genders: list[str] = list(_carry_in[1]) if _carry_in else []
            _scene_last_present_refs: list[Path] = list(_carry_in[2]) if _carry_in else []
            _scene_last_present_conditioned: list[str] = list(_carry_in[3]) if _carry_in else []
            _scene_last_present_conditions: dict[str, str] = dict(_carry_in[4]) if _carry_in else {}
            # **Which body each carried-forward entity was resolved from.**
            # `entity_id -> persona_id`, captured at the same moment as the
            # appearance strings above. A carried string is only honest for
            # as long as the entity is still in that body -- a scene can
            # span a body transition (RI ch1 blocks 80->84, Fang Yuan's
            # rebirth into his child body) and a beat whose own PRESENT scan
            # comes up empty used to reuse whatever was cached with no check
            # at all, so blocks 84-85 rendered in body1's adult green robes
            # from block 80/81 while `character_looks` called fresh at 84
            # already correctly returns body2's `white_robes`. See the
            # invalidation check at the carry-forward reuse site below.
            _scene_last_present_bodies: dict[str, str] = dict(_carry_in[5]) if _carry_in else {}
            _scene_last_present_entity_labels: dict[str, str] = dict(_carry_in[6]) if _carry_in else {}
            _scene_last_present_entity_genders: dict[str, str] = dict(_carry_in[7]) if _carry_in else {}

            budget = scene.image_budget
            # Which slot (0=establishing, 1=close-up, 2=wide/secondary)
            # each block in this scene draws its picture from. Budget 1:
            # everything shares the one image. Budget 2: narration blocks
            # get the establishing image, dialogue-bearing blocks get the
            # close-up -- the spec's own "alternate on dialogue exchanges"
            # rule. Budget 3: non-dialogue still anchors on establishing;
            # dialogue blocks alternate between close-up and wide/
            # secondary by position, so a scene with several speakers
            # doesn't hold on only one of them for its entire length.
            slot_for_block: dict[int, int] = {}
            for i, b in enumerate(story_scene_blocks):
                has_dialogue = any(
                    s.span_type in (SpanType.DIALOGUE, SpanType.INNER_MONOLOGUE)
                    for s in by_block_spans.get(b, [])
                )
                if budget == 1:
                    base = 0
                elif budget == 2:
                    base = 1 if has_dialogue else 0
                else:
                    base = 0 if not has_dialogue else (1 if i % 2 == 0 else 2)
                # **A scene is not a shot, and this is where relevance was
                # being lost.** Slots were assigned by content type only, so
                # a scene of any length produced at most three images, each
                # anchored to the first block that claimed its slot.
                # Measured on RI ch1: 22 panels for 92 blocks, with two
                # panels covering 12 and 16 consecutive blocks -- sixteen
                # blocks of narration read aloud over one picture of the
                # scene's opening moment. The picture was not wrong about
                # the scene; it was answering a question the audio had
                # stopped asking twelve blocks earlier.
                #
                # Chunking keeps everything scene grouping bought (one
                # locale, one cast, continuity) and restores beat-level
                # granularity: each run of blocks gets its own slot, hence
                # its own director call, drawn from its own prose.
                chunk = i // blocks_per_panel
                slot_for_block[b] = chunk * _SLOTS_PER_CHUNK + base

            # Only slots a block actually maps to get generated -- an
            # all-narration long scene never needs its close-up/wide
            # slots just because the budget allows them.
            needed_slots = sorted(set(slot_for_block.values()))
            slot_lead: dict[int, int] = {}
            for b in story_scene_blocks:
                slot_lead.setdefault(slot_for_block[b], b)

            # **One locale per scene, resolved from the whole scene's text.**
            # `scene_locale` rotates through the novel's locales by block
            # index when no cue matches -- a deliberate choice from when
            # panels were generated per block, and actively wrong now that
            # they are generated per scene: consecutive slots of one
            # continuous scene came back as a cave, then a courtyard, then a
            # bamboo grove, by sheer block-index arithmetic. Measured on RI
            # ch1's opening siege, which rendered as five unrelated places.
            # Resolving once from the joined scene text also stops a single
            # stray word deciding the whole location -- block 18's *poem*
            # ("night is like...") flipped that panel to a moonlit forest
            # while its own prose said "looking at the setting sun".
            _scene_narration = " ".join(
                sp.text.strip()
                for sp in spans
                if sp.block_index in set(story_scene_blocks)
                and sp.span_type
                in (SpanType.NARRATION_ACTION, SpanType.NARRATION_DESCRIPTION)
                and sp.text.strip()
            )
            _scene_text = " ".join(
                by_index[b].text for b in story_scene_blocks if b in by_index
            )
            # What this scene's own text says about each character's clothes and condition, asked once per character by the
            # director pass (`client` set) and stored, so the image pass (`client=None`) reads the same words
            # (`persona/identity_lock.py`).
            from echotales.pipeline.persona.identity_lock import SceneContext

            _scene_ctx = SceneContext(
                key=f"{chapter_number:g}:{scene.blocks[0]}", text=_scene_text, client=client, novel_id=novel_id
            )
            # Moved above locale resolution so `SceneState` derivation can
            # see the mob signal in the same pass -- a reordering, not new
            # logic (`_scene_mobs` used to be computed just below, right
            # before `_crowd_slot`'s allocation).
            _scene_mobs = detect_mobs(_scene_text, scene.blocks[0])

            # **`SceneState`: one persisted location/crowd-mood/severity
            # floor per scene, not three locally-recomputed answers.** See
            # `render/scene_state.py` -- `location` is the same
            # `scene_locale` call this line always made (HANDOFF Section 4.48
            # root cause 3's own fix: lock it once per `ActiveScene` span),
            # `crowd_mood` is the same gate `_crowd_slot`'s allocation below
            # already uses, and `default_severity` (2.4) is new. Storing it
            # is what lets a second consumer (the crowd/layout contradiction
            # check in `direction.py`, or a future voice/TTS scene-mood
            # signal) read the same answer instead of silently re-deriving a
            # possibly-different one.
            _scene_state = get_or_derive_scene_state(
                store,
                novel_id,
                scene,
                _scene_text,
                _scene_narration,
                _scene_mobs,
                len(story_scene_blocks),
                DiscoursePosition(chapter=int(chapter_number), offset=scene.blocks[0]),
                chapter_number=chapter_number,
            )
            scene_locale_text = _scene_state.location
            _location_source = "scene"
            #: One staging sheet per scene (`render/staging.py`), filled by the first directed panel of the scene and
            #: repeated verbatim on every later one so set, light and blocking cannot drift between panels.
            _staging_text: str | None = None
            # **Unstated is not a different place.** For a scene with no place cue of its own, `scene_locale` rotates
            # through the book's locales by block number, so one bedroom scene was drawn in a study, on a street and on
            # a moor (LotM render review, 2026-10-18). These books inherit the chapter's own most-cued place instead,
            # and invent none when the chapter has none either.
            if setting_first(novel_id) and not scene_locale(novel_id, _scene_text, strict=True):
                scene_locale_text = _chapter_locale
                _location_source = "chapter"
            elif not setting_first(novel_id) and _carried_locales[_scene_i] and not scene_locale(
                novel_id, _scene_text, strict=True
            ):
                scene_locale_text = _carried_locales[_scene_i]
                _location_source = "carried"

            # **The crowd gets its own cut, not a corner of the hero's
            # panel.** Four rounds of prompt work could not put a crowd in
            # frame beside a named character on this checkpoint -- and the
            # same checkpoint renders a dense crowd readily when the prompt
            # names nobody. So a scene with a mob earns one extra panel that
            # is *only* the mob: no character clause, no reference sheet,
            # nothing for the model to collapse onto a single figure. This
            # is also what the source medium does with this beat -- cut to
            # the faces reacting, then back -- so it is the honest structure
            # rather than a workaround for a model limit, though it is both.
            # Whose people these are. A role word without a faction is a
            # continuity hazard in a novel that runs "the elders" past four
            # clans in one volume -- see `render/factions.py`.
            _scene_faction = scene_faction(_scene_text)
            _crowd_slot = None
            if _scene_mobs and len(story_scene_blocks) > 1:
                _crowd_slot = 3
                # It belongs on a line somebody in the crowd speaks, which
                # is the moment a reader would be looking at them.
                _dialogue_blocks = [
                    b
                    for b in story_scene_blocks
                    if any(
                        sp.span_type in (SpanType.DIALOGUE,)
                        for sp in by_block_spans.get(b, [])
                    )
                ]
                if _dialogue_blocks:
                    # In the chunk that block belongs to, so the crowd cut
                    # lands next to the lines it illustrates rather than at
                    # the top of a scene it may be far into.
                    _crowd_block = _dialogue_blocks[0]
                    _crowd_chunk = (
                        story_scene_blocks.index(_crowd_block) // blocks_per_panel
                    )
                    _crowd_slot = _crowd_chunk * _SLOTS_PER_CHUNK + 3
                    slot_for_block[_crowd_block] = _crowd_slot
                    slot_lead[_crowd_slot] = _crowd_block
                    needed_slots = sorted(set(slot_for_block.values()))
                else:
                    _crowd_slot = None

            slot_images: dict[int, PanelImage] = {}
            _scene_panel_n = 0
            for slot in needed_slots:
                lead = slot_lead[slot]
                block = by_index[lead]
                is_crowd_cut = slot == _crowd_slot
                style = (STYLE_ESTABLISHING, STYLE_CLOSEUP, STYLE_SCENE, STYLE_SCENE)[
                    slot % _SLOTS_PER_CHUNK
                ]
                closeup = style is STYLE_CLOSEUP

                # **What this panel's own blocks say, not the scene's.**
                # `cast.background_mobs` is resolved over the whole scene,
                # which was harmless when a scene produced one image and is
                # wrong now that it produces several: RI ch1's opening scene
                # mentions a besieging crowd in its first blocks, so *every*
                # chunk of it -- including a dying man's private last
                # thoughts -- inherited "many people present", lost its
                # character sheet as a crowd wide, and picked up the
                # one-vs-many composition reference. That is the "random
                # crowds": the same crowd, asserted everywhere.
                _chunk_blocks = sorted(
                    b
                    for b, sl in slot_for_block.items()
                    if sl // _SLOTS_PER_CHUNK == slot // _SLOTS_PER_CHUNK
                )
                _chunk_text = " ".join(
                    by_index[b].text for b in _chunk_blocks if b in by_index
                )
                _chunk_mobs = detect_mobs(_chunk_text, lead)
                # **This panel's own blocks, not the wider chunk-group.**
                # `_chunk_blocks` above spans every slot sharing this
                # chunk's 4-block group -- right for mob/form detection,
                # which benefits from a wider look, but wrong for
                # narration/dialogue extraction: a chunk of blocks 25-28
                # actually splits into two *separate* panels (25/27
                # dialogue-alternating to one slot, 26/28 to another --
                # `has_dialogue` position parity, see `slot_for_block`
                # above), and pooling `_chunk_blocks` for beat text would
                # hand both panels the same narration/dialogue regardless
                # of which one a sentence actually belongs to. Confirmed:
                # `slot_for_block` gives {25:5, 27:5} and {26:6, 28:6} --
                # two slots, not one. `_slot_blocks` is exactly the blocks
                # assigned to *this* slot.
                _slot_blocks = sorted(b for b, sl in slot_for_block.items() if sl == slot)
                # A transformation is a property of this passage, not of the
                # character -- see `persona/forms.py` on why it is an
                # overlay and why reverting needs no detection.
                _form = detect_form(_chunk_text)

                chapter_dir = out_dir / f"ch{chapter_number:g}"
                if version:
                    chapter_dir = chapter_dir / version
                # **The crowd cut needs its own file.** `slot_lead` is
                # built before the crowd slot is assigned, so the crowd's
                # lead block is usually already some other slot's lead too --
                # both then resolve to the same block{n}.png, the normal
                # panel writes it first, and the crowd panel is silently
                # dropped by the `image_path.exists()` cache check. Cost
                # three rounds of "the crowd cut fires but never appears".
                # **Numbered in the order they play, block kept for tracing.**
                # Naming by lead block alone put `block0047.png` after
                # `block0048.png` in a directory listing and gave three
                # panels of one scene numbers 21, 26 and 47 -- readable only
                # if you already knew how slots were assigned. `p003_b0026`
                # sorts as it plays and still says which block it came from.
                _panel_seq += 1
                stem = f"p{_panel_seq:03d}_b{lead:04d}"
                image_path = chapter_dir / (
                    f"{stem}_crowd.png" if is_crowd_cut else f"{stem}.png"
                )

                if chapter_dir not in cache_indexes:
                    _idx_path = chapter_dir / "cache_index.json"
                    if _idx_path.exists():
                        try:
                            cache_indexes[chapter_dir] = json.loads(
                                _idx_path.read_text(encoding="utf-8")
                            )
                        except json.JSONDecodeError:
                            cache_indexes[chapter_dir] = {}
                    else:
                        # **No recorded key means no provenance, not "assume
                        # it's fine".** A directory with images on disk but
                        # no `cache_index.json` predates Phase 1b/1c wiring
                        # -- there is no way to know what config produced
                        # those files, so every panel in it is honestly a
                        # miss (regenerate, and start recording keys from
                        # here on) rather than a silent, unproven hit. This
                        # is the same principle the old `image_path.exists()`
                        # check violated.
                        cache_indexes[chapter_dir] = {}
                cache_index = cache_indexes[chapter_dir]

                cast = get_panel_cast(
                    novel_id,
                    chapter,
                    lead,
                    mentions=mentions,
                    segments=segments,
                    spans=spans,
                    store=store,
                    # **Scoped to this panel's own blocks.** Scene-wide was
                    # right when a scene produced one image and is a
                    # hallucination source now that it produces several: the
                    # protagonist is present somewhere in almost every
                    # scene, so a chunk of clan elders gossiping about a
                    # third party was handed Fang Yuan as cast and the
                    # director wrote "Fang Yuan stands in a stone courtyard,
                    # his gaze distant as he contemplates the future of the
                    # Bai clan" for a passage he does not appear in.
                    block_window=(min(_chunk_blocks), max(_chunk_blocks)),
                )

                references: list[Path] = []
                conditioned: list[str] = []
                appearances: dict[str, str] = {}
                conditions: dict[str, str] = {}
                genders: list[str] = []
                # Same fractional-position convention as
                # `persona/split.py::write_epochs`'s own boundaries --
                # required, not cosmetic: see `character_looks`'s
                # docstring for the mid-chapter body-selection bug this
                # fixes.
                story_position = story_position_of(chapter_number, lead, _chapter_block_count)
                from echotales.pipeline.persona.split import persona_at

                _beat_bodies: dict[str, str] = {}
                _beat_entity_labels: dict[str, str] = {}
                _beat_entity_genders: dict[str, str] = {}
                _present_entities = list(
                    present_beat_entities_with_reveals(
                        mentions,
                        _chunk_blocks,
                        store=store,
                        novel_id=novel_id,
                        chapter_number=chapter_number,
                    )
                )
                # **The person who speaks a line is in the frame, first.** The cast above is PRESENT mentions only, and a speaker is
                # not a mention: P&P ch1 drew Mr. Bennet for "My dear Mr. Bennet" (said by his wife) and Mrs. Bennet in 6 of 32
                # panels, because the husband was the one PRESENT mention and every later beat carried him forward. The graph holds
                # the speaker of every line; the listener stays (a fresh PRESENT cast, else the scene's carried one).
                _slot_speakers = speaker_ids(
                    spans, _slot_blocks, lead=lead,
                    label_of=lambda sp: (
                        _speaker_name(sp, store) if (_e := store.get_self(sp.speaker_self_id or "")) is not None and _e.kind.is_person else ""
                    ),
                )
                if _slot_speakers:
                    _present_entities = _slot_speakers + [
                        e for e in (_present_entities or list(_scene_last_present_bodies)) if e not in _slot_speakers
                    ]
                if not _present_entities and not _scene_last_present:
                    # The first scene of RI ch1 is the enemies' shouting (blocks 0-4); Fang Yuan is first PRESENT at block 5, in the
                    # scene after it, so a scene-bounded scan left the ultimatum panels without him. Look 12 blocks ahead.
                    _present_entities = addressed_scene_cast(
                        mentions, _chunk_blocks, list(range(scene.blocks[0], scene.blocks[-1] + 13))
                    )
                # One compile per beat, at the fractional in-chapter position:
                # the persona and appearance the prompt is built from below
                # are read out of it, and the plan's cache-key digest is
                # computed from the same object (`build_render_plan(gen_state=)`).
                _beat_state = compile_render_state(
                    store,
                    novel_id,
                    _present_entities,
                    position=story_position,
                    observer_id=observer_id,
                    resolver=_state_resolver,
                )
                for entity_id in _present_entities:
                    looks = character_looks(
                        store,
                        entity_id,
                        novel_id=novel_id,
                        chapter=story_position,
                        crowd=bool(_chunk_mobs),
                        beat_text=_chunk_text,
                        floor_severity=_scene_state.default_severity,
                        resolver=_state_resolver,
                        gen_state=_beat_state,
                    )
                    if looks is None:
                        continue
                    label, clause, sheet, gender, condition = looks
                    genders.append(gender)
                    if clause or _form.active:
                        appearances[label] = _form.apply_to(clause)
                    if condition:
                        conditions[label] = condition
                    # A hand-picked portrait beats the generated sheet when
                    # one exists: the sheets are themselves diffusion output
                    # and inherit the same drift they are supposed to
                    # prevent (Fang Yuan kept coming back bulked and
                    # bright-eyed), while the curated image is ground truth.
                    sheet = (
                        curated_character_reference(
                            label, chapter=story_position,
                            root=paths.asset_dir(novel_id, "scene-references"),
                        )
                        or sheet
                    )
                    if sheet is not None:
                        references.append(sheet)
                        conditioned.append(label)
                    # Which body this label was actually drawn from, so a
                    # later empty beat in this scene can tell whether it is
                    # still honest to reuse it -- see the invalidation check
                    # below.
                    _beat_bodies[entity_id] = persona_at(store, entity_id, story_position)
                    _beat_entity_labels[entity_id] = label
                    _beat_entity_genders[entity_id] = gender

                if appearances or _beat_entity_labels:
                    # A real PRESENT cast for this beat -- becomes what the
                    # next empty beat in this scene (if any) carries forward.
                    _scene_last_present = dict(appearances)
                    _scene_last_present_genders = list(genders)
                    _scene_last_present_refs = list(references)
                    _scene_last_present_conditioned = list(conditioned)
                    _scene_last_present_conditions = dict(conditions)
                    _scene_last_present_bodies = dict(_beat_bodies)
                    _scene_last_present_entity_labels = dict(_beat_entity_labels)
                    _scene_last_present_entity_genders = dict(_beat_entity_genders)
                elif _scene_last_present:
                    # The PRESENT-only pass produced no cast for this beat,
                    # but an earlier beat in this same scene had one -- carry
                    # it forward rather than reaching past it. This used to
                    # fall back to *any* mention (dialogue/narrator reference)
                    # in the beat's own blocks, which is why Fang Yuan -- the
                    # protagonist, referenced constantly in dialogue even in
                    # scenes he is not physically in -- ended up cast in
                    # nearly every panel: a beat only needed one incidental
                    # mention of him to pull him in. A scene's cast does not
                    # actually change every few blocks; the immediately
                    # preceding in-scene beat's real presence is the honest
                    # answer for "who's still here", not a fresh scan for any
                    # name that happens to appear in this beat's own text.
                    appearances = dict(_scene_last_present)
                    genders = list(_scene_last_present_genders)
                    references = list(_scene_last_present_refs)
                    conditioned = list(_scene_last_present_conditioned)
                    conditions = dict(_scene_last_present_conditions)

                    # **But not across a body transition.** A carried
                    # appearance string is only honest for as long as the
                    # entity is still in the body it was resolved from; a
                    # scene can span a `persona_at` boundary (RI ch1 blocks
                    # 80->84, Fang Yuan's rebirth) and nothing above re-checks
                    # that, so a beat whose own mention scan comes up empty
                    # was silently redrawn in the *previous* body's
                    # clothes/build. Re-resolve, fresh, any entity whose
                    # active body at this beat's position has moved on from
                    # the one the cached string was drawn from -- even
                    # though the local PRESENT scan found nobody, that is
                    # what makes this different from "nobody's here at all".
                    _any_stale = False
                    for entity_id, cached_body in list(_scene_last_present_bodies.items()):
                        current_body = persona_at(store, entity_id, story_position)
                        if current_body == cached_body:
                            continue
                        _any_stale = True
                        stale_label = _scene_last_present_entity_labels.get(entity_id)
                        if stale_label is not None:
                            appearances.pop(stale_label, None)
                            conditions.pop(stale_label, None)
                            if stale_label in conditioned:
                                idx = conditioned.index(stale_label)
                                conditioned.pop(idx)
                                if idx < len(references):
                                    references.pop(idx)
                        _scene_last_present_entity_genders.pop(entity_id, None)
                        fresh = character_looks(
                            store,
                            entity_id,
                            novel_id=novel_id,
                            chapter=story_position,
                            crowd=bool(_chunk_mobs),
                            beat_text=_chunk_text,
                            floor_severity=_scene_state.default_severity,
                            resolver=_state_resolver,
                            gen_state=compile_render_state(
                                store,
                                novel_id,
                                [entity_id],
                                position=story_position,
                                observer_id=observer_id,
                                resolver=_state_resolver,
                            ),
                        )
                        if fresh is None:
                            _scene_last_present_bodies.pop(entity_id, None)
                            _scene_last_present_entity_labels.pop(entity_id, None)
                            continue
                        new_label, new_clause, new_sheet, new_gender, new_condition = fresh
                        if new_clause or _form.active:
                            appearances[new_label] = _form.apply_to(new_clause)
                        if new_condition:
                            conditions[new_label] = new_condition
                        new_sheet = (
                            curated_character_reference(
                                new_label, chapter=story_position,
                                root=paths.asset_dir(novel_id, "scene-references"),
                            )
                            or new_sheet
                        )
                        if new_sheet is not None:
                            references.append(new_sheet)
                            conditioned.append(new_label)
                        # Persist the refresh into the scene cache so later
                        # empty beats carry forward the *current* body, not
                        # the one this check just replaced.
                        _scene_last_present_bodies[entity_id] = current_body
                        _scene_last_present_entity_labels[entity_id] = new_label
                        _scene_last_present_entity_genders[entity_id] = new_gender
                    if _any_stale:
                        # **Rebuild from the per-entity map, don't append.**
                        # `genders` is a flat list with no entity key of its
                        # own; appending a refreshed entity's gender to the
                        # list already carried forward from the cache double-
                        # counted it -- one stale entry plus one fresh entry
                        # for the same person, which is exactly how a single
                        # Fang Yuan panel first came back tagged "2boys".
                        # Rebuilding from `_scene_last_present_entity_genders`
                        # (updated in place above) keeps one entry per entity.
                        genders = list(_scene_last_present_entity_genders.values())
                    _scene_last_present = dict(appearances)
                    _scene_last_present_genders = list(genders)
                    _scene_last_present_refs = list(references)
                    _scene_last_present_conditioned = list(conditioned)
                    _scene_last_present_conditions = dict(conditions)
                # else: first beat of the scene, nobody PRESENT yet -- no
                # character to draw. Environment/setting only; the director
                # is told CAST is empty (direction.py SYSTEM rule 5) rather
                # than being handed an invented or borrowed subject.

                # The slot's own representative block's prose, not the
                # whole scene's -- what makes the establishing/close-up/
                # wide images of one scene distinct pictures rather than
                # the same prompt three times.
                # **Fall back to the scene's narration, never to the
                # spoken line.** `beat_text` already prefers narration, but
                # its fallback was the raw block, so a pure-dialogue block
                # handed the director an insult to illustrate: RI ch1 block
                # 1 is "Old bastard Fang, stop attempting to resist", and
                # the director duly wrote "Old bastard Fang stands
                # resolute", inventing a character out of a slur. Panels are
                # scene-grouped now, so the scene almost always has real
                # narration somewhere -- which describes the same moment and
                # is actually visual.
                # **An all-dialogue slot has to be drawn from its dialogue.**
                # Falling back to the scene's narration here was reaching
                # into a different moment for the picture -- which is the
                # very mismatch chunking removes -- and measurably so: every
                # panel scoring 0.00 in the relevance audit was a chunk of
                # pure dialogue. Handing the director the lines themselves,
                # with who says them, lets its "draw the speaker saying it
                # in their surroundings" rule apply to real material.
                #
                # Kept short on purpose. `fit_to_budget` rations 77 CLIP
                # tokens by priority, and a verbatim exchange is long enough
                # to be dropped whole -- which is what happened: the panel
                # for the elders' gossip came out as locale scenery with no
                # beat in it at all. One speaker, a few words, is what
                # survives the budget and is also all a picture of someone
                # talking can show.
                _lines = [
                    (sp.block_index, _speaker_label(sp, store), " ".join(sp.text.split()[:10]))
                    for sp in spans
                    if sp.block_index in set(_slot_blocks)
                    and sp.span_type is SpanType.DIALOGUE
                    and sp.text.strip()
                ]
                # **This slot's own block's line, not another slot's.**
                # `_lines` is now scoped to `_slot_blocks` (this panel's own
                # blocks only, not the wider chunk-group `_chunk_blocks`
                # spans), so a sibling slot's dialogue can no longer leak in
                # here at all. Within *this* slot, still prefer the line
                # belonging to `lead` over another block sharing the same
                # slot, so two blocks assigned to one panel don't average
                # into whichever line happened to sort first.
                _own_lines = [ln for ln in _lines if ln[0] == lead]
                _picked = _own_lines[0] if _own_lines else (_lines[0] if _lines else None)
                _slot_dialogue = (
                    f"{_picked[1]} speaking: {_picked[2]}" if _picked else ""
                )

                # **Narration pools across the whole slot, not just `lead`.**
                # `beat_text` below now takes `_slot_blocks` rather than a
                # single block index, so any narration anywhere in this
                # panel's own blocks is available for extraction --
                # confirmed necessary: RI ch1 blocks 9-12 share one slot
                # (lead=9), but "his expression did not change, it was
                # calm" is block 10's own sentence, not block 9's, and a
                # lead-only scan never saw it. Safe against the earlier
                # 25/26/27/28 collapse bug precisely because `_slot_blocks`
                # is now the narrower, correct scope: blocks 25/27 and
                # 26/28 are two different slots (confirmed via
                # `slot_for_block`), so block 25's narration never enters
                # block 26's slot in the first place -- no special-casing
                # needed to keep them apart.
                _fallback = _slot_dialogue or _scene_narration or block.text
                beat_prose = beat_text(spans, _slot_blocks, _fallback)

                directive = ""

                # **Keyed by the beat, not just the block.** The key was
                # `chapter:block`, which silently outlived every change to
                # how beats are chosen: after scenes were chunked, a render
                # kept serving prompts written for the old whole-scene
                # beats, and two rounds of "the fix changed nothing" were
                # actually the cache answering. The beat digest makes a
                # changed beat a different entry, so stale prompts fall out
                # of use on their own while genuinely identical work is
                # still reused across the two phases.
                # Who says each line and to whom (`render/speech.py`), for the director's per-speaker faces; part of the digest so a
                # changed attribution is a different beat.
                _speech = spoken_lines(
                    spans, _slot_blocks, label_of=lambda sp: _speaker_name(sp, store),
                    cast=list(_beat_entity_labels.values()) or list(_scene_last_present_entity_labels.values()),
                )
                _prev_scene_cast = (
                    dict(_scene_last_present), list(_scene_last_present_genders), list(_scene_last_present_refs),
                    list(_scene_last_present_conditioned), dict(_scene_last_present_conditions),
                    dict(_scene_last_present_bodies), dict(_scene_last_present_entity_labels),
                    dict(_scene_last_present_entity_genders),
                ) if _scene_last_present_bodies else None
                _prev_scene_segment = scene.segment_id
                _beat_digest = hashlib.sha256(
                    f"{beat_prose}|{directive}|{_speech}".encode()
                ).hexdigest()[:12]
                cache_key = (
                    f"{chapter_number:g}:{lead}:{_beat_digest}:{_db_fingerprint}"
                    + (":crowd" if is_crowd_cut else "")
                )
                cached_prompt = prompt_cache.get(cache_key)
                directed = None  # may be set in the else branch below; None on cache hit
                _cached_direction = None
                _direction_reason: str | None = None
                _fit_before: int | None = None
                _fit_dropped: list[str] | None = None
                _dropped_fields: list[str] | None = None

                if cached_prompt is not None:
                    # A direction pass already ran (`prompt_cache_path`) and
                    # settled this slot's prompt -- reuse it verbatim rather
                    # than re-calling the director or falling back to the
                    # mechanical assembler, which is the whole point of the
                    # two-phase split (this function's own docstring).
                    prompt = cached_prompt.prompt
                    # Phase 1's direction rides along with its prompt. Without it
                    # phase 2 built its plan with empty shot/layout/mood and took
                    # the mechanical style bucket, so its negative prompt and cache
                    # key differed from a single-phase render of the same panel.
                    _cached_direction = cached_prompt.direction
                    _direction_reason = cached_prompt.direction_reason
                    _fit_before = cached_prompt.tokens_before_fit
                    _fit_dropped = cached_prompt.dropped
                    _dropped_fields = cached_prompt.dropped_fields
                    report.prompt_cache_hits += 1
                else:
                    # **Ask a model what this panel should show**, and only
                    # fall back to mechanical assembly when there is no
                    # client or the call fails. An assembled prompt is
                    # grammatical and about nothing: it cannot know what is
                    # happening in the beat, which is why panels came back
                    # unrelated to the story around them.
                    if client is not None:
                        brief = story_context(
                            novel_id, store, chapter_number, scene.blocks
                        ).to_brief()
                        # What this novel's own words denote. The graph is
                        # the only thing that knows "demon" is a man here,
                        # and the director is the cheapest place to say so.
                        if _lexicon_note:
                            brief = f"{brief}\n{_lexicon_note}".strip()
                        if _scene_setting:
                            brief = (
                                f"{brief}\nScene setting, from the text of this whole scene "
                                f"(keep it unless this passage moves elsewhere): {_scene_setting}"
                            ).strip()
                        directed_prose = (
                            f"{directive} {beat_prose}".strip() if directive else beat_prose
                        )
                        if _slot_dialogue and beat_prose == _slot_dialogue:
                            # A pure-dialogue slot used to hand the director the quoted words alone, so the picture showed
                            # nothing of the line (RI ch1 block 0: a lone figure holding a letter). The line is what is
                            # drawn: who says it, to whom, with what face.
                            directed_prose = (
                                "A line is spoken aloud in the scene; draw the person saying it, in the posture and with the "
                                "face the words and the scene imply, addressing the one it is said to. "
                                + ("The line, its speaker and its addressee are under SPOKEN LINES." if _speech
                                   else f"The spoken words: {directed_prose}")
                            )
                        # State the crowd to the director explicitly -- but
                        # only on the slot that actually needs to know.
                        # **Real bug, found by generating and looking at
                        # one panel repeatedly (4.45): this injection had no
                        # `is_crowd_cut` gate at all, so a scene with a mob
                        # got "many people present ... surrounding him"
                        # stapled onto *every* slot's prompt in the chunk --
                        # including the main/establishing slot, whose job is
                        # a solo shot of the named subject and whose own
                        # dedicated crowd cut (`_crowd_slot`, just below)
                        # already exists specifically to carry the crowd.
                        # Result: the crowd got asserted twice, and the
                        # solo-capable slot never had a chance to be solo --
                        # confirmed directly: three checkpoint/prompt fixes
                        # failed on this exact scene, and the *only* thing
                        # that worked in testing was a prompt with no crowd
                        # mention in it at all.
                        if _chunk_mobs and (is_crowd_cut or _crowd_slot is None):
                            roles = ", ".join(
                                qualify_role(role, _scene_faction)
                                for role in sorted({m.role for m in _chunk_mobs})
                            )
                            directed_prose = (
                                f"{directed_prose} "
                                f"(many people present: {roles}, standing in rows on one side of the frame, facing him)"
                            ).strip()
                        elif _chunk_mobs and not is_crowd_cut:
                            # A dedicated crowd cut exists elsewhere in this
                            # scene -- tell the director explicitly to leave
                            # the crowd to it, rather than leaving the
                            # omission implicit and hoping the model infers
                            # the same division of labour the pipeline
                            # already decided on.
                            directed_prose = (
                                f"{directed_prose} "
                                "(draw only the named subject alone here -- "
                                "the surrounding crowd is a separate panel)"
                            ).strip()
                        # **The scenery word list alone let the director
                        # invent genre-typical props.** `world_setting`
                        # says "ancient Chinese cultivation world" with no
                        # information about what this *specific* novel's
                        # combat actually looks like, so a small local
                        # model (qwen2.5:7b) filled `key_objects` with
                        # whatever xianxia expects -- measured on RI ch1
                        # blocks 0-3 (pure dialogue, no object named at
                        # all): `key_objects` still came back "blades,
                        # talismans, swords". `world_context` is the
                        # grounded fix (see `persona/attire.py`'s citation
                        # trail); `genre_mismatch_negative` below is the
                        # backstop for whatever still slips through.
                        _world_ctx = world_context(novel_id)
                        _novel_style = (
                            f"{world_setting(novel_id)}. {_world_ctx}"
                            if _world_ctx
                            else world_setting(novel_id)
                        )
                        # Who the director may name. An empty appearance clause (the Z-Image path writes identity in the
                        # compiler) used to drop the person from CAST, so the validator rewrote his name to "a figure" (RI
                        # ch1 block 0: the lone cliff figure holding a scroll). A name with no look is still a name.
                        _director_cast = {
                            lbl: appearances.get(lbl, "")
                            for lbl in (list(_beat_entity_labels.values()) or list(_scene_last_present_entity_labels.values()))
                        }
                        _director_cast.update({k: v for k, v in appearances.items() if v})
                        log.info("director cast for block %s: present=%s labels=%s", block.index if hasattr(block, 'index') else lead, _present_entities, list(_director_cast))
                        if _staging_text is None and _location_source != "scene" and _prev_staging_text:
                            # No place cue of its own: the previous scene's set and light carry (RI ch1: the laugh scene has no
                            # setting words and the director drew a meadow beside a cliff scene).
                            _staging_text = _prev_staging_text
                        elif _staging_text is None:
                            from echotales.pipeline.render.staging import direct_staging

                            _st = direct_staging(
                                _scene_text, cast=_director_cast,
                                novel_style=_novel_style, client=client, novel_id=novel_id, previous=_prev_staging_text,
                                lookahead=(
                                    " ".join(by_index[b].text for sc in scenes[_scene_i + 1:_scene_i + 3] for b in sc.blocks if b in by_index)
                                    if _location_source != "scene" and not _prev_staging_text else ""
                                ),
                            )
                            _staging_text = _st.text() if _st is not None else ""
                            _prev_staging_text = _staging_text or _prev_staging_text
                        directed = direct_beat(
                            directed_prose,
                            staging=_staging_text,
                            spoken=_speech,
                            context_brief=brief,
                            cast=_director_cast,
                            novel_style=_novel_style,
                            client=client,
                            novel_id=novel_id,
                            store=store,
                            conditions=dict(conditions),
                            crowd_mood=_scene_state.crowd_mood,
                            recent_shots=_recent_shots[-2:],
                        )

                    if directed is not None:
                        prompt_parts = directed.to_image_prompt_parts(
                            scene_locale=scene_locale_text,
                            world_context=_world_ctx,
                        )
                        # **Assert the crowd as a count tag, in front.**
                        # Removing "1boy" stopped the prompt insisting on
                        # exactly one man, but nothing replaced it, and prose
                        # like "surrounded by enemies on the ground and in
                        # the air" sitting mid-prompt does not survive
                        # against a named subject -- three rounds of real
                        # generation produced a lone figure every time while
                        # saying exactly that. Danbooru count tags are the
                        # vocabulary this checkpoint actually weights (the
                        # same reason "1boy" and "solo" were able to override
                        # everything), so the crowd has to be stated in that
                        # vocabulary and placed where truncation cannot reach
                        # it.
                        # Only the crowd *cut* asserts a crowd. Prefixing
                        # every wide panel in a mob scene with "crowd,
                        # multiple people, 6+boys" turned the hero's own
                        # panel into a wall of faces on a checkpoint that
                        # actually honours the tag -- the count tag is a
                        # blunt instrument and belongs only on the panel
                        # whose subject *is* the crowd.
                        if is_crowd_cut:
                            prompt_parts = ["crowd, multiple people, 6+boys"] + prompt_parts
                        elif tags := cast_tags(
                            genders,
                            # **Combine beat prose with the director's own
                            # action+layout text.** When a block is pure
                            # dialogue the beat prose has no narration and
                            # therefore no he/him/his pronouns (e.g. block 0
                            # RI ch1: an enemy shouts at Fang Yuan in second
                            # person, so beat_prose never mentions "he").
                            # The director's output often does: "enemies ring
                            # *him* on all sides." Including those fields
                            # catches the pronoun even when the original prose
                            # doesn't carry it.
                            beat=(
                                f"{beat_prose} "
                                f"{directed.direction.action or ''} "
                                f"{directed.direction.layout or ''}"
                            ),
                        ):
                            # **The director path never carried the headcount
                            # tags, and that is the whole "everyone is a
                            # woman" bug.** `build_image_prompt` puts
                            # `1boy, male focus` at the very front for the
                            # measured reason that these checkpoints weight
                            # Danbooru count tags far above any English
                            # phrasing -- and `Direction.to_image_prompt`
                            # composes its own string from action, cast,
                            # setting and mood, with no tags anywhere. So
                            # every panel a real director wrote fell back to
                            # the checkpoint's training prior, which is
                            # overwhelmingly female, no matter how plainly
                            # the prose said "he". The negative clause alone
                            # could not hold the line on its own.
                            #
                            # `cast_tags` now also covers the *unresolved*
                            # cast case (`beat=` param): a beat whose cast
                            # never resolved to a named persona -- an
                            # unnamed mob role, a director-named character
                            # whose block window carried no matching mention
                            # -- used to leave `genders` empty and fall
                            # through with no tag at all. Confirmed still
                            # failing after the fix above, on a *different*
                            # checkpoint (noobai): RI ch1 blocks 0 and 36
                            # both rendered feminine-presenting subjects
                            # despite `gender_negative`'s exclusion already
                            # applying, because a negative clause opposes a
                            # look without asking for one. `cast_tags` falls
                            # back to the same beat-pronoun signal
                            # `gender_negative` already trusts, so both the
                            # positive and negative clauses now agree.
                            prompt_parts = [tags] + prompt_parts
                        prompt = fit_to_budget(prompt_parts, limit=_prompt_limit)
                        _fit_before = count_tokens(", ".join(p for p in prompt_parts if p))
                        _fit_dropped = dropped_clauses(prompt_parts, prompt)
                    else:
                        _direction_reason = (
                            "no director client"
                            if client is None
                            else "mechanical fallback after director error "
                            "(call or validation failed; see log)"
                        )
                        prompt = build_image_prompt(
                            cast,
                            beat=beat_prose,
                            directive=directive,
                            character_appearances=appearances,
                            character_genders=genders,
                            world="" if closeup else world_setting(novel_id),
                            limit=_prompt_limit,
                            locale=(
                                ""
                                if closeup
                                else scene_locale_text
                            ),
                            style=style,
                            novel_id=novel_id,
                        )
                    prompt = sanitize_prompt(prompt)
                    prompt_cache[cache_key] = CachedPrompt(
                        prompt=prompt,
                        direction=directed.direction if directed is not None else None,
                        direction_reason=_direction_reason,
                        tokens_before_fit=_fit_before,
                        dropped=_fit_dropped,
                    )

                # What the director decided for this panel, whether it just ran or
                # phase 1 saved it. Everything below that reads the decision uses
                # this, so the two phases cannot disagree about it.
                _direction = directed.direction if directed is not None else _cached_direction
                if _direction is not None:
                    # A composed paragraph already states its camera; rewriting `shot` afterwards would only make the
                    # fields disagree with it, so the director is asked to vary shots itself (`_recent_shots`).
                    if _last_panel_direction is not None and not _direction.composition:
                        from echotales.pipeline.render.direction import enforce_shot_variety
                        _direction = enforce_shot_variety([_last_panel_direction, _direction])[1]
                    # The shot and angle come from the passage, not the director: gemma2:9b said "medium" for 16 of 16 LotM panels
                    # and the compiled prompt never named a shot at all (round 3, EVOLUTION 4.171).
                    _cast_labels = list(_beat_entity_labels.values()) or list(_scene_last_present_entity_labels.values())
                    _set_now = staging_set(_direction.staging)
                    _alone = len(_cast_labels) <= 1 and not _direction.others and not crowd_in_scene(_direction.others, _direction.staging)
                    _framing = plan_framing(
                        beat_prose, expression=_direction.expression, names=_cast_labels,
                        director_props=[*_direction.props, *_direction.key_objects], spoken=_speech, crowd=is_crowd_cut,
                        crowd_in_scene=crowd_in_scene(_direction.others, _direction.staging) or bool(_chunk_mobs),
                        alone=_alone,
                        others_present=bool(_direction.others) or len(_cast_labels) > 1 or "others" in _direction.staging.lower(),
                        opens_chapter=lead == 0,
                        new_place=_scene_panel_n == 0 and bool(_set_now) and _set_now != _prev_panel_set,
                        state=_framing_state,
                    )
                    _direction = apply_framing(
                        _direction, _framing, _cast_labels[0] if _cast_labels else "",
                        alone=_alone, desk=desk_objects(novel_id),
                    )
                    _scene_panel_n += 1
                    _prev_panel_set = _set_now or _prev_panel_set
                    _last_panel_direction = _direction
                    _recent_shots.append(_direction.shot)
                # **The negative prompt's style bucket must follow the
                # director's own shot choice, not the mechanical
                # slot%4 cycle above.** That cycle picks `style` (and
                # therefore `negative_for(style)`, below) purely by
                # this panel's position in its chunk, with no
                # knowledge of what the director actually asked for.
                # `NEGATIVE_HEAD_BY_STYLE[STYLE_CLOSEUP]` is `"full
                # body, wide shot, crowd, tiny face"` -- so a panel
                # the director marked `shot="wide"` (enemies ringing
                # the subject, a mountain stronghold) could still land
                # on the cycle's closeup slot and get "wide shot,
                # crowd" put in its own negative prompt: the prompt
                # fighting itself before the sampler ever runs.
                # Confirmed on RI ch1 block 1, whose wide-shot siege
                # prompt landed on exactly this slot. Override with
                # the real per-panel decision whenever one exists.
                    style = {
                        "wide": STYLE_ESTABLISHING,
                        "medium": STYLE_SCENE,
                        "close": STYLE_CLOSEUP,
                    }.get(_direction.shot, style)
                    closeup = style is STYLE_CLOSEUP

                if is_crowd_cut:
                    # No character clause and no reference sheet: those are
                    # exactly the two things that collapse this panel back
                    # into a single figure. Danbooru count tags lead, since
                    # that is the vocabulary this checkpoint weights most.
                    _roles = ", ".join(
                        qualify_role(role, _scene_faction)
                        for role in sorted({m.role for m in (_chunk_mobs or _scene_mobs)})
                    )
                    # Framing leads. The first crowd panel that rendered put
                    # the crowd as tiny figures at the foot of a mountain --
                    # a landscape with people in it, not a reaction shot --
                    # because the locale outweighed everything. The point of
                    # this cut is the faces, so the shot has to be stated
                    # first and the locale demoted to a backdrop.
                    # **Distant-crowd-in-a-landscape is this checkpoint's
                    # ceiling, and it is worth taking.** Two attempts to pull
                    # the framing in for legible faces both collapsed: a
                    # "medium shot ... angry mob, shouting, bloodied" returned
                    # screaming muscular berserkers over a field of corpses,
                    # and a calmer "group standing together, front view"
                    # returned a garish poster collage with text artefacts.
                    # The locale-led version below is the one that produced a
                    # real crowd (people with banners on the mountain path
                    # under mist), so it stays until a checkpoint that can
                    # hold a crowd at closer range replaces it.
                    # **This used to REPLACE `prompt` outright with a fully
                    # static template below, discarding the SceneState/
                    # director-aware `prompt` computed just above** --
                    # `directed.layout` (post Section 4.1's crowd-contradiction
                    # fix) and `SceneState.crowd_mood`/`.location` never
                    # reached image generation for any crowd-cut panel,
                    # confirmed by a real re-render producing a byte-for-byte
                    # identical image to before under a genuinely different
                    # upstream prompt (HANDOFF Section 4.52). Fixed by
                    # layering the proven-safe crowd-structural boilerplate
                    # (genre anchor, framing, role list -- see the comment
                    # block above on why "angry mob, shouting, bloodied" and
                    # "front view" wording both failed) around the actual
                    # scene-specific content, instead of replacing it.
                    #
                    # `hostile_confrontation_modifier` is the other half of
                    # this fix: `scene_locale_text` alone ("a narrow mountain
                    # path, pine and mist, cliffs falling away") correctly
                    # identifies RI ch1's opening siege as a mountain scene
                    # -- `scene_locale()`'s cue-matching was never the gap --
                    # but reads as a serene nature scene, not a siege. This
                    # asserts the mood the scene's own text supports
                    # ("surrounded... no way out", block 8) without the
                    # gore/collage-triggering wording the comment above
                    # already ruled out.
                    _hostility = hostile_confrontation_modifier(_scene_narration or beat_prose)
                    _crowd_count = (
                        f"crowd, {_hostility}, multiple people, 6+boys"
                        if _hostility
                        else "crowd of chinese cultivators, multiple people, 6+boys"
                    )
                    _director_layout = _direction.layout if _direction is not None else ""
                    # Section 6.2: this template was one of the three
                    # independent prompt-assembly bypasses that hand-ordered
                    # a single flat list instead of going through an
                    # explicit tier mechanism -- see
                    # `persona/prompt.py::fit_tiers_to_budget`'s docstring
                    # for the full history. Tiered here to match the
                    # priority this block's own comments already document
                    # (genre anchor + crowd count must survive; layout/roles
                    # are what's happening; scene locale and quality tags
                    # are the lowest-priority style/place content), so a
                    # future edit to any one tier's wording can no longer
                    # accidentally starve a higher tier by list position.
                    _crowd_tiers = [
                        ["ancient china, xianxia, wuxia, hanfu robes", _crowd_count],
                        [
                            "large figures in the foreground, seen from behind",
                            f"{_roles} standing close together, facing away",
                            _director_layout,
                        ],
                        [scene_locale_text, "manhwa illustration, dramatic lighting, highly detailed"],
                    ]
                    prompt = fit_tiers_to_budget(_crowd_tiers, limit=_prompt_limit)
                    _crowd_parts = [p for tier in _crowd_tiers for p in tier]
                    _fit_before = count_tokens(", ".join(p for p in _crowd_parts if p))
                    _fit_dropped = dropped_clauses(_crowd_parts, prompt)
                    references = []
                    conditioned = []

                # **Negative prompt is computed here, before the cache
                # decision, not inside the generation branch.** It is one of
                # `compute_render_cache_key`'s required inputs -- a cache
                # key that can't see the negative prompt can't tell a panel
                # apart from one whose only difference is what it suppresses.
                # Every input below is already available at this point
                # regardless of whether this turns out to be a cache hit.
                gender_neg = gender_negative(
                    genders,
                    beat=(
                        f"{beat_prose} "
                        f"{(_direction.action or '') if _direction is not None else ''} "
                        f"{(_direction.layout or '') if _direction is not None else ''}"
                    ),
                )
                _base_neg = _form.filtered_negative(
                    negative_for(style, novel_id) + _lexicon_negatives
                )
                _crowd_gore_neg = (
                    "gore, blood splatter, muscular, bare chest, screaming, western comic, corpses, fire"
                    if is_crowd_cut
                    else ""
                )
                _crowd_female_neg = (
                    "girl, girls, female, woman, women, bishoujo"
                    if is_crowd_cut
                    else ""
                )
                _color_neg = (
                    "teal clothing, cyan robe, blue-green robe, turquoise outfit"
                    if "white robe" in prompt.lower()
                    else ""
                )
                _genre_neg = genre_mismatch_negative(novel_id, beat_prose)
                _neg_parts = (
                    ([p.strip() for p in _color_neg.split(",") if p.strip()] if _color_neg else [])
                    + ([p.strip() for p in _genre_neg.split(",") if p.strip()] if _genre_neg else [])
                    + ([p.strip() for p in gender_neg.split(",") if p.strip()] if gender_neg else [])
                    + ([p.strip() for p in _crowd_female_neg.split(",") if p.strip()] if _crowd_female_neg else [])
                    + [p.strip() for p in _base_neg.split(",") if p.strip()]
                    + ([p.strip() for p in _crowd_gore_neg.split(",") if p.strip()] if _crowd_gore_neg else [])
                )
                neg_prompt = fit_to_budget(_neg_parts)

                # Stage A (2026-11-15), off by default: with `render.prompt_compiler` on, the prompt and negative come from
                # the graph's brief (cast state at this position, scene, crowd, shot) written in the model family's own
                # format, not from the inline assembly above, which forced "solo" and lost the setting to a 77-token fit.
                # The legacy path above still runs, so with the switch off nothing changes byte for byte.
                _prompt_sections: list[tuple[str, str]] | None = None
                _panel_expectation = None
                from echotales.pipeline.config import get_settings

                if get_settings().render_prompt_compiler:
                    from echotales.pipeline.render.compiler import (
                        OutputMode,
                        brief_from_direction,
                        compile_prompt,
                        model_profile,
                    )

                    _brief = brief_from_direction(
                        store, novel_id,
                        list(_beat_bodies.keys()) or list(_scene_last_present_bodies.keys()),
                        story_position, _direction, location=scene_locale_text,
                        mode=OutputMode(_panel_mode), is_crowd=is_crowd_cut,
                        gender_hint="male" if "male" in genders else "",
                        beat_text=beat_prose, scene=_scene_ctx,
                    )
                    _compiled = compile_prompt(_brief, model_profile(get_settings().render_image_model))
                    from echotales.pipeline.keyframes.qa import expectation_from_brief

                    _panel_expectation = expectation_from_brief(_brief)
                    prompt, neg_prompt = _compiled.positive, _compiled.negative
                    _prompt_sections = _compiled.section_texts()
                    # Clear legacy fit_to_budget stats so compiled PanelPlan rows reflect the actual compiled prompt
                    # (previously legacy _fit_before=66 and _fit_dropped remained alongside 250+ tok Z-Image prompts).
                    # Note: compiled prompts bypass `engine.generate()` via `compiled_route.generate_compiled_batch`
                    # using `render.image_model` (Z-Image/Anima or chunked-compel NoobAI), never CLIP-77 truncation.
                    _compiled_tokens = count_tokens(prompt)
                    _fit_before = _compiled_tokens
                    _fit_dropped = []
                    _dropped_fields = list(_compiled.dropped_fields)
                    if _dropped_fields:
                        record_interstage_loss(
                            "render.panels",
                            dropped_fields=_dropped_fields,
                            reason="compiled prompt suppressed brief fields",
                            kind="dropped_fields",
                            context={"chapter": chapter_number, "block": lead},
                        )
                elif _fit_dropped:
                    record_interstage_loss(
                        "render.panels",
                        dropped_clauses=_fit_dropped,
                        reason="legacy CLIP fit_to_budget dropped clauses",
                        kind="dropped_clauses",
                        context={"chapter": chapter_number, "block": lead, "tokens_before_fit": _fit_before},
                    )

                # **Visual Rendering Track Phase 1b/1c: real cache identity.**
                # `cast_self_ids` mirrors whichever cast this beat actually
                # ended up with -- the fresh PRESENT scan when this beat had
                # one, else the carried-forward scene cast (see the two
                # branches above this block) -- so the plan's cast always
                # matches what the prompt was actually built from.
                _cast_self_ids = list(_beat_bodies.keys()) or list(
                    _scene_last_present_bodies.keys()
                )
                _lead_self_id = _cast_self_ids[0] if _cast_self_ids else None
                _plan = build_render_plan(
                    store,
                    novel_id,
                    chapter=chapter_number,
                    beat_id=f"{novel_id}:{chapter_number:g}:{_panel_seq}",
                    panel_seq=_panel_seq,
                    cast_self_ids=_cast_self_ids,
                    lead_self_id=_lead_self_id,
                    location=_scene_state.location,
                    lighting=_direction.lighting if _direction is not None else "",
                    mood=_direction.mood if _direction is not None else "",
                    shot=_direction.shot if _direction is not None else "",
                    layout=_direction.layout if _direction is not None else "",
                    is_crowd_cut=is_crowd_cut,
                    pose_hint=_direction.action if _direction is not None else "",
                    expression_hint=_direction.expression if _direction is not None else "",
                    resolver=_state_resolver,
                    position=story_position,
                    gen_state=_beat_state,
                )
                _panel_request = PanelImageRequest(
                    prompt=prompt,
                    out_path=image_path,
                    negative_prompt=neg_prompt,
                    width=width,
                    height=height,
                    seed=seed,
                    reference_images=[],
                    reference_weight=0.0,
                )
                # B3 (CHIMERA backlog): `conditioned` lists labels that HAVE a
                # reference sheet, but the request above carries no reference
                # images, so nothing conditioned this panel. The manifest and
                # the conditioned/prompt-only counters are derived from what
                # the request actually contains, never from what could have
                # been attached; if reference conditioning is ever re-wired
                # (reference_images non-empty) this becomes `conditioned`.
                _honest_conditioned = list(conditioned) if _panel_request.reference_images else []
                _gen_request = GenerationRequest(
                    base=_panel_request,
                    backend_name=engine.name,
                    checkpoint_id=getattr(engine, "model_id", ""),
                    steps=getattr(engine, "steps", 0),
                    guidance_scale=getattr(engine, "guidance_scale", 0.0),
                    renderer_version="1",
                )
                render_cache_key = compute_render_cache_key(_plan, _gen_request)

                digest = hashlib.sha256(prompt.encode("utf-8")).hexdigest()
                _cached_image = cache_index.get(render_cache_key)
                if _cached_image and Path(_cached_image).exists():
                    report.skipped_cached += 1
                    _provenance = "cached"
                elif digest in generated_by_digest:
                    image_path.parent.mkdir(parents=True, exist_ok=True)
                    src_file = generated_by_digest[digest]
                    if src_file.exists():
                        shutil.copyfile(src_file, image_path)
                    else:
                        pending_copies.append((src_file, image_path))
                    report.deduped_panels += 1
                    _provenance = "deduped"
                    cache_index[render_cache_key] = str(image_path)
                else:
                    # 0.65 (the default) is right for a close-up -- a face
                    # is exactly what the reference sheet is meant to
                    # anchor there. It is wrong for a wide/establishing
                    # shot that needs a crowd, an environment, or an
                    # action pose the reference's neutral front-facing
                    # portrait never shows: confirmed directly on RI ch1's
                    # opening panel, whose prompt correctly described
                    # "warlords with drawn swords" and a mountain
                    # stronghold, but which rendered as a clean solo
                    # portrait regardless -- the reference *image*, not
                    # just its "solo" text tag (already fixed separately),
                    # was pulling the whole composition toward its own
                    # plain-background single-figure framing. Any panel
                    # with a background mob needs the most room for the
                    # prompt to actually draw the scene.
                    # **A wide shot of a crowd gets no reference sheet at
                    # all.** The sheet is a solo figure on a plain
                    # background, and IP-Adapter reproduces composition as
                    # well as face -- so on exactly the panels that need
                    # other people in frame it was overriding them. Verified
                    # both ways on RI ch1's opening siege: with the sheet
                    # attached the panel renders one man alone however
                    # explicitly the prompt asks for warlords, and a
                    # standalone generation at the same weight *without* a
                    # sheet produced the crowd and the environment. What the
                    # sheet buys is face consistency, which is worth almost
                    # nothing at wide-shot scale where faces are a few
                    # pixels -- so this trades a benefit we cannot see for a
                    # failure we can.
                    if _chunk_mobs and not closeup:
                        references = []
                        conditioned = []

                    # ...but a *curated* image is the exact opposite of a
                    # solo sheet: it was picked because it already shows the
                    # composition this panel needs (one figure against a
                    # crowd, a clan hall that reads as a clan hall). So the
                    # panels that just gave up their generated sheets are
                    # the ones most worth conditioning on a hand-picked one.
                    curated = match_scene_references(
                        _chunk_text,
                        has_mob=bool(_chunk_mobs),
                        closeup=closeup,
                        root=paths.asset_dir(novel_id, "scene-references"),
                    )
                    # **Section 4.4: `conditioned_on` must not claim
                    # conditioning that never happens.** `engine.generate`
                    # below is unconditionally called with
                    # `reference_images=[], reference_weight=0.0` -- a
                    # leftover from HANDOFF Section 4.47's deliberate
                    # IP-Adapter removal that this tagging was never
                    # updated to match. Tagging a panel `["curated"]` here
                    # recorded conditioning that never reached the actual
                    # generation call, which is how block 75's manifest
                    # entry ended up lying about why its subject vanished
                    # (a plain prompt-adherence failure, not a reference-
                    # conditioning one -- see the real root cause fixed
                    # above via `tier1`'s "a figure" promotion). `curated`/
                    # `references`/`weight` below are left in place as the
                    # selection this would apply if reference conditioning
                    # is ever re-wired for real -- re-enabling it is a
                    # bigger decision than this fix, per HANDOFF 4.47's own
                    # measured reason for removing it.
                    if curated:
                        references = curated + references[:1]

                    if closeup:
                        _weight = 0.65
                    elif curated:
                        # 0.3 exists because a *sheet* on a wide shot
                        # reproduces its own solo framing and erases the
                        # crowd. A curated composition reference has the
                        # opposite problem -- at 0.3 its layout barely
                        # registers -- and copying its layout is the entire
                        # reason it is attached.
                        _weight = 0.5
                    elif _chunk_mobs:
                        _weight = 0.3
                    else:
                        _weight = 0.45
                    # Negative prompt (`neg_prompt`) and the request/plan
                    # objects (`_panel_request`/`_plan`/`_gen_request`) are
                    # already built above -- needed by the cache key before
                    # this branch could even be reached.
                    # Reference conditioning removed: IP-Adapter reference
                    # sheets caused color/composition contamination and cannot
                    # generalise across novels. Appearance is constrained by
                    # prompt text (appearance clause + style anchor) instead.
                    if _prompt_sections is not None and not isinstance(engine, StubImageEngine):
                        # Compiled prompts are whole; batch them across the chapter for single model load
                        pending_batch.append((_panel_request, _prompt_sections))
                        if _panel_expectation is not None:
                            pending_expect[image_path] = _panel_expectation
                    else:
                        engine.generate(_panel_request)
                    _provenance = "generated"
                    generated_by_digest[digest] = image_path
                    cache_index[render_cache_key] = str(image_path)
                    if _honest_conditioned:
                        report.conditioned_panels += 1
                    else:
                        report.prompt_only_panels += 1

                # One plan row per image, after it exists: an engine error on panel N
                # leaves rows 1..N-1 on disk instead of nothing.
                _plan_labels = _beat_entity_labels if _beat_bodies else _scene_last_present_entity_labels
                _persona_of = {c.self_id: c.persona_id for c in _plan.characters}
                _plan_path = chapter_dir / PANEL_PLAN_FILE
                append_panel_plan(
                    _plan_path,
                    PanelPlan(
                        novel_id=novel_id,
                        chapter=chapter_number,
                        panel_seq=_panel_seq,
                        panel_id=_plan.beat_id,
                        scene_index=scene.index,
                        segment_id=scene.segment_id,
                        scene_state_id=_scene_state.id,
                        slot_kind=("establishing", "closeup", "scene", "crowd")[
                            slot % _SLOTS_PER_CHUNK
                        ],
                        lead_block=lead,
                        block_indexes=_slot_blocks,
                        cast=[
                            PlanCastMember(
                                self_id=sid,
                                persona_id=_persona_of.get(sid),
                                label=_plan_labels.get(sid, ""),
                            )
                            for sid in _cast_self_ids
                        ],
                        cast_source=(
                            "present" if _beat_bodies
                            else "carried" if _scene_last_present_bodies
                            else "none"
                        ),
                        location=scene_locale_text,
                        location_source=_location_source,
                        direction=_direction,
                        direction_source=(
                            "director" if directed is not None
                            else "prompt_cache" if _direction is not None
                            else None
                        ),
                        direction_reason=None if _direction is not None else _direction_reason,
                        prompt=prompt,
                        negative_prompt=neg_prompt,
                        prompt_sections=_prompt_sections,
                        prompt_tokens=count_tokens(prompt),
                        prompt_tokens_before_fit=_fit_before,
                        dropped_clauses=_fit_dropped,
                        dropped_fields=_dropped_fields or None,
                        engine=engine.name,
                        look="bw" if _panel_mode == "manga" else "colour",
                        width=width,
                        height=height,
                        seed=seed,
                        image_path=image_path.relative_to(chapter_dir).as_posix(),
                        cache_key=render_cache_key,
                        plan_digest=_plan.plan_digest,
                        state_digest=_plan.state_digest,
                        provenance=_provenance,
                    ),
                    truncate=_plan_path not in _plan_started,
                )
                _plan_started.add(_plan_path)

                slot_images[slot] = PanelImage(
                    chapter=chapter_number,
                    block_index=lead,
                    prompt=prompt,
                    image_path=str(image_path),
                    conditioned_on=_honest_conditioned,
                    negative_prompt=neg_prompt,
                    cache_key=render_cache_key,
                )
                report.panels += 1
                render_artifacts.append(
                    RenderArtifact(
                        plan=_plan,
                        attempt=GenerationAttempt(
                            request=_gen_request, seed_used=seed, output_path=image_path
                        ),
                        cache_key=render_cache_key,
                    )
                )

            # One manifest row per block, all blocks sharing a slot
            # pointing at the same (already generated) image -- this is
            # what gives `render/timeline.py` its per-block shot mapping
            # while keeping the actual generation count down to the
            # scene's budget, not the scene's block count.
            for b in story_scene_blocks:
                image = slot_images[slot_for_block[b]]
                manifest.append(
                    PanelImage(
                        chapter=chapter_number,
                        block_index=b,
                        prompt=image.prompt,
                        image_path=image.image_path,
                        conditioned_on=image.conditioned_on,
                        negative_prompt=image.negative_prompt,
                        cache_key=image.cache_key,
                    )
                )

        if pending_batch:
            from echotales.pipeline.render.compiled_route import generate_compiled_batch

            _model_key = get_settings().render_image_model
            _stats_before = len(getattr(_stats_worker(_model_key), "stats", []))
            _gen_t0 = time.time()
            _failed = generate_compiled_batch(
                [req for req, _ in pending_batch],
                [secs for _, secs in pending_batch],
                _model_key,
                greyscale=_panel_mode == "manga",
            )
            _image_wall_s += time.time() - _gen_t0
            _image_stats.extend(getattr(_stats_worker(_model_key), "stats", [])[_stats_before:])
            if _failed:
                # The cache index and digest map were filled when each panel was queued, before the worker wrote
                # anything; a panel that never got a file must not be served as a cache hit or a dedupe source later.
                log.warning("%d panel(s) of chapter %s were not generated", len(_failed), chapter_number)
                report.failed += len(_failed)
                for _req in _failed:
                    for _d in [d for d, src in generated_by_digest.items() if src == _req.out_path]:
                        del generated_by_digest[_d]
            _rows = _vision_check(pending_batch, pending_expect, _failed, _panel_mode)
            if _rows:
                from echotales.pipeline.keyframes.qa import summarise, write_rows

                write_rows(Path(pending_batch[0][0].out_path).parent / "vision_check.jsonl", _rows)
                log.info("vision check chapter %s: %s", chapter_number, summarise(_rows))
            pending_batch.clear()
            pending_expect.clear()
        for src, dst in pending_copies:
            dst.parent.mkdir(parents=True, exist_ok=True)
            if src.exists():
                shutil.copyfile(src, dst)
            else:
                report.failed += 1  # a dedupe copy of a panel the worker did not draw
        pending_copies.clear()

    out_dir.mkdir(parents=True, exist_ok=True)
    # The root manifest is "the latest run" (what `render_videos` reads). Each
    # version folder also gets its own, so a render stays self-describing after
    # a later run replaces the root copy -- until now an old version's record
    # survived only as a hand-renamed `manifest_vN.jsonl`, if at all.
    # Rows of chapters this run did not render are kept: rewriting the file from
    # this run alone dropped every chapter rendered earlier. A chapter this run
    # did render is replaced whole, so `render_videos` sees the same rows for it.
    _kept: list[str] = []
    _root_manifest = out_dir / "manifest.jsonl"
    if _root_manifest.exists():
        for _line in _root_manifest.read_text(encoding="utf-8").splitlines():
            try:
                _row = json.loads(_line)
            except json.JSONDecodeError:
                continue
            if _row.get("chapter") not in _rendered_chapters:
                _kept.append(_line)
    _root_manifest.write_text(
        "\n".join([*_kept, *(json.dumps(asdict(p)) for p in manifest)]) + "\n",
        encoding="utf-8",
    )
    by_run_dir: dict[Path, list[PanelImage]] = {}
    for p in manifest:
        run_dir = Path(p.image_path).parent
        if run_dir != out_dir:
            by_run_dir.setdefault(run_dir, []).append(p)
    for run_dir, items in by_run_dir.items():
        run_dir.mkdir(parents=True, exist_ok=True)
        (run_dir / "manifest.jsonl").write_text(
            "\n".join(json.dumps(asdict(p)) for p in items) + "\n", encoding="utf-8"
        )
    # `default=str` (not strict round-trip JSON): this is a provenance
    # sidecar for audit/query, the real `render/bench/manifest.py`
    # (contract.py's own "Phase 2") is explicitly out of scope this
    # session -- see the plan's "what must NOT be changed" list.
    if render_artifacts:
        (out_dir / "render_artifact.jsonl").write_text(
            "\n".join(json.dumps(asdict(a), default=str) for a in render_artifacts) + "\n",
            encoding="utf-8",
        )
    if _image_wall_s:
        _dirs = set(by_run_dir) or {out_dir}
        write_run_stats(
            _dirs, _image_stats, model=get_settings().render_image_model,
            render_wall_s=time.time() - _render_t0, image_wall_s=_image_wall_s,
        )
    if cache_path is not None:
        dump_prompt_cache(cache_path, prompt_cache)
    # Visual Rendering Track Phase 1b: persist every chapter_dir's real
    # cache index so a later run (or a later phase of a two-phase render)
    # sees this run's cache-key -> image-path records, not just its files.
    for _cache_dir, _index in cache_indexes.items():
        # Entries are written when a panel is queued, so a panel the worker never produced would persist as a hit on a
        # missing file; the read side re-checks existence, but the sidecar should not claim what is not on disk.
        for _k in [k for k, v in _index.items() if not Path(v).exists()]:
            del _index[_k]
        _cache_dir.mkdir(parents=True, exist_ok=True)
        (_cache_dir / "cache_index.json").write_text(
            json.dumps(_index, indent=2), encoding="utf-8"
        )
    return report
