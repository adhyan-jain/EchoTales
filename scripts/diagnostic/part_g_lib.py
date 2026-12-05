"""Part G pure helpers: tone to emotion, per-engine control maps, prosody and mix maths, blind-sheet randomiser.

Everything here is CPU, numpy and stdlib only (no model, no GPU) so it is unit-testable. Model code lives in part_g.py.
Why a lexicon and not a per-novel table: breakdown `tone` is free text (102 distinct values over the 8 gold
breakdowns); a root-word lexicon of English affect words generalises to a new novel, a table of those 102 strings would not.
"""

from __future__ import annotations

import math
import random
import re
from collections.abc import Sequence

import numpy as np

# ----- tone -> emotion (EARS names, the vocabulary voice/delivery.py already understands) --------------------------

# Order matters: the first matching root wins, so compound tones ("calm_no_regret") resolve on their leading word and
# an intensifier root ("furious") is tested before the weaker family word ("angry").
_TONE_ROOTS: list[tuple[str, int, tuple[str, ...]]] = [
    ("anger", 3, ("furious", "enraged", "livid", "hostile", "threatening", "condemning", "unforgiving", "accusatory")),
    ("anger", 2, ("indignant", "angry", "exasperated", "icy", "scornful", "disdainful", "scoffing", "stern", "strict")),
    ("anger", 1, ("firm", "commanding", "pressuring", "dismissive", "cold", "warning", "emphatic")),
    ("distress", 3, ("desperate", "horrified", "alarmed", "stammering", "panicked", "terrified")),
    ("fear", 2, ("fearful", "dread", "afraid", "frightened", "ominous")),
    ("fear", 1, ("worried", "troubled", "concerned", "timid", "anxious", "nervous")),
    ("amazement", 3, ("shocked", "stunned", "awestruck", "amazed", "incredulous", "disbelief")),
    ("amazement", 2, ("surprised", "awed", "enlightened", "impressed", "admiring", "thrilled")),
    ("sadness", 2, ("grieving", "mournful", "sorrowful", "sad", "wistful", "nostalgic", "reminiscent")),
    ("amusement", 2, ("amused", "playful", "teasing", "joyous", "excited", "enthusiastic", "mock")),
    ("contentment", 1, ("hopeful", "upbeat", "eager", "encouraging", "approving", "earnest", "agreeable", "relaxed")),
    ("whisper", 1, ("hushed", "whispering", "furtive")),
    ("interest", 1, ("curious", "inquisitive", "probing", "skeptical", "doubtful", "suspicious", "confused", "speculative")),
    ("serenity", 1, ("calm", "serene", "composed", "reflective", "solemn", "grave", "measured", "regal", "cool")),
]
_NEUTRAL_ROOTS = (
    "respectful", "deferential", "polite", "formal", "authoritative", "businesslike", "direct", "terse", "attentive",
    "instructive", "explanatory", "analytical", "matter", "editorial", "decisive", "determined", "enigmatic", "persuasive",
    "calculating", "feigned",
)


def tone_to_emotion(tone: str | None) -> tuple[str, int, str | None]:
    """(EARS emotion, intensity 1-3, matched root). Unknown or empty tones are ('neutral', 1, None), never guessed."""
    if not tone:
        return "neutral", 1, None
    words = re.findall(r"[a-z]+", tone.lower())
    for emotion, level, roots in _TONE_ROOTS:
        for w in words:
            if w in roots:
                return emotion, level, w
    for w in words:
        if w in _NEUTRAL_ROOTS:
            return "neutral", 1, w
    return "neutral", 1, None


def tone_coverage(tones: Sequence[str]) -> dict[str, object]:
    """How many distinct tones the lexicon resolves. `unmapped` tones fall to neutral and are listed, not hidden."""
    total = len(set(tones))
    mapped, neutral_known, unmapped = 0, 0, []
    for t in sorted(set(tones)):
        emo, _lvl, root = tone_to_emotion(t)
        if root is None:
            unmapped.append(t)
        elif emo == "neutral":
            neutral_known += 1
        else:
            mapped += 1
    return {"distinct": total, "emotional": mapped, "neutral_known": neutral_known, "unmapped": unmapped}


