"""Task-to-model routing.

Different pipeline stages need genuinely different things from a model, and
using one model everywhere wastes capability on easy stages and starves the
hard ones.

**Hard constraint: every local model must fit entirely in VRAM.** Partial CPU
offload is not an acceptable trade here — the machine has ~4.5 GB of free
system RAM and the pipeline already streams chapters to stay inside it, so a
model spilling into RAM competes with the pipeline itself and degrades
throughput far beyond the model's own slowdown.

On an 8 GB card that caps local models at **7-8B at q4**: ~4.7 GB of weights
plus ~0.5-1 GB of KV cache at `num_ctx=8192` leaves roughly 2 GB of headroom.
A 14B at q4 is ~9 GB of weights *before* any context and cannot fit, so it is
deliberately not used regardless of its quality advantage. `ModelClient.preflight()`
enforces this by measured size, not by name.

**NER and mention detection** need cultural knowledge. Qwen2.5 is trained on
Chinese web-novel content *and* its English translations, so it recognises
xianxia naming conventions -- compound epithet-names built from a descriptor
plus a personal name -- in English prose. Western-trained models have no such
prior and read those as noun phrases rather than names.

**Segmentation, span classification and sentiment** are language-agnostic
structural tasks. "Is this a flashback?" and "is this dialogue or narration?"
do not require knowing what a Gu Master is, so a smaller general model is the
right trade.

**Hard adjudication** gets the strongest available model at higher temperature.
These are the cases the deterministic path could not settle; sampling less
greedily lets the model consider a second reading rather than committing to the
first token path.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from enum import StrEnum


class Task(StrEnum):
    """A pipeline stage that calls a model."""

    #: Character and location recognition. Needs xianxia cultural knowledge.
    NER = "ner"
    #: Hybrid mention detector's tie-breaker (D69): is this one mid-confidence candidate a name, given its sentence?
    #: Same model and temperature as NER, so it adds no model swap on the 8 GB card.
    NER_CLASSIFY = "ner_classify"
    #: Layer 3 gap-fill sweep over a chapter. Same knowledge requirement.
    MENTION_SWEEP = "mention_sweep"
    #: Deferred identity decisions. The expensive tier.
    ADJUDICATION = "adjudication"
    #: Pronoun resolution over an ambiguous paragraph.
    COREFERENCE = "coreference"
    #: Narrative-layer boundaries. Structural, language-agnostic.
    SEGMENTATION = "segmentation"
    #: Span typing. Structural.
    SPAN_CLASSIFICATION = "span_classification"
    #: Delivery and emotion extraction. Structural.
    SENTIMENT = "sentiment"
    #: Tier 4 of speaker attribution: who speaks/thinks a line the deterministic
    #: ladder could not settle, given the established cast. Cold-start chapters
    #: only -- see `speakers/contextual.py`.
    SPEAKER_ATTRIBUTION = "speaker_attribution"
    #: One call per prominent entity (never per mention), turning that
    #: entity's accumulated evidence into the demographics and Big Five
    #: traits voice casting and image generation bind to -- see `4b` and
    #: `persona/traits.py`.
    CHARACTER_PROFILE = "character_profile"
    #: One call per prominent entity, turning the narration around that
    #: entity's PRESENT mentions into the physical-appearance attributes
    #: image generation binds to -- see `resolve/appearance_extract.py`.
    APPEARANCE_EXTRACTION = "appearance_extraction"
    #: One call per *beat* (~14 a chapter), deciding what a panel should
    #: actually depict. Comprehension, not assembly -- see
    #: `render/direction.py`.
    PANEL_DIRECTION = "panel_direction"
    #: One call per *lexical candidate* (not per entity, and not per
    #: chapter): does this passage narrate a character's body changing, or
    #: merely refer back to a change? The cue regexes in `persona/split.py`
    #: propose, this vetoes.
    PERSONA_SPLIT = "persona_split"
    #: Chapter reader pass: who says each quoted line given the cast list, plus
    #: the appearance facts, new names and ages the chapter states, each with
    #: its evidence quote -- see `reader/`. Local 7B first (decisions D2).
    READER = "reader"
    #: One call per entity of any kind, filling the structured world
    #: vocabulary in `world/schema.py` -- the stage that stops locations
    #: and factions being names with nothing attached.
    WORLD_FACTS = "world_facts"
    #: One call per scene window (~12-16 blocks): the storyboard director's panel list for that window
    #: (`storyboard/director.py`). Replaces one-panel-per-block with the grammar of a real adaptation.
    STORYBOARD = "storyboard"
    #: One call per run of up to 8 panels of one segment: a short manga caption (or an omission) for each NARRATION
    #: letter (`storyboard/captions.py`). Same model as STORYBOARD so it adds no model swap on the 8 GB card.
    CAPTION = "caption"
    #: One call per run of up to 6 panels: gesture and feeling for empty pictures, one insert (`storyboard/staging.py`).
    STAGING = "staging"
    WORLD_PROFILE = "world_profile"


@dataclass(frozen=True, slots=True)
class TaskProfile:
    """Model and sampling settings for one task."""

    ollama_model: str
    temperature: float = 0.0
    max_tokens: int = 1024


#: Ollama is the only real backend (D71: local models only). No call site names a model.
TASK_PROFILES: dict[Task, TaskProfile] = {
    # Qwen2.5 for anything needing cultural knowledge: it is trained on Chinese
    # web-novel content and its English translations, so it has priors for
    # compound epithet-plus-name forms that read in English as ordinary noun
    # phrases. The 7b rather than the 14b purely because the 14b cannot fit in
    # 8 GB of VRAM -- this is a capability sacrifice made knowingly to keep the
    # model fully resident on the GPU.
    Task.NER: TaskProfile(
        ollama_model="qwen2.5:7b",
        temperature=0.0,
        max_tokens=2048,
    ),
    # Routed exactly like NER (decisions D69): the candidates it judges are the ones the encoders were unsure of, which
    # are the unfamiliar romanized names the cultural prior in Qwen2.5 exists for. max_tokens covers 40 verdicts of
    # {id, is_name, label, reason}; a truncated JSON object fails validation outright, so it is sized for a full batch.
    Task.NER_CLASSIFY: TaskProfile(
        ollama_model="qwen2.5:7b",
        temperature=0.0,
        max_tokens=2048,
    ),
    Task.MENTION_SWEEP: TaskProfile(
        ollama_model="qwen2.5:7b",
        temperature=0.0,
        max_tokens=1536,
    ),
    # Higher temperature on purpose: these are the cases greedy decoding
    # already failed to settle, so a less committed sampling path is the point.
    #
    # This is the stage that most wants a larger model and cannot have one
    # locally. In `hybrid`/`api` mode it escalates to the API tier instead,
    # which is the intended path for hard adjudication.
    Task.ADJUDICATION: TaskProfile(
        ollama_model="qwen2.5:7b",
        temperature=0.3,
        max_tokens=800,
    ),
    Task.COREFERENCE: TaskProfile(
        ollama_model="qwen2.5:7b",
        temperature=0.0,
        max_tokens=800,
    ),
    # Structural tasks: language-agnostic, no cultural knowledge needed, so a
    # general model is the correct trade rather than a compromise. They use the same model as every other task: a
    # separate `llama3:latest` was not installed on a fresh machine, so the first run of any new book was refused
    # (2026-10-24, Pride and Prejudice), and one model also saves the load/unload swaps on an 8 GB card.
    Task.SEGMENTATION: TaskProfile(
        ollama_model="qwen2.5:7b",
        temperature=0.0,
        max_tokens=800,
    ),
    Task.SPAN_CLASSIFICATION: TaskProfile(
        ollama_model="qwen2.5:7b",
        temperature=0.0,
        max_tokens=1024,
    ),
    Task.SENTIMENT: TaskProfile(
        ollama_model="qwen2.5:7b",
        temperature=0.0,
        max_tokens=512,
    ),
    # Needs the same cultural-naming prior as NER (the roster it picks from is
    # xianxia-style names), so qwen2.5:7b locally. Unlike adjudication this is
    # not a hard call between close identity candidates -- it is "does the
    # surrounding text name one of these N established characters" -- so the
    # cheaper Haiku tier is deliberately used on the API backend rather than
    # Sonnet, mirroring the local/API cost split the module already makes
    # elsewhere for tasks that do not need the strongest model.
    Task.SPEAKER_ATTRIBUTION: TaskProfile(
        ollama_model="qwen2.5:7b",
        temperature=0.0,
        max_tokens=300,
    ),
    # Cultural knowledge again: judging a xianxia character's age band and
    # register from their dialogue needs the same priors NER does (an "Elder"
    # is old, a "Young Master" is not, and neither is stated outright).
    # Budget is not a concern here the way it is for per-chapter stages --
    # this fires once per *prominent entity*, so a 199-chapter novel with an
    # 82-entity cast is well under a hundred calls for the whole book.
    Task.CHARACTER_PROFILE: TaskProfile(
        ollama_model="qwen2.5:7b",
        temperature=0.0,
        max_tokens=500,
    ),
    # Reading appearance out of scattered narration needs the same cultural
    # priors NER does (xianxia robe/insignia vocabulary is not everyday
    # English), and the same fires-once-per-entity budget as
    # CHARACTER_PROFILE above.
    #
    # **qwen2.5:7b, not the 14b originally specified for this stage.** A 14B
    # q4 is ~9 GB of weights against Section 3's 8 GB card and this file's own
    # VRAM_BUDGET_FRACTION (0.70 -> ~5.7 GB), so it cannot be resident here
    # at all -- naming it would fail `models_required`'s preflight rather
    # than degrade quietly, which is the right failure but not a usable
    # stage. Revisit if the hardware constraint changes.
    Task.APPEARANCE_EXTRACTION: TaskProfile(
        ollama_model="qwen2.5:7b",
        temperature=0.0,
        # 600 was sized for a flat {key: value} response. The citation-forced
        # schema (`appearance_extract.py::AttributeClaim`) doubles that: every
        # key now costs a quoted source sentence as well as a value, and a
        # truncated JSON object fails validation outright rather than
        # degrading -- so this must cover the citation cost, not just the
        # values.
        max_tokens=1200,
    ),
    # The reader pass reads whole windows and answers one entry per tagged quote.
    # 1500 tokens covers ~40 tags of {"tag", "speaker"}; a truncated JSON object
    # fails validation outright, so this is sized for the longest window.
    Task.READER: TaskProfile(
        # Overridable so a model can be compared on every reference chapter without editing code
        # (`scripts/eval/reader_ablation.py`). Default gemma2:9b, not D2's original qwen2.5:7b: on all 16 reference
        # chapters it gave 339 vs 282 correct speakers (decisions D19), at 2.75x the time, and still fits the 8 GB card.
        ollama_model=os.environ.get("ECHOTALES_READER_MODEL", "gemma2:9b"),
        temperature=0.0,
        max_tokens=1500,
    ),
    # Deciding what to draw is a creative call, not an extraction.
    # gemma2:9b over qwen2.5:7b here: measured on RI ch1, qwen2.5:7b at
    # temperature 0.4 ignored explicit negative rules in the system prompt
    # (invented "warrior women", copied the layout "X" placeholder verbatim,
    # described appearance details not in the passage).  gemma2:9b has
    # stronger instruction-following on constrained creative tasks.
    # Temperature lowered to 0.2: enough variation to avoid a flat chapter,
    # not so much that rule violations become likely.
    Task.PANEL_DIRECTION: TaskProfile(
        ollama_model="gemma2:9b",
        temperature=0.2,
        max_tokens=500,
    ),
    # Same cultural-knowledge requirement as NER -- a cultivation rank and a
    # sect's hierarchy are xianxia vocabulary -- and the same once-per-entity
    # budget as the other profile stages. Temperature 0: this is extraction,
    # not invention, and the whole point is that it does not embellish.
    Task.WORLD_FACTS: TaskProfile(
        ollama_model="qwen2.5:7b",
        temperature=0.0,
        max_tokens=900,
    ),
    # Storyboard director (MANHWA_DIRECTING_PATTERNS.md grammar). Model picked by measurement on RI ch1
    # (docs/results/STORYBOARD_DIRECTOR.md); overridable so the bake-off needs no code edit. Temperature low: the
    # validators reject rule breaks, so variety is not worth the extra malformed panels. 3000 tokens covers ~14
    # panels of the compact schema; a truncated JSON object fails validation outright.
    Task.STORYBOARD: TaskProfile(
        ollama_model=os.environ.get("ECHOTALES_STORYBOARD_MODEL", "gemma2:9b"),
        temperature=0.2,
        max_tokens=3000,
    ),
    # Caption pass: rewording is a constrained-creative call like the director, so the director's model, and low
    # temperature because `captions.py` rejects any caption that adds a name or number, so variety only buys rejects.
    # 1200 tokens covers 8 panels x ~3 narration lines of {panel_id, letter_index, action, display_text}.
    Task.CAPTION: TaskProfile(
        ollama_model=os.environ.get("ECHOTALES_STORYBOARD_MODEL", "gemma2:9b"),
        temperature=0.1,
        max_tokens=1200,
    ),
    # Staging pass: the director's model again, so no swap. Temperature 0 because a resumed render must get the same
    # board back: a changed board changes the run digest and redraws the whole chapter.
    Task.STAGING: TaskProfile(
        ollama_model=os.environ.get("ECHOTALES_STORYBOARD_MODEL", "gemma2:9b"),
        temperature=0.0,
        max_tokens=1500,
    ),
    # The two-beat colour and crowd ablation needed a source-specific palette and dress pass.
    Task.WORLD_PROFILE: TaskProfile(
        ollama_model="qwen3:8b",
        temperature=0.0,
        max_tokens=1400,
    ),
    # A narrow yes/no read over one passage the regexes already flagged --
    # "is this the moment, or a reference back to it" -- so the cheap API
    # tier, mirroring SPEAKER_ATTRIBUTION's split rather than ADJUDICATION's.
    # Fires only on lexical hits, which are rare: a whole novel produces a
    # handful, not one per entity.
    Task.PERSONA_SPLIT: TaskProfile(
        ollama_model="qwen2.5:7b",
        temperature=0.0,
        max_tokens=250,
    ),
}

#: Weights must not exceed this fraction of total VRAM, leaving room for the
#: KV cache and the CUDA context. 0.70 of 8 GB is ~5.7 GB, which accommodates a
#: 7B q4 (~4.7 GB) plus an 8k-context cache without spilling.
VRAM_BUDGET_FRACTION = 0.70


def profile_for(task: Task) -> TaskProfile:
    return TASK_PROFILES[task]


def models_required(backend: str, tasks: set[Task] | None = None) -> set[str]:
    """Every model the configured backend needs, or only those `tasks` use.

    Used by the preflight check so a missing pull fails at startup with a
    `ollama pull` command rather than mid-run on chapter 140. A stage that
    uses one task passes it: `echotales render` was refused over `llama3:latest`
    (segmentation, sentiment) though it only ever calls the panel director
    (2026-10-18, first real render under the genre profiles).
    """
    profiles = TASK_PROFILES if tasks is None else {t: TASK_PROFILES[t] for t in tasks}
    return {p.ollama_model for p in profiles.values()}
