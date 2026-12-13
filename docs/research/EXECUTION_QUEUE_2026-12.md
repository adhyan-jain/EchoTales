# Execution queue (planned 2026-12-12, after the adversarial review)

> **2026-12-13:** the ordering below is partly superseded by `docs/research/NEXT_GOALS_2026-12-13.md` and D87 (visual direction first; Q0 and Q8 parked, Q5 dropped).

Status: **plan only, nothing here is implemented.** Executed by agy (or Claude subagents) when quota returns; main session plans and reviews.
Sources: `ADVERSARIAL_PLAN_REVIEW_2026-12.md`, `data/eval/adaptation_analysis/RI/SUMMARY.md`, `data/eval/rnd2/RND2_PROGRESS.md`, `docs/results/INTERSTAGE_LOSS_AUDIT.md`, `docs/results/COMPONENT_LEDGER.md`.

## 1. What we are claiming (the ladder; each rung needs its own evidence)
1. **Floor (must hold):** the local pipeline produces readable, text-faithful colour comic pages for a chapter of any of RI / LotM / ORV with no cloud calls. Evidence: deterministic page checks + owner glance.
2. **Narrow win (target):** on the state/continuity tasks (age and outfit by epoch, invented facts, spoiler-safe state), local+graph is **better than ChatGPT raw** or equal at $0. ChatGPT's measured weakness is invention (female Bai Ning Bing, living parents, graded Fang Zheng B).
3. **Stretch:** visual craft near ChatGPT (3.87/5 vs 2.3-2.5). Only if the klein probe shows the renderer is not the ceiling.
4. **Not claimed:** general frontier reasoning from an 8B model (CharToM 0.44 = passage-only).

## 2. Hard constraints the schedule must respect
| Resource | State 2026-12-12 | Consequence |
|---|---|---|
| agy quota | out until ~12-15 (owner may switch account) | queue below is written so any agy/Claude agent can start cold |
| Claude usage | low | main only plans/reviews; agents report in <250 words |
| ChatGPT Plus image cap | resets ~23:30 IST daily; ~3-5 image chapters/day | baseline needs days, not hours; RI 1-3, LotM 1-5, ORV 1-3 valid now |
| GPU (8 GB) | idle; one job at a time | klein probe and all renders are serial |
| Owner time | ~1 h total over 2 weeks | Studio on phone via ngrok; 100-row audit first |
| Judge | one judge is not evidence | any visual preference gate: >= 30 pairs, 2 judges (one non-Claude or owner), sealed key script, p < 0.1 |

## 3. Queue (strict order; a failed gate stops that branch, never silently continues)

### Q0 - Teacher-precision audit (owner phone, 20 min; CPU prep 0.5 d)
- Prep: script draws 100 random rows per layer (speaker, appearance, location, time) from RI ch1-20 gold, seed fixed, and writes a Studio review set.
- Gate: report precision with CI. Speaker < 90% or appearance < 70% => **cancel Q8** (fine-tune); gold stays a diagnostic only.
- Why first: every "agreement with ChatGPT" number and Q8 depend on it.

### Q1 - Lettering and caption condensation (CPU, 3-5 d) [defect class 21%]
- Do: condense captions to <= 12 words (median), speaker-aware balloons, no clipped balloons, no empty last page, never paste whole source sentences.
- Gate (deterministic, no judge): RI ch1-3 + LotM ch1-3 pages: median words/balloon <= 12, clipped balloons = 0, beat coverage unchanged (graph-checkable).
- Show owner: before/after sheet of the same 10 pages.

### Q1b - Director from ChatGPT's portrayal choices (CPU, 3-5 d) [owner observation 2026-12-12; "adaptation choices" 3.3 vs 1.7/2.0]
- Do: mine ChatGPT's RI/LotM/ORV pages (valid chapters) for per-page decisions: panels per page, shot type, which beat gets the large panel, caption density, transitions. Build an exemplar bank keyed by scene type. Retrieve the 2-3 nearest exemplars into the local director prompt (ctx 4096). No fine-tuning.
- Gate (plan-level, deterministic, no rendering): on held-out chapters (RI ch4-6 plans, LotM ch1-3), distance of the plan's shot-type distribution, panels-per-page, large-panel-on-key-beat rate and words/balloon to ChatGPT's; beat coverage not lower than baseline. Win = closer to ChatGPT than the current director on >= 4 of 5 metrics, counts reported.
- Limit: this copies layout and emphasis; it may not transfer the reasons a moment matters. Invention is checked separately by Q4.

### Q2 - FLUX.2 klein 4B probe (GPU, 0.5 d) [tests whether the renderer is the ceiling]
- Do: Q4 GGUF, multi-reference, 8 two-shot + 8 establishing prompts from the existing hard-shot list, same checklist as the Z-Image 0/8 measurement.
- Gate: peak VRAM <= 7.5 GB, no CPU offload, >= 4/8 two-shots with two distinct named characters. Else stop: renderer stays Z-Image and shot planning uses the static capability table.
- Show owner: one randomised A/B contact sheet (key sealed by script).

