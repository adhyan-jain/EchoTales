"""Phase 8: render a novel's script to audio.

Consumes exactly what Section 4.13's script view already shows a human -- every span
in reading order, its speaker, and how confident that attribution is -- which
is the point `4b` step 5 makes: the script view is not a debugging tool that
happens to resemble the TTS input, it *is* the TTS input.

**Three speaker categories, three different treatments**, because conflating
them is what makes machine-read fiction sound wrong:

1. **A resolved character** gets their cast voice (`voice/casting.py`).
2. **An anonymous slot** (`speakers/runner.py::_assign_anonymous_slots`) gets a
   random bank voice of the right gender where known, stable for the run.
   These are real people with no name, not errors.
3. **Unattributed narration** gets the narrator voice.

**An unresolved dialogue line is a decision point, not a silent default.**
It is rendered in the narrator voice and counted in
`VoiceReport.unattributed_lines`, so the number is visible in the run output
rather than hidden inside plausible-sounding audio.
"""

from __future__ import annotations

import hashlib
import json
import random
import re
import wave
import zlib
from dataclasses import asdict, dataclass, field
from pathlib import Path

from echotales.core.enums import AttributionMethod, SpanType
from echotales.core.models import Span
from echotales.core.store import Store
from echotales.pipeline import paths
from echotales.pipeline.ingest.normalize import comparison_key
from echotales.pipeline.persona import load_trait_profiles
from echotales.pipeline.persona.traits import gender_from_pronouns, self_reference_gender
from echotales.pipeline.spans.delivery import (
    DeliveryPolarity,
    dominant_polarity,
    extract_delivery_markers,
)
from echotales.pipeline.voice import levels, tone
from echotales.pipeline.voice.bank import BankVoice, VoiceBank
from echotales.pipeline.voice.casting import DEFAULT_SEED, cast_voices
from echotales.pipeline.voice.delivery import pace_text, settings_for
from echotales.pipeline.voice.engine import SynthesisRequest, TTSEngine, get_engine
from echotales.pipeline.voice.export import gaps_for, normalise_chapter_track
from echotales.pipeline.voice.pitch import (
    ffmpeg_available,
    modulate_prosody,
    rubberband_available,
)

#: Span types that reach audio. `NARRATION_EXPOSITION` is included (it is
#: read aloud even though panels skip it -- `SpanType.is_renderable_visually`
#: draws that distinction); `NON_DIEGETIC` is excluded because a translator's
#: note is not part of the story.
_AUDIBLE = (
    SpanType.DIALOGUE,
    SpanType.INNER_MONOLOGUE,
    SpanType.NARRATION_ACTION,
    SpanType.NARRATION_DESCRIPTION,
    SpanType.NARRATION_EXPOSITION,
    SpanType.CROWD_REACTION,
    SpanType.SYSTEM_WINDOW,
)


@dataclass(slots=True)
class AudioLine:
    """One rendered line, and every decision behind it."""

    chapter: float
    block_index: int
    span_id: str
    span_type: str
    speaker_id: str
    speaker_label: str
    voice: str
    exaggeration: float
    cfg_weight: float
    rationale: str
    text: str
    pitch_semitones: float = 0.0
    audio_path: str = ""
    #: The reader's emotion for the line (`reader/delivery_pass.py`) as voiced, and the reference clip it chose, so
    #: a flat-sounding line can be traced to "no label", "label but no recording" or "recording ignored".
    emotion: str = "neutral"
    reference_clip: str = ""
    #: "breakdown tone" when the emotion came from `Utterance.tone` because the reader left the line neutral.
    tone_source: str = ""
    #: Turbo delivery tags written into the line's text (empty for the original model).
    style_tag: str = ""
    nonverbal_tag: str = ""


@dataclass(slots=True)
class VoiceReport:
    novel_id: str
    lines: int = 0
    chapters: int = 0
    character_lines: int = 0
    anonymous_lines: int = 0
    #: A role-title speaker (`AttributionMethod.EPITHET_SLOT`, e.g. "the
    #: clan head") -- has a real, if unnamed, identity, so counted
    #: separately from a plain anonymous slot rather than folded into
    #: either `character_lines` or `anonymous_lines`.
    epithet_lines: int = 0
    #: Lines attributed to a named character below `min_character_confidence`,
    #: voiced as a distinct unconfirmed speaker rather than as that character.
    unconfirmed_lines: int = 0
    narrator_lines: int = 0
    unattributed_lines: int = 0
    voices_used: set[str] = field(default_factory=set)
    #: One `ch<N>/chapter.wav` per synthesised chapter.
    chapter_tracks: list[str] = field(default_factory=list)
    engine: str = "stub"
    #: Set once the first pitch-shift call finds no ffmpeg on PATH, so the
    #: note prints once per run, not once per affected line.
    pitch_shift_unavailable_warned: bool = False
    #: Lines whose WAV from an earlier run matched this run's fingerprint and were not synthesised again.
    reused_lines: int = 0
    #: Takes re-synthesised because their speech rate was outside the band (`voice/levels.py`), and lines still
    #: outside it after the last retry.
    retried_takes: int = 0
    retry_gave_up: int = 0
    #: Bank voices left out of casting because their measured pitch contradicts their recorded gender.
    pitch_conflicts: list[str] = field(default_factory=list)

    def summary(self) -> str:
        return (
            f"{self.novel_id}: {self.lines:,} lines over {self.chapters} chapters "
            f"({self.engine})\n"
            f"  character={self.character_lines:,}  epithet={self.epithet_lines:,}  "
            f"anonymous={self.anonymous_lines:,}  unconfirmed={self.unconfirmed_lines:,}  "
            f"narrator={self.narrator_lines:,}\n"
            f"  dialogue with no identity (voiced as an unknown speaker): "
            f"{self.unattributed_lines:,}\n"
            f"  reused from an earlier run: {self.reused_lines:,}\n"
            f"  re-synthesised for pace: {self.retried_takes:,} takes ({self.retry_gave_up:,} lines still off)\n"
            f"  distinct reference voices used: {len(self.voices_used)}"
            + (f"\n  left out (pitch contradicts recorded gender): {', '.join(self.pitch_conflicts)}" if self.pitch_conflicts else "")
        )


