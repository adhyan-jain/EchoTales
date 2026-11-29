"""One reference image per character, for identity-consistent panels.

The gap this closes: nothing had ever generated a reference image for any
character, so IP-Adapter conditioning in `render/panels.py` had nothing to
condition *against* and every panel re-rolled a new face. A reference sheet
is the anchor that makes "the same character across panels" mean anything.

**Built from the appearance attributes, not from the prose.**
`resolve/appearance_extract.py` already turned scattered narration into
structured `Attribute` rows; this stage only has to phrase them. That split
matters: appearance is extracted once per novel and reused by every
downstream visual consumer, rather than each of them re-reading the text.

**Regenerated only when the appearance changes.** A digest of the character's
appearance attributes is stored alongside the image path, and generation is
skipped when the digest still matches -- re-generating every principal on
every run is not viable at a few seconds of GPU time each, and the source
data changes far more rarely than the pipeline is run.

**Prominence decides the budget**, as `docs/design/plans.md` Phase 8 always specified:
principals get a full detailed sheet, recurring characters a shorter prompt,
and incidental characters no reference image at all (they fall back to the
archetype/faction defaults in `persona/attire.py`, which is what those tiers
exist for).

The engine is `render/panels.py`'s `PanelImageEngine` protocol, unchanged --
a reference sheet is one more text-to-image call, and giving it its own
parallel backend abstraction would mean two places to wire every new
checkpoint.
"""

from __future__ import annotations

import functools
import hashlib
import logging
from dataclasses import dataclass, field
from pathlib import Path

from echotales.core.enums import (
    OBSERVER_READER,
    AssertedBy,
    Prominence,
    TargetKind,
    TruthStatus,
)
from echotales.core.interval import FuzzyInterval
from echotales.core.models import Attribute
from echotales.core.store import Store
from echotales.pipeline import paths
from echotales.pipeline.persona.attire import (
    reference_anchor,
    reference_style,
    resolve_appearance,
)
from echotales.pipeline.persona.canon import apply_canon
from echotales.pipeline.persona.prompt import fit_to_budget
from echotales.pipeline.persona.split import bodies_of, standing_values

log = logging.getLogger(__name__)

#: Attribute key holding the generated sheet's path.
REFERENCE_PATH_KEY = "reference_image_path"

#: Attribute key holding the digest of the appearance data that produced it.
#: Its whole job is cache invalidation -- see the module docstring.
REFERENCE_DIGEST_KEY = "reference_appearance_digest"

#: Appearance keys, in the order they read naturally in a prompt. Not the
#: same order as `appearance_extract.APPEARANCE_KEYS`, which is the storage
#: vocabulary; this is a sentence.
_PROMPT_ORDER = (
    "height_build",
    "hair_color",
    "hair_style",
    "eye_color",
    "skin_tone",
    "distinguishing_features",
    "typical_attire",
    "rank_insignia",
)

#: The style contract. Non-negotiable per the brief: the output must be
#: inked black-and-white manga.
#:
#: **"character reference sheet" is deliberately absent.** It reads to the
#: model as a literal instruction to draw a *sheet* -- the first real
#: generation came back as a collage of twelve thumbnail poses, which is
#: the worst possible IP-Adapter input: the adapter needs one clear face to
#: lock onto, and given twelve small ones it locks onto none of them. What
#: this stage wants is a single portrait that happens to serve as a
#: reference, not a page of model sheets.
#: **Three-quarter, not an upper-body crop.** The sheet was asking for
#: "upper body portrait", and a bust crop discards the two things that
#: identify a xianxia character in silhouette: the length of the hair and
#: the shape of the robe. Measured on the first real cast -- a sheet showing
#: shoulders and up, for a protagonist whose canon description is
#: waist-length hair, so the sheet could not carry the feature the panels
#: were supposed to inherit from it.
#:
#: Three-quarter rather than full body because IP-Adapter needs a clear
#: face to lock onto -- the reference-sheet-as-collage failure was exactly
#: a face too small to read. Head-to-thigh keeps the face large and still
#: shows the hair falling past the waist.
#:
#: **Vocabulary matches `persona/prompt.py` deliberately**, including the
#: terms that moved to the negative side there: "rich colors, cinematic
#: lighting, masterpiece, best quality" were in this string while the panel
#: prompt was rejecting them, so the sheet and the panels conditioned on it
#: were asking for opposite pictures. That divergence is the failure mode
#: `prompt.py`'s docstring warns about, found in this file.
#: The framing and medium, short enough to lead every sheet prompt. Split
#: out of `REFERENCE_STYLE` for the same reason panel framing was split out
#: of the panel style: the appearance clause alone is ~65 of the 75
#: available tokens, so anything appended after it is dropped -- and what
#: was being dropped was the three-quarter framing and the ink-painting
#: medium, i.e. the entire point of the style string.
#: **Now per-novel** (`persona/attire.py::reference_anchor`/`reference_style`)
#: -- these used to be the RI-only text hardcoded here and shared by every
#: novel, the same bug `persona/prompt.py::STYLE_ANCHOR` had. RI's table
#: entry keeps this exact original vocabulary, so nothing changes for RI.
# Tried dropping "serious cold expression ... sharp features" in favour of
# neutral framing-only language, reasoning that it fought characters
# described as plain/ordinary. Reverted: the author's own visual judgement
# on the resulting images was that they were worse on every axis except
# clothing colour, which was the actual bug (see `canon.py`'s
# `CANON_APPEARANCE`, now fixed there instead of here).

