"""Regression test for Gu Yue clan head (gu_yue_bo) hair identity in RI panel prompts."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from scripts.ceiling import auto_panel_engine as ape
from scripts.ceiling.world_director import RI_WORLD_BIBLE

_REPLAN_FLAGS = (
    "ECHOTALES_STYLE_LOCK",
    "ECHOTALES_STAGING_SPEC",
    "ECHOTALES_BODY_STATE",
    "ECHOTALES_CROWD_VARIETY",
    "ECHOTALES_ACTION_POSE",
    "ECHOTALES_REPLAN",
)

_FORBIDDEN_HAIR_RE = re.compile(
    r"\b(?:grizzled\s+white|white-and-grey|white\s+hair|silver\s+hair|iron-silver\s+hair|grey\s+hair|gray\s+hair)\b",
    re.I,
)


def _s07_and_s11_panels() -> dict[str, ape.AutoPanelSpec]:
    return {
        "s07_clan_head_prayer": ape.AutoPanelSpec(
            panel_id="ri_ch01_s2_p1",
            beat_index=1,
            narrative_layer="present",
            setting_anchor="inside the Gu Yue Village ancestral temple hall under a covered roof, brownish yellow floor, spring rain falling outside",
            caption_summary="On a rainy spring night the Gu Yue clan head and his elders pray before the ancestral tablets.",
            shot_framing="wide shot from behind the kneeling group toward the shrine",
            time_grade="warm bright ceremonial lamplight inside, rainy night outside",
            subject_ref="gu_yue_bo",
            subject_action_and_emotion="The middle-aged clan head with graying sideburns kneels straight in ceremonial white robes, hands pressed together, eyes tightly shut in sincere prayer, then bows his forehead to the brownish yellow floor",
            gaze_direction="eyes closed, face turned toward the shrine case",
            choreography="He kneels at the front facing a tall black case of three tiers of memorial tablets with copper incense burners on both sides and smoke rising; behind him more than ten elders in loose white ceremonial garments kneel in rows and kowtow in unison, all sheltered inside the temple hall with dry floors",
            aspect_w=16,
            aspect_h=9,
            location_group="ancestral_temple",
            is_location_master=True,
        ),
        "s11_clan_head_window": ape.AutoPanelSpec(
            panel_id="ri_ch01_s2_p3",
            beat_index=3,
            narrative_layer="present",
            setting_anchor="inside the third-floor garret of the Gu Yue Village temple, sheltered by the roof, window overlooking the lit village on a rainy spring night",
            caption_summary="Alone, the clan head goes up to the garret window and looks out over the sleepless, glowing village.",
            shot_framing="medium shot from behind and slightly to the side at the window, village lights beyond",
            time_grade="night, cool blue rain haze outside, warm glow of many village lights",
            subject_ref="gu_yue_bo",
            subject_action_and_emotion="The clan head in ceremonial white robes stands at the garret window, thoughtful and quietly hopeful, many small lights dancing in his eyes",
            gaze_direction="out of the window over the lit village below",
            choreography="He stands alone at the open garret window; beyond it dozens of tiny lights from tall buildings run down the mountainside like a bright band under light spring rain, all while he stays dry indoors under the roof",
            aspect_w=9,
            aspect_h=16,
            location_group="garret_window",
            is_location_master=True,
        ),
    }


@pytest.mark.parametrize("replan_on", [False, True])
@pytest.mark.parametrize("sentinel_id", ["s07_clan_head_prayer", "s11_clan_head_window"])
def test_clan_head_prompt_has_black_hair_and_no_white_silver_grey_hair(
    monkeypatch: pytest.MonkeyPatch,
    replan_on: bool,
    sentinel_id: str,
) -> None:
    for name in _REPLAN_FLAGS:
        monkeypatch.delenv(name, raising=False)
    if replan_on:
        monkeypatch.setenv("ECHOTALES_REPLAN", "1")

    bd_s2 = json.loads(Path("data/gold/breakdowns/ri_ch01_s2.json").read_text(encoding="utf-8"))
    traits = ape.extract_canon_cast_traits(None, "reverend-insanity", None, bd_s2)
    panel = _s07_and_s11_panels()[sentinel_id]
    prompt = ape.compile_autonomous_prompt(
        panel,
        RI_WORLD_BIBLE,
        traits,
        spec_key_map={"gu_yue_bo": "clan_head"},
    )

    assert "black hair" in prompt.lower(), f"{sentinel_id} (replan={replan_on}) missing 'black hair': {prompt}"
    match = _FORBIDDEN_HAIR_RE.search(prompt)
    assert match is None, f"{sentinel_id} (replan={replan_on}) has forbidden hair phrase {match.group(0)!r}: {prompt}"