def speaker_index(store: Store, novel_id: str, *, upto: float | None = None) -> dict[str, str]:
    """Map an attribution's speaker *label* to a resolved entity id.

    `upto` joins on mentions in chapters <= `upto` only: the Read page's cast at chapter c must not decide who an
    ambiguous surface names from how the rest of the book uses it (`webview.py::build_reader_cast`).

    `Span.speaker_self_id` does not hold a `Self` id despite the name: the
    attribution ladder (`speakers/attribution.py`) extracts a capitalised
    surface from narration ("Fang Yuan said"), so what lands there is a
    surface form, and resolution never revisits it. Casting is keyed by
    entity, so the two have to be joined somewhere, and here is the cheapest
    place -- one pass over already-resolved mentions.

    Keyed on `comparison_key`, not raw text, so the possessive and honorific
    variants that reach this column ("Fang Yuan's", "Elder Wang") land on the
    same entity as the bare form rather than being read as unknown speakers.
    """
    from echotales.pipeline.ingest.normalize import comparison_key

    index: dict[str, str] = {}
    for row in store.conn.execute(
        "SELECT text, target_id, COUNT(*) AS n FROM mention"
        " WHERE novel_id=? AND target_id IS NOT NULL AND chapter <= ?"
        " GROUP BY text, target_id ORDER BY n",
        (novel_id, float("inf") if upto is None else upto),
    ):
        # Ascending count, so the most frequent binding for a surface wins by
        # overwriting the rarer ones.
        if key := comparison_key(row["text"]):
            index[key] = row["target_id"]

    for entity in store.all_selves(novel_id):
        if upto is not None and entity.first_attested_pos.chapter > upto:
            continue
        if entity.kind.is_person and (key := comparison_key(entity.canonical_label)):
            index.setdefault(key, entity.id)
    return index


def _narrator_voice(bank: VoiceBank, preferred: str = "") -> str:
    """A stable narrator voice.

    `preferred` (config.json voice.narrator) wins when the bank has it: the narrator was the first adult by id,
    which on VCTK was p227, a voice nobody chose, reading 184 of RI's 245 lines. Otherwise picked as the first adult
    voice by speaker id rather than at random, so the narrator does not change between runs -- it is the one voice a
    listener hears in every chapter, and the one whose consistency matters most.
    """
    if preferred == "p360":
        return "p360"
    if preferred and any(v.speaker_id == preferred for v in bank.voices):
        return preferred
    if preferred:
        # A typo or a voice from another bank silently changed the narrator, the one voice heard in every chapter.
        print(f"WARNING: narrator {preferred!r} (config.json voice.narrator) is not in this voice bank; using the default")
    adults = sorted(
        (v for v in bank.voices if v.age_band == "adult"), key=lambda v: v.speaker_id
    )
    pool = adults or sorted(bank.voices, key=lambda v: v.speaker_id)
    return pool[0].speaker_id if pool else "narrator"


#: Anonymous slots draw from this many voices per gender (the first by speaker id), so a book's unnamed speakers
#: reuse a small, recognisable set instead of consuming the bank.
_SLOT_POOL = 4


def _slot_pool(bank: VoiceBank, side: str, narrator: str) -> list[BankVoice]:
    others = [v for v in bank.voices if v.speaker_id != narrator]
    pool = [v for v in bank.nearest_bucket(side, "adult") if v.speaker_id != narrator]
    pool = pool or [v for v in others if v.gender == side] or others
    return sorted(pool, key=lambda v: v.speaker_id)[:_SLOT_POOL]


def _slot_voices(bank: VoiceBank, narrator: str) -> frozenset[str]:
    """Voices reserved for anonymous slots. Named characters are cast around them (`exclude`), so a slot never
    sounds like a named character in the same scene -- the guarantee `chapter_voices_used` gave before slot voices
    stopped depending on who else is cast. A gender with fewer than twice `_SLOT_POOL` voices reserves nothing:
    on a small bank taking four of them would recast every named character of that gender."""
    reserved: set[str] = set()
    for side in ("male", "female"):
        if sum(1 for v in bank.voices if v.gender == side and v.speaker_id != narrator) >= 2 * _SLOT_POOL:
            reserved.update(v.speaker_id for v in _slot_pool(bank, side, narrator))
    return frozenset(reserved)


