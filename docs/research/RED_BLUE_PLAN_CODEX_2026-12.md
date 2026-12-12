# RED/BLUE plan review (2026-12-12)

Scope: read-only review of the queue and permitted result documents. No novel text or EPUB was read. Claims below cite `README.md`, `EXECUTION_QUEUE_2026-12.md` (EQ), `ADVERSARIAL_PLAN_REVIEW_2026-12.md` (AR), `RESULTS_2026-12.md` (RES), `COMPONENT_LEDGER.md` (CL), `IMAGE_PIPELINE_MERGE_PLAN.md` (IPMP), and `RND2_PROGRESS.md` (R2). “Hypothesis” marks an unmeasured expectation.

## BLUE — defend and improve

The queue’s useful spine is causal: establish label quality, remove deterministic presentation defects, test the renderer ceiling, then spend on learning. I sharpen every gate so it cannot be won by deleting beats, copying a teacher, or optimizing an engine’s own judge.

| Q | Strongest version; un-gameable gate | Cheapest path; expected effect and basis | Dependencies |
|---|---|---|---|
| Q0 | Audit 100 fixed-seed rows per layer (speaker, appearance, location, time), with correctness and Wilson CIs. Cancel fine-tune if speaker CI is below 90% or appearance CI below 70%; evidence must be independently checked, not merely span-present. | Existing Annotation Studio/sample tooling; CPU, ~20 owner min. Effect: validates or kills the training premise. Basis: ChatGPT labels are `machine_candidate`; only five human rows are recorded (AR A2, RES limits). | None; first. |
| Q1 | Condense captions/balloons. On RI ch1–3 and LotM ch1–3: median balloon words <=12, clipped=0, empty final page=0, and graph-checkable beat coverage no lower than baseline. Add a 30-page random visual audit only as a sanity check. | `pages`/lettering path; CPU, 3–5 days. Expected large gain on the documented 21% verbatim-dump defect (RES visual defect shares); deterministic counters prevent gaming. | Q0 optional; before render bets. |
| Q1b | Retrieval-based director: retrieve 2–3 nearest frontier-derived layout exemplars by scene type, but gate on held-out plan statistics plus preserved beats: closer than current director on >=4/5 of shot distribution, panels/page, key-beat emphasis, balloon words, and transition pattern; no raw novel text leaves the machine. | Existing Q1b branch, director/plan modules; CPU, 3–5 days. Hypothesis: improves the 24% staging/invented-panel defect (RES), but it copies choices, not reasons. | Q1 lettering metrics; held-out chapters fixed before retrieval. |
| Q2 | FLUX.2 klein 4B probe: fixed 8 two-shot + 8 establishing prompts, Q4 GGUF, 1–3 references; peak <=7.5 GiB, no offload, >=4/8 two-shots with two distinct named characters. Then compare 14 sentinels only if it clears. | Existing engine registry/feasibility path; 0.5–3 GPU h. Expected high information value: Z-Image measured 0/8 on both hard classes (R2, AR A5), but klein quality remains a hypothesis. | Before Q3/Q7 GPU work. |
| Q3 | Epoch-grounded age/outfit path: `state_of` supplies only epoch-supported facts; unknown remains unknown. Gate with denominators on RI ch1–3 and LotM ch1–3, plus no regression on 14 sentinel setting checks; report unresolved cases separately. | Fix packaged persona/build + hop 10 and cast joins; CPU plus one short render, 3–5 days. Hypothesis: attacks the largest 27% same-face/age/outfit defect (RES), more directly than reader tuning. | Q0 labels; Q2 informs whether to render. |
| Q4 | Graph-grounded invention/continuity evaluation: per chapter count unsupported name, gender, kinship, rank, place, and identity changes; compare local and frontier on RI ch1–6 where available. Facts must be supported by accepted graph evidence or marked unknown; no teacher agreement score. Gate is a reported effect with CIs, not “win” by fewer panels. | Extend deterministic evaluator and existing sheets; CPU, 1 week. Expected effect is measurement rather than assumed quality; basis: frontier’s observed invented gender/family/rank facts (AR A2/A9) and local’s intended graph advantage. | Q0 and Q3; frozen fact schema. |
| Q5 | Frontier+harness arm: give ChatGPT the graph/state pack and compare to raw ChatGPT on invention and identity consistency; this is measurement only, not runtime. Gate: fewer unsupported facts and no loss on a pre-sealed 30-pair/2-judge sheet. | Existing pack/driver; no GPU, 3–5 days plus daily image-cap risk. Effect isolates graph value from 8B reasoning; hypothesis until run. | Q4 schema; explicit owner approval for any external text. |
| Q6 | Non-model continuity guard: flag only changes explainable from the epoch table and accepted `state_of`; measure precision/recall on fixed human-checked rows, not its own flags. Do not claim image verification. | `state_of`/storyboard validator modules; CPU, 2–3 days. Expected prevention of detectable age/outfit contradictions; effect uncertain because extraction and guard errors are correlated (AR A7–A8). | Q0, Q3; no image judge required. |
| Q7 | Merge P1/V7 only after same-plan, same-seed, saved-plan comparison on RI and LotM, >=30 pairs, two judges, sealed key. Delete nothing unless the loser is lower on blind mean and deterministic gates; otherwise port only per-defect winners. | IPMP merge modules plus plan dump/replay; CPU + 1–2 GPU days. Basis: P1 2.47 vs V7 2.27 (RES), while sentinel gates are partly self-judges (AR A6/A7). | Q1–Q6; Q2 determines renderer branch. |
| Q8 | Fine-tune only if Q0 passes and Q3/Q4 show a reader bottleneck. Train the actually served model, <=1,536 tokens, with human-checked held-out novel rows; reject RI ch21–35 agreement as accuracy. Gate: >=5-point gain over untuned on held-out rows with CI excluding zero and no cross-novel regression. | Existing LoRA trainer; 8 GB, estimated 8–20 GPU h (hypothesis; feasibility says 1,024–1,536 is credible, 4,096 is not: AR A1). No director fine-tune. | Q0, held-out labels, Q3/Q4; last. |
| Q9 | Audio bake-off after visual floor: 30-line blind Chatterbox Turbo vs CosyVoice3, per-character/epoch voices, narrator baseline; deterministic loudness/clip checks plus owner blind listen. | Existing voice QA/compositor; CPU plus <=2 GPU h, 2–3 days. Effect is unmeasured; audio has never had a blind test (README). | Q1 floor and owner time; after visual showcase. |

