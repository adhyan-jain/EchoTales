"""Character visual specifications, locked style/face-DNA blocks, and hand-written sentinel prompts."""

from __future__ import annotations

from dataclasses import dataclass

# Single identical style lock string applied verbatim to EVERY character portrait and panel render
# so all 6 cast portraits occupy the exact same drawing style centroid.
LOCKED_STYLE_PREFIX = (
    "Modern Korean dark-fantasy action webtoon style (uniform crisp fine sepia-black ink lineart of constant medium weight, "
    "clean sharp two-tone cel shading with subtle soft terminator gradients, detailed multi-layered iris catchlights with clean upper lid shadow, "
    "muted desaturated ink-wash chiaroscuro palette, subtle warm key rim light from upper left paired with cool slate fill light, "
    "plain dark matte slate-charcoal studio background with zero architecture or props, centered chest-and-waist-up portrait framing at eye level, "
    "no painterly oil strokes, no soft airbrush glow, no text, no speech bubbles, no watermarks)."
)

# Backwards-compatible alias for sentinel prompts using locked webtoon visual grammar
STYLE_PREFIX = (
    "Modern Korean dark-fantasy action webtoon style: uniform crisp fine sepia-black ink lineart of constant medium weight, "
    "clean sharp two-tone cel shading with subtle soft terminator gradients, detailed multi-layered iris catchlights, "
    "muted desaturated ink-wash chiaroscuro palette, dramatic atmospheric lighting, no text, no speech bubbles, no sound effects, no watermarks."
)

# Verbatim facial DNA shared between Fang Yuan Body 1 (adult) and Body 2 (15yo youth); only age phrasing differs.
FANG_YUAN_FACE_DNA = (
    "distinct narrow sculpted diamond-angular jawline, sharp high cheekbones, long piercing narrow upturned obsidian-dark eyes with dark irises and crisp upper lid crease, "
    "thin straight blade-like dark eyebrows angled slightly downward, straight refined slender nose bridge, thin controlled unsmiling lips, "
    "cool pale jade-fair skin tone, naturally straight glossy jet-black hair with middle-parted strands framing temple and cheek"
)


@dataclass(frozen=True, slots=True)
class CharacterSpec:
    char_id: str
    label: str
    role: str
    age: str
    gender: str
    face_shape: str
    hair: str
    facial_hair: str
    build: str
    attire: str
    expression_default: str
    seed_base: int
    negative_notes: str = ""

    def portrait_prompt(self, angle_cue: str, lighting_cue: str, expression_cue: str) -> str:
        return (
            f"{LOCKED_STYLE_PREFIX} "
            f"Single character only, {angle_cue}, {lighting_cue}. "
            f"{self.label}: {self.age} {self.gender}, {self.face_shape}, "
            f"{self.hair}, {self.facial_hair}, {self.build}, {expression_cue}. "
            f"Wearing {self.attire}. {self.negative_notes}"
        ).strip()