# Chatterbox Turbo ignores exaggeration and cfg_weight (library warning); its only emotion levers are the style tokens in
# `added_tokens.json` and the reference clip, so the tone map emits a tag.
TURBO_STYLE_TAG: dict[str, str] = {
    "anger": "[angry]", "fear": "[fear]", "distress": "[fear]", "amazement": "[surprised]", "amusement": "[happy]",
    "contentment": "[happy]", "whisper": "[whispering]", "sadness": "[crying]", "disgust": "[sarcastic]",
}


#: The Turbo tokenizer's added_tokens.json (read from the downloaded weights, 19 entries): style tokens and paralinguistic tags. A tag outside
#: this set ([sob], [scream]) is plain text to the model and is read aloud.
TURBO_VALID_TAGS = frozenset({
    "[angry]", "[fear]", "[happy]", "[sarcastic]", "[surprised]", "[whispering]", "[crying]", "[dramatic]", "[narration]",
    "[laugh]", "[chuckle]", "[sigh]", "[gasp]", "[cough]", "[groan]", "[sniff]", "[shush]", "[clear throat]",
    "[advertisement]",
})


def turbo_tag_for(emotion: str, intensity: int) -> str:
    """Empty when the emotion has no token or the intensity is too low to justify one (a weak tone must not overact)."""
    if emotion == "sadness" and intensity < 3:
        return ""
    return TURBO_STYLE_TAG.get(emotion, "") if intensity >= 2 or emotion == "whisper" else ""


# ----- what a speech-emotion model can be expected to recognise ---------------------------------------------------

#: superb/wav2vec2-base-superb-er is IEMOCAP 4-class (neu, hap, ang, sad). Categories outside that label set have no
#: defined expected label and are excluded from the accuracy denominator rather than scored wrong.
SER_EXPECTED: dict[str, str] = {"calm": "neu", "rage": "ang", "grief": "sad", "light_laugh": "hap", "shout": "ang"}


def ser_accuracy(rows: Sequence[dict]) -> dict[str, object]:
    """rows: {category, predicted}. Returns correct, scored (the denominator), and the number excluded."""
    scored = correct = 0
    for r in rows:
        want = SER_EXPECTED.get(r["category"])
        if want is None or r.get("predicted") is None:
            continue
        scored += 1
        correct += r["predicted"] == want
    return {"correct": correct, "scored": scored, "excluded": len(rows) - scored,
            "accuracy": correct / scored if scored else None}


# ----- prosody and level maths -------------------------------------------------------------------------------------


def semitone_range(f0_hz: np.ndarray, lo: float = 10, hi: float = 90) -> float | None:
    """Pitch span between two percentiles in semitones; None for fewer than 5 voiced frames (0/0 is a fail)."""
    f = f0_hz[np.isfinite(f0_hz) & (f0_hz > 0)]
    if f.size < 5:
        return None
    a, b = np.percentile(f, [lo, hi])
    return float(12 * math.log2(b / a))