#: The xianxia-specific part of `_REFERENCE_NEGATIVE_PARTS`, swapped for the novel's genre (`persona/genre.py`).
_REFERENCE_CULTURE_PART = "school uniform, modern clothing, cherry blossoms, birds"

#: Ordered most-discriminating first and fitted to CLIP's 77 tokens, same
#: as `prompt.py::negative_for`. The collage terms lead because that is the
#: failure that destroys a sheet's whole purpose: IP-Adapter handed twelve
#: small faces locks onto none of them.
_REFERENCE_NEGATIVE_PARTS = (
    "multiple views, character sheet, multiple poses, collage, grid",
    "two people, crowd, extra limbs, deformed hands",
    "chibi, cute, moe, kawaii, big round eyes, child",
    "photorealistic, 3d render, western comic",
    "rich colors, oversaturated, glossy, plastic skin",
    _REFERENCE_CULTURE_PART,
    "watermark, text, speech bubble",
)


@functools.cache
def _fitted(parts: tuple[str, ...]) -> str:
    return fit_to_budget(list(parts))


def reference_negative(novel_id: str | None = None) -> str:
    """The fitted negative prompt, computed on first use (cached on the final parts).

    It was a module constant, so importing anything under `persona` (the web server's reader-cast and character
    routes only want `split.py`) loaded the CLIP tokenizer, transformers and torch: 3.5 s and torch's RAM on the
    first Read-page request, measured 2026-10-17. Its culture line forbade modern clothing for every novel, which is
    what ORV's modern-day cast must wear; with `novel_id` that line comes from the novel's genre. The cache is keyed
    on the parts, not the novel id: the genre is a setting that can change while the server runs, and a cache keyed
    on the id kept the old genre's negative until restart (code review, 2026-10-18).
    """
    parts = list(_REFERENCE_NEGATIVE_PARTS)
    if novel_id is not None:
        from echotales.pipeline.persona.genre import profile

        culture = profile(novel_id).negative_culture
        parts = [culture if p == _REFERENCE_CULTURE_PART else p for p in parts]
    return _fitted(tuple(p for p in parts if p))


@dataclass(slots=True)
class ReferenceReport:
    novel_id: str
    generated: int = 0
    reused_cached: int = 0
    skipped_no_appearance: int = 0
    skipped_incidental: int = 0
    engine: str = "stub"
    paths: dict[str, str] = field(default_factory=dict)

    def summary(self) -> str:
        return (
            f"{self.novel_id}: {self.generated} reference sheets generated "
            f"({self.engine}), {self.reused_cached} reused from cache\n"
            f"  skipped: {self.skipped_incidental} incidental, "
            f"{self.skipped_no_appearance} with no appearance data"
        )


def appearance_of(
    store: Store,
    persona_id: str,
    *,
    standing_only: bool = True,
    position: float | None = None,
) -> dict[str, str]:
    """Appearance attributes for a persona, key -> value.

    Later attestations win on a repeated key: `appearance_extract` appends
    rather than overwrites (a scar is added later), so the most recent row
    is the current reading -- among those attested by `position`, when one
    is given.

    `standing_only` (the default) drops `TRANSIENT_KEYS` -- a character's
    injuries belong to the scene that caused them, not to their face. This
    is the second half of the consistency guarantee: the extractor is asked
    to keep condition out of the identity fields, and this drops it again
    at the boundary in case the model ignored the instruction. A reference
    sheet built from a character's worst day would redraw them wounded in
    every chapter thereafter.

    `position` (a chapter number) excludes any attribute whose interval
    starts after it -- **temporal leakage otherwise**: without this, a
    chapter 5 panel can pick up a scar the text doesn't reveal until chapter
    100, because a flat read has no notion of "known yet". Reference sheets
    (`generate_references`) call this with no position -- a sheet is meant
    to be the character's canonical, whole-novel appearance, not a snapshot.
    Panel-time reads (`render/panels.py::character_looks`) must pass the
    panel's own chapter.
    """
    from echotales.pipeline.resolve.appearance_extract import (
        APPEARANCE_KEYS,
        TRANSIENT_KEYS,
    )

    allowed = set(APPEARANCE_KEYS)
    if standing_only:
        allowed -= set(TRANSIENT_KEYS)

    # The row whose story interval began latest wins; learned time only breaks a tie. Learned-latest alone made a
    # default trait stated late (blue eyes, chapter 12, true from chapter 1) override a change that happened earlier in
    # the story (hair gone white in chapter 8). Rows that share a story start (the prefix-causal revisions) still go to
    # the latest learned, as before.
    best: dict[str, tuple[float, object, str]] = {}
    for attr in store.get_attributes(TargetKind.PERSONA, persona_id):
        if attr.key not in allowed or not attr.is_standing or not attr.value:
            continue
        if position is not None and attr.interval.from_lb > position:
            continue
        prev = best.get(attr.key)
        if prev is None or (attr.interval.from_lb, attr.learned_at_pos) >= (prev[0], prev[1]):
            best[attr.key] = (attr.interval.from_lb, attr.learned_at_pos, attr.value)
    return {key: value for key, (_from, _learned, value) in best.items()}