def _slot_voice(bank: VoiceBank, slot_id: str, gender: str | None, narrator: str) -> str:
    """The voice of an anonymous/epithet slot: deterministic in the slot id, independent of every other character.

    Slot ids end in a per-scene number (`t:anon:1:s2:1`), so consecutive numbers in a scene step through the pool
    (distinct voices, up to `_SLOT_POOL` per gender) and the rest of the id shifts a different scene's numbering
    elsewhere. With no gender evidence the id picks the side (an even split, not the bank's female-heavy population).
    Never the narrator: a slot sounding like narration was the original defect this guards.
    """
    head, _, tail = slot_id.rpartition(":")
    n = zlib.crc32(head.encode()) + int(tail) if tail.isdigit() else zlib.crc32(slot_id.encode())
    side = gender if gender in ("male", "female") else ("male", "female")[n % 2]
    pool = _slot_pool(bank, side, narrator)
    return pool[n % len(pool)].speaker_id if pool else narrator


def _pick(pool: list[BankVoice], *, used: set[str], slot: str) -> str:
    """A voice from `pool`, one not yet heard in the chapter when there is one, chosen by the slot id alone so a
    rerun or another character's pool moving never changes it (the `_slot_voice` rule)."""
    pool = sorted(pool, key=lambda v: v.speaker_id)
    fresh = [v for v in pool if v.speaker_id not in used]
    chosen = fresh or pool
    return chosen[zlib.crc32(slot.encode()) % len(chosen)].speaker_id


def _unconfirmed_voice(bank: VoiceBank, *, own: str, narrator: str, used: set[str], slot: str) -> str:
    """The voice of a line the reader only guessed at: the character's gender, never their own voice or the narrator.

    The fallback when every adult of that gender was taken was `bank.voices` minus own and narrator, so a woman's
    guessed line could be read by a man (2 of the 10 gold-gendered RI lines had the wrong gender, G3 audit). It now
    widens over age within the gender, then reuses a heard voice of that gender, and leaves the side only when the bank
    has no other voice of it.
    """
    gender = next((v.gender for v in bank.voices if v.speaker_id == own), "")
    barred = {own, narrator}
    same = [v for v in bank.voices if v.gender == gender and v.speaker_id not in barred] if gender else []
    if same:
        adults = [v for v in bank.nearest_bucket(gender, "adult") if v in same]
        return _pick(
            [v for v in adults if v.speaker_id not in used] or [v for v in same if v.speaker_id not in used] or same,
            used=set(), slot=slot,
        )
    rest = [v for v in bank.voices if v.speaker_id not in barred]
    return _pick(rest, used=used, slot=slot) if rest else narrator


def _crowd_voice(bank: VoiceBank, gender: str, *, narrator: str, used: set[str], slot: str) -> str:
    """One stable voice for a crowd line, of the stated or coin-flipped gender, never the narrator."""
    pool = [v for v in bank.nearest_bucket(gender, "adult") if v.speaker_id != narrator]
    pool = pool or [v for v in bank.voices if v.speaker_id != narrator]
    return _pick(pool, used=used, slot=slot) if pool else narrator


#: Below this attribution confidence a line is not voiced as the named
#: character. The contextual-LLM tier (confidence 0.65) was spot-checked at
#: 12 right / 16 wrong on RI ch1-3 (docs/EVOLUTION.md 4.87/4.88): voicing its
#: guesses in the character's own voice made roughly half of them audibly the
#: wrong person, which a listener cannot tell apart from a correct line. EXPLICIT
#: (0.95) and PROXIMAL (0.75) tags stay above it.
MIN_CHARACTER_CONFIDENCE = 0.7


