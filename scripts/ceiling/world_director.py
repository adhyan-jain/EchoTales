"""World-grounded CFG-free drama compiler, monotonic SceneLightingCurve, and Gu Master cast specs."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any

from scripts.ceiling.specs import CharacterSpec

# Single unified ink-wash dark-fantasy webtoon style anchor (CFG-free: concise, concrete drawable tokens ONLY;
# NEVER include negative words like 'speech bubbles', 'circle', or 'cicada' since Z-Image has no CFG).
WORLD_STYLE_LEAD = (
    "Dark moody crimson-and-ink painterly Korean dark-fantasy webtoon artwork, "
    "uniform crisp sepia-black ink lineart, deep chiaroscuro two-tone shadows, rich atmospheric lighting, "
    "clean edge-to-edge full-bleed illustration."
)


@dataclass(frozen=True, slots=True)
class WorldBible:
    world_id: str
    genre_label: str
    combat_aesthetic: str
    attire_aesthetic: str
    elder_build_default: str
    forbidden_tropes: str
    # Why: a scene's must_not_show omitted `katana` in xuanhuan Gu battles and Z-Image drew one. These
    # terms feed only prompt scrubbing and VLM QA; the positive replacement is what the prompt may state.
    world_forbidden_props: tuple[str, ...] = ()
    world_prop_replacements: str = ""
    # Why: owner judged square clean-line webtoon frames off-genre for LotM against the official donghua
    # (2026-12-04). Empty keeps WORLD_STYLE_LEAD so RI/ORV behave as before; `cinematic` also switches the
    # planner to wide frames and close-up-heavy coverage.
    style_lead: str = ""
    cinematic: bool = False
    # Why: m15 invented a thatched hut and a classroom for a gaslit Victorian-style room. Interiors and light
    # sources are induced from the volume text (grounded in it), then stated positively in the planner prompt.
    interiors: str = ""
    light_sources: str = ""


# Why: one shared cinematic look for every non-xianxia novel; palette must come from the scene's own light
# sources (crimson moon in LotM, subway fluorescents in ORV), so no colour is named here.
DONGHUA_STYLE_LEAD = (
    "Hand-painted 2D anime donghua key frame with visible cel-shaded linework, painterly matte background, cinematic framing, "
    "lighting motivated by the scene's own light sources, deep shadow, muted rich colour, "
    "stylised illustration, full-bleed frame."
)
LOTM_PALETTE = "Crimson moonlight and faint green-copper gaslight glow."

RI_WORLD_BIBLE = WorldBible(
    world_id="reverend-insanity",
    genre_label="dark xuanhuan Gu Master cultivation world",
    combat_aesthetic="luminous spiritual Gu worm energy wards, emerald-gold aperture blasts, mist and blood qi",
    attire_aesthetic="layered wide-sleeved Chinese cultivation silk and linen robes, cloth waist sashes, jade hair crowns",
    elder_build_default="lean sinewy or sturdy weathered martial Gu Master elder build with sharp battle-hardened eyes",
    forbidden_tropes="pure ancient Chinese xuanhuan cultivation robes and spiritual Gu energy only",
)


_FY_MASCULINE_FACE_DNA = (
    "strong chiseled masculine jawline, sharp angular cheekbones, thick straight masculine brow ridge, "
    "deep-set piercing narrow dark obsidian eyes, straight nose bridge, thin firm unsmiling lips, "
    "weathered cool pale skin, sturdy masculine neck"
)

WORLD_CHARACTER_SPECS: dict[str, CharacterSpec] = {
    "fy_body1": CharacterSpec(
        char_id="fy_body1",
        label="Fang Yuan (First Life, Demon Peak)",
        role="28-year-old adult demon lord at cliff standoff",
        age="28-year-old adult man",
        gender="male",
        face_shape=f"{_FY_MASCULINE_FACE_DNA}, hollow weathered adult cheeks",
        hair="long waist-length glossy jet-black hair partially loose and wind-swept around his broad shoulders",
        facial_hair="completely clean-shaven sharp masculine jaw, zero beard, zero moustache",
        build="tall broad-shouldered sinewy martial man physique",
        attire="tattered deep forest-green wide-sleeved cultivation robes darkened with dried crimson bloodstains, ripped collar exposing bruised collarbone",
        expression_default="icy calm indifferent dark eyes, ruthless masculine composure",
        seed_base=11000,
        negative_notes="Unmistakably a sharp masculine late-20s man; strong jaw and brow.",
    ),
    "fy_body2": CharacterSpec(
        char_id="fy_body2",
        label="Fang Yuan (Reborn 15yo Boy)",
        role="15-year-old adolescent boy after 500-year rebirth",
        age="15-year-old teenage boy",
        gender="male",
        face_shape="younger 15-year-old teenage version of Fang Yuan: pale chiseled diamond-oval masculine face, sharp youthful jawline, deep-set piercing narrow dark obsidian eyes, straight nose bridge, thin firm lips, cool pale skin, sturdy teenage neck",
        hair="long straight glossy jet-black hair hanging loose past his shoulders around his face",
        facial_hair="clean-shaven pale teenage boy jawline",
        build="lean athletic 15-year-old teenage boy shoulders and upright posture",
        attire="clean undyed pale grey-blue coarse cotton night sleeping tunic with neatly closed cross-collar and cloth waist tie",
        expression_default="subtle stunned shock melting into fierce dark excitement and sharp alert clarity",
        seed_base=22000,
        negative_notes="Younger 15-year-old version of adult Fang Yuan; cool pale skin, long loose black hair, masculine.",
    ),
    "clan_head": CharacterSpec(
        char_id="clan_head",
        label="Gu Yue Bo (Clan Head)",
        role="48-year-old black-haired clan patriarch with silver-streaked sideburns",
        age="48-year-old middle-aged",
        gender="male",
        face_shape="heavy broad square authoritative jaw, thick stern brows, firm steady eyes with faint lines, strong straight nose",
        hair="black hair with silver-streaked sideburns combed upward into a tall topknot bound inside a formal carved jade-and-silver guan hair crown",
        facial_hair="neatly trimmed black short beard and moustache",
        build="lean sturdy authoritative middle-aged martial patriarch torso, upright regal stance",
        attire="crisp pure-white heavy ceremonial silk clan robes with structured metallic silver-trimmed collar and ornate silver cloud cuff embroidery",
        expression_default="grave solemn clan patriarch authority",
        seed_base=33000,
        negative_notes="Authoritative middle-aged patriarch with black hair and silver-streaked sideburns in formal jade guan crown.",
    ),
    "accuser_female": CharacterSpec(
        char_id="accuser_female",
        label="Furious Female Gu Master Cultivator",
        role="26-year-old righteous faction female Gu Master",
        age="26-year-old adult",
        gender="female",
        face_shape="heart-shaped feminine face, sharp slanted phoenix eyes brimming with bitter rage, arched dark eyebrows, tapered chin",
        hair="long dark indigo-black hair gathered in a half-up topknot pinned with a cracked pale-jade hairpin, loose wind-whipped strands",
        facial_hair="smooth feminine skin, slender neck",
        build="slender agile female cultivator silhouette, narrow sloping shoulders",
        attire="layered crimson and off-white wide-sleeved Chinese cultivation martial robes with tied crimson silk waist sash",
        expression_default="furious bitter glare, lips parted shouting accusation",
        seed_base=44000,
        negative_notes="Unmistakably a female Gu Master cultivator in flowing robes, NOT male, NOT steel armor, NO sword.",
    ),
    "accuser_male": CharacterSpec(
        char_id="accuser_male",
        label="Elderly Righteous Faction Gu Master",
        role="65-year-old weathered righteous sect master leading cliff siege",
        age="65-year-old older martial master",
        gender="male",
        face_shape="gaunt craggy scarred face, deep etched brow ridges, jagged pale scar across left eyebrow, fierce hawk eyes",
        hair="swept-back iron-silver hair bound in a dark bronze hair ring",
        facial_hair="long trimmed silver-white beard and thick white eyebrows",
        build="tall lean sinewy weathered martial master build",
        attire="slate-blue and dark-charcoal wide-sleeved Chinese cultivation robes with crimson inner trim and jade belt",
        expression_default="grim fierce wrath, pointing accusingly",
        seed_base=55000,
        negative_notes="Weathered martial Gu Master elder in robes, NOT plate armor, NOT sword, NOT Fang Yuan.",
    ),
    "elder_1": CharacterSpec(
        char_id="elder_1",
        label="Gu Yue Martial Clan Elder",
        role="60-year-old lean weathered clan elder",
        age="60-year-old older martial elder",
        gender="male",
        face_shape="gaunt angular weathered cheekbones, stern experienced dark eyes, crisp silver eyebrows, faint old brow scar",
        hair="iron-grey hair tied neatly in a low scholar-warrior knot behind the crown",
        facial_hair="neatly trimmed grey moustache and short pointed chin beard",
        build="lean wiry battle-hardened martial elder build, upright posture",
        attire="loose unadorned warm-ivory linen ceremonial clan robes with wide sleeves and plain cloth sash",
        expression_default="measured grave elder composure",
        seed_base=77000,
        negative_notes="Lean weathered Gu Master martial elder in plain ivory robes; NOT plump, NOT fat monk, NOT clan_head crown.",
    ),
}


@dataclass(frozen=True, slots=True)
class V3SentinelSpec:
    sentinel_id: str
    char_key: str | None
    anchor_char_key: str | None  # Training-free anchor portrait for non-MC supporting faces
    use_mc_lora: bool
    control_group: str | None  # Scene location group locked via ControlNet Depth
    is_location_master: bool
    time_grade: str
    width: int
    height: int
    seed: int
    prompt: str
    skip_face_detail: bool = False


def build_scene_lighting_curve(
    time_of_day: str,
    lighting_weather: str,
    num_panels: int,
) -> list[str]:
    """Return one monotonic lighting grade per panel for a scene so palettes never jump arbitrarily."""
    if num_panels <= 0:
        return []
    tod = (time_of_day or "").lower()
    lw = (lighting_weather or "").strip()
    lw_low = lw.lower()

    # Reuse the v3 sentinel monotonic progression for dusk/sunset/afternoon scenes
    if tod in ("dusk", "sunset", "evening", "twilight", "afternoon") or any(
        k in lw_low for k in ("sunset", "dusk", "twilight", "afternoon")
    ):
        stages = (
            "Late-afternoon slanted amber-gold raking sunlight casting long hard slate shadows",
            "Blazing bronze-orange late sunset sky, warm crimson rim light",
            "Deepening blood-red dusk twilight sky with heavy violet-crimson shadows",
            "Dark crimson-and-black final twilight sky with dramatic hard shadows",
        )
        return [stages[min(3, (i * 4) // max(1, num_panels))] for i in range(num_panels)]

    # Night / candlelit / moonlit scenes keep one unified chiaroscuro night grade
    if tod in ("night", "midnight", "late night") or any(
        k in lw_low for k in ("night", "moon", "lantern", "candle")
    ):
        base = lw or "Cool dark chiaroscuro night ink lighting with deep black shadows"
        return [base] * num_panels

    if tod in ("dawn", "morning", "sunrise") or any(k in lw_low for k in ("dawn", "morning", "sunrise")):
        stages = (
            "Cool pale pre-dawn mist lighting with soft slate shadows",
            "Warm early-morning golden sunlight filtering cleanly across the scene",
        )
        return [stages[min(1, (i * 2) // max(1, num_panels))] for i in range(num_panels)]

    base = lw or "Balanced chiaroscuro atmospheric lighting"
    return [base] * num_panels


def infer_panel_emotions(
    scene_texts: dict[str, str],
    panel_summaries: dict[str, str],
    *,
    model: str = "ministral-3:8b",
) -> dict[str, str]:
    """Use LLM common-sense reasoning over chapter/scene prose to infer authentic facial emotion & gaze per panel."""
    import json
    import urllib.request

    items = "\n".join(f"- {pid}: {desc}" for pid, desc in panel_summaries.items())
    ctx = "\n\n".join(f"### {k}\n{v[:3500]}" for k, v in scene_texts.items())
    prompt = (
        "Read the novel scenes and infer the TRUE emotional state, facial expression, and gaze direction for each comic panel below.\n"
        "Use psychological common sense from the story context (e.g., if a character just survived death and regressed 500 years into his youth, he is thrilled, intensely excited, and triumphant—NOT blankly neutral—and gazes out at his past world).\n"
        "Output ONLY a JSON object mapping panel_id -> concise drawable emotion/gaze phrase (10-18 words).\n\n"
        f"Panels:\n{items}\n\nStory Context:\n{ctx}"
    )
    payload = json.dumps({
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "stream": False,
        "format": "json",
        "keep_alive": 0,
        "options": {"temperature": 0.1, "num_ctx": 8192, "num_predict": 600},
    }).encode("utf-8")
    req = urllib.request.Request("http://127.0.0.1:11434/api/chat", data=payload, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    raw = data.get("message", {}).get("content", "{}")
    parsed = json.loads(raw)
    return {str(k): str(v).strip() for k, v in parsed.items() if isinstance(v, str) and v.strip()}


def build_v3_sentinels(
    emotion_overrides: dict[str, str] | None = None,
    scene_states: dict[str, Any] | None = None,
) -> list[V3SentinelSpec]:
    """Build 14 Ch 1 sentinel prompts using WorldBible + SceneLightingCurve + canon elders + LLM emotion overrides."""
    emo = emotion_overrides or {}
    fy1 = WORLD_CHARACTER_SPECS["fy_body1"]
    fy2 = WORLD_CHARACTER_SPECS["fy_body2"]
    ch = WORLD_CHARACTER_SPECS["clan_head"]
    af = WORLD_CHARACTER_SPECS["accuser_female"]
    am = WORLD_CHARACTER_SPECS["accuser_male"]
    el = WORLD_CHARACTER_SPECS["elder_1"]
    wb = RI_WORLD_BIBLE

    # Monotonic Ch 1 Scene 1 (6-hr Demon Mountain Siege): late afternoon -> bronze sunset -> crimson dusk -> deep blood-twilight
    g_afternoon = "Late-afternoon slanted amber-gold raking sunlight casting long hard slate shadows across dark jagged cliff stone."
    g_sunset = "Blazing bronze-orange late sunset sky behind distant dark mountain peaks, warm crimson rim light raking across bloodied cliff rock."
    g_dusk = "Deepening blood-red dusk twilight sky with heavy violet-crimson shadows and warm dying sunset rim light."
    g_twilight_climax = "Dark crimson-and-black final twilight sky with dramatic hard shadows lit by flaring emerald-and-crimson aperture energy."

    # Scene 2 (Ancestral Hall -> Corridor) & Scene 3 (Night Bedroom Window)
    g_hall = "Dim candlelit warm amber-ochre interior inside a dark-timber clan ancestral hall at night, deep black ink shadows in upper rafters."
    g_corridor = "Warm hanging lantern glow along a dark-timber clan corridor while cool slate-blue spring rain falls outside open eaves."
    g_window_night = "Cool dark slate-blue rain-washed night light from an open wooden lattice window, tiny warm distant village lantern lights far below."

    specs = [
        V3SentinelSpec(
            sentinel_id="s01_accuser1",
            char_key="accuser_male",
            anchor_char_key="accuser_male",
            use_mc_lora=False,
            control_group=None,
            is_location_master=False,
            time_grade=g_afternoon,
            width=768,
            height=960,
            seed=7001,
            prompt=(
                f"{WORLD_STYLE_LEAD} Medium-close low-angle shot on a blood-stained rocky mountain cliff. {g_afternoon} "
                f"{am.label}: {am.age} {am.gender}, {am.face_shape}, {am.hair}, {am.facial_hair}, {am.build}, "
                f"wearing {am.attire}, thrusting an accusing finger forward and shouting furiously. "
                f"Distant blurred Gu Master cultivators in robes behind him. {wb.forbidden_tropes}."
            ),
        ),
        V3SentinelSpec(
            sentinel_id="s02_accuser4_female",
            char_key="accuser_female",
            anchor_char_key="accuser_female",
            use_mc_lora=False,
            control_group=None,
            is_location_master=False,
            time_grade=g_afternoon,
            width=768,
            height=960,
            seed=7002,
            prompt=(
                f"{WORLD_STYLE_LEAD} Dramatic medium-close shot on a jagged rocky cliff plateau. {g_afternoon} "
                f"{af.label}: {af.age} {af.gender}, {af.face_shape}, {af.hair}, {af.build}, "
                f"wearing {af.attire}, shouting with bitter tear-rimmed eyes and furious hatred as wind whips loose dark hair strands. "
                f"{wb.forbidden_tropes}."
            ),
        ),
        V3SentinelSpec(
            sentinel_id="s03_fy_cliff_calm",
            char_key="fy_body1",
            anchor_char_key=None,
            use_mc_lora=True,
            control_group="mountain_cliff",
            is_location_master=True,
            time_grade=g_sunset,
            width=768,
            height=1024,
            seed=7003,
            prompt=(
                f"{WORLD_STYLE_LEAD} Dramatic low-angle medium-wide shot on a jagged blood-stained mountain cliff ledge. {g_sunset} "
                f"Standing alone at center foreground: {fy1.label}, {fy1.age} {fy1.gender}, {fy1.face_shape}, {fy1.hair}, {fy1.facial_hair}, "
                f"wearing tattered bloodstained deep forest-green Chinese cultivation robes billowing in mountain wind, calm icy detached eyes. "
                f"Across a wide open combat gap far in the background stand scattered distant righteous Gu Masters in robes with glowing spiritual Gu wards, never crowding near him. {wb.forbidden_tropes}."
            ),
        ),
        V3SentinelSpec(
            sentinel_id="s04_fy_laughing",
            char_key="fy_body1",
            anchor_char_key="fy_body1",
            use_mc_lora=True,
            control_group="mountain_cliff",
            is_location_master=False,
            time_grade=g_dusk,
            width=768,
            height=960,
            seed=7004,
            prompt=(
                f"{WORLD_STYLE_LEAD} Expressive medium shot at the solitary rocky cliff edge overlooking vast blood-red sunset peaks, completely empty air behind him with zero bystanders. {g_dusk} "
                f"{fy1.label}: {fy1.age} {fy1.gender}, {fy1.face_shape}, {fy1.hair}, {fy1.facial_hair}, "
                f"wearing tattered bloodstained deep forest-green wide-sleeved cultivation robes, pale bruised cheek, "
                f"sober bitter-serene half-smile gazing toward the dying sunset horizon with ruthless calm clarity. {wb.forbidden_tropes}."
            ),
        ),
        V3SentinelSpec(
            sentinel_id="s05_crowd_reaction_laugh",
            char_key="accuser_male",
            anchor_char_key="accuser_male",
            use_mc_lora=False,
            control_group=None,
            is_location_master=False,
            time_grade=g_dusk,
            width=896,
            height=768,
            seed=7005,
            prompt=(
                f"{WORLD_STYLE_LEAD} Medium-wide dramatic reverse shot on the dark rocky mountain ridge facing away from the cliff edge, NO Fang Yuan anywhere in frame. {g_dusk} "
                f"Four distinct righteous Gu Masters—{am.label} ({am.age}, {am.face_shape}, {am.hair}, {am.facial_hair}, {am.attire}), "
                f"a wary younger scholar-cultivator in dark-indigo robes, a wounded female cultivator clutching her bandaged sleeve, and a lean bearded elder in grey silk robes—recoiling a step back in alarm while raising faint luminous jade and amber Gu spirit shields in their palms. {wb.forbidden_tropes}."
            ),
        ),
        V3SentinelSpec(
            sentinel_id="s06_energy_surge_boom",
            char_key="fy_body1",
            anchor_char_key=None,
            use_mc_lora=True,
            control_group="mountain_cliff",
            is_location_master=False,
            time_grade=g_twilight_climax,
            width=768,
            height=1152,
            seed=7006,
            prompt=(
                f"{WORLD_STYLE_LEAD} Vertical full-bleed dramatic low-angle climax shot on the dark bloodstained mountain cliff edge. {g_twilight_climax} "
                f"Centered heroically: blood-streaked {fy1.label} ({fy1.age}, {_FY_MASCULINE_FACE_DNA}, crimson blood on cheek and chest, deeply tattered blood-soaked dark forest-green robes whipping violently), "
                f"grim fierce unyielding expression as blinding crimson-and-emerald Gu aperture energy detonates outward from his chest, hurling distant dark silhouettes of attacking Gu Masters backward across the cliff. {wb.forbidden_tropes}."
            ),
        ),
        V3SentinelSpec(
            sentinel_id="s07_clan_head_prayer",
            char_key="clan_head",
            anchor_char_key="clan_head",
            use_mc_lora=False,
            control_group="ancestral_hall",
            is_location_master=True,
            time_grade=g_hall,
            width=768,
            height=960,
            seed=7007,
            prompt=(
                f"{WORLD_STYLE_LEAD} Medium-wide three-quarter shot inside a solemn dark-timber ancestral hall at night. {g_hall} "
                f"In foreground center, kneeling upright with eyes shut in solemn prayer before a tall black-lacquered ancestral shrine holding tiered wooden memorial tablets and smoking copper incense: "
                f"{ch.label} ({ch.age} {ch.gender}, {ch.face_shape}, {ch.hair}, {ch.facial_hair}, {ch.build}, wearing {ch.attire}). "
                f"Ordered straight rows of distinct canon clan elders kneel behind him in plain white ceremonial robes: a short pockmarked old man with a full head of fiery red hair and beard (Gu Yue Chi Lian), a tall narrow horse-faced senior man (Gu Yue Mo Chen), a hunched treebark-wrinkled old woman (Gu Yue Yao Ji), and varied middle-aged martial male branch leaders. {wb.forbidden_tropes}."
            ),
        ),
        V3SentinelSpec(
            sentinel_id="s08_elders_kowtow",
            char_key=None,
            anchor_char_key=None,
            use_mc_lora=False,
            control_group=None,
            is_location_master=False,
            time_grade=g_hall,
            width=896,
            height=768,
            seed=7008,
            prompt=(
                f"{WORLD_STYLE_LEAD} Symmetrical one-point perspective high-angle shot inside the candlelit dark-timber ancestral hall at night looking straight down the central aisle toward the far altar wall. {g_hall} "
                f"On the left and right of the straight central stone aisle, eight distinct clan elders—including a short red-haired old man, a tall gaunt horse-faced elder, a hunched elderly woman, and varied middle-aged bearded male branch elders—in loose ivory-white ceremonial robes kneel in two straight grid-aligned parallel columns of four behind the white-haired Clan Head, every elder seen from behind facing strictly straight ahead toward the tall black-lacquered memorial shrine on the far wall in solemn kowtow. {wb.forbidden_tropes}."
            ),
        ),
        V3SentinelSpec(
            sentinel_id="s09_corridor_elder",
            char_key="elder_1",
            anchor_char_key="elder_1",
            use_mc_lora=False,
            control_group=None,
            is_location_master=False,
            time_grade=g_corridor,
            width=768,
            height=960,
            seed=7009,
            prompt=(
                f"{WORLD_STYLE_LEAD} Medium three-shot standing inside a traditional dark-wood ancestral temple corridor at night. {g_corridor} "
                f"Standing and conversing quietly in loose post-ceremony grouping: {el.label} ({el.age} {el.gender}, {el.face_shape}, {el.hair}, {el.facial_hair}, {el.build}, wearing {el.attire}) "
                f"beside short pockmarked old man Gu Yue Chi Lian (with a full head of fiery red hair and trimmed red-grey beard, wearing plain ivory ceremonial robes) and tall narrow horse-faced senior man Gu Yue Mo Chen (iron-grey hair, stern narrow jaw, ivory ceremonial robes). {wb.forbidden_tropes}."
            ),
        ),
        V3SentinelSpec(
            sentinel_id="s10_bai_ning_bing_inset",
            char_key=None,
            anchor_char_key=None,
            use_mc_lora=False,
            control_group=None,
            is_location_master=False,
            time_grade="Cool pale mist and chiaroscuro night ink lighting.",
            width=640,
            height=832,
            seed=7010,
            prompt=(
                f"{WORLD_STYLE_LEAD} Dramatic medium-close portrait emerging from swirling cool white mist. "
                f"A strikingly handsome 15-year-old rival prodigy boy with shoulder-length glossy silver-white hair, sharp refined pale features, cold piercing ice-blue eyes, aloof half-smirk, "
                f"wearing crisp white and ice-blue Chinese cultivation martial robes. {wb.forbidden_tropes}."
            ),
        ),
        V3SentinelSpec(
            sentinel_id="s11_clan_head_window",
            char_key="clan_head",
            anchor_char_key="clan_head",
            use_mc_lora=False,
            control_group="night_window",
            is_location_master=False,
            time_grade=g_window_night,
            width=768,
            height=960,
            seed=7011,
            prompt=(
                f"{WORLD_STYLE_LEAD} Atmospheric interior three-quarter side-back shot inside a third-floor dark wooden garret room at night. {g_window_night} "
                f"Standing inside beside an open wooden lattice window looking out over rain-slicked dark roofs and warm village lanterns below: "
                f"{ch.label} ({ch.age} {ch.gender}, {ch.hair}, {ch.facial_hair}, wearing {ch.attire}). {wb.forbidden_tropes}."
            ),
        ),
        V3SentinelSpec(
            sentinel_id="s12_reborn_eyes_match_cut",
            char_key="fy_body2",
            anchor_char_key=None,
            use_mc_lora=False,
            control_group="night_window",
            is_location_master=True,
            time_grade=g_window_night,
            width=768,
            height=896,
            seed=7012,
            skip_face_detail=True,
            prompt=(
                f"{WORLD_STYLE_LEAD} Cinematic atmospheric close-up three-quarter profile inside a dark-wood bedroom at an open wooden lattice window looking out onto glowing golden village lanterns in spring rain. {g_window_night} "
                f"{fy2.label} ({fy2.face_shape}, {fy2.hair}, wearing {fy2.attire}) gazes outward through the rain-speckled window with subtle stunned shock and sharp gleaming obsidian eyes reflecting distant warm village lights."
            ),
        ),
        V3SentinelSpec(
            sentinel_id="s13_young_palms_fist",
            char_key="fy_body2",
            anchor_char_key="fy_body1",
            use_mc_lora=False,
            control_group="night_window",
            is_location_master=False,
            time_grade=g_window_night,
            width=768,
            height=896,
            seed=7013,
            skip_face_detail=False,
            prompt=(
                f"{WORLD_STYLE_LEAD} Expressive medium-close three-quarter shot inside a dark-wood bedroom standing beside an open rainy lattice window at night, looking OUT through the open window with both hands resting calmly on the wooden windowsill. {g_window_night} "
                f"{fy2.label} ({fy2.age} {fy2.gender}, {fy2.face_shape}, {fy2.hair}, {fy2.build}, wearing {fy2.attire}), "
                f"{emo.get('s13_young_palms_fist', 'subtle breathless shock melting into burning dark excitement and a sharp thrilled half-smirk as he realizes he has truly regressed 500 years into his past')}, "
                f"rainy dark night outside the window."
            ),
        ),
        V3SentinelSpec(
            sentinel_id="s14_reborn_window",
            char_key="fy_body2",
            anchor_char_key="fy_body1",
            use_mc_lora=False,
            control_group="night_window",
            is_location_master=False,
            time_grade=g_window_night,
            width=768,
            height=1024,
            seed=7014,
            skip_face_detail=False,
            prompt=(
                f"{WORLD_STYLE_LEAD} Full-figure three-quarter side-view inside a dark-wood bedroom standing right beside a tall open wooden lattice window with hands resting at his sides and gazing intently OUT through the open window at the rainy village lantern lights far below. {g_window_night} "
                f"{fy2.label} ({fy2.age} {fy2.gender}, {fy2.face_shape}, {fy2.hair}, {fy2.facial_hair}, {fy2.build}, wearing {fy2.attire}), "
                f"{emo.get('s14_reborn_window', 'face turned toward the open night window with subtle stunned awe turning into burning dark excitement, triumphant sharp smirk, and fierce ambition gleaming in his eyes as he looks out over his reborn world')}, "
                f"clear rainy night air outside."
            ),
        ),
    ]
    if not scene_states:
        return specs

    from scripts.ceiling.scene_state import NovelVocab, render_location_clause, render_slot_phrases

    ri_vocab = NovelVocab(
        figures="cultivators",
        focus="the ancestral memorial tablets",
        garment="robes",
        locations={
            "mountain_cliff": "on a blood-stained rocky mountain cliff",
            "ancestral_hall": "inside a solemn dark-timber ancestral hall before tiered wooden memorial tablets",
            "temple_corridor": "inside a traditional dark-wood ancestral temple corridor",
            "ancestral_hall_corridor": "inside a traditional dark-wood ancestral temple corridor",
            "clan_head_room": "inside a third-floor dark wooden garret room beside an open rainy wooden lattice window",
            "garret_window": "inside a third-floor dark wooden garret room beside an open rainy wooden lattice window",
            "fy_room": "inside a dark-wood bedroom at an open rainy wooden lattice window looking out onto village lights",
            "thought_inset": "emerging from swirling cool white mist against a plain smoky background",
        },
    )

    slot_map: dict[str, dict[str, str]] = {
        "s01_accuser1": {
            "setting": f"{WORLD_STYLE_LEAD} Medium-close low-angle shot on a blood-stained rocky mountain cliff.",
            "lighting": g_afternoon,
            "subject_pose": (
                f"{am.label}: {am.age} {am.gender}, {am.face_shape}, {am.hair}, {am.facial_hair}, {am.build}, "
                f"wearing {am.attire}, thrusting an accusing finger forward and shouting furiously."
            ),
            "background_people": "Distant blurred Gu Master cultivators in robes behind him.",
            "tail": f"{wb.forbidden_tropes}.",
        },
        "s02_accuser4_female": {
            "setting": f"{WORLD_STYLE_LEAD} Dramatic medium-close shot on a jagged rocky cliff plateau.",
            "lighting": g_afternoon,
            "subject_pose": (
                f"{af.label}: {af.age} {af.gender}, {af.face_shape}, {af.hair}, {af.build}, "
                f"wearing {af.attire}, shouting with bitter tear-rimmed eyes and furious hatred as wind whips loose dark hair strands."
            ),
            "background_people": "",
            "tail": f"{wb.forbidden_tropes}.",
        },
        "s03_fy_cliff_calm": {
            "setting": f"{WORLD_STYLE_LEAD} Dramatic low-angle medium-wide shot on a jagged blood-stained mountain cliff ledge.",
            "lighting": g_sunset,
            "subject_pose": (
                f"Standing at center foreground: {fy1.label}, {fy1.age} {fy1.gender}, {fy1.face_shape}, {fy1.hair}, {fy1.facial_hair}, "
                f"wearing tattered bloodstained deep forest-green Chinese cultivation robes billowing in mountain wind, calm icy detached eyes."
            ),
            "background_people": "Across a wide open combat gap far in the background stand scattered distant righteous Gu Masters in robes with glowing spiritual Gu wards, never crowding near him.",
            "tail": f"{wb.forbidden_tropes}.",
        },
        "s04_fy_laughing": {
            "setting": f"{WORLD_STYLE_LEAD} Expressive medium shot at the solitary rocky cliff edge overlooking vast mountain peaks.",
            "lighting": g_dusk,
            "subject_pose": (
                f"{fy1.label}: {fy1.age} {fy1.gender}, {fy1.face_shape}, {fy1.hair}, {fy1.facial_hair}, "
                f"wearing tattered bloodstained deep forest-green wide-sleeved cultivation robes, pale bruised cheek, "
                f"sober bitter-serene half-smile gazing toward the horizon with ruthless calm clarity."
            ),
            "background_people": "completely empty air behind him with zero bystanders.",
            "tail": f"{wb.forbidden_tropes}.",
        },
        "s05_crowd_reaction_laugh": {
            "setting": f"{WORLD_STYLE_LEAD} Medium-wide dramatic reverse shot on the dark rocky mountain ridge facing away from the cliff edge, NO Fang Yuan anywhere in frame.",
            "lighting": g_dusk,
            "subject_pose": (
                f"Four distinct righteous Gu Masters—{am.label} ({am.age}, {am.face_shape}, {am.hair}, {am.facial_hair}, {am.attire}), "
                f"a wary younger scholar-cultivator in dark-indigo robes, a wounded female cultivator clutching her bandaged sleeve, and a lean bearded elder in grey silk robes—recoiling a step back in alarm while raising faint luminous jade and amber Gu spirit shields in their palms."
            ),
            "background_people": "",
            "tail": f"{wb.forbidden_tropes}.",
        },
        "s06_energy_surge_boom": {
            "setting": f"{WORLD_STYLE_LEAD} Vertical full-bleed dramatic low-angle climax shot on the dark bloodstained mountain cliff edge.",
            "lighting": g_twilight_climax,
            "subject_pose": (
                f"Centered heroically: blood-streaked {fy1.label} ({fy1.age}, {_FY_MASCULINE_FACE_DNA}, crimson blood on cheek and chest, deeply tattered blood-soaked dark forest-green robes whipping violently), "
                f"grim fierce unyielding expression as blinding crimson-and-emerald Gu aperture energy detonates outward from his chest."
            ),
            "background_people": "hurling distant dark silhouettes of attacking Gu Masters backward across the cliff.",
            "tail": f"{wb.forbidden_tropes}.",
        },
        "s07_clan_head_prayer": {
            "setting": f"{WORLD_STYLE_LEAD} Medium-wide three-quarter shot inside a solemn dark-timber ancestral hall.",
            "lighting": g_hall,
            "subject_pose": (
                f"In foreground center, kneeling upright with eyes shut in solemn prayer before a tall black-lacquered ancestral shrine holding tiered wooden memorial tablets and smoking copper incense: "
                f"{ch.label} ({ch.age} {ch.gender}, {ch.face_shape}, {ch.hair}, {ch.facial_hair}, {ch.build}, wearing {ch.attire})."
            ),
            "background_people": (
                "Ordered straight rows of distinct canon clan elders kneel behind him in plain white ceremonial robes: "
                "a short pockmarked old man with a full head of fiery red hair and beard (Gu Yue Chi Lian), "
                "a tall narrow horse-faced senior man (Gu Yue Mo Chen), a hunched treebark-wrinkled old woman (Gu Yue Yao Ji), "
                "and varied middle-aged martial male branch leaders."
            ),
            "tail": f"{wb.forbidden_tropes}.",
        },
        "s08_elders_kowtow": {
            "setting": f"{WORLD_STYLE_LEAD} Symmetrical one-point perspective high-angle shot inside the candlelit dark-timber ancestral hall looking straight down the central aisle toward the far altar wall.",
            "lighting": g_hall,
            "subject_pose": (
                "Eight distinct clan elders—including a short red-haired old man, a tall gaunt horse-faced elder, a hunched elderly woman, "
                "and varied middle-aged bearded male branch elders—in loose ivory-white ceremonial robes, led by the white-haired Clan Head."
            ),
            "background_people": "kneeling in two straight grid-aligned parallel columns of four behind the Clan Head, every elder seen from behind facing strictly straight ahead toward the tall black-lacquered memorial shrine on the far wall in solemn kowtow.",
            "tail": f"{wb.forbidden_tropes}.",
        },
        "s09_corridor_elder": {
            "setting": f"{WORLD_STYLE_LEAD} Medium three-shot standing inside a traditional dark-wood ancestral temple corridor.",
            "lighting": g_corridor,
            "subject_pose": (
                f"Standing and conversing quietly in loose post-ceremony grouping: {el.label} ({el.age} {el.gender}, {el.face_shape}, {el.hair}, {el.facial_hair}, {el.build}, wearing {el.attire}) "
                f"beside short pockmarked old man Gu Yue Chi Lian (with a full head of fiery red hair and trimmed red-grey beard, wearing plain ivory ceremonial robes) "
                f"and tall narrow horse-faced senior man Gu Yue Mo Chen (iron-grey hair, stern narrow jaw, ivory ceremonial robes)."
            ),
            "background_people": "",
            "tail": f"{wb.forbidden_tropes}.",
        },
        "s10_bai_ning_bing_inset": {
            "setting": f"{WORLD_STYLE_LEAD} Dramatic medium-close portrait emerging from swirling cool white mist.",
            "lighting": "Cool pale mist and chiaroscuro ink lighting.",
            "subject_pose": (
                "A strikingly handsome 15-year-old rival prodigy boy with shoulder-length glossy silver-white hair, sharp refined pale features, cold piercing ice-blue eyes, aloof half-smirk, "
                "wearing crisp white and ice-blue Chinese cultivation martial robes."
            ),
            "background_people": "",
            "tail": f"{wb.forbidden_tropes}.",
        },
        "s11_clan_head_window": {
            "setting": f"{WORLD_STYLE_LEAD} Atmospheric interior three-quarter side-back shot inside a third-floor dark wooden garret room.",
            "lighting": g_window_night,
            "subject_pose": (
                f"Standing inside beside an open wooden lattice window looking out over rain-slicked dark roofs and warm village lanterns below: "
                f"{ch.label} ({ch.age} {ch.gender}, {ch.hair}, {ch.facial_hair}, wearing {ch.attire})."
            ),
            "background_people": "",
            "tail": f"{wb.forbidden_tropes}.",
        },
        "s12_reborn_eyes_match_cut": {
            "setting": f"{WORLD_STYLE_LEAD} Cinematic atmospheric close-up three-quarter profile inside a dark-wood bedroom at an open wooden lattice window looking out onto glowing golden village lanterns in spring rain.",
            "lighting": g_window_night,
            "subject_pose": (
                f"{fy2.label} ({fy2.face_shape}, {fy2.hair}, wearing {fy2.attire}) gazes outward through the rain-speckled window with subtle stunned shock and a sharp gleaming gaze reflecting distant warm village lights."
            ),
            "background_people": "",
            "tail": "",
        },
        "s13_young_palms_fist": {
            "setting": f"{WORLD_STYLE_LEAD} Expressive medium-close three-quarter shot inside a dark-wood bedroom standing beside an open rainy lattice window, looking OUT through the open window with both hands resting calmly on the wooden windowsill.",
            "lighting": g_window_night,
            "subject_pose": (
                f"{fy2.label} ({fy2.age} {fy2.gender}, {fy2.face_shape}, {fy2.hair}, {fy2.build}, wearing {fy2.attire}), "
                f"{emo.get('s13_young_palms_fist', 'subtle breathless shock melting into burning dark excitement and a sharp thrilled half-smirk as he realizes he has truly regressed 500 years into his past')}."
            ),
            "background_people": "",
            "tail": "",
        },
        "s14_reborn_window": {
            "setting": f"{WORLD_STYLE_LEAD} Full-figure three-quarter side-view inside a dark-wood bedroom standing right beside a tall open wooden lattice window with hands resting at his sides and gazing intently OUT through the open window at the rainy village lantern lights far below.",
            "lighting": g_window_night,
            "subject_pose": (
                f"{fy2.label} ({fy2.age} {fy2.gender}, {fy2.face_shape}, {fy2.hair}, {fy2.facial_hair}, {fy2.build}, wearing {fy2.attire}), "
                f"{emo.get('s14_reborn_window', 'face turned toward the open window with subtle stunned awe turning into burning dark excitement, triumphant sharp smirk, and fierce ambition gleaming in his eyes as he looks out over his reborn world')}."
            ),
            "background_people": "",
            "tail": "",
        },
    }

    out: list[V3SentinelSpec] = []
    for sp in specs:
        st = scene_states.get(sp.sentinel_id)
        if st is None:
            out.append(sp)
            continue
        slots = dict(slot_map[sp.sentinel_id])
        replacements = render_slot_phrases(st, vocab=ri_vocab)
        if not replacements:
            out.append(sp)
            continue
        if "lighting" in replacements:
            slots["lighting"] = f"{replacements['lighting']}."
        if "background_people" in replacements:
            slots["background_people"] = f"{replacements['background_people']}."
        loc_clause = render_location_clause(st, vocab=ri_vocab)
        if getattr(st, "bg_relation", None) == "ritual_same_direction" or getattr(st, "formation", None) == "rows_facing_focus":
            # Rear view puts backs to the camera so everyone faces the focal object naturally and stays faceless.
            focus_phrase = ri_vocab.focus or "the focal object"
            loc_suffix = f" {loc_clause}" if loc_clause else ""
            slots["setting"] = (
                f"{WORLD_STYLE_LEAD} Rear view from behind the kneeling rows, backs to camera, "
                f"all kneeling and facing away toward {focus_phrase}{loc_suffix}."
            )
            pose_txt = slots["subject_pose"]
            for cue in (
                "with eyes shut ",
                "upright regal stance, ",
                "upright regal stance",
                f"{ch.face_shape}, ",
                f"{ch.facial_hair}, ",
            ):
                pose_txt = pose_txt.replace(cue, "")
            slots["subject_pose"] = (
                f"Kneeling low from behind, back to camera, no visible face, facing away toward {focus_phrase}: {pose_txt}"
            )
        elif getattr(st, "shot_framing", ""):
            loc_suffix = f" {loc_clause}" if loc_clause else ""
            slots["setting"] = f"{WORLD_STYLE_LEAD} {st.shot_framing.capitalize()}{loc_suffix}."
        elif loc_clause and loc_clause.lower() not in slots["setting"].lower():
            slots["setting"] = f"{slots['setting'].rstrip('.')} {loc_clause}."
        if "subject_pose" in replacements:
            body_phrase = replacements["subject_pose"]
            if getattr(st, "body_state", "unharmed") != "unharmed":
                # Prepend injury state before the long face DNA so it survives prompt attention/truncation.
                slots["subject_pose"] = f"{body_phrase}; {slots['subject_pose']}"
            else:
                slots["subject_pose"] = f"{slots['subject_pose']} ({body_phrase})."
        ordered = [
            slots["setting"],
            slots["lighting"],
            slots["subject_pose"],
            slots["background_people"],
            slots["tail"],
        ]
        new_prompt = " ".join(p.strip() for p in ordered if p and p.strip())
        out.append(replace(sp, prompt=new_prompt))
    return out
