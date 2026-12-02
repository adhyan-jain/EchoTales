"""Public-domain-only few-shot exemplars for `SceneBreakdown` generation (zero RI/LotM/P&P-ch3 leakage)."""

from __future__ import annotations

import json
from typing import Any

# Exemplar 1: Adapted strictly from Arthur Conan Doyle's "A Study in Scarlet" (Project Gutenberg #244)
# Demonstrates: figurative vehicle ("empty attic" / "furniture" NOT literally drawn), named dialogue, verbatim quotes.
_PD_EXEMPLAR_STUDY_IN_SCARLET: dict[str, Any] = {
    "scene_input": (
        "[10] “You appear to be astonished,” he said, smiling at my expression of surprise. "
        "“Now that I do know it I shall do my best to forget it.”\n"
        "[11] “To forget it!”\n"
        "[12] “You see,” he explained, “I consider that a man’s brain originally is like a little empty attic, "
        "and you have to stock it with such furniture as you choose. A fool takes in all the lumber of every sort "
        "that he comes across, so that the knowledge which might be useful to him gets crowded out.”"
    ),
    "output_json": {
        "schema_version": "1.0",
        "novel_id": "study-in-scarlet",
        "chapter": 2.0,
        "scene_id": "study_ch2_attic_demo",
        "block_from": 10,
        "block_to": 12,
        "narrative_layer": "present",
        "model_id": "pd_exemplar",
        "time": {
            "story_time": "daytime conversation in Baker Street lodgings",
            "time_of_day": "daytime",
            "relation_to_previous": "continuous",
            "evidence": {"block_index": 10, "quote": "You appear to be astonished,"},
        },
        "location": {
            "name": "Baker Street sitting room",
            "scale": "room_or_site",
            "parent_location": "London",
            "lighting_weather": "indoor daylight",
            "visual_details": ["conversation between two flatmates"],
            "evidence": {"block_index": 10, "quote": "smiling at my expression of surprise"},
        },
        "participants": {
            "named": [
                {
                    "entity_id": "sherlock_holmes",
                    "label": "Sherlock Holmes",
                    "epoch": "default",
                    "role_in_scene": "explains his selective memory philosophy",
                    "entry_block": 10,
                    "referenced_only": False,
                    "appearance_cues": [],
                    "evidence": {"block_index": 10, "quote": "he said, smiling at my expression"},
                },
                {
                    "entity_id": "john_watson",
                    "label": "Dr. John Watson",
                    "epoch": "default",
                    "role_in_scene": "astonished narrator questioning Holmes",
                    "entry_block": 10,
                    "referenced_only": False,
                    "appearance_cues": [],
                    "evidence": {"block_index": 10, "quote": "my expression of surprise"},
                },
            ],
            "groups": [],
            "speaker_slots": [],
        },
        "utterances": [
            {
                "line_id": "10.0",
                "block_index": 10,
                "q_index": 0,
                "text": "You appear to be astonished,",
                "kind": "speech",
                "speaker_ref": "sherlock_holmes",
                "addressee_ref": "john_watson",
                "gender": "male",
                "gender_evidence": {"block_index": 10, "quote": "he said, smiling"},
                "tone": "amused",
                "evidence": {"block_index": 10, "quote": "“You appear to be astonished,” he said"},
            },
            {
                "line_id": "10.1",
                "block_index": 10,
                "q_index": 1,
                "text": "Now that I do know it I shall do my best to forget it.",
                "kind": "speech",
                "speaker_ref": "sherlock_holmes",
                "addressee_ref": "john_watson",
                "gender": "male",
                "gender_evidence": {"block_index": 10, "quote": "he said, smiling"},
                "tone": "matter-of-fact",
                "evidence": {"block_index": 10, "quote": "I shall do my best to forget it."},
            },
            {
                "line_id": "11.0",
                "block_index": 11,
                "q_index": 0,
                "text": "To forget it!",
                "kind": "speech",
                "speaker_ref": "john_watson",
                "addressee_ref": "sherlock_holmes",
                "gender": "male",
                "gender_evidence": {"block_index": 10, "quote": "my expression of surprise"},
                "tone": "astonished",
                "evidence": {"block_index": 11, "quote": "To forget it!"},
            },
            {
                "line_id": "12.0",
                "block_index": 12,
                "q_index": 0,
                "text": "You see,",
                "kind": "speech",
                "speaker_ref": "sherlock_holmes",
                "addressee_ref": "john_watson",
                "gender": "male",
                "gender_evidence": {"block_index": 12, "quote": "he explained"},
                "tone": "explanatory",
                "evidence": {"block_index": 12, "quote": "“You see,” he explained"},
            },
            {
                "line_id": "12.1",
                "block_index": 12,
                "q_index": 1,
                "text": "I consider that a man’s brain originally is like a little empty attic, and you have to stock it with such furniture as you choose. A fool takes in all the lumber of every sort that he comes across, so that the knowledge which might be useful to him gets crowded out.",
                "kind": "speech",
                "speaker_ref": "sherlock_holmes",
                "addressee_ref": "john_watson",
                "gender": "male",
                "gender_evidence": {"block_index": 12, "quote": "he explained"},
                "tone": "didactic",
                "evidence": {"block_index": 12, "quote": "a man’s brain originally is like a little empty attic"},
            },
        ],
        "spatial_layout": [
            {
                "subject_ref": "sherlock_holmes",
                "posture_or_action": "conversing with a smile",
                "position_relation": "facing",
                "relative_to": "john_watson",
                "evidence": {"block_index": 10, "quote": "smiling at my expression of surprise"},
            }
        ],
        "beats": [
            {
                "beat_index": 1,
                "block_from": 10,
                "block_to": 12,
                "summary": "Holmes explains why he intentionally forgets useless astronomy facts using an attic analogy.",
                "reveal_withheld_until_block": None,
                "evidence": {"block_index": 12, "quote": "he explained"},
            }
        ],
        "object_states": [],
        "figurative_spans": [
            {
                "span_text": "a man’s brain originally is like a little empty attic, and you have to stock it with such furniture as you choose",
                "device": "simile",
                "literal_subject": "human memory capacity",
                "non_literal_vehicle": "empty attic stocked with furniture and lumber",
                "why_not_physical": "analogy in speech; there is no literal attic or lumber in the scene",
                "evidence": {"block_index": 12, "quote": "a man’s brain originally is like a little empty attic"},
            }
        ],
        "must_not_show": [
            {
                "item": "physical attic room, literal furniture boxes, or piles of lumber",
                "reason": "Figurative simile describing human memory only.",
                "applies_to_blocks": [12],
                "evidence": {"block_index": 12, "quote": "like a little empty attic"},
            }
        ],
        "review_flags": [],
    },
}