### Three highest-leverage additions

1. **Graph-grounded fact checker** over both local and ChatGPT-style panels: deterministic supported/unsupported/unknown facts, identity continuity, and evidence IDs. It targets the frontier’s observed hallucinations and makes the graph’s contribution measurable (Q4).
2. **Retrieval-based director** with held-out plan-distribution gates (Q1b). It is the cheapest attack on the documented 24% staging loss and avoids unsupported director fine-tuning.
3. **Renderer branch decision plus hybrid product seam**: run klein first; keep graph/state local and make image generation pluggable (local default, optional approved external measurement/provider). This turns a renderer ceiling into a product choice rather than silently deleting the better-scoring path (AR A5/A7; IPMP).

## RED — ten failure modes

| Attack | Detection test | Mitigation |
|---|---|---|
| 1. Metric gaming by dropping crowds/beats | Compare beat-set, subject count, shot mix, and panel count before/after; audit removed panels | Require coverage and narrative-equivalence gates; report omissions. |
| 2. Dev/test leakage | Hash prompt exemplars, style leads, plans, and chapter IDs; prefix-causal replay; held-out novel | Keep Q8 test human-checked and cross-novel; fail on any future-dependent output. |
| 3. Circular teacher labels | Q0 sample against independent checks; separate teacher agreement from truth | Train only on passed labels; never call `machine_candidate` gold. |
| 4. Circular self-judge | Run gates on artifacts independent of the engine; compare to two judges and deterministic counters | Do not use V7’s own staging/setting judge as sole merge gate. |
| 5. 8 GB/resource failure | Record peak device VRAM, offload flags, wall time, retries, and concurrent processes for every run | One GPU job; hard stop at 7.5/8.188 GiB; cap attempts and budget. |
| 6. Renderer ceiling disguised as planning gain | Fixed hard-shot probe and identity/crowd rubric; compare two-shot success, not extra-face flags alone | Q2 before Q3/Q7; static capability table if klein fails. |
| 7. Evaluation noise/blinding leak | >=30 pairs, two judges, random side, sealed machine key, sign test/CIs; discard leaked pairs | Replace 12-pair binary gates; save plans and reproducible pair IDs. |
| 8. Hidden cost/image-cap/owner time | Log GPU-hours, retries, external prompts, wall time, and owner minutes; stop when budget is exceeded | One-hour owner budget; no new frontier batches unless explicitly approved. |
| 9. Genre/novel overfit | Repeat decisive gates on RI and LotM; reserve ORV as later check; forbid novel-specific production constants | Hand-written RI lead is control only, never product default. |
| 10. Scope creep/unsupported claims | Every item has a named artifact, gate, and claim boundary; review against README/RES after each result | Cut director training, continuity image verifier, and P1/V7 deletion until measured. |

