"""The breakdown `tone` reaches the voice stage.

J A3 (data/diagnostic/J_root_causes_and_plan.md): 39 of 237 labels were about tone never being consumed. G4: the lexicon
resolves 102 of 102 distinct gold `tone` strings (coverage, not held-out accuracy: it was written looking at them).
"""

from __future__ import annotations

import glob
import json
from pathlib import Path

import pytest
from echotales.core.enums import SpanType
from echotales.core.models import Span
from echotales.pipeline.voice import tone
from echotales.pipeline.voice.delivery import _settings_for


def test_the_lexicon_maps_the_tones_the_gold_breakdowns_use() -> None:
    cases = {
        "furious": ("anger", 3), "stern": ("anger", 2), "worried": ("fear", 1), "stunned": ("amazement", 3),
        "amused and playful": ("amusement", 2), "hushed": ("whisper", 1), "calm": ("serenity", 1),
    }
    for text, (emotion, level) in cases.items():
        got = tone.tone_to_emotion(text)
        assert (got[0], got[1]) == (emotion, level), text


def test_an_unknown_or_empty_tone_is_neutral_not_guessed() -> None:
    assert tone.tone_to_emotion("") == ("neutral", 1, None)
    assert tone.tone_to_emotion(None) == ("neutral", 1, None)
    assert tone.tone_to_emotion("zzyzx")[0] == "neutral"


def test_the_lexicon_covers_every_distinct_gold_tone() -> None:
    files = glob.glob("data/gold/breakdowns/*.json")
    if not files:
        pytest.skip("gold breakdowns are not in this checkout")
    tones = {u.get("tone") for f in files for u in json.load(open(f)).get("utterances", []) if u.get("tone")}
    unmapped = [t for t in tones if tone.tone_to_emotion(t)[2] is None]
    assert not unmapped, unmapped


def test_turbo_style_tag_needs_enough_intensity_and_a_real_token() -> None:
    assert tone.turbo_style_tag("anger", 3) == "[angry]"
    assert tone.turbo_style_tag("anger", 1) == ""            # a weak tone must not overact
    assert tone.turbo_style_tag("whisper", 1) == "[whispering]"
    assert tone.turbo_style_tag("sadness", 2) == ""          # [crying] only at full intensity
    assert tone.turbo_style_tag("neutral", 3) == ""
    assert tone.turbo_style_tag("serenity", 3) == ""          # no token: never invent one


def test_no_tag_the_tokenizer_lacks_is_ever_emitted() -> None:
    from echotales.pipeline.voice.engine import TURBO_TAGS

    for emotion in ("anger", "fear", "distress", "amazement", "amusement", "contentment", "whisper", "sadness", "disgust"):
        for level in (1, 2, 3):
            t = tone.turbo_style_tag(emotion, level)
            assert t == "" or t in TURBO_TAGS


def test_nonverbal_tag_comes_from_the_tone_words_and_is_never_sob_or_scream() -> None:
    assert tone.nonverbal_tag("laughing bitterly") == "[laugh]"
    assert tone.nonverbal_tag("chuckling") == "[chuckle]"
    assert tone.nonverbal_tag("sighing") == "[sigh]"
    assert tone.nonverbal_tag("sobbing") == ""
    assert tone.nonverbal_tag("screaming") == ""
    assert tone.nonverbal_tag("calm") == ""


def _span(i: str, block: int, start: int, end: int, kind: SpanType = SpanType.DIALOGUE) -> Span:
    return Span(id=i, novel_id="n", chapter=1.0, block_index=block, start=start, end=end, span_type=kind, text="x")


def test_span_tones_map_block_and_quote_index_to_the_span(tmp_path: Path) -> None:
    (tmp_path / "s1.json").write_text(json.dumps({
        "novel_id": "n", "chapter": 1.0,
        "utterances": [{"line_id": "2.1", "tone": "furious"}, {"line_id": "2.0", "tone": "calm"}],
    }))
    (tmp_path / "other.json").write_text(json.dumps({
        "novel_id": "other", "chapter": 1.0, "utterances": [{"line_id": "2.0", "tone": "furious"}],
    }))
    blocks = {2: 'He said “Go.” She said “No.”'}
    spans = [_span("a", 2, 8, 13), _span("b", 2, 19, 24)]
    got = tone.span_emotions_from_tones(tmp_path, "n", 1.0, blocks, spans)
    assert got == {"a": ("serenity", 1), "b": ("anger", 3)}


