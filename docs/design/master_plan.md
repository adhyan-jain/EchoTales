# EchoTales Master Plan (single source of truth)

> **Execution precedence, updated 2026-12-14:** The owner's “Final Development,
> Intelligence Architecture and Production Completion Plan” in the active
> implementation session supersedes conflicting instructions below. This file's
> older numbered steps remain historical context, not permission to restart
> model bake-offs, offload GPU weights, or promote uncalibrated judges.
>
> Current constraints: local production only; advertised 8B-class models or
> smaller unless explicitly authorized; no active GPU-weight CPU/RAM offload;
> sampled device-wide ceiling 7,680 MiB on the 8,188 MiB device; sequential heavy
> model residency; no private novel material shared externally. Sampled peaks
> are evidence, not proof of a hard device-memory quota. Comics ship first,
> followed by audiobook integration, then motion comics/animation. Frontier
> parity requires independent evidence and is not a release claim today.
>
> Current production evidence and limitations live in `docs/HANDOFF.md` and
> `docs/results/ADAPTATION_GUIDE.md`. In particular, Granite's factual observer
> failed the multi-person sentinel; detector counts and embedding similarities
> remain advisory. Resume reconstructs image feedback by causal batch replay;
> do not preload future observations into earlier planning. The unified image
> path exists in the working tree, but full consolidation and release quality
> are incomplete. The historical “plan only” merge status below is stale.

**Supersedes:** the v68 agent brief, `ECHOTALES_FIX_PLAN.md`, `ECHOTALES_PRODUCTION_PLAN.md` / `docs/design/studio_pipeline_plan.md`, and all earlier amendments.

**Update 2026-12-12:** the goal is now D84/D85 (`decisions.md`): frontier LLMs are the measured opponent, comic pages first, then audio. Part A below is paused at Step 2c / Step 3 behind closing the measured gap (blind RI ch1-3: ChatGPT 3.87 vs shipped 2.47 vs harness 2.27, `data/eval/adaptation_analysis/RI/SUMMARY.md`). Where Section 0 says "no API anywhere" it still holds for the runtime; frontier models are baselines only. Image-path merge: `docs/results/IMAGE_PIPELINE_MERGE_PLAN.md` (plan only).

**Status:** Part A = the Steps 0-9 currently being executed (keep going as is). Parts B-C start only after Part A's gates pass. Part D applies throughout.

---

## 0. Goal and non-negotiables

- **Outputs (all equally important):** web novel -> manhwa (vertical scroll), web novel -> manga (B/W, right-to-left), web novel -> anime (motion comic / limited animation, voiced), manhwa -> anime (owned/CC material only).
- **Look:** stylized manhwa/manga/anime. Never photoreal. Quality bar: nothing in a frame catches the eye; distinct, consistent characters and costumes; smooth flow across panels/shots.
- **Local only:** every model used at runtime and in every automated gate/evaluation runs on the owner's machine. No Claude/OpenAI/Seedance/fal or any API inside the pipeline, gates, profile induction, few-shot generation or scoring. (The coding agent is a dev tool, not part of the product.)
- **Model size:** <= 8B parameters (Gemma/Qwen may be slightly larger). Hardware: RTX 4060 8 GB VRAM, 16 GB RAM.
- **Genre-general:** no novel-, chapter- or genre-specific strings, block IDs, keyword lists or costumes in code. Genre behaviour comes from an induced genre profile.
- **Faithful to the text:** text facts win; later canon only for consistency and never revealed early; designed facts fill gaps. Every fact carries provenance: `text` / `later_canon` / `designed`.
- **Autonomous by default:** every selection step runs without the owner; optional veto sheets; owner input is used for calibration and blind evaluation only.

## 1. What the diagnostic established (the basis for this plan)

