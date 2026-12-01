# EchoTales v68 Plan — From "Engineered" to "Actually Good"

**Plan of record from 2026-12-01** (replaces v3 master plan ordering; prior plans moved to `docs/archive/`).

- **Target hardware:** RTX 4060 8 GB VRAM, 16 GiB RAM, Z-Image-Turbo (NF4/GGUF), `qwen3:8b` + `qwen2.5vl:3b` / `minicpm-v` via Ollama, YOLO + CCIP face metric (`youden_threshold = 0.825`), Chatterbox TTS.
- **Benchmark:** Reverend Insanity ch1 (vs `v66_phase1` A/B baseline).
- **Blind generalization:** Reverend Insanity ch2, Lord of the Mysteries ch1.

## Non-Negotiable Rules

1. **One stage at a time.** Do not start Stage N+1 until Stage N's gate passes and the owner signs off on `sentinel_sheet.png`.
2. **Pictures are ground truth.** Gates run on rendered images (CCIP face identity, >=80%-calibrated VLM coarse checks, YOLO face occlusion) or human-written gold (`data/gold/sentinels/*.yaml`). Zero `0/0` vacuous passes.
3. **Zero chapter-specific code** in pipeline modules. All novel canon lives strictly under `data/gold/`.
4. **Guessing is worse than failing.** Unresolved casts emit `unresolved:*` and fail/surface; never fall back to `last_lead_by_seg` or `present_cast[0]`.
5. **General tests.** Every fix gets a synthetic mini-chapter test (no RI strings).
6. **Always A/B against `v66_phase1`.**
7. **Report honestly.** Uncalibrated checks stay marked `UNVERIFIED`.

## Stages

- **Stage A — Restore sane baseline & evaluation harness (current):**
  - Config feature flags in `pipeline/config.py` all **OFF** by default (`storyboard_forward_cast_completion`, `storyboard_ledger_attire_injection`, `storyboard_location_hint_keywords`, `render_use_untrusted_loras`).
  - Human-written sentinel specs (`data/gold/sentinels/ri_ch1.yaml`, `lotm_ch1.yaml`).
  - Image evaluator `pipeline/eval/sentinel_eval.py` (`echotales sentinel-eval`), sentinel-only draw (`echotales pages --storyboard ... --draw zimage --sentinels auto`), panel rect persistence in `layout.json`.
- **Stage B — Identity binding:** Carry `source_line_id` + `split_index` on every `Letter`; fix vocative vs speaker attribution; segment-isolated cast resolution with `unresolved` surfacing; entity-isolated appearance & physical age evidence; owner-approved cast sheet.
- **Stage C — Adaptation fidelity:** Figurative-language guard; narration classifier distinguishing **necessary story/rule exposition** (`EXPOSITION_NEEDED` — e.g. what the Spring Autumn Cicada does) from **drawable visual descriptions** (`DRAWABLE` — e.g. robes, blood, setting, shown visually without redundant caption boxes); image-verified story fact coverage & additions audit; canon lookahead; YOLO-guided balloon placement; clean place cards.
- **Stage D — Character & style lock:** Curated owner-picked character LoRAs, series style LoRA, best-of-N rerank, YOLO face detailer pass, hi-res upscale, per-scene colour grade, location plates.
- **Stage E — Directing:** Beat-driven shot planning, shot grammar validation, Blocking -> ControlNet, expression acting cues verified on key beats, pacing/SFX.
- **Stage F — Blind generalization:** Zero-edit run on RI ch2 & LotM ch1 (zero xianxia leakage).
- **Stage G — Motion comic & renderer abstraction:** `video/renderer.py` (`local_compositor`, `local_i2v`, optional `seedance_api`) + Chatterbox voiced timeline (`ch1_motion_comic.mp4`).