def _demographics(
    store: Store, persona_id: str, *, novel_id: str = "", entity_id: str = "",
    position: float | None = None,
) -> tuple[str, str]:
    """`(gender, age_band)` from the trait profile `persona/build.py` wrote.

    **Falls back to pronoun evidence when the stored gender is `unknown`.**
    That column is as stale as `Self.prominence` in existing databases --
    measured on RI, Fang Yuan himself reads `unknown` -- and an unknown
    gender is not a harmless default here the way it is for voice casting:
    `build_reference_prompt` degrades to "person", and an anime checkpoint
    handed "person" draws a woman. The protagonist of a 199-chapter novel
    came out female on the first real run.

    `traits.py::gender_from_pronouns` is the existing answer to exactly this
    question (English translation makes narration unavoidably gendered even
    when the name and honorifics state nothing), so it is consulted rather
    than reimplemented -- and it returns `None` on thin or mixed evidence,
    which is preserved as `unknown` rather than forced.

    `position` (a panel's story position) drops facts whose interval starts
    later, the same rule `appearance_of` applies: without it a gender first
    stated at chapter 100 already changed a chapter-5 panel's count tags
    (2026-09-27, found by `test_generation_state_wiring.py`). Reference sheets
    pass none -- a sheet is the whole-novel canonical look.
    """
    attrs = standing_values(store, persona_id, position=position)
    gender = attrs.get("gender", "unknown")
    age_band = attrs.get("age_band", "adult")

    if gender == "unknown" and novel_id and entity_id:
        from echotales.pipeline.persona.traits import gender_from_pronouns
        from echotales.pipeline.resolve.appearance_extract import (
            gather_appearance_passages,
        )

        passages = gather_appearance_passages(store, novel_id, entity_id)
        inferred, _reason = gender_from_pronouns(passages)
        if inferred:
            gender = inferred

    # **Same treatment for age, and it must be scoped to *this body*.**
    # `age_band` had no evidence path at all -- nothing ever overrode the
    # `"adult"` default -- so RI's reborn fifteen-year-old was prompted as a
    # grown man on every panel and every reference sheet. Unlike gender, age
    # differs *between bodies* of the same character, so the evidence has to
    # come from this persona's own chapters: pooling both bodies would let
    # the 500-year-old's chapters answer for the teenager's.
    if age_band == "adult" and novel_id and entity_id:
        from echotales.pipeline.persona.traits import age_band_from_text
        from echotales.pipeline.resolve.appearance_extract import (
            _chapters_by_body,
        )
        from echotales.pipeline.resolve.appearance_extract import (
            gather_appearance_passages as _passages,
        )

        scoped = dict(_chapters_by_body(store, novel_id, entity_id, None))
        chapters = scoped.get(persona_id)
        body_passages = _passages(
            store, novel_id, entity_id, allowed_chapters=chapters
        )
        if body_passages:
            inferred_age, _why = age_band_from_text(body_passages)
            if inferred_age:
                age_band = inferred_age

    # Consult ALL extracted apparent_age and hair/feature cues across the persona's
    # chapters when age_band is still "adult" (a single later action/expression row
    # in appearance_of must not erase an earlier "white hair all over" / "old").
    if age_band == "adult":
        all_attrs = [
            a for a in store.get_attributes(TargetKind.PERSONA, persona_id)
            if a.value and (position is None or a.interval.from_lb <= position)
        ]
        app_ages = " ".join(a.value.casefold() for a in all_attrs if a.key == "apparent_age")
        hair_feats = " ".join(
            a.value.casefold() for a in all_attrs if a.key in ("hair_color", "distinguishing_features")
        )
        if any(w in app_ages for w in ("old", "elder", "aged", "senior", "ancient")) or any(
            w in hair_feats for w in ("white hair", "grizzled", "grey hair", "gray hair", "wrinkled", "white beard")
        ):
            age_band = "elder"
        elif "middle" in app_ages:
            age_band = "middle_aged"
        elif any(w in app_ages for w in ("teen", "youth", "adolescent", "boy", "girl")):
            age_band = "youth"
        elif any(w in app_ages for w in ("child", "kid", "infant")):
            age_band = "child"

    ent = store.get_self(entity_id) if entity_id else None
    cname = (ent.canonical_label if ent is not None else "").casefold()
    if age_band == "adult" and cname:
        if any(w in cname for w in ("old ", "elder", "grandma", "grandpa", "ancestor", "patriarch")):
            age_band = "elder"
        elif any(w in cname for w in ("young master", "young lady", "little ")):
            age_band = "youth"
    if gender == "unknown" and cname:
        if any(w in cname for w in ("lady ", "miss ", "sister ", "aunt", "mother ", "grandma", "matriarch")):
            gender = "female"
        elif any(w in cname for w in ("lord ", "sir ", "brother ", "uncle", "father ", "grandpa", "young master", "monk")):
            gender = "male"

    return gender, age_band


