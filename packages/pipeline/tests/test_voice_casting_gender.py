"""Gender-constrained casting with one voice per speaker.

G3 audit of the shipped RI cast (data/diagnostic/G_audio_results.md): 19 gold speakers sat on 7 voices and 2 of the
10 dialogue lines with a known gold gender got a voice of the other gender. Reuse was counted per `gender:age_band`
bucket, so two characters whose bands both relaxed onto the same adult voices never saw each other, and an unconfirmed
line fell back to every voice in the bank.
"""

from __future__ import annotations

from echotales.pipeline.voice.bank import BankVoice, VoiceBank
from echotales.pipeline.voice.casting import cast_voices
from echotales.pipeline.voice.runner import _crowd_voice, _unconfirmed_voice
from echotales.pipeline.persona.traits import TraitProfile


def _bank(males: int = 6, females: int = 6, age: int = 35) -> VoiceBank:
    voices = [BankVoice(f"m{i:02d}", "male", age) for i in range(males)]
    voices += [BankVoice(f"f{i:02d}", "female", age) for i in range(females)]
    return VoiceBank(voices=voices)


def _profiles(spec: list[tuple[str, str, str]]) -> dict[str, TraitProfile]:
    return {
        tid: TraitProfile(target_id=tid, label=tid, gender=g, age_band=a) for tid, g, a in spec
    }


def test_every_named_speaker_gets_a_voice_of_their_recorded_gender() -> None:
    bank = _bank()
    spec = [(f"m{i}", "male", "adult") for i in range(4)] + [(f"f{i}", "female", "adult") for i in range(4)]
    assignments, _ = cast_voices("t", _profiles(spec), bank)
    gender = {v.speaker_id: v.gender for v in bank.voices}
    assert all(gender[a.speaker_id] == ("male" if a.target_id.startswith("m") else "female") for a in assignments.values())


def test_speakers_in_different_age_bands_do_not_share_a_voice_while_unused_ones_exist() -> None:
    # The bank holds adults only, so the elder and the youth both relax onto the adult voices.
    bank = _bank(males=6, females=0)
    spec = [("elder", "male", "elder"), ("youth", "male", "youth"), ("adult_a", "male", "adult"),
            ("adult_b", "male", "adult")]
    assignments, _ = cast_voices("t", _profiles(spec), bank)
    voices = [a.speaker_id for a in assignments.values()]
    assert len(set(voices)) == len(voices)


def test_a_speaker_is_never_cast_a_voice_of_the_other_gender_when_the_side_has_voices() -> None:
    bank = _bank(males=2, females=6)
    spec = [(f"m{i}", "male", "adult") for i in range(5)]  # more men than male voices: reuse a man, never a woman
    assignments, _ = cast_voices("t", _profiles(spec), bank)
    assert {a.speaker_id[0] for a in assignments.values()} == {"m"}


def test_an_unconfirmed_line_keeps_the_characters_gender_and_never_their_voice_or_the_narrator() -> None:
    bank = _bank(males=3, females=3)
    for own in ("m00", "f00"):
        for n in range(12):
            voice = _unconfirmed_voice(bank, own=own, narrator="f01" if own[0] == "f" else "m01",
                                       used={own}, slot=f"t:unconfirmed:1:{own}:{n}")
            assert voice[0] == own[0]
            assert voice not in (own, "f01" if own[0] == "f" else "m01")


def test_an_unconfirmed_line_prefers_a_voice_not_yet_heard_in_the_chapter() -> None:
    bank = _bank(males=4, females=0)
    voice = _unconfirmed_voice(bank, own="m00", narrator="m01", used={"m00", "m01", "m02"}, slot="s")
    assert voice == "m03"


def test_an_unconfirmed_line_reuses_a_same_gender_voice_when_all_are_used_rather_than_the_other_side() -> None:
    bank = _bank(males=2, females=4)
    voice = _unconfirmed_voice(bank, own="m00", narrator="f00", used={"m00", "m01", "f00"}, slot="s")
    assert voice == "m01"


def test_the_unconfirmed_voice_is_a_function_of_the_slot_not_of_call_order() -> None:
    bank = _bank(males=6, females=0)
    a = _unconfirmed_voice(bank, own="m00", narrator="m01", used=set(), slot="t:unconfirmed:2:x")
    b = _unconfirmed_voice(bank, own="m00", narrator="m01", used=set(), slot="t:unconfirmed:2:x")
    assert a == b


def test_a_crowd_is_not_voiced_by_the_narrator() -> None:
    bank = _bank(males=3, females=0)
    assert _crowd_voice(bank, "male", narrator="m00", used={"m00"}, slot="crowd") != "m00"
