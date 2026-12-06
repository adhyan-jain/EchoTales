"""Fun-CosyVoice3-0.5B-2512 (Apache-2.0): instruct text carries emotion, zero-shot clone prompt required.

CosyVoice3 needs the 'You are a helpful assistant.<|endofprompt|>' prefix on the instruct/prompt text (example.py); inline tags
are [laughter] and [breath]. Why instruct2 and not zero_shot: breakdown `tone` strings map onto the instruct text directly.
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _proc import ENV, ProcAdapter, worker_loop

TAGS = {"[laugh]": "[laughter]", "[chuckle]": "[laughter]", "[sigh]": "[breath]"}  # gasp/scream/sob have no CosyVoice token


def make_adapter() -> ProcAdapter:
    return ProcAdapter("cosyvoice3", True, os.path.abspath(__file__), "llm.pt", TAGS)


def build_instruct(tone: str | None) -> str:
    """Format CosyVoice3 instruct prompt from an optional breakdown tone."""
    if tone:
        return f"You are a helpful assistant. Speak in a {tone} tone.<|endofprompt|>"
    return "You are a helpful assistant.<|endofprompt|>"


def _load():
    src = ENV / "src" / "CosyVoice"
    sys.path[:0] = [str(src), str(src / "third_party" / "Matcha-TTS")]
    import torchaudio as ta
    from cosyvoice.cli.cosyvoice import AutoModel

    model = AutoModel(model_dir=str(ENV / "weights" / "cosyvoice3"), fp16=True)

    def synth(text, tone, ref, out):
        if not ref:
            raise ValueError("CosyVoice3 needs a reference clip (--ref-audio)")
        instruct = build_instruct(tone)
        chunks = [j["tts_speech"] for j in model.inference_instruct2(text, instruct, ref, stream=False)]
        import torch

        ta.save(out, torch.cat(chunks, dim=1).cpu(), model.sample_rate)

    return synth


if __name__ == "__main__":
    if "--worker" in sys.argv:
        worker_loop(_load)