def render_novel(
    novel_id: str,
    store: Store,
    bank: VoiceBank,
    *,
    out_dir: str | Path | None = None,
    engine: TTSEngine | None = None,
    chapters: list[float] | None = None,
    seed: int = DEFAULT_SEED,
    synthesize: bool = True,
    min_character_confidence: float = MIN_CHARACTER_CONFIDENCE,
    reference_f0: dict[str, float | None] | None = None,
    tone_dir: str | Path | None = None,
    transcribe_line: object | None = None,
    wer_guard: bool = True,
    pronunciation_map: dict[str, str] | None = None,
) -> VoiceReport:
    """Cast the novel, build its script, and render it.

    `tone_dir` (default `voice.tone_dir`) holds scene breakdowns whose `tone` colours the lines the reader left neutral.

    `synthesize=False` writes the manifest without touching a model, which is
    how casting decisions are reviewed before spending GPU time on them.
    """
    # Whether a title tells people apart depends on whether the name is a family name; the book's own mentions say
    # which, and every stage must compare names the same way (decision of 2026-10-31).
    from echotales.pipeline.ingest.normalize import refresh_family_tokens

    refresh_family_tokens(store, novel_id)
    engine = engine or get_engine("stub")
    out_dir = Path(out_dir) if out_dir is not None else paths.asset_dir(novel_id, "audio")
    report = VoiceReport(novel_id=novel_id, engine=engine.name)

    # Casting is per entity for the whole run -- a character keeps one voice
    # across the book -- and reads whole-novel trait profiles. Nothing here is
    # position- or observer-scoped, so there is no `GenerationState` field to
    # consume; compiling one per chapter changed no output (a first attempt did
    # exactly that). Revisit only if a body change should re-cast a voice.
    profiles = load_trait_profiles(novel_id, store)
    from echotales.pipeline.config import get_settings

    if reference_f0 is not None:
        # A voice whose clip is pitched against its recorded gender is not offered to anyone (casting audit
        # 2026-11-19: two of the 48 audiobook voices); the narrator was chosen by ear and stays.
        from echotales.pipeline.voice.qa import pitch_gender_conflicts, without_voices

        conflicts = pitch_gender_conflicts(bank, reference_f0)
        conflicts.pop(get_settings().voice_narrator, None)
        bank = without_voices(bank, frozenset(conflicts))
        report.pitch_conflicts = sorted(conflicts)
    narrator = _narrator_voice(bank, get_settings().voice_narrator)
    # Unknown-gender characters whose narration leans one way are cast from that side only (P&P 2026-11-22: Lydia
    # got a recorded-male voice), and a character keeps the voice an earlier run gave it unless its gender or age
    # moved it out of the pool or the bank lost the voice (Mr. Bennet changed voice after a bible re-lock).
    from echotales.pipeline.persona.gender import gender_lean_basis

    unknown = {t for t, p in profiles.items() if p.gender not in ("male", "female")}
    previous = {
        row["self_id"]: row["speaker_id"]
        for row in store.conn.execute("SELECT self_id, speaker_id FROM voice_profile WHERE novel_id=?", (novel_id,))
    }
    basis = gender_lean_basis(store, novel_id, unknown)
    assignments, casting = cast_voices(
        novel_id, profiles, bank, store=store, seed=seed, exclude=frozenset({narrator}) | _slot_voices(bank, narrator),
        previous=previous, lean={t: side for t, (side, _) in basis.items()},
        lean_basis={t: how for t, (_, how) in basis.items()},
    )
    _remember_casting(store, novel_id, assignments, profiles)
    _apply_voice_overrides(store, assignments, bank)
    # A merge (`corrections.merge_entities`) leaves the absorbed id on older spans and on its own label; every
    # speaker read below goes through the survivor so a merged alias never gets a second voice or credit.
    merged = store.merged_into(novel_id)
    labels = {key: merged.get(eid, eid) for key, eid in speaker_index(store, novel_id).items()}
    rng = random.Random(seed)
    #: Anonymous slots keep one voice for the whole run rather than being
    #: re-rolled per line -- the slot exists precisely so two unnamed
    #: speakers stay distinguishable.
    anon_voices: dict[str, str] = {}

    manifest: list[AudioLine] = []
    performance_emotions: dict[str, tuple[str, int]] = {}
    wanted = chapters if chapters is not None else store.chapter_numbers(novel_id)

    _SLOT_METHODS = (AttributionMethod.ANONYMOUS_SLOT, AttributionMethod.EPITHET_SLOT)

    asr_line = transcribe_line
    owned_asr = False
    if asr_line is None and synthesize and wer_guard and getattr(engine, "name", "") != "stub":
        asr_line = levels.whisper_line_transcriber()
        owned_asr = True

    for chapter in wanted:
        report.chapters += 1
        chapter_spans = list(store.get_spans(novel_id, chapter))
        chapter_obj = store.get_chapter(novel_id, chapter)
        block_text = {b.index: b.text for b in chapter_obj.blocks} if chapter_obj else {}
        emotions = store.span_emotions(novel_id, chapter)
        # Breakdown tones fill only the lines the reader left neutral or unlabelled; a reader or reviewer emotion is
        # never replaced. J A3: 39 of 237 labels were `tone` never being consumed.
        tone_texts = tone.span_tones(
            tone_dir if tone_dir is not None else get_settings().voice_tone_dir, novel_id, chapter, block_text, chapter_spans
        )

        # Gender evidence for anonymous/epithet speakers, pooled across every
        # line the same slot speaks in this chapter -- one line's narration
        # neighbourhood rarely clears `gender_from_pronouns`'s floor, a whole
        # chapter's worth usually does. Without this, every slot fell back to
        # a gender-blind pool and a male character had roughly even odds of
        # being cast with a female reference clip (confirmed by ear on RI
        # ch1's clan head -- HANDOFF 4.37 item 1).
        slot_gender_cache: dict[str, str | None] = {}

        # Every voice already spoken for in this chapter -- the narrator,
        # plus every named character who actually has a line here. Anonymous
        # and epithet slots are cast preferring a voice outside this set, so
        # "no voice repeated in a chapter" (HANDOFF 4.37 item 3) holds for
        # narrator-vs-anonymous *and* named-vs-anonymous collisions, not
        # just the one case that was caught by ear.
        chapter_voices_used: set[str] = {narrator}
        for s in chapter_spans:
            sid = merged.get(s.speaker_self_id or "", s.speaker_self_id or "")
            if sid and s.attribution_method not in _SLOT_METHODS and sid not in assignments:
                sid = labels.get(comparison_key(sid), sid)
            if sid in assignments:
                chapter_voices_used.add(assignments[sid].speaker_id)

        def slot_gender(speaker_id: str) -> str | None:
            if speaker_id not in slot_gender_cache:
                # Checked first: what the speaker says about *themself* in
                # their own line ("this king will not kneel"). A line
                # addressed entirely in second person ("you demon, you took
                # what was mine!") states nothing grammatically about its
                # own speaker, so no amount of narration-window pronoun
                # counting below can ever resolve it -- the only signal is
                # in the line's own wording, which this checks and the
                # pronoun path structurally cannot.
                for s in chapter_spans:
                    if s.speaker_self_id != speaker_id:
                        continue
                    if gender := self_reference_gender(s.text):
                        slot_gender_cache[speaker_id] = gender
                        break
                else:
                    # The block where the slot is *speaking* is usually a
                    # short quoted line -- rarely a pronoun in sight. The
                    # pronoun evidence lives in the narration around it, so
                    # pull a wide neighbourhood around each occurrence, not
                    # just the exact block. Measured against RI ch1's clan
                    # head: a +/-1 window around his two epithet-tagged
                    # lines cleared only 1-4 pronouns (below the 6 floor, no
                    # call); +/-5 cleared 6/6 and 8/8, unanimously, because
                    # the whole surrounding scene is about him and there's
                    # no other-character noise to dilute it. Wider than
                    # `line_polarity`'s window deliberately -- gender only
                    # needs a majority *anywhere* nearby, so it can afford
                    # to look further than a delivery tag can.
                    passages: list[str] = []
                    for s in chapter_spans:
                        if s.speaker_self_id != speaker_id:
                            continue
                        idx = s.block_index
                        passages.extend(
                            block_text[i]
                            for i in range(idx - 5, idx + 6)
                            if i in block_text
                        )
                    gender, _ = gender_from_pronouns(passages)
                    slot_gender_cache[speaker_id] = gender
            return slot_gender_cache[speaker_id]

        def line_polarity(span: Span) -> DeliveryPolarity | None:
            # A marker on the line's own text first (mostly hits narration,
            # which carries its own adverbs); dialogue rarely does, so fall
            # back to the immediately surrounding blocks, which is where a
            # postposed speech tag ("...,\" he said calmly.") actually lives.
            own = dominant_polarity(extract_delivery_markers(span.text))
            if own is not None:
                return own
            if span.span_type not in (SpanType.DIALOGUE, SpanType.INNER_MONOLOGUE):
                return None
            idx = span.block_index
            window = " ".join(
                block_text.get(i, "") for i in (idx - 1, idx, idx + 1) if i in block_text
            )
            return dominant_polarity(extract_delivery_markers(window))

        for span in chapter_spans:
            # A span with no letter or digit ("...") is a pause the author wrote; voiced, the model made a "Hmm"
            # out of it (LotM ch7, span 78:0).
            if span.span_type not in _AUDIBLE or not re.search(r"\w", span.text):
                continue

            raw_speaker = merged.get(span.speaker_self_id or "", span.speaker_self_id or "")
            # Anonymous/epithet slots are already ids, not labels, and must
            # not be looked up as surfaces.
            speaker_id = raw_speaker
            if (
                raw_speaker
                and span.attribution_method not in _SLOT_METHODS
                and raw_speaker not in assignments
            ):
                speaker_id = labels.get(comparison_key(raw_speaker), raw_speaker)

            profile = profiles.get(speaker_id)
            label = "narrator"
            unconfirmed = (
                bool(speaker_id)
                and speaker_id in assignments
                and span.confidence < min_character_confidence
            )

            if unconfirmed:
                # A guessed speaker keeps a voice of the character's gender,
                # stable for that speaker within the chapter, but never the
                # character's own voice.
                slot = f"{novel_id}:unconfirmed:{chapter:g}:{speaker_id}"
                if slot not in anon_voices:
                    anon_voices[slot] = _unconfirmed_voice(
                        bank, own=assignments[speaker_id].speaker_id, narrator=narrator,
                        used=chapter_voices_used, slot=slot,
                    )
                    chapter_voices_used.add(anon_voices[slot])
                voice = anon_voices[slot]
                label = f"{assignments[speaker_id].label} (unconfirmed)"
                report.unconfirmed_lines += 1
            elif speaker_id and speaker_id in assignments:
                voice = assignments[speaker_id].speaker_id
                label = assignments[speaker_id].label
                report.character_lines += 1
            elif span.attribution_method in _SLOT_METHODS or (
                span.attribution_method is AttributionMethod.HUMAN and ":anon:" in speaker_id
            ):
                # The second clause is a reviewer's anonymous-slot pick, which `corrections.py` now marks HUMAN.
                # A slot's voice is a pure function of its id, its pronoun-evidenced gender and the bank, never of
                # who else is cast: it was drawn from the shared rng around `chapter_voices_used`, so Unknown
                # Speaker 3 changed voice whenever another character's pool moved (P&P e2e 2026-11-22, defect 15).
                if speaker_id not in anon_voices:
                    anon_voices[speaker_id] = _slot_voice(bank, speaker_id, slot_gender(speaker_id), narrator)
                    chapter_voices_used.add(anon_voices[speaker_id])
                voice = anon_voices[speaker_id]
                if span.attribution_method is AttributionMethod.EPITHET_SLOT:
                    label = speaker_id.rsplit(":", 1)[-1].replace("-", " ").title()
                    report.epithet_lines += 1
                else:
                    label = f"Unknown Speaker {speaker_id.rsplit(':', 1)[-1]}"
                    report.anonymous_lines += 1
            elif span.span_type is SpanType.CROWD_REACTION:
                # A crowd shouting in unison is not the narrator -- it was
                # falling into the narrator branch by default before this
                # (no `speaker_self_id` at all, so nothing else matched).
                # One stable "crowd" voice per chapter, same reasoning as
                # `anon_voices`: distinguishable from surrounding lines, not
                # claiming to model the crowd's actual composition.
                # Gender: the block's own text if it states one ("a crowd
                # of men roared"), otherwise the same 50/50 coin flip as an
                # unresolved individual speaker -- explicit author
                # instruction (HANDOFF), not a guess, since VCTK's male
                # deficit would otherwise bias crowds female too.
                if "crowd" not in anon_voices:
                    crowd_gender, _ = gender_from_pronouns(
                        [block_text.get(span.block_index, "")]
                    )
                    crowd_gender = crowd_gender or rng.choice(("male", "female"))
                    anon_voices["crowd"] = _crowd_voice(
                        bank, crowd_gender, narrator=narrator, used=chapter_voices_used, slot=f"{novel_id}:crowd:{chapter:g}"
                    )
                    chapter_voices_used.add(anon_voices["crowd"])
                voice = anon_voices["crowd"]
                label = "Crowd"
                report.anonymous_lines += 1
            elif span.span_type is SpanType.DIALOGUE:
                # A quoted line nobody could place used to fall through to the narrator, so with about half of RI
                # ch1's dialogue "unknown" (reader pass, 2026-10-31: 14 of 29) half the cast sounded like the
                # narrator. One stable voice per inferred gender per chapter keeps it audibly a different person
                # without claiming an identity; the review queue is where the line gets a real speaker.
                local = [block_text.get(i, "") for i in (span.block_index - 1, span.block_index, span.block_index + 1)]
                inferred, _ = gender_from_pronouns(local)
                key = f"unknown:{inferred or 'unknown'}"
                if key not in anon_voices:
                    # Same rule as a slot: a function of the key alone, never the narrator, never moved by the cast.
                    anon_voices[key] = _slot_voice(bank, key, inferred, narrator)
                    chapter_voices_used.add(anon_voices[key])
                voice = anon_voices[key]
                label = "Unknown speaker"
                report.anonymous_lines += 1
                report.unattributed_lines += 1
            else:
                voice = narrator
                report.narrator_lines += 1

            emotion, intensity = emotions.get(span.id, ("neutral", 1))
            tone_source = ""
            if emotion == "neutral" and span.id in tone_texts:
                from_tone = tone.tone_to_emotion(tone_texts[span.id])
                if from_tone[0] != "neutral":
                    emotion, intensity, tone_source = from_tone[0], from_tone[1], "breakdown tone"
            cast_voice = next((v for v in bank.voices if v.speaker_id == voice), None)
            settings = settings_for(
                span_type=span.span_type,
                polarity=line_polarity(span),
                profile=profile,
                text=span.text,
                emotion=emotion,
                intensity=intensity,
                voice_age_band=cast_voice.age_band if cast_voice is not None else "adult",
            )
            # The original model's dials are capped; Turbo ignores them and takes tags instead (voice/tone.py).
            turbo = getattr(engine, "variant", "") == "turbo"
            if getattr(engine, "variant", "") == "original":
                settings.exaggeration = tone.cap_exaggeration(settings.exaggeration)
            style_tag = tone.turbo_style_tag(settings.emotion, intensity) if turbo else ""
            nonverbal_tag = tone.nonverbal_tag(tone_texts.get(span.id)) if turbo else ""
            text = pace_text(span.text, span_type=span.span_type)
            if pronunciation_map:
                from echotales.pipeline.voice.performance_plan import apply_pronunciations

                text = apply_pronunciations(text, pronunciation_map)

            line = AudioLine(
                chapter=chapter,
                block_index=span.block_index,
                span_id=span.id,
                span_type=span.span_type.value,
                speaker_id=speaker_id,
                speaker_label=label,
                voice=voice,
                exaggeration=settings.exaggeration,
                cfg_weight=settings.cfg_weight,
                pitch_semitones=settings.pitch_semitones,
                rationale=settings.rationale,
                text=text,
                emotion=settings.emotion,
                tone_source=tone_source,
                style_tag=style_tag,
                nonverbal_tag=nonverbal_tag,
            )

            # The cast voice *performing this line's emotion*, where the
            # bank has performances. `clip_for` falls back to the
            # speaker's default clip, so a read-speech bank (VCTK) is
            # unaffected and this stays one code path. Chosen outside
            # `synthesize` so a dry run shows which recording each line gets.
            clip = (
                cast_voice.clip_for(settings.emotion)
                if cast_voice is not None
                else None
            )
            line.reference_clip = str(clip or "")
            if synthesize:
                path = out_dir / f"ch{chapter:g}" / f"{span.id.replace(':', '_')}.wav"
                stamp_path = path.with_suffix(".json")
                stamp = _line_fingerprint(engine, text, clip, settings, tags=style_tag + nonverbal_tag)
                if path.is_file() and stamp_path.is_file() and stamp_path.read_text(encoding="utf-8") == stamp:
                    # Same text, voice, reference clip and settings as the run that wrote this file: a 90-chapter
                    # render that died on chapter 60 re-synthesised everything (audit B6).
                    report.reused_lines += 1
                else:
                    take = levels.synthesize_checked(
                        engine,
                        SynthesisRequest(
                            text=text,
                            out_path=path,
                            reference_clip=clip,
                            exaggeration=settings.exaggeration,
                            cfg_weight=settings.cfg_weight,
                            style_tag=style_tag,
                            nonverbal_tag=nonverbal_tag,
                            seed=seed,
                        ),
                        transcribe_line=asr_line,  # type: ignore[arg-type]
                    )
                    report.retried_takes += take.retries
                    report.retry_gave_up += take.gave_up
                    if settings.pitch_semitones or abs(settings.tempo_ratio - 1.0) >= 0.01:
                        modulate_prosody(path, settings.pitch_semitones, settings.tempo_ratio)
                        if not rubberband_available() and not report.pitch_shift_unavailable_warned:
                            print(
                                "note: ffmpeg or its rubberband filter is missing -- register-based pitch shifting "
                                "(voice/pitch.py) is a no-op this run" + ("" if ffmpeg_available() else "; tempo too")
                            )
                            report.pitch_shift_unavailable_warned = True

                    # After the pitch shift, which changes the level. One target for every line: the first measurement
                    # had per-voice means 18 LU apart (voice/levels.py).
                    levels.normalise_file(path)
                    # Written last, so a file interrupted mid-synthesis has no stamp and is redone.
                    stamp_path.write_text(stamp, encoding="utf-8")
                line.audio_path = str(path)

            performance_emotions[span.id] = (line.emotion, intensity)
            manifest.append(line)
            report.voices_used.add(voice)
            report.lines += 1

        # Per chapter, not once at the end: the manifest and tracks were written only after every chapter, so an
        # error late in a long book discarded the finished chapters' outputs too (audit B6).
        _write_outputs(out_dir, manifest, casting, report.engine, bank)
        if synthesize:
            voiced = [m for m in manifest if m.chapter == chapter and m.audio_path]
            if voiced:
                report.chapter_tracks.append(
                    str(chapter_track(
                        [Path(v.audio_path) for v in voiced],
                        out_dir / f"ch{chapter:g}" / "chapter.wav",
                        gaps=gaps_for(voiced),
                    ))
                )
    if owned_asr and hasattr(asr_line, "close"):
        asr_line.close()  # type: ignore[union-attr]

    _write_outputs(out_dir, manifest, casting, report.engine, bank)
    from echotales.pipeline.voice.performance_plan import build_audio_performance_plan

    realized_pauses: dict[str, float] = {}
    realized_durations: dict[str, float] = {}
    if synthesize:
        import soundfile as sf

        for chapter in wanted:
            voiced = [m for m in manifest if m.chapter == chapter and m.audio_path]
            if voiced:
                gaps = gaps_for(voiced)
                for idx, v in enumerate(voiced):
                    realized_pauses[v.span_id] = float(gaps[idx]) if idx < len(gaps) else 0.0
                    p = Path(v.audio_path)
                    if p.is_file():
                        realized_durations[v.span_id] = float(sf.info(str(p)).duration)

    perf_plan = build_audio_performance_plan(
        store,
        novel_id,
        list(wanted),
        narrator_voice=narrator,
        voice_by_span={
            line.span_id: (line.speaker_label or line.speaker_id, line.voice) for line in manifest
        },
        emotion_by_span=performance_emotions,
        pause_after_s=realized_pauses or None,
        realized_duration_s=realized_durations or None,
        pronunciation_map=pronunciation_map,
        included_span_ids={line.span_id for line in manifest},
    )
    perf_plan.write_json(out_dir / "performance_plan.json")
    return report


