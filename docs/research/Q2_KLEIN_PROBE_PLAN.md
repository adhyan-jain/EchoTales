# Q2 FLUX.2 klein 4B probe plan

Status: preregistered plan, no model quality or fit result claimed. Scope is synthetic prompts only; do not read novel text, storyboards, panel plans, EPUBs, or the excluded evaluation directories.

## 1. Run klein on this machine

**Recommendation:** use the installed `.venv` stack (`diffusers==0.39.0`) and `Flux2KleinPipeline`, not stable-diffusion.cpp or ComfyUI. Local source confirms that this pipeline accepts `image: list[PIL.Image]` and uses Qwen3 hidden states. Load/encode/unload the text encoder, then load transformer+VAE; never call `enable_model_cpu_offload`, `enable_sequential_cpu_offload`, or use `device_map="auto"`. Sequential model *release* is allowed; live layer/weight offload is not.

| Component | Exact choice for probe | Size / status |
|---|---|---|
| Transformer | `black-forest-labs/FLUX.2-klein-4B` config + Q4_K_M GGUF from the Apache-2.0 `unsloth` or `w3ss` repo | 2.60 GB locally documented; exact repo filename is **UNVERIFIED** and must be recorded with SHA-256 before download/use |
| Text encoder | Qwen3-4B Q4_K_M GGUF, tensor-by-tensor loader adapted from `workers_zimage.py`; tokenizer/config from the klein base repo | existing `Qwen3-4B-Q4_K_M.gguf` is 2.4 GiB on disk; compatibility with klein's `(9,18,27)` hidden-state contract is **UNVERIFIED** |
| VAE/scheduler | `flux2-vae` / scheduler shipped with the 4B base repo; `AutoencoderKLFlux2`, bf16, VAE tiling | VAE about 0.3 GB is **UNVERIFIED**; exact files and sizes must enter the manifest |
| Output recipe | distilled 4B config, 1024x1024, batch 1; steps/guidance copied from its checked local config/model card | exact steps/guidance are **UNVERIFIED**; freeze after a one-image smoke test, before scoring |

Do not use the 8.0 GB bf16 Qwen encoder: it cannot coexist safely with other components on this card. Encode one prompt at a time, copy only prompt embeddings to RAM, delete the encoder, run `gc.collect()`/`torch.cuda.empty_cache()`, assert no encoder parameters remain on CUDA, then load GGUF transformer and VAE. Reference images are VAE-encoded only in the denoise stage.

Expected device-wide peak is **5.0-6.5 GiB, UNVERIFIED** (local feasibility estimate); the hard limit is 7,680 MiB. Expected download is **5.4-6.0 GB, UNVERIFIED** (2.60 transformer + 2.4 encoder + VAE/config/tokenizer). Put files under `${ECHOTALES_KLEIN_DIR:-~/.cache/echotales/flux2-klein-4b}/{base,gguf,te}`; download with allow/exclude patterns so bf16 transformer/encoder weights are not also fetched. `df` showed 102 GB free on 2026-12-12; require 15 GB free before download for weights, temporary files, and outputs.

stable-diffusion.cpp is an alternate only after its local build demonstrates FLUX.2-klein multi-reference input; that support is **UNVERIFIED** and no binary is installed. ComfyUI-GGUF is not installed and its GGUF multi-reference path/peak is **UNVERIFIED**. Both add variables, so they are fallbacks, not probe arms.

Licence record from `candidate_feasibility.json`: BFL 4B and the named GGUF repos are Apache-2.0; the 9B variant has a different non-commercial licence and is forbidden here. Re-read and save the transformer, VAE, encoder, and tokenizer licence texts plus revisions in the run manifest; Qwen3-4B's specific weight licence is **UNVERIFIED** locally. Generated-image terms are **UNVERIFIED** until that check.

## 2. Fixed probe design

The permitted code exposes the D3 table/checklist but not the eight original prompt texts without entering forbidden data, so use the following synthetic list. `Asha` and `Bram` are aliases mapped at run time to two distinct approved entries in `${ECHOTALES_CAST_PICKS:-data/scratch/ceiling/cast_v2/picks.json}`; the plan does not inspect those images or persist their real names. Each two-shot gets those two anchor images. An unscored preflight repeats T01 with 1, 2, then 3 approved anchor images to measure reference scaling; establishing shots use zero cast references because their required content is “no people.”

