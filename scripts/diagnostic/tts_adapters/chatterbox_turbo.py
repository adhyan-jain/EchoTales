"""Chatterbox Turbo (ResembleAI, MIT, 350M): paralinguistic tags in text, clone-prompt required."""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _proc import ENV, ProcAdapter, worker_loop

# Official tag names on the model card: [cough] [laugh] [chuckle]; sigh/gasp come from added_tokens.json (community-sourced).
# [scream] and [sob] are not in the vocabulary, so they are dropped rather than read aloud.
TAGS = {"[laugh]": "[laugh]", "[chuckle]": "[chuckle]", "[sigh]": "[sigh]", "[gasp]": "[gasp]"}


def make_adapter() -> ProcAdapter:
    ad = ProcAdapter("chatterbox_turbo", True, os.path.abspath(__file__), "t3_turbo_v1.safetensors", TAGS)
    # Use repo .venv python as fallback when the isolated venv has not been populated (chatterbox-tts is already in .venv).
    venv_py = ENV.parents[3] / ".venv" / "bin" / "python"
    if not (ENV / "chatterbox_turbo" / "lib").exists() or not any((ENV / "chatterbox_turbo" / "lib").rglob("chatterbox")):
        if venv_py.exists():
            ad.py = venv_py
    return ad


def _load():
    import numpy as np
    import torch
    import torchaudio as ta
    from chatterbox.tts_turbo import ChatterboxTurboTTS

    orig_norm = ChatterboxTurboTTS.norm_loudness
    # chatterbox 0.1.7 returns float64 here under numpy 2, which the float32 S3 tokenizer rejects.
    ChatterboxTurboTTS.norm_loudness = lambda self, w, s, target_lufs=-27: np.asarray(
        orig_norm(self, w, s, target_lufs), dtype=np.float32
    )
    model = ChatterboxTurboTTS.from_local(str(ENV / "weights" / "chatterbox_turbo"), "cuda" if torch.cuda.is_available() else "cpu")

    def synth(text, tone, ref, out):
        if not ref:
            raise ValueError("Chatterbox Turbo needs a reference clip (--ref-audio)")
        wav = model.generate(text, audio_prompt_path=ref)
        ta.save(out, wav.cpu(), model.sr)

    return synth


if __name__ == "__main__":
    if "--worker" in sys.argv:
        worker_loop(_load)
