# G2 TTS candidates (Run 2, Part G)

Web research (WebSearch, standard, 2026-12-05) plus local inspection. Nothing downloaded or run. Items marked UNVERIFIED rest on a single third-party page or on my memory and must be confirmed from the model card before the bake-off; none of these figures is a measurement on this machine. The target is an 8 GB GPU, <=8B params, one resident model at a time.

## Already installed locally

| thing | state |
|---|---|
| `chatterbox-tts 0.1.7` in `.venv` | installed; contains `tts.py` (original), `tts_turbo.py`, `mtl_tts.py` |
| Chatterbox weights in `~/.cache/huggingface/hub` | `ResembleAI--chatterbox` ORIGINAL only (conds.pt, s3gen, t3_cfg, ve, tokenizer). No `chatterbox-turbo`, no multilingual. |
| ASR | `openai--whisper-base.en` weights cached (usable through `transformers 5.15`); `faster_whisper`, `whisper`, `jiwer` NOT installed |
| speaker embedding | `resemblyzer`, `speechbrain` NOT installed (torch 2.6.0+cu124, torchaudio 2.6.0, librosa 0.11, pyloudnorm, soundfile present). `microsoft--deberta-v3-base`, `gliner` cached, irrelevant. |
| IndexTTS / CosyVoice / F5 / Kokoro / Orpheus / Dia | none installed, no weights in HF cache, no TTS dirs in `data/models` (only depth-anything, lama) |
| ffmpeg | `/usr/bin/ffmpeg` present |

## Candidates

| model | params | VRAM (8 GB fit) | license (exact, as found) | emotion control | duration control | non-verbal | install | risk |
|---|---|---|---|---|---|---|---|---|
| Chatterbox original (current) | 0.5B | ~5 GB measured in repo notes (Studio kept ~4.9 GB after a job, `engine.py::close`) | MIT (per `engine.py` docstring; not re-verified online today) | one `exaggeration` dial + `cfg_weight` | none | none | already installed | ceiling already measured: flat emotion, no non-verbals |
| Chatterbox Turbo | 350M, English only | lower than original (UNVERIFIED figure) | Resemble AI repo, MIT (UNVERIFIED today; search did not return the licence text) | paralinguistic text tags; official names `[cough]`, `[laugh]`, `[chuckle]`; HF discussion says `added_tokens.json` also has clear throat, sigh, shush, groan, sniff, gasp (community-sourced). Whether `exaggeration`/`cfg_weight` still act on Turbo is UNVERIFIED. | none | YES via tags | `ChatterboxTurboTTS` already in the installed package; needs `ResembleAI/chatterbox-turbo` weights (not cached) | smallest change from the current stack; still English-only clone-prompt emotion |
| IndexTTS2 (and 2.5) | ~0.8B GPT backbone (plus s2mel, BigVGAN, w2v-BERT, CAMPPlus, optional Qwen emotion model) | HF card for 2.5: "roughly 6 GB" on NVIDIA; BF16/FP16 reduces it; QwenEmotion (`use_qwen_emo=True`) adds more (UNVERIFIED combined). Tight on 8 GB. | bilibili Model Use License Agreement (2025-09-09 in scancode DB): worldwide, non-exclusive, non-transferable, royalty-free LIMITED licence; commercial use needs contact with `indexspeech@bilibili.com`; some mirrors wrongly say Apache-2.0. Treat as NON-COMMERCIAL until bilibili authorises in writing. | strongest: separate emotion reference audio, 8-value emotion vector (happy, angry, sad, afraid, disgusted, melancholic, surprised, calm), or text emotion via QwenEmotion; emotion disentangled from speaker timbre | IndexTTS2 paper: explicit token-count control; README (Sep 2025) said not yet enabled. 2.5 card: `duration_factor` 0.5-2.0 (speed). | no tag system found; laughs/sighs only by emotion reference audio | `git clone index-tts/index-tts`, `uv sync --all-extras`, `hf download IndexTeam/IndexTTS-2.5` (or IndexTTS-2) | licence, VRAM headroom, Python 3.10/3.11 vs repo's 3.12 venv (needs separate env). **IndexTTS 2.5 exists** (arXiv 2601.03888, Jan 2026) and **adds Japanese**, Spanish, Arabic to Chinese/English; faster and cheaper than 2. |
| Fun-CosyVoice3-0.5B-2512 (CosyVoice 3) | 0.5B | blog claim 2.5-4 GB FP16 (UNVERIFIED, single third-party page) | Apache-2.0 (card mirrors; confirm on the official FunAudioLLM repo) | instruct text prompts (emotion, dialect, speed, volume) and zero-shot reference | speed via instruct; no hard duration target (UNVERIFIED) | few; instruct-style `[laughter]`-type tokens exist in the CosyVoice line (UNVERIFIED for v3) | FunAudioLLM/CosyVoice repo (conda, py3.10), HF `FunAudioLLM/Fun-CosyVoice3-0.5B-2512`; GGUF/ONNX/OpenVINO community ports exist | install weight of the repo (pynini, deepspeed, vllm optional); English quality vs Chinese-first training; CosyVoice2-0.5B is the fallback |
| Orpheus TTS 3B (Canopy Labs) | 3B (Llama) | bf16 ~7 GB+ (too tight); quantised fits "roughly 8 GB" per a single blog (UNVERIFIED); SNAC codec adds ~1 GB | Apache-2.0 for the Orpheus repo and weights; base is Llama 3.2 so the Llama community licence also applies (UNVERIFIED; check the card) | emotion by inline tags and by fine-tune; 8 preset voices; zero-shot cloning weaker | none explicit | YES: `<laugh> <chuckle> <sigh> <cough> <sniffle> <groan> <yawn> <gasp>` | `pip install orpheus-speech` (vLLM) or HF + GGUF via llama.cpp | cloning is not first-class (you get preset voices or fine-tune), so voice casting by clip is lost; vLLM memory |
| Dia 1.6B (Nari Labs) | 1.6B | ~10 GB at bf16 reported at release, later lower (UNVERIFIED) | Apache-2.0 | audio-prompt conditioning for emotion/voice; dialogue tags `[S1] [S2]` | none | YES: `(laughs) (sighs) (gasps) (coughs) (clears throat)` | `pip install` from repo, HF `nari-labs/Dia-1.6B` | not post-trained; speaker drift without audio prompt; VRAM. Reserve. |
| F5-TTS | ~330M | ~3-4 GB (UNVERIFIED) | code MIT; WEIGHTS CC-BY-NC (trained on Emilia) (UNVERIFIED today; I did not get the page) | none beyond reference clip | explicit total-duration input (strong) | none | `pip install f5-tts` | non-commercial weights; no emotion |
| Kokoro-82M | 82M | <1 GB | Apache-2.0 (UNVERIFIED today) | none; fixed preset voices | speed factor | none | `pip install kokoro` | no cloning, no emotion; fast narrator-only fallback |
| Higgs Audio v2 | 3B | ~13 GB FP16, ~3 GB INT4 per one GPU guide; community card says 24 GB | model card `license: other`; GitHub README now says v3 under a Boson RESEARCH AND NON-COMMERCIAL licence, commercial use needs a separate licence; v2 tokenizer has extra terms; v2 exact terms not confirmed | strong, prompt-style | none | yes (laughs etc.) | repo + HF | licence + VRAM: EXCLUDED |
| VibeVoice 1.5B | 1.5B | ~7 GB class for 1.5B (UNVERIFIED) | MIT, but card says research use and "do not recommend commercial or real-world applications"; Microsoft reportedly pulled the original repo (community mirrors remain) | scene-level, long-form conversational | none | background music/spontaneous only | HF mirrors | provenance of weights, designed for long multi-speaker podcast, weak per-line control: EXCLUDED |

