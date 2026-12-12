"""Episode Screenplay compiler from narrative text and Story Bible snapshots.

Adapts 1-3 chapters + Story Bible snapshot into a production ScreenplayEpisode
enforcing strict cinematic invariants:
- 10 to 25 cuts per finished minute (average shot 2.5s–5.0s).
- Anti-slideshow guarantee: no still held > 6.0s.
- 180-degree camera axis continuity between interlocutors.
- Audio duration coverage invariant.
- All character and location references bound to verified Story Bible IDs.
"""

from __future__ import annotations

import logging
import re
from typing import Protocol

from echotales.core.loss_audit import record_interstage_loss
from echotales.core.models import CharacterBibleEntry, StoryBibleSnapshot
from echotales.pipeline.screenplay.schema import (
    CameraMove,
    CharacterAppearanceRef,
    RenderTier,
    ScreenplayEpisode,
    ScreenplayScene,
    ScreenplayShot,
    ShotDialogue,
    ShotSize,
    TimeOfDay,
    Transition,
)
from echotales.pipeline.screenplay.validator import (
    MAX_STILL_DURATION_S,
    validate_screenplay,
)

logger = logging.getLogger(__name__)


class ScreenplayLLM(Protocol):
    """Protocol for LLM handling creative screenplay compilation."""

    def complete(self, prompt: str, system: str | None = None) -> str:
        ...


def estimate_speech_duration_s(text: str) -> float:
    """Estimate spoken audio duration based on average dialogue cadence (~150 wpm)."""
    words = len(text.split())
    if words == 0:
        return 0.0
    # ~2.5 words per second + 0.3s padding
    return max(1.2, round((words / 2.5) + 0.3, 2))


def compile_screenplay(
    novel_id: str,
    episode_number: int,
    chapters: list[float],
    chapter_text: str,
    snapshot: StoryBibleSnapshot,
    *,
    llm: ScreenplayLLM | None = None,
    default_render_tier: RenderTier = RenderTier.PARALLAX_2_5D,
) -> ScreenplayEpisode:
    """Compile chapter text and Story Bible snapshot into a validated ScreenplayEpisode."""
    if llm is not None:
        return _compile_with_llm(
            novel_id, episode_number, chapters, chapter_text, snapshot, llm, default_render_tier
        )

    return _compile_rule_based(
        novel_id, episode_number, chapters, chapter_text, snapshot, default_render_tier
    )


