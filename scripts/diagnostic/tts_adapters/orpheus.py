"""Orpheus 3B 0.1 ft, Q4_K_M GGUF via llama.cpp (Apache-2.0 card; base Llama-3.2-3B-Instruct, so Llama terms may also apply).

Preset voices only (no cloning): `ref_audio` is ignored, so this tests expressiveness and tags, not casting. Token layout
(from Orpheus-TTS README): prompt ids = [128259] + text ids + [128009, 128260, 128261, 128257]; generated custom tokens
decode to SNAC codes as id - 128256 - 10 - (position % 7) * 4096; stop token 128258.
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _proc import ENV, ProcAdapter, worker_loop

# Orpheus tags are angle-bracket; scream and sob are not in its set.
TAGS = {"[laugh]": "<laugh>", "[chuckle]": "<chuckle>", "[sigh]": "<sigh>", "[gasp]": "<gasp>"}
VOICE = os.environ.get("TTS_ORPHEUS_VOICE", "tara")


def make_adapter() -> ProcAdapter:
    return ProcAdapter("orpheus", True, os.path.abspath(__file__), "orpheus-3b-0.1-ft-q4_k_m.gguf", TAGS)


def decode_snac_token(tok: int, pos: int) -> int | None:
    """Decode one Orpheus custom token id into a [0, 4096) SNAC code at stream position `pos`."""
    if tok < 128266:
        return None
    code = tok - 128256 - 10 - (pos % 7) * 4096
    return code if 0 <= code < 4096 else None


def _load():
    import numpy as np
    import soundfile as sf
    import torch
    from llama_cpp import Llama
    from snac import SNAC

    w = ENV / "weights"
    llm = Llama(model_path=str(w / "orpheus" / "orpheus-3b-0.1-ft-q4_k_m.gguf"), n_ctx=4096, n_gpu_layers=-1, verbose=False)
    snac = SNAC.from_pretrained(str(w / "snac_24khz")).eval().to("cuda" if torch.cuda.is_available() else "cpu")

    def to_wave(codes: list[int]):
        n = len(codes) // 7 * 7
        c = torch.tensor(codes[:n], dtype=torch.int32).view(-1, 7)
        l0 = c[:, 0:1].reshape(1, -1)
        l1 = torch.stack([c[:, 1], c[:, 4]], 1).reshape(1, -1)
        l2 = torch.stack([c[:, 2], c[:, 3], c[:, 5], c[:, 6]], 1).reshape(1, -1)
        dev = next(snac.parameters()).device
        with torch.inference_mode():
            return snac.decode([l0.to(dev), l1.to(dev), l2.to(dev)]).squeeze().cpu().numpy()

    def synth(text, tone, ref, out):
        ids = [128259, *llm.tokenize(f"{VOICE}: {text}".encode(), add_bos=True, special=False), 128009, 128260, 128261, 128257]
        codes: list[int] = []
        for tok in llm.generate(ids, temp=0.6, top_p=0.8, repeat_penalty=1.3):
            if tok in (128258, 128009) or len(codes) >= 2450:
                break
            code = decode_snac_token(int(tok), len(codes))
            if code is not None:
                codes.append(code)
        if len(codes) < 7:
            raise RuntimeError("Orpheus produced fewer than one audio frame")
        sf.write(out, np.asarray(to_wave(codes), dtype="float32"), 24000)

    return synth


if __name__ == "__main__":
    if "--worker" in sys.argv:
        worker_loop(_load)