def body_age_years(
    store: Store, persona_id: str, *, novel_id: str, entity_id: str, position: float | None = None,
) -> int:
    """The age in years this body is stated to have, or 0: a reader-stored `age` fact first, else the youngest age
    stated in the passages of this body's own chapters (the scoping `_demographics` uses for the band).

    Why a number and not only the band: "youth" cannot make an image model draw a boy of fifteen, "a 15-year-old boy" can
    (RI's reborn body, owner review 2026-11-19)."""
    from echotales.pipeline.persona.traits import age_years_from_text
    from echotales.pipeline.resolve.appearance_extract import (
        _chapters_by_body,
        gather_appearance_passages,
    )

    stored = standing_values(store, persona_id, position=position).get("age", "")
    if stored.strip().isdigit():
        return int(stored)
    scoped = dict(_chapters_by_body(store, novel_id, entity_id, None))
    passages = gather_appearance_passages(store, novel_id, entity_id, allowed_chapters=scoped.get(persona_id))
    return age_years_from_text(passages) or 0


def build_reference_prompt(
    label: str,
    appearance: dict[str, str],
    *,
    gender: str = "unknown",
    age_band: str = "adult",
    detailed: bool = True,
    with_style: bool = True,
    solo: bool = True,
    crowd: bool = False,
    novel_id: str = "",
) -> str:
    """Phrase a character's stored appearance as a generation prompt.

    `detailed=False` (recurring characters) keeps only the strongest identity
    cues, which is the whole point of the prominence tiering: a walk-on does
    not need -- and has not got the evidence to support -- a full sheet.

    **`solo=False` for anything but an actual reference sheet.** This
    function is reused by `render/panels.py::character_looks` to phrase a
    character's clause *inside a scene panel's prompt*, and the "solo" tag
    was leaking through there unconditionally -- a real, confirmed bug:
    RI ch1's opening panel prompt read "...1boy, solo, male... a xianxia
    mountain stronghold..., warlords with drawn swords..." in the same
    string, and the generated image was a single clean solo portrait with
    no warlords, no wound, no crowd at all. `solo` is a strongly-weighted
    anime-tag token on this checkpoint (see below) and was overriding
    everything else in the prompt describing other people in frame.
    Reference-sheet generation (`generate_references`) always wants
    `solo=True`; panel prompts embedding a cast member never do.
    """
    parts: list[str] = []

    # Danbooru-style tags first. Anime/manga checkpoints are trained on that
    # vocabulary and weight `1boy`/`1girl` far more strongly than the plain
    # English word -- and this is the token that decides whether the
    # protagonist comes out male, so it leads the prompt rather than sitting
    # inside a descriptive clause. `solo` reinforces the single-figure
    # framing that `REFERENCE_STYLE` is also asking for -- but only when
    # actually generating a reference sheet; see the `solo` param docs.
    # **`crowd=True` drops the numeric headcount.** "1boy" is a Danbooru
    # count tag meaning *exactly one male*, and this checkpoint weights it
    # far above any English phrasing -- so a panel whose prompt also said
    # "surrounded by armed warlords and warrior women" rendered one man
    # alone on a mountainside. Only resolved characters reach this clause,
    # and a mob never resolves, so the count was systematically wrong for
    # exactly the scenes that needed other people in them. Same failure as
    # the `solo` tag above, one layer along.
    if gender == "male":
        head = "male" if crowd else ("1boy, solo, male" if solo else "1boy, male")
    elif gender == "female":
        head = "female" if crowd else ("1girl, solo, female" if solo else "1girl, female")
    else:
        head = "androgynous person" if (crowd or not solo) else "solo, androgynous person"
    parts.append(head)

    if age_band != "adult":
        parts.append(age_band)

    # **The short form still has to carry build, eyes and demeanour.**
    # Trimming it to hair and attire saved the tokens that let a panel show
    # its scene, but it dropped exactly the traits that make this character
    # himself: reviewed panels came back as a bulked, bright-eyed "righteous
    # warrior" for a lean demonic cultivator whose canon says "cold and
    # narrow eyes ... deep as the abyss". Build and eye colour are a handful
    # of tokens and they are the difference between the right character and
    # a generic hero.
    keys = (
        _PROMPT_ORDER
        if detailed
        else (
            "height_build",
            "hair_color",
            "hair_style",
            "eye_color",
            # `distinguishing_features` stays out: it is by far the longest
            # value ("aged, hollow-cheeked, cold expressionless stare,
            # utterly ruthless demeanour") and putting it back cost ~25
            # tokens, which is the scene again. Demeanour is carried by
            # `_NEGATIVE_PHYSIQUE` instead, where it costs the positive
            # prompt nothing.
            "typical_attire",
        )
    )
    for key in keys:
        value = appearance.get(key)
        if not value:
            continue
        if key == "hair_color":
            # Merged with hair_style below when both are present, so a
            # prompt reads "long black hair", not "black, long hair".
            continue
        if key == "hair_style":
            colour = appearance.get("hair_color", "")
            # Canon styles read as full phrases ("very long straight hair
            # down to the waist"); appending "hair" to those produced
            # "...down to the waist hair".
            phrase = f"{colour} {value}".strip()
            if "hair" not in value.casefold():
                phrase = f"{phrase} hair"
            parts.append(phrase)
        elif key == "eye_color":
            parts.append(f"{value} eyes")
        elif key == "typical_attire":
            parts.append(f"wearing {value}")
        else:
            parts.append(value)

    if appearance.get("hair_color") and not appearance.get("hair_style"):
        parts.append(f"{appearance['hair_color']} hair")

    if not with_style:
        return ", ".join(p for p in parts if p)

    # Priority order, fitted to CLIP's 77 tokens. The headcount tag and the
    # framing/medium anchor lead because losing them changes *what kind of
    # picture this is*; the appearance follows; the style elaboration goes
    # last because it is the cheapest thing to lose. Before this, appearance
    # ran to ~65 tokens and the style never reached the model at all.
    head, *appearance_parts = parts
    return fit_to_budget([
        head, reference_anchor(novel_id), *appearance_parts, reference_style(novel_id),
    ])