def test_a_missing_directory_gives_no_tones(tmp_path: Path) -> None:
    assert tone.span_emotions_from_tones(tmp_path / "nope", "n", 1.0, {}, []) == {}


def test_the_original_models_exaggeration_is_capped() -> None:
    # G4: the tone-driven dials clipped 11 of 30 lines against 3 of 30 flat. The cap value itself is untested.
    s = _settings_for(span_type=SpanType.DIALOGUE, emotion="anger", intensity=3, text="Die!")
    assert s.exaggeration == 1.0
    assert tone.cap_exaggeration(s.exaggeration) == pytest.approx(tone.MAX_EXAGGERATION)
    assert tone.cap_exaggeration(0.4) == 0.4


# ----- wired into render_novel -------------------------------------------------------------------------------------

def _novel_with_tone(tmp_path: Path, tone_text: str, line: str = "0.0") -> tuple:
    import test_voice_render_novel as base

    tone_dir = tmp_path / "tones"
    tone_dir.mkdir(parents=True)
    (tone_dir / "s.json").write_text(json.dumps({
        "novel_id": "t", "chapter": 1.0, "utterances": [{"line_id": line, "tone": tone_text}],
    }))
    return base._store(tmp_path), base._bank(), tone_dir


def _render(tmp_path: Path, engine, tone_text: str, **kw) -> dict:
    from echotales.pipeline.voice.runner import render_novel

    store, bank, tone_dir = _novel_with_tone(tmp_path, tone_text)
    out = tmp_path / "audio"
    render_novel("t", store, bank, out_dir=out, engine=engine, synthesize=False, tone_dir=tone_dir, **kw)
    rows = [json.loads(x) for x in (out / "manifest.jsonl").read_text().splitlines() if x.strip()]
    return {r["span_id"]: r for r in rows}


def test_a_neutral_line_takes_its_emotion_from_the_breakdown_tone(tmp_path: Path) -> None:
    from echotales.pipeline.voice.engine import get_engine

    row = _render(tmp_path, get_engine("stub"), "furious")["sp0"]
    assert row["emotion"] == "anger"
    assert row["tone_source"] == "breakdown tone"


def test_turbo_gets_the_style_tag_and_the_original_gets_a_capped_dial(tmp_path: Path) -> None:
    from echotales.pipeline.voice.engine import ChatterboxEngine

    turbo = _render(tmp_path / "a", ChatterboxEngine(model_id="turbo"), "furious")["sp0"]
    assert turbo["style_tag"] == "[angry]"
    original = _render(tmp_path / "b", ChatterboxEngine(model_id="original"), "furious")["sp0"]
    assert original["style_tag"] == ""
    assert original["exaggeration"] <= tone.MAX_EXAGGERATION + 1e-9


def test_a_tone_laugh_adds_the_nonverbal_tag_for_turbo_only(tmp_path: Path) -> None:
    from echotales.pipeline.voice.engine import ChatterboxEngine

    assert _render(tmp_path / "a", ChatterboxEngine(model_id="turbo"), "laughing")["sp0"]["nonverbal_tag"] == "[laugh]"
    assert _render(tmp_path / "b", ChatterboxEngine(model_id="original"), "laughing")["sp0"]["nonverbal_tag"] == ""


def test_the_readers_own_emotion_wins_over_the_breakdown_tone(tmp_path: Path) -> None:
    from echotales.pipeline.voice.engine import get_engine
    from echotales.pipeline.voice.runner import render_novel
    import test_voice_render_novel as base

    store, bank, tone_dir = _novel_with_tone(tmp_path, "furious")
    store.set_span_emotions("t", 1.0, {"sp0": ("fear", 2)})
    out = tmp_path / "audio"
    render_novel("t", store, bank, out_dir=out, engine=get_engine("stub"), synthesize=False, tone_dir=tone_dir)
    row = {json.loads(x)["span_id"]: json.loads(x) for x in (out / "manifest.jsonl").read_text().splitlines() if x.strip()}["sp0"]
    assert row["emotion"] == "fear"
    assert row["tone_source"] == ""
    assert base  # the harness module is imported for its store builder


def test_a_tag_change_is_a_new_take() -> None:
    from echotales.pipeline.voice.engine import ChatterboxEngine
    from echotales.pipeline.voice.runner import _line_fingerprint

    class S:
        exaggeration, cfg_weight, pitch_semitones, tempo_ratio = 0.5, 0.5, 0.0, 1.0

    e = ChatterboxEngine(model_id="turbo")
    assert _line_fingerprint(e, "hi", None, S(), tags="[angry]") != _line_fingerprint(e, "hi", None, S(), tags="")