# Exemplar 2: Adapted strictly from "A Scandal in Bohemia" (Project Gutenberg #1661)
# Demonstrates: masked stranger (physical object state + canon constraint), group onlookers/step, metaphor ("chest of Hercules").
_PD_EXEMPLAR_BOHEMIA: dict[str, Any] = {
    "scene_input": (
        "[05] A slow and heavy step, which had been heard upon the stairs and in the passage, paused immediately outside the door. "
        "Then there was a loud and authoritative tap.\n"
        "[06] “Come in!” said Holmes.\n"
        "[07] A man entered who could hardly have been less than six feet six inches in height, with the chest and limbs of a Hercules. "
        "He wore across the upper part of his face, extending down past the cheekbones, a black vizard mask."
    ),
    "output_json": {
        "schema_version": "1.0",
        "novel_id": "sherlock-adventures",
        "chapter": 1.0,
        "scene_id": "bohemia_mask_entry_demo",
        "block_from": 5,
        "block_to": 7,
        "narrative_layer": "present",
        "model_id": "pd_exemplar",
        "time": {
            "story_time": "evening appointment at 221B Baker Street",
            "time_of_day": "evening",
            "relation_to_previous": "continuous",
            "evidence": {"block_index": 5, "quote": "paused immediately outside the door"},
        },
        "location": {
            "name": "221B Baker Street study",
            "scale": "room_or_site",
            "parent_location": "London",
            "lighting_weather": "indoor lamp light",
            "visual_details": ["doorway opening to stairs and passage"],
            "evidence": {"block_index": 5, "quote": "outside the door"},
        },
        "participants": {
            "named": [
                {
                    "entity_id": "sherlock_holmes",
                    "label": "Sherlock Holmes",
                    "epoch": "default",
                    "role_in_scene": "invites the mysterious visitor inside",
                    "entry_block": 6,
                    "referenced_only": False,
                    "appearance_cues": [],
                    "evidence": {"block_index": 6, "quote": "“Come in!” said Holmes."},
                }
            ],
            "groups": [],
            "speaker_slots": [
                {
                    "slot_id": "masked_visitor_1",
                    "label": "Tall masked visitor (King of Bohemia)",
                    "member_of": None,
                    "gender": "male",
                    "distinguishing_cue": "six feet six inches tall, wearing a black vizard mask across upper face",
                    "evidence": {"block_index": 7, "quote": "A man entered who could hardly have been less than six feet six inches"},
                }
            ],
        },
        "utterances": [
            {
                "line_id": "6.0",
                "block_index": 6,
                "q_index": 0,
                "text": "Come in!",
                "kind": "speech",
                "speaker_ref": "sherlock_holmes",
                "addressee_ref": "masked_visitor_1",
                "gender": "male",
                "gender_evidence": {"block_index": 6, "quote": "said Holmes"},
                "tone": "direct",
                "evidence": {"block_index": 6, "quote": "“Come in!” said Holmes."},
            }
        ],
        "spatial_layout": [
            {
                "subject_ref": "masked_visitor_1",
                "posture_or_action": "steps into the doorway from the passage",
                "position_relation": "entering_through",
                "relative_to": "study door",
                "evidence": {"block_index": 7, "quote": "A man entered"},
            }
        ],
        "beats": [
            {
                "beat_index": 1,
                "block_from": 5,
                "block_to": 7,
                "summary": "Heavy footsteps stop outside; Holmes invites the towering visitor in, who enters wearing a black vizard mask.",
                "reveal_withheld_until_block": None,
                "evidence": {"block_index": 7, "quote": "wore across the upper part of his face, extending down past the cheekbones, a black vizard mask"},
            }
        ],
        "object_states": [
            {
                "object_id": "black_vizard_mask",
                "name": "black vizard mask",
                "holder_or_location": "worn by masked_visitor_1",
                "state_description": "covers upper face down past the cheekbones",
                "later_canon_constraints": ["Do NOT reveal visitor's unmasked identity/name card before he unmasks."],
                "evidence": {"block_index": 7, "quote": "black vizard mask"},
            }
        ],
        "figurative_spans": [
            {
                "span_text": "chest and limbs of a Hercules",
                "device": "metaphor",
                "literal_subject": "broad heavily muscled build of the tall visitor",
                "non_literal_vehicle": "mythological Greek hero Hercules",
                "why_not_physical": "descriptive comparison of muscular build; no Greek god/mythical figure present",
                "evidence": {"block_index": 7, "quote": "chest and limbs of a Hercules"},
            }
        ],
        "must_not_show": [
            {
                "item": "mythological Hercules figure",
                "reason": "Figurative build comparison only.",
                "applies_to_blocks": [7],
                "evidence": {"block_index": 7, "quote": "chest and limbs of a Hercules"},
            }
        ],
        "review_flags": [],
    },
}