def _digest(prompt: str) -> str:
    return hashlib.sha256(prompt.encode("utf-8")).hexdigest()[:16]


def _seed_for(entity_id: str, base: int) -> int:
    """A stable seed unique to this character.

    Derived from the entity id rather than `random`, so the same character
    regenerates to the same face on any machine and in any run -- the whole
    point of a reference sheet. Mixed with `base` so a caller can shift the
    entire cast to a different draw without losing per-character
    separation.
    """
    digest = hashlib.sha256(f"{base}:{entity_id}".encode()).hexdigest()
    return int(digest[:8], 16)


def _write_marker(
    store: Store, novel_id: str, persona_id: str, key: str, value: str, entity: object
) -> None:
    store.add_attribute(
        novel_id,
        Attribute(
            target_kind=TargetKind.PERSONA,
            target_id=persona_id,
            key=key,
            value=value,
            interval=FuzzyInterval.open_ended(
                entity.first_attested_pos.chapter,  # type: ignore[attr-defined]
                last_evidence=entity.first_attested_pos.chapter,  # type: ignore[attr-defined]
            ),
            learned_at_pos=entity.first_attested_pos,  # type: ignore[attr-defined]
            observer_id=OBSERVER_READER,
            asserted_by=AssertedBy.INFERENCE,
            truth_status=TruthStatus.INFERRED,
        ),
    )


def generate_references(
    novel_id: str,
    store: Store,
    *,
    engine: object | None = None,
    out_dir: str | Path | None = None,
    top: int | None = None,
    include_recurring: bool = True,
    width: int = 768,
    height: int = 1024,
    seed: int = 0,
    reference_transition_mode: str = "txt2img",
) -> ReferenceReport:
    """Generate one cached reference sheet per prominent character.

    `top` limits the run to the N most-mentioned eligible characters, which
    is how a first pass gets reviewed before committing GPU time to a full
    cast.

    **`reference_transition_mode` is experimental and opt-in only, default
    `"txt2img"` (unchanged behaviour).** Every existing call site omits it
    and gets exactly the independent-generation-per-body behaviour this
    module has always had. `"img2img"` is the only other value: for the
    *second and later* body of a split character (`persona/split.py`'s
    `bodies_of` -- a regression, transmigration, possession, or permanent
    injury), instead of an independent txt2img draw it runs an img2img pass
    guided by the *previous* body's own reference image, so the new body's
    sheet is a transform of the old one rather than an unrelated roll.
    Built to close a measured drift problem (adjacent body-states of one
    character coming out with different attire/palette because they share
    no generation history), not to reintroduce IP-Adapter -- HANDOFF 4.47
    removed that permanently for a different, specific, documented reason
    (colour/composition contamination that did not generalise across
    novels) and this does not touch that decision or its engines' default
    path. An engine with no img2img support for `request.init_image`
    degrades to plain txt2img (see `PanelImageRequest.init_image`'s
    docstring), which is why it is safe to pass unconditionally to
    `_generate_one` rather than feature-detecting the engine here.
    """
    if reference_transition_mode not in ("txt2img", "img2img"):
        raise ValueError(
            f"unknown reference_transition_mode {reference_transition_mode!r}; "
            "expected 'txt2img' or 'img2img'"
        )
    from echotales.pipeline.render.panels import get_engine
    from echotales.pipeline.resolve.appearance_extract import eligible_prominence

    engine = engine or get_engine("stub")
    from echotales.pipeline.persona.genre import use_store_genre

    use_store_genre(store, novel_id)  # every style lookup below is keyed by novel id only
    # The novel-scoped folder already names the novel; the old default
    # (`data/references`) needed the extra level, `data/novels/<CODE>/references` does not.
    out_dir = Path(out_dir) if out_dir is not None else paths.asset_dir(novel_id, "references")
    report = ReferenceReport(novel_id=novel_id, engine=getattr(engine, "name", "?"))
    prune_invalid_characters(store, novel_id)

    people = [e for e in store.all_selves(novel_id) if e.kind.is_person]
    ranked = sorted(
        people, key=lambda e: -store.mention_count_for(novel_id, e.id)
    )

    eligible: list[tuple[object, Prominence]] = []
    for entity in ranked:
        prominence = eligible_prominence(store, novel_id, entity)
        if prominence is Prominence.INCIDENTAL:
            report.skipped_incidental += 1
            continue
        if prominence is Prominence.RECURRING and not include_recurring:
            continue
        eligible.append((entity, prominence))

    if top is not None:
        eligible = eligible[:top]

    # One sheet per **body**, not per character. A reborn or transmigrated
    # character has two personas with genuinely different appearances, and a
    # single sheet would condition every panel in the book on whichever one
    # happened to be extracted first. `bodies_of` returns exactly one entry
    # for the overwhelming majority of the cast, so this loop costs nothing
    # for characters who never change.
    for entity, prominence in eligible:
        bodies = [pid for pid, _interval in bodies_of(store, str(entity.id))]
        # Only relevant in img2img mode: the previous body's own image path,
        # threaded body-to-body so the second body transforms the first, the
        # third transforms the second, and so on. Populated from whatever
        # `_generate_one` actually wrote (fresh or reused-from-cache) --
        # not re-read from the store, since a cache hit and a fresh
        # generation both leave `image_path` valid on disk either way.
        prior_image: Path | None = None
        for persona_id in bodies or [f"{entity.id}:body1"]:
            written = _generate_one(
                store,
                novel_id,
                entity,
                persona_id,
                prominence,
                engine=engine,
                out_dir=out_dir,
                report=report,
                width=width,
                height=height,
                seed=seed,
                multi_body=len(bodies) > 1,
                init_image=(
                    prior_image if reference_transition_mode == "img2img" else None
                ),
            )
            if written is not None:
                prior_image = written

    store.conn.commit()
    return report