## RESOLUTION — ordered plan (owner budget ~60 min; GPU budget ~20 h)

1. Freeze schemas, seeds, plan dumps, privacy checks, and report provenance (owner 5 min; 0 GPU). Go only if no forbidden path/provider is touched.
2. Run Q0 teacher audit (20 min; 0 GPU). Go to Q8 only if both label thresholds pass; otherwise cut fine-tune.
3. Implement/run Q1 lettering (owner 10 min; 0–1 GPU). Go if all deterministic page gates pass.
4. Run Q2 klein probe (owner 10 min; 1–3 GPU h). Go to multi-reference branch only if the two-shot gate passes; else use static table.
5. Fix Q3 epoch/appearance plumbing (owner 10 min; 1–3 GPU h). Go if both-novel labels pass with no sentinel regression.
6. Run Q4 fact/identity scoreboard (owner 5 min; 0 GPU). Go if counts/CIs are reproducible; do not require local visual parity.
7. Run Q1b retrieval director (0 owner min; 0 GPU). Go if >=4/5 held-out plan metrics improve without beat loss.
8. Run Q5 frontier+harness measurement (owner 5 min plus explicit approval; 0 GPU). Go if graph pack reduces unsupported facts; otherwise keep graph local-only.
9. Run Q6 guard only if Q4 exposes actionable contradictions (0 owner min; 0 GPU). Go if precision is useful on independent rows; otherwise cut.
10. Run Q7 merge comparison (owner 10 min; 4–8 GPU h). Go only for same-plan, two-judge superiority; otherwise retain P1/V7 pieces separately.
11. Run Q8 fine-tune only after Q0/Q3/Q4 (0 owner min; 8–20 GPU h). Go only on held-out human-checked improvement; otherwise publish as negative.
12. Run Q9 audio only after a showable visual floor (owner 10 min; <=2 GPU h). Go on loudness checks and owner preference; otherwise defer.

Cut now: director fine-tuning, 12-pair single-judge gates, automatic face verifier claims, blind RI ch21–35 “accuracy,” and delete-the-loser refactors before Q7. RED/BLUE still disagree on whether klein will materially improve manhwa quality and whether retrieval transfers beyond RI; Q2’s fixed 16-prompt probe and Q1b’s LotM held-out distribution test are the cheap experiments that settle them. The existing queue also prioritizes Q0, but BLUE makes Q1 deterministic lettering precede long model work; that ordering is the main process disagreement.