- Story understanding is not the main bottleneck. The local planner failed mainly because ctx 4096 truncated it; scene breakdowns from local models match or beat Sonnet-without-schema on speakers. No area was proven to fail *only* because the model is local.
- Visual failures are created late:
  - unscoped facts from `merge_fact_cues`: 32% of visual labels
  - shot mix: 32%
  - renderer limits: 37%
  - compiled prompts 5/14 vs short direct prompts 9/14
  - hardcoded `WORLD_STYLE_LEAD` in 30/30 non-xianxia prompts (style correct 2/30 with it, 56-60/60 without)
- Renderer reliability by shot type: single CU 8/8, single MS 7/8, OTS 7/8, two-shot 0/8 (identity), crowd wide 1/8, establishing 0/8 (people appear in "empty" frames).
- With correct prompts, two-person attire binding is 40/40; the per-person face+attire detailer is 40/40; self-built regional inpaint is worse (34/40).
- Hard renderer limits at every seed: laugh, eyes-shut lone kneeler, extreme eye close-up, one elder's identity.
- Built but never live: character LoRAs, best-of-N, CCIP redraw, must_not_show image check.
- Audio: no mastering (62% of audio labels), wrong voices 16/29, `tone` never reaches TTS, no non-verbals, fast pacing, plus config bugs (`model_id`, `tempo_ratio`, `master_loudness`, dead emotion refs).

---

## Part A: Current work (Steps 0-9, in progress)

**Step 0: Phase 0 wiring and compiler fixes**
- planner ctx 8192; fail loudly on truncation (`done_reason=length`)
- scope `merge_fact_cues` by (scene, entity, epoch); drop prompt text matching the plan's forbidden props
- remove `WORLD_STYLE_LEAD`; use the genre profile's style lead (neutral fallback)
- audio: read `ChatterboxEngine.model_id`, honour `tempo_ratio`, `master_loudness` on, fix or drop dead emotion refs; mastering chain (-16 LUFS, -1 dBFS true-peak limiter, room tone, ducked bed)
- add the local-only check: fail the regression run if any API client/endpoint is reachable from runtime code

Gate: 0 truncated plans; 0 "torn to shreds" in RI s3 prompts; K3 style >= 55/60; 0 audio lines over -1 dBFS; chapter -16 +/-1 LUFS.

**Step 1: Image model bake-off** (14 sentinels + D3 shot types, 3 seeds)
A. Z-Image-Turbo Q4_K_M (current) / B. Z-Image-Turbo Q8/fp8 (offloaded) / C. anime SDXL (Illustrious/NoobAI family) / D. two-stage (Z-Image composition -> C low-denoise refine). Pick by gate pass rate + owner blind score + seconds per shot. One look per series.

**Step 2: Cheap consistency pieces, one at a time, each measured against the baseline**
- 2a. Scoped **canonical costume string** (verbatim, never paraphrased) + **outfit ledger** (costume changes only when the text/breakdown says so)
- 2b. **Colour-match** each panel to its scene's reference grade frame
- 2c. **Small gate + adaptive best-of-N:** generate sequentially, stop at the first pass; cap 4 (8 for hero beats)

**Step 3: Gate design**
- Hard checks only: **identity** (CCIP relative), **people count** (detector count == planned cast), **costume colour** (clothing-region histogram vs swatches)
- Each hard check ships only if its false-reject rate on known-good, hand-labelled frames is <= 2%
- All other checks (hands, artifacts, baked text, must_not_show, style/lighting continuity, expression) are **ranking scores**, not rejections, until calibrated
- Local judges only: CCIP, YOLO/imgutils detectors, colour histograms, a <=8B VLM calibrated per category (>= 80%) on the labelled set
- Owner blind spot-check of 10 frames per gate run

**Step 4: Sequence test (flow)**
8-10 consecutive panels of RI ch1 s2 and one LotM scene. Metrics: colour/lighting variance across the sequence, style-embedding variance, costume consistency per character, owner blind "flow" rating vs current.

**Step 5: Generic fallback**
When a shot fails its cap, step down to the next most reliable shot type in the D3 table that keeps the beat's required elements. No per-failure rules. Log every fallback.