def _supports_img2img_subprocess(engine: object) -> bool:
    """True only for the SDXL-family engines that actually built the
    img2img path (`IllustriousEngine`/`NoobAIEngine`, see `render/panels.py`).
    `StubImageEngine` (tests, no GPU) and anything else must keep calling
    `generate()` in-process -- there is no OOM to dodge without a real GPU
    pipeline, and a subprocess would only add cost and a new failure mode.
    """
    return hasattr(engine, "_ensure_img2img_pipe")


def _run_img2img_subprocess(
    *,
    engine_name: str,
    prompt: str,
    out_path: Path,
    negative_prompt: str,
    width: int,
    height: int,
    seed: int,
    init_image: Path,
    transition_strength: float,
) -> None:
    """Run one img2img generation in a fresh process via `_img2img_worker.py`.

    See that module's docstring and EVOLUTION 4.55/4.56 for why this exists
    at all -- a fresh CUDA context is the only thing that reliably clears
    the fragmentation an in-process `empty_cache()` could not.
    """
    import json
    import subprocess
    import sys
    import tempfile

    from echotales.pipeline.persona import _img2img_worker

    payload = {
        "engine_name": engine_name,
        "prompt": prompt,
        "out_path": str(out_path),
        "negative_prompt": negative_prompt,
        "width": width,
        "height": height,
        "seed": seed,
        "init_image": str(init_image),
        "transition_strength": transition_strength,
    }
    with tempfile.NamedTemporaryFile(
        "w", suffix=".json", delete=False
    ) as handle:
        json.dump(payload, handle)
        request_path = handle.name

    try:
        result = subprocess.run(
            [sys.executable, _img2img_worker.__file__, request_path],
            capture_output=True,
            text=True,
        )
    finally:
        Path(request_path).unlink(missing_ok=True)

    if result.returncode != 0:
        raise RuntimeError(
            f"img2img subprocess failed (exit {result.returncode}) for "
            f"{out_path}:\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )


_NON_CHARACTER_LABELS = frozenset({
    "january", "february", "march", "april", "may", "june", "july", "august",
    "september", "october", "november", "december", "hehehe", "hahaha", "great immortal",
})


def prune_invalid_characters(store: Store, novel_id: str) -> list[str]:
    """Remove noise/month/onomatopoeia SELF entities and near-duplicate typo aliases from `store`."""
    from difflib import SequenceMatcher

    rows = store.conn.execute(
        "SELECT id, canonical_label, prominence FROM self_entity WHERE novel_id=? AND kind='SELF'",
        (novel_id,),
    ).fetchall()
    rank = {"PRINCIPAL": 3, "RECURRING": 2, "INCIDENTAL": 1}
    ordered = sorted(rows, key=lambda r: (-rank.get(r["prominence"], 0), len(r["canonical_label"])))
    kept: list[tuple[str, str]] = []
    to_remove: list[tuple[str, str]] = []
    for r in ordered:
        sid, name = r["id"], r["canonical_label"]
        norm_name = " ".join(name.casefold().split())
        if norm_name in _NON_CHARACTER_LABELS or len(norm_name) < 2:
            to_remove.append((sid, name))
            continue
        # Detect typo duplicates (e.g. "Flower Wink Monk" vs "Flower Wine Monk", "Tie Leng Xue" vs "Tie Xue Leng")
        is_dup = False
        tokens = sorted(norm_name.split())
        for _, kname in kept:
            knorm = " ".join(kname.casefold().split())
            if len(tokens) >= 2 and tokens == sorted(knorm.split()):
                is_dup = True
                break
            if len(norm_name) >= 10 and SequenceMatcher(None, norm_name, knorm).ratio() >= 0.90:
                is_dup = True
                break
        if is_dup:
            to_remove.append((sid, name))
        else:
            kept.append((sid, name))

    for sid, _ in to_remove:
        pids = [x[0] for x in store.conn.execute("SELECT persona_id FROM self_persona_binding WHERE self_id=?", (sid,)).fetchall()]
        for pid in pids:
            store.conn.execute("DELETE FROM attribute WHERE target_id=?", (pid,))
            store.conn.execute("DELETE FROM persona WHERE id=?", (pid,))
        store.conn.execute("DELETE FROM self_persona_binding WHERE self_id=?", (sid,))
        store.conn.execute("DELETE FROM ref_image_candidate WHERE self_id=?", (sid,))
        store.conn.execute("DELETE FROM alias_binding WHERE target_id=?", (sid,))
        store.conn.execute("DELETE FROM self_entity WHERE id=?", (sid,))
    if to_remove:
        store.conn.commit()
    return [name for _, name in to_remove]


def _fill_distinct_defaults(
    entity_id: str, appearance: dict[str, str], gender: str, age_band: str
) -> dict[str, str]:
    """Deterministically vary unstated hair/eye/attire traits per character ID so sparse cast don't look like clones."""
    import hashlib

    out = dict(appearance)
    h = int(hashlib.sha1(entity_id.encode("utf-8")).hexdigest()[:8], 16)
    if not out.get("hair"):
        if age_band == "elder":
            styles = ("silver-streaked topknot", "long grey hair", "white hair tied back", "thinning white hair")
        elif gender == "female":
            styles = ("long dark hair in twin braids", "high ponytail with hairpins", "shoulder-length black hair", "half-up flowing hair")
        else:
            styles = ("short cropped black hair", "shoulder-length dark hair", "neatly tied topknot", "messy dark bangs")
        out["hair"] = styles[h % len(styles)]
    if not out.get("eyes"):
        eyes = ("sharp dark eyes", "calm amber eyes", "narrow brown eyes", "intense black eyes", "cool grey eyes")
        out["eyes"] = eyes[(h >> 4) % len(eyes)]
    if not out.get("typical_attire"):
        robes = (
            "dark indigo clan robes with leather bracers",
            "slate-grey martial tunic and sash",
            "deep crimson-trimmed scholar robes",
            "forest-green cultivation robes",
            "ash-brown coarse linen robes",
            "charcoal-black robe with silver clasp",
        )
        out["typical_attire"] = robes[(h >> 8) % len(robes)]
    return out


def _generate_one(
    store: Store,
    novel_id: str,
    entity: object,
    persona_id: str,
    prominence: Prominence,
    *,
    engine: object,
    out_dir: Path,
    report: ReferenceReport,
    width: int,
    height: int,
    seed: int,
    multi_body: bool,
    init_image: Path | None = None,
) -> Path | None:
    """Generate (or reuse) the sheet for one body of one character.

    Returns the image path actually on disk for this body (fresh or
    cached), or `None` when there is no appearance data to generate from --
    the caller (`generate_references`) uses this as "the previous body's
    image" for the next body's img2img transition, so a skipped body simply
    leaves the chain unbroken rather than transitioning from nothing.
    """
    from echotales.pipeline.render.panels import PanelImageRequest

    appearance = appearance_of(store, persona_id)
    # Canon first: a reader beats an extractor. A novel's canon entries
    # describe characters the extractor never saw or had no passages for.
    appearance = apply_canon(
        novel_id,
        str(entity.canonical_label),  # type: ignore[attr-defined]
        appearance,
        persona_id,
    )
    gender, age_band = _demographics(
        store, persona_id, novel_id=novel_id, entity_id=str(entity.id)  # type: ignore[attr-defined]
    )
    if not appearance and gender == "unknown" and age_band == "adult":
        report.skipped_no_appearance += 1
        return None
    # Genre defaults + deterministic per-character variation for unstated traits so sparse cast stay distinct.
    appearance = resolve_appearance(novel_id, appearance)
    appearance = _fill_distinct_defaults(str(entity.id), appearance, gender, age_band)  # type: ignore[attr-defined]
    prompt = build_reference_prompt(
        entity.canonical_label,  # type: ignore[attr-defined]
        appearance,
        gender=gender,
        age_band=age_band,
        detailed=prominence is Prominence.PRINCIPAL,
        novel_id=novel_id,
    )
    # `init_image` is folded into the cache digest so that switching
    # `reference_transition_mode` between runs invalidates the cache rather
    # than silently reusing a txt2img-era sheet for an img2img-mode run (or
    # vice versa) -- the two are different generations of the same prompt.
    digest = _digest(prompt if init_image is None else f"{prompt}::img2img:{init_image}")

    stored = {
        a.key: a.value
        for a in store.get_attributes(TargetKind.PERSONA, persona_id)
        if a.is_standing
    }
    image_path = out_dir / f"{persona_id.replace(':', '_')}.png"

    if (
        stored.get(REFERENCE_DIGEST_KEY) == digest
        and image_path.exists()
    ):
        report.reused_cached += 1
        report.paths[_report_key(entity, persona_id, multi_body)] = str(image_path)
        from echotales.pipeline.persona.refimg import register_sheet_candidate

        register_sheet_candidate(
            store,
            novel_id=novel_id,
            self_id=str(entity.id),  # type: ignore[attr-defined]
            persona_id=persona_id,
            image_path=image_path,
            character_label=str(entity.canonical_label),  # type: ignore[attr-defined]
            selected=False,
        )
        return image_path

    seed_for_body = _seed_for(persona_id, seed)
    # A body-state transition is a real physical change, not a style
    # reskin, so it gets more denoise room than `RefinedEngine`'s 0.35
    # restyle -- low enough to keep the same face and hair reading as the
    # same character, high enough that "younger" or an added permanent
    # injury actually lands. Not independently tuned per-transition-kind
    # yet; see this experiment's honest verdict in docs/HANDOFF.md before
    # promoting it.
    transition_strength = 0.5

    # **A real img2img transform runs in its own subprocess, never in this
    # one.** EVOLUTION 4.55: body1 (txt2img) and body2 (img2img) sharing one
    # process leaves too little VRAM headroom for body2's `vae.decode` on
    # this 7.65 GiB card -- an in-process `empty_cache()`+`gc.collect()`
    # mitigation got the denoise loop running but still OOM'd at decode,
    # because PyTorch's caching allocator does not hand every block back to
    # the driver even when cleared, and body1's run already fragmented that
    # same CUDA context. A subprocess gets a fresh CUDA context with none of
    # that fragmentation -- the only fix that actually closes the gap rather
    # than narrowing it. Gated on `_supports_img2img_subprocess`: the stub
    # engine (tests, no GPU) and any engine without `_ensure_img2img_pipe`
    # keep the original in-process call, unchanged.
    if init_image is not None and _supports_img2img_subprocess(engine):
        _run_img2img_subprocess(
            engine_name=getattr(engine, "name", "noobai"),
            prompt=prompt,
            out_path=image_path,
            negative_prompt=reference_negative(novel_id),
            width=width,
            height=height,
            seed=seed_for_body,
            init_image=init_image,
            transition_strength=transition_strength,
        )
    else:
        engine.generate(  # type: ignore[attr-defined]
            PanelImageRequest(
                prompt=prompt,
                out_path=image_path,
                negative_prompt=reference_negative(novel_id),
                width=width,
                height=height,
                # Per-*body*, not per-run: two characters sharing one seed
                # and a similar prompt come out looking like siblings, a
                # seed that moved between runs would redraw a face
                # downstream panels are already conditioned on, and two
                # bodies of one character must not come out as the same
                # face -- which is the entire point of splitting them.
                seed=seed_for_body,
                # Experimental body-state-transition path -- see this
                # module's `reference_transition_mode` docstring and
                # `PanelImageRequest.init_image`. `None` on every ordinary
                # call (body1 of any character, or any body generated in
                # the default `txt2img` mode), which keeps this call
                # byte-for-byte identical to before the flag existed.
                init_image=init_image,
                transition_strength=transition_strength,
            )
        )

    if stored.get(REFERENCE_PATH_KEY) != str(image_path):
        _write_marker(
            store, novel_id, persona_id, REFERENCE_PATH_KEY, str(image_path), entity
        )
    _write_marker(store, novel_id, persona_id, REFERENCE_DIGEST_KEY, digest, entity)

    report.generated += 1
    report.paths[_report_key(entity, persona_id, multi_body)] = str(image_path)
    from echotales.pipeline.persona.refimg import register_sheet_candidate

    register_sheet_candidate(
        store,
        novel_id=novel_id,
        self_id=str(entity.id),  # type: ignore[attr-defined]
        persona_id=persona_id,
        image_path=image_path,
        character_label=str(entity.canonical_label),  # type: ignore[attr-defined]
        selected=False,
    )
    return image_path


def _report_key(entity: object, persona_id: str, multi_body: bool) -> str:
    """How a generated sheet is named in the report.

    Unqualified for the ordinary one-body character, so existing output is
    unchanged; qualified by body when there is more than one, because two
    rows reading "Fang Yuan" would silently overwrite each other.
    """
    label = str(entity.canonical_label)  # type: ignore[attr-defined]
    return label if not multi_body else f"{label} [{persona_id.rsplit(':', 1)[-1]}]"


def reference_path_for(store: Store, persona_id: str) -> Path | None:
    """The stored reference sheet for a persona, if one exists on disk.

    Returns None rather than raising when the attribute points at a file
    that has since been deleted -- `render/panels.py` treats a missing
    reference as "fall back to prompt-only", which is a degradation, not a
    failure.
    """
    for attr in store.get_attributes(TargetKind.PERSONA, persona_id):
        if attr.key == REFERENCE_PATH_KEY and attr.is_standing and attr.value:
            path = Path(attr.value)
            if path.exists():
                return path
    return None


# Reveal-Aware Visual Memory (Phase 2): Scoped reference emission (PEP 562 lazy re-export)
def __getattr__(name: str) -> object:
    if name in ("emit_scoped_reference", "EmissionStatus", "ScopedEmissionResult"):
        import echotales.pipeline.persona.scoped_reference as _sr

        return getattr(_sr, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