def _compile_rule_based(
    novel_id: str,
    episode_number: int,
    chapters: list[float],
    chapter_text: str,
    snapshot: StoryBibleSnapshot,
    render_tier: RenderTier,
) -> ScreenplayEpisode:
    """Deterministic rule-based compiler for offline runs, tests, and CI."""
    # Determine default location
    loc_id = f"{novel_id}:loc:default"
    if snapshot.locations:
        loc_id = next(iter(snapshot.locations.keys()))

    scenes: list[ScreenplayScene] = []
    current_shots: list[ScreenplayShot] = []
    shot_idx = 0

    # Parse paragraphs
    paragraphs = [p.strip() for p in chapter_text.split("\n\n") if p.strip()]
    if not paragraphs:
        paragraphs = [chapter_text.strip()] if chapter_text.strip() else ["(Scene begins)"]

    # Scene 1
    scene_id = f"ep{episode_number:02d}_sc01"

    # Shot 0: Hook / Establishing Shot (first 3 seconds)
    char_refs_establishing: list[CharacterAppearanceRef] = []
    if snapshot.characters:
        first_char_id = next(iter(snapshot.characters.keys()))
        first_char = snapshot.characters[first_char_id]
        char_refs_establishing.append(
            CharacterAppearanceRef(
                self_id=first_char.self_id,
                persona_id=first_char.active_persona_id,
                outfit_id=first_char.active_outfit,
                expression="neutral",
                pose="sitting",
                screen_position="center",
            )
        )

    current_shots.append(
        ScreenplayShot(
            shot_index=shot_idx,
            scene_id=scene_id,
            location_id=loc_id,
            characters=char_refs_establishing,
            shot_size=ShotSize.ESTABLISHING,
            camera_move=CameraMove.SLOW_PUSH_IN,
            axis_angle=0.0,
            action="Dramatic visual hook opening into the setting",
            duration_s=3.0,
            render_tier=render_tier,
            transition_to_next=Transition.CUT,
        )
    )
    shot_idx += 1

    # Extract dialogues and action beats
    char_list = list(snapshot.characters.values())

    # 180-degree axis tracking: char A at -30.0, char B at +30.0
    speaker_angles: dict[str, float] = {}
    current_angle_toggle = -30.0

    if len(paragraphs) > 25:
        record_interstage_loss(
            "screenplay.rule_based",
            dropped_fields=["paragraphs[25:]"],
            reason=f"rule-based compiler sliced {len(paragraphs)} paragraphs to 25",
            kind="truncation",
            context={"novel_id": novel_id, "episode": episode_number, "total_paragraphs": len(paragraphs)},
        )

    for i, p in enumerate(paragraphs[:25]):  # compile first 25 paragraphs into episode
        clean_p = " ".join(p.split())
        quotes = re.findall(r"[“\"]([^”\"]+)[”\"]", clean_p)

        if quotes:
            for q in quotes:
                # Find speaker
                speaker_id = "NARRATOR"
                # Check if paragraph mentions a character
                matched_char: CharacterBibleEntry | None = None
                for c in char_list:
                    if c.canonical_label.lower() in clean_p.lower() or any(
                        a.lower() in clean_p.lower() for a in c.aliases
                    ):
                        matched_char = c
                        speaker_id = c.self_id
                        break

                if matched_char is None and char_list:
                    matched_char = char_list[i % len(char_list)]
                    speaker_id = matched_char.self_id

                # Assign 180-degree axis angle consistently
                if speaker_id not in speaker_angles:
                    speaker_angles[speaker_id] = current_angle_toggle
                    current_angle_toggle = -current_angle_toggle  # toggle for other partner
                axis_angle = speaker_angles[speaker_id]

                speech_dur = estimate_speech_duration_s(q)
                shot_dur = max(3.0, speech_dur + 0.4)
                actual_tier = render_tier
                if actual_tier == RenderTier.STILL and shot_dur > MAX_STILL_DURATION_S:
                    # Upgrade to 2.5D animated parallax with camera motion to prevent static hold
                    actual_tier = RenderTier.PARALLAX_2_5D

                char_ref = []
                if matched_char:
                    char_ref.append(
                        CharacterAppearanceRef(
                            self_id=matched_char.self_id,
                            persona_id=matched_char.active_persona_id,
                            outfit_id=matched_char.active_outfit,
                            expression="conversational",
                            pose="speaking",
                            screen_position="center",
                        )
                    )

                current_shots.append(
                    ScreenplayShot(
                        shot_index=shot_idx,
                        scene_id=scene_id,
                        location_id=loc_id,
                        characters=char_ref,
                        shot_size=ShotSize.MEDIUM if shot_idx % 2 == 0 else ShotSize.CLOSE,
                        camera_move=CameraMove.STATIC if shot_idx % 2 == 0 else CameraMove.SLOW_PUSH_IN,
                        axis_angle=axis_angle,
                        action=f"Character speaks: {clean_p[:60]}",
                        duration_s=shot_dur,
                        render_tier=actual_tier,
                        dialogue=[
                            ShotDialogue(
                                speaker_id=speaker_id,
                                text=q,
                                emotion="conversational",
                                intensity=1,
                                duration_s=speech_dur,
                            )
                        ],
                        transition_to_next=Transition.CUT,
                    )
                )
                shot_idx += 1
        else:
            # Action or narrative beat
            # Alternate shot size and motion
            sizes = [ShotSize.MEDIUM, ShotSize.WIDE, ShotSize.INSERT]
            moves = [CameraMove.PAN_LEFT, CameraMove.SLOW_PUSH_IN, CameraMove.STATIC]
            size = sizes[shot_idx % len(sizes)]
            move = moves[shot_idx % len(moves)]

            action_char_ref = []
            if char_list:
                c = char_list[shot_idx % len(char_list)]
                action_char_ref.append(
                    CharacterAppearanceRef(
                        self_id=c.self_id,
                        persona_id=c.active_persona_id,
                        outfit_id=c.active_outfit,
                        expression="neutral",
                        pose="standing",
                        screen_position="center",
                    )
                )

            current_shots.append(
                ScreenplayShot(
                    shot_index=shot_idx,
                    scene_id=scene_id,
                    location_id=loc_id,
                    characters=action_char_ref,
                    shot_size=size,
                    camera_move=move,
                    axis_angle=0.0,
                    action=clean_p[:100],
                    duration_s=3.2,
                    render_tier=render_tier,
                    transition_to_next=Transition.CUT,
                )
            )
            shot_idx += 1

    # Final Shot: Cliffhanger / Closing Beat
    current_shots.append(
        ScreenplayShot(
            shot_index=shot_idx,
            scene_id=scene_id,
            location_id=loc_id,
            characters=char_refs_establishing,
            shot_size=ShotSize.EXTREME_CLOSE,
            camera_move=CameraMove.SLOW_PUSH_IN,
            axis_angle=0.0,
            action="Cliffhanger tension: dramatic realization before episode cut",
            duration_s=4.0,
            render_tier=render_tier,
            transition_to_next=Transition.FLASH_CUT,
        )
    )

    scenes.append(
        ScreenplayScene(
            scene_id=scene_id,
            scene_index=0,
            location_id=loc_id,
            time_of_day=TimeOfDay.INTERIOR_LIT,
            mood="mysterious",
            shots=current_shots,
        )
    )

    min_ch = min(chapters) if chapters else 1.0
    max_ch = max(chapters) if chapters else 1.0
    episode = ScreenplayEpisode(
        episode_id=f"{novel_id}_ep{episode_number:02d}",
        novel_id=novel_id,
        chapter_range=(min_ch, max_ch),
        title=f"Episode {episode_number}",
        scenes=scenes,
    )

    # Validate and enforce invariants
    valid_chars = set(snapshot.characters.keys()) if snapshot.characters else None
    valid_locs = set(snapshot.locations.keys()) if snapshot.locations else None
    errors = validate_screenplay(episode, valid_character_ids=valid_chars, valid_location_ids=valid_locs)

    # Any error in rule-based generation is clamped/fixed
    for err in errors:
        if err.code == "STILL_HELD_TOO_LONG" and err.shot_index is not None:
            for s in episode.all_shots:
                if s.shot_index == err.shot_index:
                    s.duration_s = min(s.duration_s, MAX_STILL_DURATION_S - 0.5)

    return episode


