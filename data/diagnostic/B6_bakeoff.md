# Part B6 Local TTS Bake-off (30 frozen lines)

- **Status:** PARTIAL (`chatterbox_turbo` RAN 30/30; `cosyvoice3`, `orpheus`, `indextts2` NOT RUN — no network downloads).
- **Reference audio:** `data/voice/libritts_r/dev-clean/174/84280/174_84280_000003_000001.wav` (`libritts_r174`, CC BY 4.0)
- **ASR backend:** `openai/whisper-base.en` (local CPU, `local_files_only=True`; 5 non-verbal-only lines excluded from WER, n=25/30)
- **GPU check:** idle (`nvidia-smi` 15 / 8188 MiB, 0% util on two checks 65 s apart: 10:18:42Z and 10:19:47Z).
- **Network / install status:** offline run (`HF_HUB_OFFLINE=1`, `TRANSFORMERS_OFFLINE=1`); no network downloads attempted.

## Results (with explicit num/den)

| engine | status | ok | RTF median | LUFS median (n) | peak > -1 dB | clipping | WER mean (n) | speaker consistency (n) | ref sim (n) |
|---|---|---|---|---|---|---|---|---|---|
| chatterbox_turbo | RAN | 30/30 | 0.329 | -26.20 (30/30) | 1/30 | 1/30 | 0.0342 (25/30) | 0.9064 (30/30) | 0.8623 (30/30) |
| cosyvoice3 | NOT RUN | 0/30 | - | - | - | - | - | - | - |
| orpheus | NOT RUN | 0/30 | - | - | - | - | - | - | - |
| indextts2 | NOT RUN | 0/30 | - | - | - | - | - | - | - |

Notes:
- `chatterbox_turbo`: ran all 30 frozen lines (`ok=30/30`), LUFS spread 11.20 LU, WER >= 0.2 on 2/25 lines, peak VRAM 3.63 GiB (`nvidia-smi`).
- `cosyvoice3`: NOT RUN — blocked by slow downloads (~15-40 KB/s link); 2.6G partial weights on disk (`flow.pt`, `hift.pt`, `campplus.onnx`, `CosyVoice-BlankEN`), remaining ~2.99G (`llm.pt`, `speech_tokenizer_v3.onnx`) and Python 3.10 venv not downloaded.
- `orpheus`: NOT RUN — blocked by slow downloads; Q4_K_M GGUF (2.3G) and `snac_24khz` (76M) weights on disk, venv install (`llama-cpp-python`, `snac`) did not complete on slow link.
- `indextts2`: NOT RUN — optional; not downloaded.

## Models

| model | params | VRAM | licence | local |
|---|---|---|---|---|
| Chatterbox Turbo | 350M | 3.63 GiB | MIT | yes |
| Fun-CosyVoice3-0.5B-2512 | 0.5B | NOT RUN | Apache-2.0 | yes |
| Orpheus 3B 0.1 ft (Q4_K_M GGUF) | 3B (Q4_K_M) | NOT RUN | Apache-2.0 + Llama-3.2 terms | yes |
| IndexTTS-2.5 (optional) | 0.8B | NOT RUN | bilibili Model Use License | yes (not downloaded) |