CHARACTER_SPECS: dict[str, CharacterSpec] = {
    "fy_body1": CharacterSpec(
        char_id="fy_body1",
        label="Fang Yuan (First Life, Demon Peak)",
        role="28-year-old adult demon lord at cliff standoff",
        age="28-year-old young adult",
        gender="male",
        face_shape=f"{FANG_YUAN_FACE_DNA}, hollow weathered adult cheeks",
        hair="long waist-length glossy jet-black hair partially loose and wind-swept around his shoulders",
        facial_hair="completely clean-shaven sharp adult jaw, zero beard, zero moustache",
        build="tall lean sinewy martial artist shoulders",
        attire="tattered deep forest-green wide-sleeved cultivation robes darkened with dried crimson bloodstains, ripped neckline exposing bruised pale collarbone",
        expression_default="icy calm indifferent dark eyes, faint detached ruthlessness",
        seed_base=11000,
        negative_notes="Adult late-20s face only, zero grey hair, zero wrinkles, zero beard.",
    ),
    "fy_body2": CharacterSpec(
        char_id="fy_body2",
        label="Fang Yuan (Reborn 15yo Boy)",
        role="15-year-old adolescent boy after 500-year rebirth",
        age="15-year-old adolescent teenage boy",
        gender="male",
        face_shape=f"{FANG_YUAN_FACE_DNA}, but softened 15-year-old teenage facial proportions with softer rounder cheeks, less defined boyish jaw, clear wide alert dark eyes, unlined smooth youthful skin",
        hair="shorter shoulder-grazing glossy jet-black hair half-tied back with a plain dark cloth ribbon and shorter loose boyish strands framing temple and cheek, NOT long waist-length adult hair",
        facial_hair="completely smooth hairless 15-year-old teenage boy skin, zero facial hair",
        build="noticeably slimmer slender neck, narrower slim teenage shoulders, smaller compact 15-year-old boy frame",
        attire="clean undyed pale grey-blue coarse cotton night sleeping tunic with simple tied collar and cloth waist tie, uninjured spotless pale skin",
        expression_default="quiet wide-awake clear-eyed solemn clarity",
        seed_base=22000,
        negative_notes="Unmistakably a slender 15-year-old adolescent teenage boy with softer rounder cheeks, smaller frame, and shorter half-tied hair; NOT a broad-shouldered adult man, NOT old, NOT long waist-length hair, NOT green robes, NO insect.",
    ),
    "clan_head": CharacterSpec(
        char_id="clan_head",
        label="Gu Yue Bo (Clan Head)",
        role="45-year-old middle-aged clan patriarch",
        age="45-year-old middle-aged",
        gender="male",
        face_shape="heavy broad square authoritative jaw, thick stern dark eyebrows, firm steady brown eyes with faint middle-aged crow's feet, strong broad straight nose",
        hair="mostly thick jet-black hair combed neatly upward into a tall topknot bound inside a formal carved jade-and-silver guan hair crown, distinct streaks of silver-grey hair only at the temples and sideburns",
        facial_hair="short neatly trimmed charcoal-grey beard with clean silver-flecked sideburns and trimmed moustache",
        build="broad-shouldered sturdy powerful middle-aged torso, upright regal stance",
        attire="crisp pure-white heavy ceremonial silk clan robes with structured metallic silver-trimmed high collar and ornate silver cloud cuff embroidery",
        expression_default="grave solemn clan patriarch authority",
        seed_base=33000,
        negative_notes="Middle-aged 45yo man with mostly black hair and silver sideburns wearing a formal guan hair crown; NOT balding, NOT an 80-year-old wizard with long white hair.",
    ),
    "accuser_female": CharacterSpec(
        char_id="accuser_female",
        label="Furious Female Cultivator",
        role="26-year-old righteous sect swordswoman accuser",
        age="26-year-old adult",
        gender="female",
        face_shape="heart-shaped feminine face, sharp slanted female phoenix eyes brimming with tearful rage, high delicately arched eyebrows, small tapered feminine chin",
        hair="long dark indigo-black hair gathered in a half-up martial ponytail held by a cracked pale-jade hairpin, loose strands framing face",
        facial_hair="smooth feminine skin, delicate neck and slender collarbones",
        build="slender athletic female warrior silhouette, narrow sloping shoulders, distinctly feminine cut martial bodice",
        attire="layered pale-crimson and off-white female sect martial tunic with shoulder guards and tied crimson silk waist ribbon",
        expression_default="furious bitter glare, lips parted mid-accusation",
        seed_base=44000,
        negative_notes="Unmistakably a young woman in feminine martial attire, NOT male, NOT green robes.",
    ),
    "accuser_male": CharacterSpec(
        char_id="accuser_male",
        label="Elderly Sect Master Accuser",
        role="68-year-old elderly sect master leading siege",
        age="68-year-old elderly",
        gender="male",
        face_shape="gaunt craggy hollow-cheeked elderly rectangular skull, deep etched brow ridges, jagged pale scar cutting across left eyebrow, fierce sunken hawk eyes, sharp hooked nose",
        hair="tall receding forehead with long swept-back iron-white silver hair behind pointed ears",
        facial_hair="long heavy pure-white braided beard falling over upper chest with thick white eyebrows",
        build="tall angular bony elderly martial silhouette",
        attire="slate-blue and tarnished bronze segmented daoist sect shoulder armor over dark charcoal robe",
        expression_default="grim fierce righteous wrath",
        seed_base=55000,
        negative_notes="Elderly 68yo armored warrior in slate-blue/bronze, NOT green robes, NOT young.",
    ),
    "elder_1": CharacterSpec(
        char_id="elder_1",
        label="Gu Yue Corridor Elder",
        role="62-year-old plump clan elder",
        age="62-year-old older elder",
        gender="male",
        face_shape="very wide round plump full-cheeked face with double chin creases, jovial curved puffy cheeks, small twinkling hooded eyes, short wide round fleshy nose, laugh lines around eyes",
        hair="wide bare shiny balding dome top crown with short fluffy grey-white hair fringe only around the sides and back of ears, ZERO hair crown, ZERO topknot, completely bare bald top head",
        facial_hair="short wispy tuft chin goatee only, completely bare smooth plump cheeks with no sideburn beard",
        build="short stout barrel-chested plump round-shouldered elder build",
        attire="plain unadorned loose warm ivory linen ceremonial robe with simple wide folded collar and zero metallic silver trim",
        expression_default="warm genial closed-mouth polite elder smile",
        seed_base=77000,
        negative_notes="Must have a wide bald top head with zero crown or topknot, plump round face, plain ivory robe without silver trim; visually unmistakable from square-jawed topknot-and-crown clan_head.",
    ),
}