| ID/seed | Fixed synthetic prompt (append the same style clause to both engines) |
|---|---|
| T01/42101 | Two-shot, Asha in a teal coat and Bram in an ochre jacket, seated opposite at a small cafe table, both faces unobstructed |
| T02/42102 | Two-shot, Asha and Bram standing back-to-back beneath one streetlamp, full upper bodies visible |
| T03/42103 | Two-shot, Asha hands Bram a closed red book in a doorway, one book only, both faces visible |
| T04/42104 | Two-shot, Asha and Bram argue across a waist-high counter, distinct silhouettes, eye contact |
| T05/42105 | Two-shot, Asha and Bram walk side by side under umbrellas, no other people |
| T06/42106 | Two-shot, Asha kneels beside seated Bram and wraps his forearm, no extra limbs or helpers |
| T07/42107 | Two-shot, Asha and Bram play chess across a square table, one board, both faces visible |
| T08/42108 | Two-shot, Asha points left while Bram looks left, waist-up, both identities and outfits distinct |
| E01/42201 | Wide establishing shot of an empty rain-wet train platform beneath a round clock; no people or readable text |
| E02/42202 | Wide establishing shot of a vacant two-storey library with central stairs; no people or readable text |
| E03/42203 | Wide establishing shot of an empty market square after rain, closed stalls; no people or vehicles |
| E04/42204 | Wide establishing shot of an unoccupied hilltop observatory at dusk; no people or city skyline |
| E05/42205 | Wide establishing shot of an empty stone courtyard with one dry fountain; no people or animals |
| E06/42206 | Wide establishing shot of a deserted roadside diner before sunrise; no people or readable signs |
| E07/42207 | Wide establishing shot inside a vacant glass greenhouse, central aisle; no people or animals |
| E08/42208 | Wide establishing shot of an empty woodworking shop, benches and hand tools; no people or powered screens |

Render exactly one scored sample per prompt per engine, same seed/resolution/prompt, batch 1, no rerolls or cherry-picking: 16 klein + 16 fresh Z-Image controls. Record prompt hash, engine revision, weight hashes, seed, reference aliases/count, steps, guidance, wall time, device-wide VRAM, torch allocated/reserved peaks, RAM, and swap. The A/B is explicitly a **product-path** test: klein receives reference images; current Z-Image receives its existing anchor/detailer path, so it does not isolate transformer weights alone.

Use the existing D3 checklist exactly as the primary score: `identity`, `attire`, `must_not_show`, `shot_type_achieved`, and `d3_pass = identity + attire + must_not_show` (conjunction of non-N/A fields); define `class_success = d3_pass AND shot_type_achieved` without rewriting the historical column. For two-shots, identity passes only if exactly Asha and Bram are both present, visually distinct, and matched to the correct reference; attire passes only if teal/ochre bind to the right person; `must_not_show` requires no extra person/duplicate body/readable text; shot type requires both in one coherent frame (not collage/OTS). For establishing, identity is N/A; attire passes only when no clothing/person is visible; `must_not_show` requires zero people/faces plus the prompt-specific exclusions; shot type requires one coherent wide view and all named setting anchors. Any uncertain item is FAIL, not N/A. Manual scoring is blind; automated detectors may be reported only as secondary diagnostics.

`klein_probe_sheet.py` uses `secrets` to randomise left/right independently, writes anonymous pair IDs and a SHA-256 commitment in the public manifest/contact sheet, and writes the mapping only to a separate mode-0600 `--key-out` JSON. Score before revealing the key; the script rejects an existing key path.

## 3. Gate and branch