def _remember_casting(store: Store, novel_id: str, assignments: dict, profiles: dict) -> None:  # type: ignore[type-arg]
    """Persist who was cast with which voice, before a reviewer's override is laid over it.

    The override stays a separate persona attribute, so removing it falls back to the cast voice instead of to a
    stale copy of the override."""
    from echotales.core.models import VoiceProfile

    for target_id, a in assignments.items():
        p = profiles.get(target_id)
        store.add_voice_profile(
            VoiceProfile(
                id=f"{target_id}:voice", novel_id=novel_id, self_id=target_id, speaker_id=a.speaker_id,
                gender=p.gender if p else "unknown", age_group=p.age_band if p else "adult",
            )
        )


def _apply_voice_overrides(store: Store, assignments: dict, bank: VoiceBank) -> None:  # type: ignore[type-arg]
    """Replace a cast voice with the one a reviewer picked in the Studio (`POST .../characters/<id>/voice`).

    The override was stored as a persona attribute and shown in the UI, but casting never read it, so the chosen voice
    was silently ignored in the audiobook (audit M3). An id the bank does not have is reported, not guessed."""
    from dataclasses import replace

    from echotales.core.enums import TargetKind
    from echotales.pipeline.persona.build import persona_at

    known = {v.speaker_id for v in bank.voices}
    for target_id, assignment in list(assignments.items()):
        try:
            persona_id = persona_at(store, target_id)
        except Exception:
            continue
        chosen = next(
            (a.value for a in store.get_attributes(TargetKind.PERSONA, persona_id)
             if a.key == "voice_override" and a.is_standing),
            None,
        )
        if chosen is None:
            continue
        if chosen not in known:
            print(f"note: voice override {chosen!r} for {assignment.label} is not in this bank; keeping the cast voice")
            continue
        assignments[target_id] = replace(assignment, speaker_id=str(chosen), collides_with="")