PUBLIC_DOMAIN_FEW_SHOTS: tuple[dict[str, Any], ...] = (
    _PD_EXEMPLAR_STUDY_IN_SCARLET,
    _PD_EXEMPLAR_BOHEMIA,
)


def format_few_shots() -> str:
    """Render strictly public-domain exemplars into prompt-ready blocks."""
    chunks: list[str] = []
    for idx, ex in enumerate(PUBLIC_DOMAIN_FEW_SHOTS, 1):
        chunks.append(
            f"### Public-Domain Example {idx}\n"
            f"Scene text:\n{ex['scene_input']}\n\n"
            f"Verified SceneBreakdown JSON:\n{json.dumps(ex['output_json'], ensure_ascii=False)}"
        )
    return "\n\n".join(chunks)


def build_few_shot_messages() -> list[dict[str, str]]:
    """Build compact multi-turn `(user, assistant)` chat pairs for zero-bleed in-context learning."""
    msgs: list[dict[str, str]] = []
    for idx, ex in enumerate(PUBLIC_DOMAIN_FEW_SHOTS, 1):
        clean_out = {k: v for k, v in ex["output_json"].items() if k not in ("model_id", "schema_version", "review_flags")}
        msgs.append({
            "role": "user",
            "content": (
                f"[DEMO EXAMPLE {idx} — REFERENCE FORMAT ONLY; DO NOT REUSE ITS CHARACTERS, SPAN TEXTS, OR QUOTES]\n"
                f"{ex['scene_input']}"
            ),
        })
        msgs.append({
            "role": "assistant",
            "content": json.dumps(clean_out, ensure_ascii=False, separators=(",", ":")),
        })
    return msgs