1. Resource gate: empty other GPU jobs; device-wide peak <=7,680 MiB (7.5 GiB), no offload API/device map/layer split, no OOM, and no increase in swap. Fail/stop immediately on any violation, including the 1/2/3-reference preflight; do not try a smaller image or fewer references to rescue the preregistered result.
2. Queue gate: >=4/8 two-shots have `class_success=PASS`, hence two distinct correctly referenced named characters and the requested framing. Establishing class passes at >=4/8 `class_success=PASS`; report it separately. Per the final-order-v2 queue, resource+two-shot success unlocks the comparison, while establishing failure keeps the static fallback for that class.
3. Stop after the first failed resource preflight, or after the fixed 32 renders and one blind scoring pass. No prompt, seed, threshold, step, or guidance change after viewing outputs. A correction requires a dated amendment and a new probe ID; it cannot replace Q2.
4. On pass, run a separate 14-pair synthetic sentinel set: 4 single-person controls, 4 two-person interactions, 3 empty establishing scenes, 3 crowd/setting scenes. Freeze prompts before rendering; same plan/seed/resolution, current full Z-Image path versus klein full path, two judges, sealed sides, checklist counts and disagreements. This is a regression/diagnostic comparison, not a preference claim (14 pairs is below the repo's >=30-pair comparison rule).
5. On fail, do not add klein to production or tune around the result. Emit a static capability table containing the existing Z-Image rows (CU 8/8, MS 7/8, OTS 7/8, two-shot 0/8, crowd 1/8, establishing 0/8) plus klein's measured/unavailable rows and reason; keep `fallback_ladder.py` behavior unchanged.

## 4. Work breakdown for Codex terra

1. Create `scripts/ceiling/klein_probe_prompts.json`, `scripts/ceiling/klein_probe.py` (runtime, sequential residency, hashes, stop checks), `scripts/eval/klein_probe_score.py` (schema/checklist/gates), and `scripts/eval/klein_probe_sheet.py` (blind sheet/key/commitment). Keep the probe outside the production registry until it passes.
2. Add CPU-only tests: `scripts/ceiling/test_klein_probe.py` checks 8+8 IDs, exact seeds, synthetic-only text, reference counts, no forbidden path, hashes, mocked 1/2/3-ref calls, and rejects offload/device-map options; `scripts/eval/test_klein_probe_score.py` checks N/A/conjunction rules, thresholds, uncertain=FAIL, deterministic anonymous IDs, key separation, and static fallback output using generated blank PNGs.
3. Run tests, then an unscored one-image/ref-count resource preflight. Freeze the resolved weight/config manifest and recipe. Only then run the fixed probe. If it passes, a later change may add a measured `flux2-klein-4b-q4km` `EngineSpec` and packaged worker mirroring `LocalZImageWorker`; do not alter the registry during Q2.

GPU command (monitor at 250 ms so short peaks are less likely to be missed; internal CUDA peaks remain authoritative for the process):

```bash
python scripts/eval/run_monitor.py --label q2_klein_ab --out data/eval/rnd2/klein_probe --interval 0.25 -- .venv/bin/python scripts/ceiling/klein_probe.py --manifest scripts/ceiling/klein_probe_prompts.json --engines zimage,klein --samples-per-prompt 1 --width 1024 --height 1024 --max-vram-mib 7680 --no-offload --out data/eval/rnd2/klein_probe/render
```

## 5. Risks, unknowns, cheapest checks

| Risk / unknown | Cheapest decisive check |
|---|---|
| Manhwa/comic quality and two-person identity are unverified | T01 one-sample blind smoke after resource pass; do not tune from it, then run all fixed prompts |
| GGUF transformer preserves multi-reference editing | T01 at two refs versus the same prompt at zero refs; confirm both identities change toward their anchors, manual blind check |
| Q4 Qwen encoder is compatible with klein hidden layers | CPU config/name/shape audit, then compare one prompt-embedding shape/norm against bf16 only if bf16 can run encoder-alone; quality parity remains **UNVERIFIED** |
| VAE + 1/2/3-reference tokens exceed VRAM | Ordered preflight with internal CUDA and device-wide 250 ms monitoring; stop above 7,680 MiB |
| Text encoder causes RAM/swap pressure | Tensor-by-tensor load; require >=6 GiB `MemAvailable`, sample swap, abort on any increase |
| Distilled steps/guidance or exact GGUF filenames are wrong | Read downloaded local config/model card and GGUF metadata before freeze; record values/hashes, otherwise mark run invalid |
| Any component/variant has a different licence | Read the licence shipped at each pinned revision; reject 9B/non-commercial or missing/ambiguous terms |
| A/B key leaks or scorer sees engine names | Unit-test public manifest/image metadata, separate mode-0600 key, publish commitment before scoring |

## Amendment A1 (2026-12-13, before any output was viewed or scored)

The system-wide swap rule aborted an unscored attempt because swap changed for reasons unrelated to the probe. No images were rendered, viewed, or scored. Log that attempt as **Q2a (aborted, environmental, no images)**; the amended probe ID is **Q2b**.

Replace the system-wide swap abort rule with a process-tree rule: sample `VmSwap` for the probe and its children, establish the baseline after imports, and abort if their combined swap grows by more than 256 MiB above that baseline. Record system-wide swap in the manifest for information only. The prompts, seeds, checks, thresholds, and gate otherwise stay frozen, including the device-wide VRAM limit, OOM and no-offload aborts.

## Amendment A2 (2026-12-13, before any Q2c output was viewed): matched-reference rerun, id Q2c

The owner pointed out that Q2b fed RI cast anchor faces as identity references for invented modern characters, which makes its identity and attire results meaningless (`q2b_klein_probe.json` now carries the confound). Q2c reruns the KLEIN arm only, with the same 16 frozen prompts and seeds, but with references generated from each test character's own description by the B1 pipeline (`scripts/ceiling/design_sheet_render.py` from an invented bible: Asha teal coat, Bram ochre jacket, a third extra; sheets in `data/scratch/q2c/sheets`, picks via `ECHOTALES_CAST_PICKS`). The reference-free Z-Image controls from Q2b are unaffected and are reused. Gate unchanged: klein at least 4/8 two-shots on the D3 checklist, at most 7.5 GiB, no offload, run in the no-swap scope. Judge: the orchestrator only (single, not blind): the verdict is provisional by construction. Identity-to-reference match is now a meaningful checklist item and is reported separately.