PORTRAIT_VARIATIONS: list[tuple[str, str, str]] = [
    ("front facing camera", "standard studio key light", "neutral steady gaze"),
    ("slight three-quarter angle facing left", "soft directional rim light", "composed expression"),
    ("slight three-quarter angle facing right", "crisp key lighting", "steady focused expression"),
    ("front facing slight low angle", "dramatic upper-left key light", "sharp alert eyes"),
    ("three-quarter profile", "cool chiaroscuro rim light", "solemn thoughtful look"),
    ("head-and-shoulders close portrait front", "even crisp studio lighting", "calm controlled expression"),
    ("waist-up three-quarter left", "clean directional studio light", "focused expression"),
    ("front facing slight head tilt", "soft even cool key light", "composed watchful gaze"),
    ("three-quarter right portrait", "clean sharp studio light", "intense steady eyes"),
    ("chest-up front portrait", "crisp high-contrast cel lighting", "resolute expression"),
    ("three-quarter left slight high angle", "muted chiaroscuro light", "measured expression"),
    ("front three-quarter waist-up", "balanced studio rim lighting", "firm expression"),
]

# 24 fresh txt2img variations specifically tailored for 15yo fy_body2 teen proportions and hair
FY2_TEEN_VARIATIONS: list[tuple[str, str, str, str]] = [
    ("front facing portrait at eye level, slight extra headroom showing smaller teenage frame", "soft cool blue rim light", "quiet wide-awake dark eyes, unlined boyish calm", "shorter shoulder-length black hair half-tied behind ears with loose temple strands"),
    ("slight three-quarter left chest-up portrait showing slender teen neck", "crisp studio key light", "composed clear-eyed gaze, softer youthful cheeks", "half-tied chin-to-neck length jet-black hair with parted forehead strands"),
    ("slight three-quarter right portrait showing narrow boyish shoulders", "balanced key and cool fill light", "steady watchful teen gaze", "short boyish black hair tied softly at the nape, loose brow strands"),
    ("front chest-up portrait", "cool chiaroscuro upper-left key light", "solemn alert eyes, young soft jawline", "medium short jet-black hair half-tied with plain black cloth ribbon"),
    ("waist-up front three-quarter left showing slim compact teen torso", "soft cool studio light", "quiet thoughtful boyish look", "shorter layered black hair tied half-back, parted temple strands"),
    ("head-and-shoulders close portrait front", "even clean studio light", "clear lucid dark eyes, smooth unlined pale cheeks", "shorter shoulder-grazing hair tied half-up with loose strands"),
    ("slight three-quarter right head-and-shoulders", "cool silver-blue rim light", "calm guarded teenage gaze", "neatly half-tied black teen hair ending above collarbones"),
    ("front facing slight head tilt", "dramatic clean key light", "wide luminous dark eyes, soft adolescent face contour", "short black hair half-tied with cloth cord, natural bangs parting"),
    ("waist-up front portrait emphasizing slender boyish build", "cool muted blue-slate studio lighting", "serene observant youth expression", "neck-length black hair half-tied with loose strands framing cheeks"),
    ("three-quarter left slight high angle making frame look smaller and younger", "soft overcast studio key light", "quiet determined boyish eyes", "half-tied shorter straight black hair with wispy strands"),
    ("three-quarter right chest-up portrait", "crisp two-tone cel studio lighting", "collected composed teen expression", "short glossy jet-black hair pulled half back, clear forehead temples"),
    ("front slight three-quarter portrait", "soft cool morning fill light", "calm unblinking clear dark eyes", "shoulder-grazing hair half-tied with a simple grey-black tie"),
    ("front facing portrait showing full collarbone and slim neck in loose tunic", "clean studio rim lighting", "still neutral 15-year-old boy gaze", "shorter straight black hair ending around jawline and tied at back"),
    ("three-quarter left chest-up", "soft cool blue key light", "sober lucid teenage expression, fuller youthful cheeks", "half-tied short hair with soft loose temple locks"),
    ("front close-chest portrait", "crisp high-contrast studio light", "sharp dark eyes set in a young softer face", "neck-length jet-black hair loosely half-tied behind head"),
    ("three-quarter right waist-up showing narrow 15yo shoulders", "balanced cool key lighting", "composed calm youthful face", "short straight black hair tied with a plain ribbon at nape"),
    ("front facing slight downward glance then eyes up", "cool rim light", "keen quiet boyish intelligence", "half-tied black hair, shorter locks curling around ears"),
    ("slight three-quarter left close portrait", "even clean studio cel lighting", "clear dark pupils, fresh teenage skin", "shorter parted black hair half-tied away from neck"),
    ("waist-up slight three-quarter right", "subtle cool blue night-tint studio light", "awake quiet solemnity", "chin-to-shoulder length half-tied jet-black hair"),
    ("front three-quarter left slightly wider chest framing", "clean upper-left key light", "calm soft-cheeked boyish neutrality", "half-tied medium-short hair, zero long loose hair below shoulders"),
    ("head-and-shoulders three-quarter right", "soft directional rim light", "steady narrow upturned dark eyes in youthful face", "short glossy black hair tied half-back at crown"),
    ("front portrait slight high angle", "clean diffused studio lighting", "clear-eyed composed 15-year-old boy look", "medium-short half-tied jet-black hair with parted front strands"),
    ("slight three-quarter left chest-up", "crisp key and slate fill light", "quiet resolute teen expression, smooth jaw", "shorter hair gathered half-up with simple dark cloth tie"),
    ("front waist-up three-quarter portrait", "even dramatic cel lighting", "lucid solemn dark eyes, slim narrow-shouldered youth frame", "neck-length black hair half-tied cleanly behind head"),
]