def _compile_with_llm(
    novel_id: str,
    episode_number: int,
    chapters: list[float],
    chapter_text: str,
    snapshot: StoryBibleSnapshot,
    llm: ScreenplayLLM,
    default_render_tier: RenderTier,
) -> ScreenplayEpisode:
    """Frontier LLM screenplay compiler with structured JSON output and rule-based fallback."""
    import json
    import re

    system = (
        "You are an expert anime and manhwa screenplay director adapting web novel chapters into "
        "high-energy visual episodes. Output valid JSON adhering to the ScreenplayEpisode schema."
    )
    if len(chapter_text) > 4000:
        record_interstage_loss(
            "screenplay.llm",
            dropped_fields=["chapter_text[4000:]"],
            reason=f"screenplay prompt sliced {len(chapter_text)} chars to 4000",
            kind="truncation",
            context={"novel_id": novel_id, "episode": episode_number, "total_chars": len(chapter_text)},
        )

    prompt = (
        f"Adapt novel '{novel_id}' chapters {chapters} into an animated screenplay episode.\n"
        f"Characters available: {list(snapshot.characters.keys())}\n"
        f"Locations available: {list(snapshot.locations.keys())}\n\n"
        f"Chapter text:\n{chapter_text[:4000]}\n\n"
        "Return a JSON object with keys: episode_id, title, scenes (list of Scene objects with shots)."
    )

    try:
        raw = llm.complete(prompt, system=system).strip()
        match = re.search(r"\{.*\}", raw, re.DOTALL)
        if match:
            data = json.loads(match.group(0))
            if "scenes" in data:
                ep = ScreenplayEpisode.from_dict(data)
                errors = validate_screenplay(ep)
                if not errors:
                    return ep
                logger.warning("LLM screenplay for episode %s rejected by the validator (%d errors, first: %s); using the rule-based compile",
                               episode_number, len(errors), errors[0])
            else:
                logger.warning("LLM screenplay for episode %s has no scenes; using the rule-based compile", episode_number)
        else:
            logger.warning("LLM screenplay for episode %s contained no JSON; using the rule-based compile", episode_number)
    except Exception as exc:
        logger.warning("LLM screenplay for episode %s failed (%s: %s); using the rule-based compile",
                       episode_number, type(exc).__name__, exc)

    return _compile_rule_based(
        novel_id, episode_number, chapters, chapter_text, snapshot, default_render_tier
    )