**Step 6: LoRAs (conditional)**
Per (character, epoch), face/hair only, leads only, and only if the per-person anchor detailer still leaves a measured identity failure (e.g. two-shot identity < 6/8). Costumes are never trained into LoRAs. Datasets: generated from the approved reference, CCIP-filtered, auto-selected for angle/expression coverage. Checkpoint chosen by relative identity + prompt adherence.

**Step 7: Location plates (conditional)**
Test after 2a-2c on the sequence test, with a harmonisation (low-denoise refine) pass. Adopt only if the sequence metrics improve.

**Step 8: Bible validation gate**
Any locked asset/fact (character sheet, costume string, location, colour key) is validated against the text first (provenance, evidence quote, veto sheet) before reuse.

**Step 9: Reporting**
Every result reports time per panel, projected GPU-hours per chapter, and a model table (job | model | params | VRAM | licence | local: yes).

---

## Re-plan 2026-12-06: generation quality before gate tuning (owner verdict)

Evidence: owner spot-check of 10 gate frames (HANDOFF 13): almost all images unusable; RI manhwa look was getting decent (Step 0 sheets), other novels need much more tuning; wants manhwa/animated look, never hyper-realistic; staging beyond common sense. Gate calibration (Step 3) is paused: a gate cannot rescue images this far off, and the labels it was calibrated on were too lenient.

Order (each item measured on RI and LotM, owner spot-check of 10 frames before a number is believed; nothing hand-coded per novel, patterns learned from the text per K1 and the induce-per-novel rule):
1. **Style lock, all novels:** one cel-shaded manhwa/anime style anchor ahead of every prompt, photoreal/3D/realistic terms in the negative and never produced by a refine stage; arm D's refine stays off (A and D tie, HANDOFF 12). Per-novel palette and light come from the induced profile, not from the style anchor itself.
2. **Cast by role, distinct people:** every named person and every group member type (clan elders vs ancestral tablets vs servants) gets its own description from the text; a group is never N copies of one face. Objects of worship (tablets, altars) are named subjects of the shot, not scenery.
3. **Staging spec per panel** (B2): relation to the focal character (hostile / allied / worshipping / conversing), facing, formation, from the text; ControlNet pose/depth from the blocking map for rings, kneeling rows, conversations.
4. **Body-state ledger:** blood, wounds, torn clothes and age are tied to the scene/epoch window in the text and reset at reincarnation or scene change (the clan head is not bloody after the reset, the boy is not an adult).
5. **Action vocabulary:** hands, gaze and gesture phrases from the text map to explicit pose notes (examining palms means hands apart, not clasped in prayer).
6. **Continuity:** one locked face/outfit per person per epoch across the whole scene (identity + outfit ledger), checked by CCIP against that person's reference, not by absolute thresholds.
7. Then re-run Steps 2c/3/4 gates on top of images the owner finds usable.

Hold: Part B items not listed above stay behind these.

## Part B: Next (only after Part A's gates pass)

**B1. Short direct prompt path**
- The local planner writes short direct prompts: subject first, one clear action/expression, that person's attire only, setting, light, profile style lead, <= ~60 content tokens.
- Few-shots: drafted by the local planner from **public-domain** scenes, validated, owner-edited once.
- The compiler becomes a validator only (checks cast, epoch, attire per person, must_not_show; rejects, never appends).

Gate: sentinels >= 9/14 over 3 seeds; K3 overall >= 40/60; LotM no worse.

