# Part B6 Local TTS Bake-off (30 frozen lines)

- **Status:** NOT RUN (ready to execute once missing env/weights finish on a faster link and GPU is idle).
- **Reference audio:** `data/novels/RI/audio_showcase/clips/` (`libritts_r174`, CC BY 4.0)
- **ASR backend (for run):** `openai/whisper-base.en` (local CPU cache present; `faster-whisper` not installed in `.venv`)
- **GPU wait:** waited 20 min (`wait_for_gpu_free(max_wait_s=1200)`); `nvidia-smi` remained at 6873 MiB (K1 `part_k1_split` job), exited `False`.
- **Network / install status:** link speed ~15-40 KB/s with PyPI timeouts. Partial downloads/venvs were deleted.

## Results (with explicit num/den)

| engine | status | ok | RTF median | LUFS median (n) | peak > -1 dB | clipping | WER mean (n) | speaker consistency (n) | ref sim (n) |
|---|---|---|---|---|---|---|---|---|---|
| chatterbox_turbo | NOT RUN | 0/30 | - | - | - | - | - | - | - |
| cosyvoice3 | NOT RUN | 0/30 | - | - | - | - | - | - | - |
| orpheus | NOT RUN | 0/30 | - | - | - | - | - | - | - |
| indextts2 | NOT RUN | 0/30 | - | - | - | - | - | - | - |

Notes:
- `chatterbox_turbo`: weights present (3.8G in `data/scratch/diagnostic/tts_env/weights/chatterbox_turbo/`) and `chatterbox-tts==0.1.7` is available in repo `.venv`; adapter falls back to `.venv/bin/python` when isolated venv is unpopulated. Blocked only by GPU wait timeout.
- `cosyvoice3`: 2.6G partial weights on disk (`flow.pt`, `hift.pt`, `campplus.onnx`, `CosyVoice-BlankEN`); remaining ~2.99G (`llm.pt`, `speech_tokenizer_v3.onnx`) stalled at ~15-40 KB/s and Python 3.10 venv install timed out on PyPI (`typer`). Partial `.incomplete` and venv files deleted.
- `orpheus`: Q4_K_M GGUF (2.3G) and `snac_24khz` (76M) weights present on disk; venv install (`llama-cpp-python`, `snac`) did not complete on slow link and partial venv was deleted.
- `indextts2`: optional; not downloaded per rule.

## Models

| model | params | VRAM | licence | local |
|---|---|---|---|---|
| Chatterbox Turbo | 350M | NOT RUN (3.47 GB in G2) | MIT | yes |
| Fun-CosyVoice3-0.5B-2512 | 0.5B | NOT RUN | Apache-2.0 | yes |
| Orpheus 3B 0.1 ft (Q4_K_M GGUF) | 3B (Q4_K_M) | NOT RUN | Apache-2.0 + Llama-3.2 terms | yes |
| IndexTTS-2.5 (optional) | 0.8B | NOT RUN | bilibili Model Use License | yes (not downloaded) |