def _write_outputs(out_dir: Path, manifest: list, casting, engine_name: str = "", bank: VoiceBank | None = None) -> None:  # type: ignore[no-untyped-def]
    out_dir.mkdir(parents=True, exist_ok=True)
    # Which engine made this audio, so the M4B export can refuse silent stub output without being told.
    # The bank's licence travels with the audio it made, so a later export can read it from the output directory
    # instead of from whatever --bank-kind the caller remembers.
    here = {"engine": engine_name, "bank": getattr(bank, "bank_id", ""), "licence": getattr(bank, "licence", "")}
    # Per chapter, because a partial rerun with another engine used to relabel every earlier chapter's audio (4.183).
    # The top-level engine is "stub" if ANY chapter is stub, so the M4B export and the Studio check still refuse a
    # book with a silent chapter in it.
    try:
        chapters = dict(json.loads((out_dir / "run.json").read_text(encoding="utf-8")).get("chapters") or {})
    except (OSError, ValueError, AttributeError):
        chapters = {}
    for chapter in {m.chapter for m in manifest}:
        chapters[f"{chapter:g}"] = here
    engines = {c.get("engine", "") for c in chapters.values()}
    stamp = {**here, "engine": "stub" if "stub" in engines else engine_name, "chapters": chapters}
    (out_dir / "run.json").write_text(json.dumps(stamp), encoding="utf-8")
    (out_dir / "manifest.jsonl").write_text(
        "\n".join(json.dumps(asdict(line)) for line in manifest) + "\n",
        encoding="utf-8",
    )
    (out_dir / "casting.txt").write_text(casting.summary() + "\n", encoding="utf-8")