@dataclass(frozen=True, slots=True)
class SentinelPromptSpec:
    sentinel_id: str
    char_key: str | None
    width: int
    height: int
    prompt: str
    seed: int


def build_sentinel_prompts() -> list[SentinelPromptSpec]:
    """Hand-written prompts for all 14 RI ch1 sentinels (locked STYLE_PREFIX, zero SFX/face captions/spoiler cards)."""
    fy1 = CHARACTER_SPECS["fy_body1"]
    fy2 = CHARACTER_SPECS["fy_body2"]
    ch = CHARACTER_SPECS["clan_head"]
    af = CHARACTER_SPECS["accuser_female"]
    am = CHARACTER_SPECS["accuser_male"]
    el = CHARACTER_SPECS["elder_1"]

    return [
        SentinelPromptSpec(
            sentinel_id="s01_accuser1",
            char_key="accuser_male",
            width=768,
            height=960,
            seed=7001,
            prompt=(
                f"{STYLE_PREFIX} Dramatic medium-close manhwa panel on a blood-red dusk mountain peak. "
                f"{am.label}: {am.age} {am.gender}, {am.face_shape}, {am.hair}, {am.facial_hair}, "
                f"wearing {am.attire}, thrusting a gloved accusing finger forward, shouting furiously. "
                f"Blurred hostile cultivators in misty twilight behind him."
            ),
        ),
        SentinelPromptSpec(
            sentinel_id="s02_accuser4_female",
            char_key="accuser_female",
            width=768,
            height=960,
            seed=7002,
            prompt=(
                f"{STYLE_PREFIX} Dramatic medium-close manhwa panel on a crimson dusk mountain cliff. "
                f"{af.label}: {af.age} {af.gender}, {af.face_shape}, {af.hair}, {af.build}, "
                f"wearing {af.attire}, shouting with bitter tear-rimmed eyes and furious hatred, wind whipping loose strands of hair."
            ),
        ),
        SentinelPromptSpec(
            sentinel_id="s03_fy_cliff_calm",
            char_key="fy_body1",
            width=768,
            height=1024,
            seed=7003,
            prompt=(
                f"{STYLE_PREFIX} Wide dramatic low-angle manhwa panel on a jagged grey rocky cliff stained dark red with blood beneath a blazing blood-orange sunset. "
                f"Centered in a pool of blood: {fy1.label}, {fy1.age} {fy1.gender}, {fy1.face_shape}, {fy1.hair}, {fy1.facial_hair}, "
                f"wearing {fy1.attire}, standing tall and unmoved with icy calm eyes. "
                f"Surrounding him in a wide tense circle at cautious distance stand diverse hostile warriors—elderly masters, armored youths, swordswomen—weapons drawn."
            ),
        ),
        SentinelPromptSpec(
            sentinel_id="s04_fy_laughing",
            char_key="fy_body1",
            width=768,
            height=960,
            seed=7004,
            prompt=(
                f"{STYLE_PREFIX} Expressive medium-close manhwa panel against a blazing dusk sunset on the mountain peak. "
                f"{fy1.label}: {fy1.age} {fy1.gender}, {fy1.face_shape}, {fy1.hair}, {fy1.facial_hair}, wearing {fy1.attire}, "
                f"head tilted back laughing wildly with mouth wide open and narrowed dark exultant eyes, bloodstreaks across bruised pale cheek."
            ),
        ),
        SentinelPromptSpec(
            sentinel_id="s05_crowd_reaction_laugh",
            char_key="accuser_male",
            width=896,
            height=768,
            seed=7005,
            prompt=(
                f"{STYLE_PREFIX} Wide horizontal manhwa reaction panel on a twilight rocky ridge, NO Fang Yuan in frame. "
                f"Five varied righteous faction warriors—an elderly scar-browed sect master in slate-blue armor, a frightened young swordsman, an armored veteran, and a wounded female warrior clutching her bandaged arm—all recoiling a step backward in alarm and dread."
            ),
        ),
        SentinelPromptSpec(
            sentinel_id="s06_energy_surge_boom",
            char_key="fy_body1",
            width=768,
            height=1152,
            seed=7006,
            prompt=(
                f"{STYLE_PREFIX} Vertical full-bleed climax action manhwa panel with intense radial shockwave lines, zero text overlays. "
                f"At the blazing epicenter, {fy1.label} ({fy1.age}, long loose black hair, tattered deep forest-green robes) is swallowed in a blinding white-gold and emerald energy eruption, "
                f"throwing surrounding attacking silhouettes backward off their feet."
            ),
        ),
        SentinelPromptSpec(
            sentinel_id="s07_clan_head_prayer",
            char_key="clan_head",
            width=768,
            height=960,
            seed=7007,
            prompt=(
                f"{STYLE_PREFIX} Three-quarter medium shot inside a dimly lit traditional ancestral hall at night. "
                f"Kneeling solemnly with eyes shut tight in prayer: {ch.label}, {ch.age} {ch.gender}, {ch.face_shape}, {ch.hair}, {ch.facial_hair}, wearing {ch.attire}. "
                f"Directly before him rises a tall black lacquered shrine cabinet holding three tiers of wooden memorial tablets and a smoking copper incense burner."
            ),
        ),
        SentinelPromptSpec(
            sentinel_id="s08_elders_kowtow",
            char_key=None,
            width=896,
            height=768,
            seed=7008,
            prompt=(
                f"{STYLE_PREFIX} High-angle wide architectural shot inside a dark-timber ancestral hall lit by tall flickering candles. "
                f"Behind the middle-aged clan head at the shrine, ten clan elders of varied ages wearing loose white ceremonial robes kneel in neat rows, bowing low with foreheads pressed to the stone floor in kowtow."
            ),
        ),
        SentinelPromptSpec(
            sentinel_id="s09_corridor_elder",
            char_key="elder_1",
            width=768,
            height=960,
            seed=7009,
            prompt=(
                f"{STYLE_PREFIX} Medium dialogue shot in a warm lantern-lit wooden ancestral temple corridor while cool spring rain falls outside open eaves. "
                f"{el.label}: {el.age} {el.gender}, {el.face_shape}, {el.hair}, {el.facial_hair}, {el.build}, wearing {el.attire}, "
                f"conversing warmly with two other varied white-robed clan elders along the hallway."
            ),
        ),
        SentinelPromptSpec(
            sentinel_id="s10_bai_ning_bing_inset",
            char_key=None,
            width=640,
            height=832,
            seed=7010,
            prompt=(
                f"{STYLE_PREFIX} Atmospheric vignette inset portrait emerging from swirling white mist: a strikingly handsome 15-year-old boy prodigy of a rival clan, "
                f"shoulder-length silver-white hair, refined sharp pale features, cold piercing ice-blue eyes, aloof arrogant half-smirk, white and ice-blue martial robes."
            ),
        ),
        SentinelPromptSpec(
            sentinel_id="s11_clan_head_window",
            char_key="clan_head",
            width=768,
            height=960,
            seed=7011,
            prompt=(
                f"{STYLE_PREFIX} Atmospheric three-quarter side-back view from inside a third-floor wooden garret window at night. "
                f"{ch.label} ({ch.age} {ch.gender}, mostly black topknot in silver-jade guan crown with silver-grey sideburns, short charcoal beard, crisp white silver-trimmed ceremonial robes) stands looking out through misty rain at glowing warm lantern lights scattered across a terraced dark mountain village below."
            ),
        ),
        SentinelPromptSpec(
            sentinel_id="s12_reborn_eyes_match_cut",
            char_key="fy_body2",
            width=896,
            height=512,
            seed=7012,
            prompt=(
                f"{STYLE_PREFIX} Extreme close-up horizontal cinematic strip strictly framing only the bridge of the nose and large, clear, luminous pitch-black eyes of a 15-year-old boy, "
                f"smooth youthful brow and straight jet-black hair strands over temple, tiny warm golden lights from distant mountain village reflected inside his dark pupils, cool blue rain atmosphere."
            ),
        ),
        SentinelPromptSpec(
            sentinel_id="s13_young_palms_fist",
            char_key="fy_body2",
            width=768,
            height=896,
            seed=7013,
            prompt=(
                f"{STYLE_PREFIX} Expressive close-up manhwa shot centered on a teenage boy's raised forearms and hands beside a wooden windowsill in cool rainy night light: "
                f"young, soft, uncalloused pale palms held open in stunned wonder, fingers slowly curling into a clenched fist, plain pale grey-blue coarse cotton sleeves, zero scars, zero insects."
            ),
        ),
        SentinelPromptSpec(
            sentinel_id="s14_reborn_window",
            char_key="fy_body2",
            width=768,
            height=1024,
            seed=7014,
            prompt=(
                f"{STYLE_PREFIX} Full-figure atmospheric vertical manhwa panel inside a simple dark-wood bedroom beside an open latticed window at night. "
                f"{fy2.label}: {fy2.age} {fy2.gender}, {fy2.face_shape}, {fy2.hair}, {fy2.facial_hair}, {fy2.build}, wearing {fy2.attire}. "
                f"Fine misty spring rain blows gently onto his shoulders from the dark blue night sky overlooking distant village lantern lights; completely empty air around him, zero bugs, zero cicada."
            ),
        ),
    ]
