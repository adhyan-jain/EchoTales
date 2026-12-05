"""IndexTTS-2.5 (bilibili Model Use License, ~0.8B GPT): emotion from text via QwenEmotion, no tag system.

Licence note: NOT Apache. Free limited licence, separate licence needed above 100M MAU or RMB 1B revenue, and outputs may not
be used to improve any AI model except non-commercial ones (LICENSE 2.2, 3.4c). Fine for a diagnostic; flag before product use.
Weights are fp32 on disk; bf16 plus use_qwen_emo=False is the 8 GB path, qwen emotion adds ~1.2 GB of weights.
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _proc import ENV, ProcAdapter, worker_loop  # noqa: E402


def make_adapter() -> ProcAdapter:
    return ProcAdapter("indextts2", False, os.path.abspath(__file__), "gpt.pth")  # no tags: _text drops them


def _load():
    sys.path.insert(0, str(ENV / "src" / "index-tts"))
    from indextts.infer_v2_5 import IndexTTS2

    w = ENV / "weights" / "indextts2"
    use_qwen = os.environ.get("TTS_INDEX_QWEN_EMO", "1") == "1"
    tts = IndexTTS2(cfg_path=str(w / "config.yaml"), model_dir=str(w), use_bf16=True, use_qwen_emo=use_qwen)

    def synth(text, tone, ref, out):
        if not ref:
            raise ValueError("IndexTTS2 needs a speaker reference clip (--ref-audio)")
        kw = {"use_emo_text": True, "emo_text": tone} if (use_qwen and tone) else {}
        tts.infer(spk_audio_prompt=ref, text=text, output_path=out, lang="en", **kw)

    return synth


if __name__ == "__main__":
    if "--worker" in sys.argv:
        worker_loop(_load)