### Q3 - Epoch age/outfit path (CPU+GPU, 3-5 d) [defect class 27%]
- Do: use the graph's epoch table (child/adult Fang Yuan etc.) and `state_of` to set age band and outfit per panel; omit unknown (never default "adult"); fix hop 10 (`persona/looks` leaking dialogue into appearance) and the open `clan head` no-cast-block defect (HANDOFF 21).
- Gate (labels, not preference): panels whose age band matches the text for that epoch, with denominators, on RI ch1-3 and LotM ch1-3; no regression in setting count on the 14 sentinels.
- Genre rule: no per-novel rules; the induced world lead is the product path, the hand-written RI lead stays a control.

### Q4 - Invented-fact evaluation (CPU, 1 wk) [where ChatGPT is weak]
- Do: extend the blind study to RI ch1-6 (ChatGPT output where valid) and add a deterministic invented-fact column: name, gender, kinship, rank, place checked against the gold-supported graph; identity consistency per character across panels.
- Gate: report invented-fact rate per chapter per system with counts and the facts quoted. A win = local lower than ChatGPT on >= 5 of 6 chapters. If not, say so.

### Q5 - Frontier + harness arm (no GPU, 3-5 d)
- Do: apply the existing pack (graph facts + state) to ChatGPT for RI ch1-3 and compare with ChatGPT raw on invented-fact and identity consistency.
- Gate: fewer invented facts with the pack and no loss on a 10-pair owner sheet. Tests whether the graph is useful independent of the 8B.

### Q6 - Continuity guard, non-model part only (CPU, 2-3 d)
- Do: `state_of` attribute-by-epoch table + StoryTrace-style window detector for unexplained attribute changes (age, outfit, location, alive/dead) over the extraction output; used as an input check to Q3 and Q4.
- No image-side verifier until one exists that passes the owner-flagged face cases (G06/G50/G61).
- Gate: precision/recall of flagged discontinuities on RI ch1-20 against the 5 human-verified + the Q0 audit rows.

### Q7 - Merge decision (after Q1-Q5)
- Blind two-judge test of P1 vs V7 (+ Q1/Q3 fixes) on RI ch1-3 and LotM ch1-3. Delete the loser path; if V7 does not beat P1 by >= 0.3 on the blind mean, port only the pieces with a per-defect gain (setting gate, duplicate re-roll, anchor detailer). Retire old tools/flags in the same change, with before/after render + test proof (owner rule).

### Q8 - Fine-tune (conditional, last)
- Only if Q0 passes. Scope: speaker/appearance adapter on the model actually used (gemma2:9b if trainable in 8 GB, else the Qwen3-4B fallback), seq <= 1,536, **no director training**. Test: a held-out novel's human-checked 100 rows, not RI ch21-35 agreement.
- Gate: beats the untuned model on the held-out novel by a CI that excludes 0, and does not regress RI.

### Q9 - Audio (after the visual floor holds)
- Mastering fix, 30-line bake-off (Chatterbox Turbo vs CosyVoice3), per-(character, epoch) voices, narrator Pocket `michael`; owner blind listen. Master plan B6.

## 4. Always-on tracks (no tokens needed)
- ChatGPT baseline: drivers sleep to 23:32 IST then redo invalid chapters; goal valid image baselines for RI/LotM/ORV ch1-5 first, then more over days.
- ChatGPT gold: loop continues; Studio on phone (ngrok, basic auth) for Q0.

## 5. Kill criteria
- 2 consecutive failed gates on the same branch => stop and write the negative result (as with R2, T1, T2).
- No new report generators or ledgers until a gap they measure is being closed.
- Any gate changed after seeing results => invalid; record an amendment before running.

## 6. First 2 weeks, what the owner sees
- Week 1: Q1 before/after pages; Q2 klein sheet.
- Week 2: Q4 invented-fact table; Q3 corrected-age sheet.

## 7. Final order v2 (merged: Claude red-team review + Codex red/blue, `RED_BLUE_PLAN_CODEX_2026-12.md`)
Both reviews agree: fine-tune last and conditional; lettering first; klein probe before any GPU-heavy work; no P1/V7 deletion without a same-plan, same-seed, 30+ pair, two-judge test; teacher-agreement is a diagnostic, never an accuracy claim.
1. Freeze schemas, seeds, saved plan dumps and privacy checks (no novel text to any outside provider; Codex reads code and docs only).
2. Q0 teacher audit (owner 20 min). Fine-tune cancelled if speaker CI < 90% or appearance CI < 70%.
3. Q1 lettering (deterministic gates).
4. Q2 klein probe (16 fixed prompts, <= 7.5 GiB, no offload; >= 4/8 two-shots).
5. Q3 epoch age/outfit plumbing (RI + LotM labels, no sentinel regression).
6. Q4 invented-fact/identity scoreboard (counts and CIs).
7. Q1b retrieval director (held-out plan metrics, LotM held out).
8. Q5 ChatGPT with vs without graph pack. **Needs explicit owner approval at run time**: the pack is facts derived from the novel and goes to the owner's ChatGPT.
9. Q6 guard only if Q4 shows actionable contradictions.
10. Q7 merge comparison, same-plan/seed, two judges.
11. Q8 fine-tune, conditional (Q0, Q3, Q4), held-out human-checked rows.
12. Q9 audio after a showable visual floor.
Open disagreements and the cheap experiment that settles each: does klein materially improve quality (Q2 probe); does retrieval transfer beyond RI (Q1b on LotM held-out).
Product seam to keep: graph/state local, image generation pluggable (local default).