**B2. Renderer-aware shot grammar + film grammar**
- Staging spec (added 2026-12-06 from the model-made gate labels, 29/90 frames failed staging): every panel gets a spec from the text: group relation to the focal character (hostile / allied / worshipping / conversing), facing direction, formation; the prompt states it. Use ControlNet pose/depth from the blocking map for rings, kneeling rows and conversations (local, within 8 GB; test VRAM first).
- Gate gains a 4th check, staging: pose-estimation body orientation vs spec plus a calibrated local VLM (<= 8B) yes/no, calibrated on `data/diagnostic/Gate_staging_addendum.md` under the same <= 2% false-reject rule.
- Use only reliable shot types: single CU/MS, OTS, soft-focus/silhouette crowds behind a single subject.
- Two people: two-shot with per-person face detailer (and LoRA if Step 6 enabled it).
- Establishing: location plate + person-detect -> inpaint-remove pass (guidance 0 ignores negatives), or an object insert.
- Extreme close-up: crop and upscale a high-res close-up.
- Film grammar: establishing -> medium -> close per scene; shot/reverse-shot; fixed screen side per character from the blocking map (180-degree rule); matching eyelines; match cuts where the text sets them up.
- Existing rules: <= 2 identical shot types in a row, POV discovery staging, prop interaction ledger, beat-driven panel budget.

Gate: RI s1 >= 10/12 over 3 seeds; LotM repeated compositions <= 2 per scene.

**B3. Identity in multi-person shots**
Per-person face detailer with the right reference/LoRA in every multi-person panel; CCIP check-and-redraw in the render loop (max 2, then fallback); references for recurring characters from the census tiers (e.g. elders).

Gate: two-shot identity >= 6/8; sentinel identity >= 12/13; LotM protagonist identity >= 90% of panels.

**B4. Expressions the renderer refuses**
Test: (a) face detailer with an expression prompt on a CU crop at denoise 0.5-0.6, (b) a face/pose ControlNet expression reference, (c) an expression LoRA. Keep what passes >= 5/8 (laugh, eyes-shut, shock).

**B5. Story-understanding items still open**
- SceneBreakdown as the single source; retire per-block `world_facts`
- crowd planner (unattributed hostile lines -> new speaker slots; faction looks; blocking map)
- body vs self split (appearance binds to the body, thoughts to the self)
- clue inference ("what is implied, what must stay implied")
- figurative filter at extraction; non-story text (footnotes, translator notes) excluded
- world bible + genre profile, **local**, schema split into small calls (world, visual style, shot grammar/pacing, lettering/SFX, voice/music, leak list) at ctx 8192
- epoch vocabulary given to the model; provenance on every fact
- renderer-prior genre leaks caught by a VLM yes/no on the profile's leak list -> next candidate

Gate: valid local profiles for all 7 benchmark books; K3 overall >= 45/60; image leaks <= 3/150.

**B6. Audio to anime-dub level (local)**
- Engine: owner blind test (G6) decides Chatterbox Turbo vs original; then a local bake-off on the 30 frozen lines: Chatterbox Turbo (MIT), CosyVoice3-0.5B (Apache-2.0), IndexTTS-2.5 (optional engine the user downloads; custom bilibili licence; never train other models on its outputs), Orpheus 3B Q4 (Apache-2.0 + Llama terms).
- Casting: one voice per (character, epoch) from gold gender + speaker-embedding distance; distinct crowd voices; separate narrator. Voices from voice design, consented recordings or licensed data. No cloning of real voice actors.
- Direction: breakdown `tone` -> emotion + intensity + delivery; non-verbals (laugh, sigh, gasp, sob, scream) via tags or CC0/recorded clips; narration only for exposition.
- Pacing: duration control or time-stretch to shot length; flag > 200 wpm.
- Production: room tone/reverb per location, ambience, SFX, one music bed per scene under the cuts, -16 LUFS.
- Metrics (local): speaker-embedding consistency, local speech-emotion recognition vs intended tone, ASR word error rate, LUFS/peaks, owner blind test vs a commercial dub clip.

Gate: wrong voice <= 2/29; non-verbals 8/8; emotion match >= 70%; owner blind preference >= 80% over today.