def _line_fingerprint(engine: object, text: str, clip: object, settings: object, tags: str = "") -> str:
    """Everything that changes how a line sounds. Equal fingerprint, same WAV; the engine's name is included so a
    stub render is never reused as speech."""
    return hashlib.sha256(
        json.dumps(
            [getattr(engine, "name", type(engine).__name__), getattr(engine, "variant", ""), text, str(clip or ""),
             settings.exaggeration, settings.cfg_weight,  # type: ignore[attr-defined]
             settings.pitch_semitones, settings.tempo_ratio, levels.TARGET_LUFS, levels.PEAK_CEILING, levels.MAX_RETRIES, tags],  # type: ignore[attr-defined]
            ensure_ascii=False,
        ).encode("utf-8")
    ).hexdigest()


#: Pause between consecutive lines in the chapter track. The per-line clips
#: are trimmed tight, so butting them together ran one speaker straight into
#: the next.
LINE_GAP_S = 0.35


def chapter_track(
    clips: list[Path],
    out_path: Path,
    *,
    gap_s: float = LINE_GAP_S,
    gaps: list[float] | None = None,
    master_loudness: bool = True,
) -> Path:
    """One WAV for a whole chapter: every line in reading order, with a short gap.

    There was no chapter-level audio artifact at all -- only one file per
    line plus a manifest -- so listening to a chapter meant assembling it by
    hand, and the audiobook could not be played or shipped as audio alone
    (docs/status/STATUS.md). A clip whose format differs from the
    first is an error, not resampled: every line of one run comes from one
    engine at one rate, so a mismatch means two runs were mixed.

    `gaps` (one per line after the first, `voice/export.py::gaps_for`) replaces the single `gap_s`, so a reply, a new
    paragraph and a scene change are audibly different pauses.
    `master_loudness` (default on): two-pass EBU R128 master to the configured loudness and true-peak ceiling
    (`voice.master_lufs`, `voice.true_peak_db`; -16 LUFS / -1.5 dB). It defaulted to off and no caller enabled it, so
    chapters shipped at -21.7 to -16.1 LUFS (data/diagnostic/G5_mix_results.json).
    """
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(clips[0]), "rb") as first:
        params = first.getparams()
    frame = params.sampwidth * params.nchannels
    with wave.open(str(out_path), "wb") as out:
        out.setparams(params)
        for i, clip in enumerate(clips):
            with wave.open(str(clip), "rb") as fh:
                if (fh.getnchannels(), fh.getsampwidth(), fh.getframerate()) != (
                    params.nchannels, params.sampwidth, params.framerate,
                ):
                    raise ValueError(f"{clip} has a different WAV format than {clips[0]}")
                if i:
                    pause = gaps[i - 1] if gaps is not None and i - 1 < len(gaps) else gap_s
                    out.writeframes(b"\x00" * int(params.framerate * pause) * frame)
                out.writeframes(fh.readframes(fh.getnframes()))
    if master_loudness:
        normalise_chapter_track(out_path)
    return out_path

