"""World-grounded CFG-free drama compiler, monotonic SceneLightingCurve, and Gu Master cast specs."""

from __future__ import annotations

from dataclasses import dataclass

from scripts.ceiling.specs import CHARACTER_SPECS, FANG_YUAN_FACE_DNA, CharacterSpec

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


RI_WORLD_BIBLE = WorldBible(
    world_id="reverend-insanity",
    genre_label="dark xuanhuan Gu Master cultivation world",
    combat_aesthetic="luminous spiritual Gu worm energy wards, emerald-gold aperture blasts, mist and blood qi",
    attire_aesthetic="layered wide-sleeved Chinese cultivation silk and linen robes, cloth waist sashes, jade hair crowns",
    elder_build_default="lean sinewy or sturdy weathered martial Gu Master elder build with sharp battle-hardened eyes",
    forbidden_tropes="pure ancient Chinese xuanhuan cultivation robes and spiritual Gu energy only",
)


WORLD_CHARACTER_SPECS: dict[str, CharacterSpec] = {
    "fy_body1": CHARACTER_SPECS["fy_body1"],
    "fy_body2": CHARACTER_SPECS["fy_body2"],
    "clan_head": CHARACTER_SPECS["clan_head"],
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


def build_v3_sentinels() -> list[V3SentinelSpec]:
    """Build 14 Ch 1 sentinel prompts using WorldBible + SceneLightingCurve + CFG-free drama ordering."""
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

    return [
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
            anchor_char_key=None,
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
                f"Centered heroically: blood-streaked {fy1.label} ({fy1.age}, {FANG_YUAN_FACE_DNA}, crimson blood on cheek and chest, deeply tattered blood-soaked dark forest-green robes whipping violently), "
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
                f"{ch.label} ({ch.age} {ch.gender}, {ch.face_shape}, {ch.hair}, {ch.facial_hair}, lean authoritative build, wearing {ch.attire}). "
                f"Ordered straight rows of lean white-robed martial clan elders kneel respectfully behind him in the candlelit gloom. {wb.forbidden_tropes}."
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
                f"On the left and right of the straight central stone aisle, eight lean martial clan elders in loose ivory-white ceremonial robes kneel in two straight grid-aligned parallel columns of four behind the Clan Head, every elder seen from behind facing strictly straight ahead toward the tall black-lacquered memorial shrine on the far wall in solemn kowtow. {wb.forbidden_tropes}."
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
                f"{WORLD_STYLE_LEAD} Medium two-shot standing inside a traditional dark-wood ancestral temple corridor at night. {g_corridor} "
                f"Standing and conversing quietly in loose post-ceremony grouping: {el.label} ({el.age} {el.gender}, {el.face_shape}, {el.hair}, {el.facial_hair}, {el.build}, wearing {el.attire}) "
                f"beside another lean weathered martial clan elder in plain ivory ceremonial robes. {wb.forbidden_tropes}."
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
                f"{ch.label} ({ch.age} {ch.gender}, black hair in tall topknot with silver-jade guan crown, silver-streaked sideburns, short trimmed charcoal beard, white silver-trimmed ceremonial robes). {wb.forbidden_tropes}."
            ),
        ),
        V3SentinelSpec(
            sentinel_id="s12_reborn_eyes_match_cut",
            char_key="fy_body2",
            anchor_char_key="fy_body2",
            use_mc_lora=False,
            control_group=None,
            is_location_master=False,
            time_grade=g_window_night,
            width=896,
            height=512,
            seed=7012,
            prompt=(
                f"{WORLD_STYLE_LEAD} Extreme close-up horizontal cinematic strip framing strictly the bridge of the nose and clear luminous pitch-black eyes of a 15-year-old boy in dark rainy night shadow. {g_window_night} "
                f"Smooth youthful brow and straight jet-black hair strands over temple, tiny warm golden village lantern reflections gleaming inside his dark pupils."
            ),
        ),
        V3SentinelSpec(
            sentinel_id="s13_young_palms_fist",
            char_key="fy_body2",
            anchor_char_key="fy_body2",
            use_mc_lora=False,
            control_group=None,
            is_location_master=False,
            time_grade=g_window_night,
            width=768,
            height=896,
            seed=7013,
            prompt=(
                f"{WORLD_STYLE_LEAD} Expressive medium-close shot inside a dark-wood bedroom beside an open rainy lattice window at night. {g_window_night} "
                f"A slim 15-year-old boy ({fy2.face_shape}, {fy2.hair}, wearing pale grey-blue coarse cotton sleeping tunic) looking down in quiet wonder at his raised bare unscarred pale palms slowly curling into a clenched fist against dark empty shadow."
            ),
        ),
        V3SentinelSpec(
            sentinel_id="s14_reborn_window",
            char_key="fy_body2",
            anchor_char_key="fy_body2",
            use_mc_lora=False,
            control_group="night_window",
            is_location_master=True,
            time_grade=g_window_night,
            width=768,
            height=1024,
            seed=7014,
            prompt=(
                f"{WORLD_STYLE_LEAD} Full-figure atmospheric vertical shot inside a dark-wood bedroom beside a tall open wooden lattice window overlooking distant rainy village lantern lights at night. {g_window_night} "
                f"Standing calm at the open window in cool misty spring rain: {fy2.label} ({fy2.age} {fy2.gender}, {fy2.face_shape}, {fy2.hair}, {fy2.facial_hair}, {fy2.build}, wearing {fy2.attire}), clear dark rainy night air around him."
            ),
        ),
    ]