**B7. Production bible (the studio model), built only from pieces proven in Part A**
- character model sheets per (character, epoch): turnaround, expression sheet, costume swatches, canonical costume string
- distinctness: no two characters in a scene share dominant colour + hair silhouette + headwear (skipped for pairs whose looks come from the text)
- location sets; colour script per scene; outfit ledger
- all validated by the Step 8 gate before reuse

---

## Part C: Outputs

**C1. Vertical slice:** RI ch1 scenes 2 + 3 (about 60-90 s) through the full pipeline, as a manhwa page and a voiced motion comic.
Bar: zero hard-gate failures in shipped frames (fallbacks logged); owner blind rating >= 4/5 on "nothing catches the eye" and "flow" next to the reference clip; every recurring character recognisable by silhouette + colour with faces blurred.

**C2. Same slice** for LotM ch1 and one K3 genre with zero code changes.

**C3. Full outputs:**
- **Manhwa:** full RI ch1 + LotM ch1; owner score vs v3 baseline; bubble tails point at the speaker; gutters used for time.
- **Manga:** `lift_levels` before `to_manga_bw`; screentone; right-to-left layout; 2 pages per benchmark first.
- **Motion comic / anime:**
  - tier 1 (blinks, lip flaps on TTS, breathing, sway, particles) with tier 0 camera moves (eased) as the default
  - LTX 2B / Wan 2.2 5B for <= 1 hero shot per ~12, rejected if CCIP drifts across frames
  - edit for flow: cut on dialogue, hold = audio length, J/L-cuts, music bed under cuts, consistent subtitles
  - layered keyframes (background, characters, foreground, overscan, mouth/eye variants) shared by all outputs
- **Manhwa -> anime:** panel detection + reading order, bubble detection + OCR -> script, text removal, speaker clustering (CCIP) -> voices, outpaint to 16:9/9:16, layers, motion ladder. Owned/CC material only.

**C4. Scale:** series runs on an explicit GPU-hour budget (adaptive best-of-N, overnight batches). Report projected and actual hours.

---

## Part D: Measurement and process (always on)

- **Benchmarks:** RI ch1, LotM ch1, K3 dev (Pride and Prejudice, Sherlock, Alice), K3 held-out (Dracula, War of the Worlds; never used for tuning); add a modern/urban text when available.
- **Rule for every change:** no regression on any benchmark beyond noise, and improve at least one. Each Part/phase as a whole must improve both RI and LotM. >= 3 seeds per decision; 0/0 = FAIL.
- **Gold:** corrected before any model comparison; dev/held-out split; constraint-based speaker gold (any-of group, not-equal pairs, chorus); provenance on facts. Gold is evaluation-only, never read at runtime.
- **Autonomy calibration:** per selection step, auto vs owner picks; a step goes autonomous at >= 80% top-1 and 100% top-3; low confidence never blocks (pick best, flag).
- **One-command regression run:** sentinels + sequence test + K3 + audio lines -> one sheet + one JSON vs the last tagged run. Every render is tagged with its code commit.
- **Process:** one step at a time; owner looks at the sheet before the next step; no out-of-scope cleanup or doc rewrites during a step; one-screen HANDOFF.

## Banned

- Falling back to "last lead", `present_cast[0]` or a "scene protagonist" when the cast is unknown
- Keyword lists that map words to scenes, costumes, ages or genres; any hardcoded novel/genre content
- Fuzzy text matching to recover line identity (use `source_line_id`)
- Pipeline hint strings reaching lettering; captions that reveal plot early
- Similes, insults, aliases or lifespans becoming pixels
- Any API/cloud model in runtime or gates
- Shipping a model/LoRA/feature change without a measured A/B
- Regional per-person inpaint (measured worse); bigger planner models as a fix; full-chapter renders before the step's gate passes

## Pending owner actions

1. Fill `G6_blind_listening.md` (about 15 min).
2. Wan 2.2 download: keep going or drop (LTX stays for hero shots either way).
3. Provide a modern/urban text you can use (K3 gap).
4. Approve or veto auto-picks via the veto sheets when they appear (optional).
