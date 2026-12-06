"""CPU unit tests for scripts/diagnostic/tts_adapters (parse, tag mapping, no-GPU import)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from scripts.diagnostic.tts_adapters import chatterbox_turbo, cosyvoice3, indextts2, orpheus
from scripts.diagnostic.tts_bakeoff import NotInstalled, TestLine


def _line(text: str = "Hello world.", tag: str = "", tone: str | None = None) -> TestLine:
    return TestLine(id="t01", category="test", text=text, breakdown_tone=tone, nonverbal_tag=tag)


def test_adapters_import_without_torch():
    # Importing the adapters on CPU must not load torch or touch CUDA.
    for mod in (chatterbox_turbo, cosyvoice3, orpheus, indextts2):
        ad = mod.make_adapter()
        assert ad.name


def test_chatterbox_turbo_tag_mapping():
    ad = chatterbox_turbo.make_adapter()
    assert ad.supports_tags is True
    assert ad._text(_line("Hi", "[laugh]"), None) == "[laugh] Hi"
    assert ad._text(_line("Hi", "[chuckle]"), None) == "[chuckle] Hi"
    assert ad._text(_line("Hi", "[sigh]"), None) == "[sigh] Hi"
    assert ad._text(_line("Hi", "[gasp]"), None) == "[gasp] Hi"
    assert ad._text(_line("Hi", "[sob]"), None) == "Hi"
    assert ad._text(_line("Hi", "[scream]"), None) == "Hi"


def test_cosyvoice3_tag_and_instruct_mapping():
    ad = cosyvoice3.make_adapter()
    assert ad.supports_tags is True
    assert ad._text(_line("Hi", "[laugh]"), None) == "[laughter] Hi"
    assert ad._text(_line("Hi", "[chuckle]"), None) == "[laughter] Hi"
    assert ad._text(_line("Hi", "[sigh]"), None) == "[breath] Hi"
    assert ad._text(_line("Hi", "[gasp]"), None) == "Hi"
    assert ad._text(_line("Hi", "[sob]"), None) == "Hi"
    assert ad._text(_line("Hi", "[scream]"), None) == "Hi"
    assert cosyvoice3.build_instruct(None) == "You are a helpful assistant.<|endofprompt|>"
    assert cosyvoice3.build_instruct("angry") == "You are a helpful assistant. Speak in a angry tone.<|endofprompt|>"


def test_orpheus_tag_and_snac_token_parse():
    ad = orpheus.make_adapter()
    assert ad.supports_tags is True
    assert ad._text(_line("Hi", "[laugh]"), None) == "<laugh> Hi"
    assert ad._text(_line("Hi", "[chuckle]"), None) == "<chuckle> Hi"
    assert ad._text(_line("Hi", "[sigh]"), None) == "<sigh> Hi"
    assert ad._text(_line("Hi", "[gasp]"), None) == "<gasp> Hi"
    assert ad._text(_line("Hi", "[sob]"), None) == "Hi"
    assert ad._text(_line("Hi", "[scream]"), None) == "Hi"
    # SNAC token decoding: id = 128256 + 10 + (pos % 7) * 4096 + code
    assert orpheus.decode_snac_token(128256 + 10 + 0 * 4096 + 42, 0) == 42
    assert orpheus.decode_snac_token(128256 + 10 + 6 * 4096 + 4095, 6) == 4095
    # Out-of-range / non-audio tokens return None
    assert orpheus.decode_snac_token(128009, 0) is None
    assert orpheus.decode_snac_token(128265, 0) is None
    assert orpheus.decode_snac_token(128256 + 10 + 0 * 4096 + 4096, 0) is None


def test_indextts2_drops_tags_and_checks_missing(tmp_path: Path):
    ad = indextts2.make_adapter()
    assert ad.supports_tags is False
    assert ad._text(_line("Hi", "[laugh]"), None) == "Hi"
    ad.py = tmp_path / "missing_python"
    with pytest.raises(NotInstalled):
        ad.synthesize(_line("Hi"), None, tmp_path / "out.wav")


def test_no_torch_imported_by_this_test():
    # Sanity check: none of the imports above dragged torch into the harness process
    assert "torch" not in sys.modules