def build_structure_few_shot_messages() -> list[dict[str, str]]:
    """Build compact structure-only public-domain chat pairs (omits utterances so outputs stay <=1k tokens)."""
    msgs: list[dict[str, str]] = []
    for idx, ex in enumerate(PUBLIC_DOMAIN_FEW_SHOTS, 1):
        out = {
            k: v
            for k, v in ex["output_json"].items()
            if k not in ("model_id", "schema_version", "review_flags", "utterances")
        }
        msgs.append({
            "role": "user",
            "content": f"[DEMO SCENE STRUCTURE {idx} — REFERENCE FORMAT ONLY; DO NOT REUSE NAMES OR QUOTES]\n{ex['scene_input']}",
        })
        msgs.append({
            "role": "assistant",
            "content": json.dumps(out, ensure_ascii=False, separators=(",", ":")),
        })
    return msgs


def build_attribution_few_shot_messages() -> list[dict[str, str]]:
    """Build compact quote-attribution public-domain chat pairs for fast exact-line_id labeling."""
    msgs: list[dict[str, str]] = []
    for idx, ex in enumerate(PUBLIC_DOMAIN_FEW_SHOTS, 1):
        out = ex["output_json"]
        compact_utts = [
            {
                "line_id": u["line_id"],
                "kind": u["kind"],
                "speaker_ref": u["speaker_ref"],
                "addressee_ref": u["addressee_ref"],
                "gender": u["gender"],
                "gender_quote": u["gender_evidence"]["quote"],
                "tone": u["tone"],
            }
            for u in out.get("utterances", [])
        ]
        attr_out = {
            "new_speaker_slots": out.get("participants", {}).get("speaker_slots", []),
            "utterances": compact_utts,
        }
        q_lines = "\n".join(
            f"- [{u['line_id']}] (block {u['block_index']}): {u['text']}"
            for u in out.get("utterances", [])
        )
        msgs.append({
            "role": "user",
            "content": f"[DEMO QUOTE ATTRIBUTION {idx}]\nScene:\n{ex['scene_input']}\n\nQuoted Spans:\n{q_lines}",
        })
        msgs.append({
            "role": "assistant",
            "content": json.dumps(attr_out, ensure_ascii=False, separators=(",", ":")),
        })
    return msgs