def rms_db_range(y: np.ndarray, sr: int, frame_s: float = 0.05) -> float | None:
    """Loudness dynamics: p95 minus p10 of frame RMS in dB, silent frames (below -60 dB) dropped."""
    n = int(sr * frame_s)
    if y.size < 2 * n:
        return None
    frames = y[: y.size // n * n].reshape(-1, n)
    db = 20 * np.log10(np.sqrt((frames**2).mean(axis=1)) + 1e-9)
    db = db[db > -60]
    if db.size < 5:
        return None
    return float(np.percentile(db, 95) - np.percentile(db, 10))


def clip_fraction(y: np.ndarray, thr: float = 0.999) -> float:
    return float((np.abs(y) >= thr).mean()) if y.size else 0.0


def true_peak_db(y: np.ndarray) -> float:
    """Sample peak in dBFS (not 4x-oversampled true peak; stated so in the results)."""
    p = float(np.abs(y).max()) if y.size else 0.0
    return 20 * math.log10(p) if p > 0 else -120.0


def cosine(a: np.ndarray, b: np.ndarray) -> float:
    return float(a @ b / (np.linalg.norm(a) * np.linalg.norm(b) + 1e-12))


def cohens_d(a: Sequence[float], b: Sequence[float]) -> float | None:
    """Effect size of group a over group b (pooled sd); None when either group has fewer than 2 values."""
    a, b = [x for x in a if x is not None], [x for x in b if x is not None]
    if len(a) < 2 or len(b) < 2:
        return None
    va, vb = np.var(a, ddof=1), np.var(b, ddof=1)
    pooled = math.sqrt(((len(a) - 1) * va + (len(b) - 1) * vb) / (len(a) + len(b) - 2))
    return float((np.mean(a) - np.mean(b)) / pooled) if pooled > 0 else None


def tag_spoken(transcript: str, tag: str) -> bool:
    """True when ASR heard the tag's word as speech ('laugh', 'sigh'...): a tag read aloud is a failure."""
    word = tag.strip("[]").lower()
    return bool(word) and re.search(rf"\b{re.escape(word)}\w*", transcript.lower()) is not None


# ----- mix chain (G5) ----------------------------------------------------------------------------------------------


def db_to_lin(db: float) -> float:
    return 10 ** (db / 20)


def duck_envelope(voice_active: np.ndarray, sr: int, depth_db: float = -9.0, attack_s: float = 0.05,
                  release_s: float = 0.35) -> np.ndarray:
    """Gain curve for the bed: `depth_db` while voice is active, smoothed with one-pole attack/release.

    voice_active: bool array at sample rate. Why smoothing: a hard gate pumps audibly on every pause between words."""
    target = np.where(voice_active, db_to_lin(depth_db), 1.0).astype(np.float64)
    a_att, a_rel = math.exp(-1 / (attack_s * sr)), math.exp(-1 / (release_s * sr))
    out = np.empty_like(target)
    g = 1.0
    for i, t in enumerate(target):
        coef = a_att if t < g else a_rel
        g = coef * g + (1 - coef) * t
        out[i] = g
    return out


def voice_activity(y: np.ndarray, sr: int, frame_s: float = 0.02, thr_db: float = -45.0) -> np.ndarray:
    """Per-sample boolean from frame RMS; hold of 3 frames stops flicker inside words."""
    n = int(sr * frame_s)
    m = y.size // n
    db = 20 * np.log10(np.sqrt((y[: m * n].reshape(m, n) ** 2).mean(axis=1)) + 1e-9)
    act = db > thr_db
    held = act.copy()
    for k in range(1, 4):
        held[k:] |= act[:-k]
    out = np.zeros(y.size, bool)  # a trailing partial frame stays inactive so the length always equals y.size
    out[: m * n] = np.repeat(held, n)
    return out


def soft_limiter(y: np.ndarray, ceiling_db: float = -1.0, lookahead: int = 96) -> np.ndarray:
    """Sample-peak limiter. The per-sample needed gain is min-filtered over the lookahead window and then averaged over the
    same window, so the smoothed curve never exceeds the needed gain at any sample (peaks stay under the ceiling) and
    gain changes ramp instead of clipping hard."""
    from scipy.ndimage import minimum_filter1d, uniform_filter1d

    need = np.minimum(1.0, db_to_lin(ceiling_db) / np.maximum(np.abs(y), 1e-9))
    width = 2 * lookahead + 1
    return y * uniform_filter1d(minimum_filter1d(need, width), width)


def room_tone(seconds: float, sr: int, level_db: float = -58.0, seed: int = 0) -> np.ndarray:
    """Synthetic room tone: low-passed pink-ish noise at `level_db` RMS. Generated, so no licence is involved."""
    rng = np.random.default_rng(seed)
    n = int(seconds * sr)
    white = rng.standard_normal(n)
    spec = np.fft.rfft(white)
    f = np.maximum(np.fft.rfftfreq(n, 1 / sr), 20.0)
    pink = np.fft.irfft(spec / np.sqrt(f), n)
    pink /= np.sqrt((pink**2).mean()) + 1e-12
    return pink * db_to_lin(level_db)


def wind_bed(seconds: float, sr: int, seed: int = 0) -> np.ndarray:
    """Procedural mountain-wind ambience: noise low-passed near 700 Hz whose level breathes on a 0.07-0.25 Hz envelope.
    Generated here, so it has no third-party licence; unit RMS before any gain."""
    from scipy.signal import butter, sosfilt

    rng = np.random.default_rng(seed)
    n = int(seconds * sr)
    x = sosfilt(butter(2, 700, "low", fs=sr, output="sos"), rng.standard_normal(n))
    t = np.arange(n) / sr
    gust = 0.65 + 0.35 * np.sin(2 * np.pi * 0.11 * t + rng.uniform(0, 6.28)) * np.sin(2 * np.pi * 0.23 * t + rng.uniform(0, 6.28))
    x = x * gust
    return x / (np.sqrt((x**2).mean()) + 1e-12)


def robe_flap(sr: int, seed: int = 1) -> np.ndarray:
    """Cloth snap: 0.7 s of noise band-passed 300-2500 Hz with a fast attack and exponential decay, peak 1.0."""
    from scipy.signal import butter, sosfilt

    rng = np.random.default_rng(seed)
    n = int(0.7 * sr)
    x = sosfilt(butter(2, [300, 2500], "band", fs=sr, output="sos"), rng.standard_normal(n))
    env = np.minimum(1.0, np.arange(n) / (0.01 * sr)) * np.exp(-np.arange(n) / (0.15 * sr))
    x = x * env
    return x / (np.abs(x).max() + 1e-12)


def gong(sr: int, f0: float = 98.0, seconds: float = 3.5) -> np.ndarray:
    """Low struck-metal hit: inharmonic partials with individual decays, peak 1.0."""
    t = np.arange(int(seconds * sr)) / sr
    parts = [(1.0, 1.0, 1.4), (2.76, 0.5, 1.8), (5.40, 0.3, 2.6), (8.93, 0.15, 3.4)]
    x = sum(a * np.sin(2 * np.pi * f0 * r * t) * np.exp(-t * d) for r, a, d in parts)
    x = x * np.minimum(1.0, t / 0.004)
    return x / (np.abs(x).max() + 1e-12)


# ----- blind listening sheet (G6) ----------------------------------------------------------------------------------


def blind_trials(conditions: dict[str, list[str]], seed: int = 20261205) -> tuple[list[dict], dict]:
    """Randomise A/B for each line. conditions: {condition_name: [wav path per line]}, exactly two conditions.

    Returns (public trials with labels only, key mapping trial id to which condition is A). The public list never names a
    condition, so the sheet can be committed while the key stays separate."""
    names = sorted(conditions)
    if len(names) != 2:
        raise ValueError("blind_trials needs exactly two conditions")
    n = len(conditions[names[0]])
    if any(len(v) != n for v in conditions.values()):
        raise ValueError("every condition needs one wav per line")
    rng = random.Random(seed)
    order = list(range(n))
    rng.shuffle(order)
    public, key = [], {}
    for pos, i in enumerate(order, 1):
        a_first = rng.random() < 0.5
        a, b = (names[0], names[1]) if a_first else (names[1], names[0])
        tid = f"T{pos:02d}"
        public.append({"trial": tid, "A": f"blind/{tid}_A.wav", "B": f"blind/{tid}_B.wav"})
        key[tid] = {"A": a, "B": b, "A_src": conditions[a][i], "B_src": conditions[b][i], "line_index": i}
    return public, key