## Bake-off picks, in order

1. **Chatterbox Turbo (with the original as control).** Why first: zero new install code, same cloning workflow as today, and the only candidate whose non-verbal tags can be tested against current failures (`nonverbal_missing` 8/8). Fetch `ResembleAI/chatterbox-turbo` weights only. Pass condition: does `[laugh]`/`[sigh]` render, and do `exaggeration`/`cfg` still work?
2. **IndexTTS2.5** (fallback IndexTTS-2). Why: the only model with true emotion-from-reference and emotion-vector control, which is what `emotion_flat` and `emotion_wrong` need, and `duration_factor` for `pacing_timing`. Risks to resolve: licence (non-commercial until bilibili authorises), VRAM with Qwen emotion on 8 GB (run BF16, qwen emotion optional), separate py3.10/3.11 env. Fine for a diagnostic; flag before any product use.
3. **Fun-CosyVoice3-0.5B-2512.** Why: Apache-2.0, smallest of the strong candidates, instruct-text emotion that maps directly from breakdown `tone` strings. Fall back to CosyVoice2-0.5B if the v3 stack will not install.
4. **Orpheus 3B (quantised GGUF) for non-verbals; Dia 1.6B is the reserve.** Why: Orpheus has the broadest documented tag set (laugh, chuckle, sigh, gasp, groan, sniffle, cough) under Apache-2.0. Cost: preset voices, so it tests expressiveness, not casting. Skip it if Turbo's tags already meet the bar.

Rejected: F5-TTS (NC weights, no emotion), Kokoro (no emotion/clone; keep as narrator-only fallback), Higgs v2 (licence and VRAM), VibeVoice (research-use, pulled repo, no per-line control).

## Gaps I could not close without GPU or more fetches

- Exact licence text for Chatterbox/Turbo, CosyVoice3 weights, Orpheus (Llama terms), F5 weights, Kokoro: read each model card's LICENSE before the run and paste into the run log.
- All VRAM numbers are from model cards or blogs, not measured. The harness (`scripts/diagnostic/tts_bakeoff.py`) records `torch.cuda.max_memory_allocated` per engine when run.

## Sources

- IndexTTS-2.5 card: https://huggingface.co/IndexTeam/IndexTTS-2.5 ; paper https://arxiv.org/abs/2601.03888
- IndexTTS2 paper: https://arxiv.org/abs/2506.21619 ; repo https://github.com/index-tts/index-tts ; licence DB https://scancode-licensedb.aboutcode.org/bilibili-model-ula-2025-09-09.html
- Fun-CosyVoice3: https://huggingface.co/agiws/Fun-CosyVoice3-0.5B ; paper https://arxiv.org/abs/2505.17589
- Chatterbox Turbo: https://huggingface.co/ResembleAI/chatterbox-turbo ; tag discussion https://huggingface.co/ResembleAI/chatterbox-turbo/discussions/21
- Orpheus: https://github.com/canopyai/Orpheus-TTS ; Dia: https://github.com/nari-labs/dia
- Higgs Audio: https://github.com/boson-ai/higgs-audio ; VibeVoice: https://huggingface.co/vibevoice/VibeVoice-1.5B
