# Adversarial review of the D85 plan and the work behind it (2026-12-12)

Role: red team. Method: read the artifacts named in the brief, re-derive a few numbers from the saved files (no experiment was re-run, no code or data was changed), and try to break each claim. Everything below cites a file; an inference that is mine, not the repo's, is marked "inference". I could not verify image-model quality claims beyond what the repo notes say (my knowledge of FLUX.2 klein and similar models is secondhand), so those are marked as unverified.

Short version: the plan bets months on the stage that is not the measured bottleneck, grades itself against the teacher it trains on, and merges the lower-scoring of two renderers into the product while deleting the higher-scoring one. The three failed trials are mostly noise plus a confounded baseline, so they neither support nor refute their hypotheses. What the owner can show in two weeks is not on the plan.

---

## A. The eight strongest objections

### A1. The main bet attacks a stage that is not the bottleneck (README status table, `RI/SUMMARY.md`)

- The project's own attribution (`data/eval/adaptation_analysis/RI/SUMMARY.md`, "Local defects ranked by share") puts the local loss at: same face / wrong age / outfit 27% (persona + renderer), wrong setting 24% (world + compiler), static staging and invented panels 24% (director), verbatim text dump / clipped balloons 21% (lettering). Reader/speaker errors are not on the list. Its closing line: "The main losses are upstream of image generation" and none of the four is a reader-speaker problem.
- The reader is already near ceiling on the task a speaker fine-tune would improve: `data/eval/reader/bakeoff-gemma2-9b.json` has RI ch1-5 speakers 81/84 (96.4%). Even the headline is 84 lines on 5 chapters, so the 95% interval is roughly 90-99%. There is at most about 3 points to gain, and the reference it is scored against is model-drafted (README: "regression numbers only").
- The one reader weakness that matters is appearance: the same file shows RI appearance 1/11 and LotM 0/8 over the listed chapters. But the ChatGPT-draft gold for RI ch1-35 holds only 103 `appearance` claims, 29 `location`, 22 `time`, 34 `staging`, 33 `lighting` (counted from `data/gold/ri_studio/reverend-insanity-candidates.owner_gpt62.jsonl`, 12,558 rows). A QLoRA on about 100 appearance rows across 35 chapters, with dev = ch1-20 (fewer still), is a prompt-memorisation job, not a generalising fine-tune.
- How it fails: the fine-tune lands, speakers go 96.4 -> 97.5 against the drafts, nothing visible changes in a comic page, and three weeks are gone.
- The owner-facing wrapper "then the director" is worse: `data/eval/rnd2/candidate_feasibility.json` (QLoRA_qwen3_8b) says max trainable sequence is 1,024-1,536 tokens, 2,048 is a stretch, "4,096 is not credible on 8 GB", and "whole-chapter prompts do not [fit]". The production reader and director run at `num_ctx` 4096 with 2,600-char windows (`INTERSTAGE_LOSS_AUDIT.md` row 15) and a 9B model (`gemma2:9b`), while the feasibility probe is for `qwen3:8b`. So the trained model, the training length, the serving quant (train NF4, serve Q4_K_M, "small train/serve mismatch to measure") and the served context all differ. A director that needs whole-scene plus world knowledge cannot be trained at 1.5k tokens.

### A2. Distilling from unreviewed ChatGPT drafts and scoring against them is circular (D85, PROVENANCE.md, HANDOFF)

- The training labels are `machine_candidate` rows (`data/gold/frontier_gpt/PROVENANCE.md`: "NOT gold and NOT truth"). The frozen test, RI ch21-35, is "frontier-agreement only" (`RND2_PROGRESS.md`, split discipline) drawn from the same generator. So the headline metric is "how well does the student imitate the teacher". A student can only look better by copying teacher errors, and it can never exceed the teacher by this metric.
- Human verification so far: in `data/gold/ri_studio/`, `reverend-insanity-mentions.jsonl` has 3 human rows, `-claims.jsonl` 1, `-characters.jsonl` 1; events, offices, cannot-link and probes have 0. Against 12,558 machine candidates. The "owner-verified subset" in D85 is 5 rows. It cannot anchor anything. The owner has also asked not to be handed annotation work (memory: "No human-eval requests"), so this will not grow by itself.
- The teacher is demonstrably unreliable on exactly this novel: the blind study records ChatGPT's visual adaptation inventing a gender swap (Bai Ning Bing female), a clan name, rank, "300 years", living parents, a plotted scene (`RI/SUMMARY.md`, "Where the frontier is worse"). The same model drafted the text annotations; its text error rate was never measured against a human.
- The local verification of each batch checks that the evidence span exists in the DB ("every evidence span matched the DB", PROVENANCE.md). That proves the quote is real, not that the claim about the quote is true. A hallucinated speaker attached to a real quote passes.
- The prompt that produced the gold "is a reconstruction, the owner's original message is not kept". So the labelling procedure is not reproducible.
- Contamination risk on the "frozen" test (inference): the gold set was imported as one RI ch1-35 zip, and the reader/ablation work (`data/eval/reader/*.json`, `v13-no-second-chance.json`) has been tuned for months on RI chapters; nothing in the repo shows ch21-35 text was kept out of prompts, few-shot examples, or style-lead induction (`world_setting_ri.json`).
- How it fails: the student scores 95% agreement on ch21-35, the owner looks at pages, nothing improved, and there is no way to tell whether agreement means correct.

### A3. Single-novel overfit and a baseline that is already hand-written for the test novel

- `style_lock.resolve_style_anchor` special-cases `reverend-insanity` and uses a hand-written `WORLD_STYLE_LEAD` plus hand-written `WORLD_CHARACTER_SPECS` (HANDOFF section 20, RND2_PROGRESS T1 row). That violates the standing rule "never hand-code one novel's conventions" (memory: induce patterns per novel; D84 keeps "no novel-specific rules"). The V7 numbers (staging 11/14, setting 12/14, `VERSIONS.md` v73) are therefore RI-tuned numbers.
- The T1 trial confirmed the cost of removing it: the induced lead (`tech_level: early_industrial_steam`) put iron chimneys and green armour on elders. So the genre-neutral path is currently worse than the hand-tuned path, and the merge plan (`IMAGE_PIPELINE_MERGE_PLAN.md`, Risk "High") admits "the induced lead is untested on the third genre".
- Everything visual is RI ch1-3 (blind study) or RI ch1 (T1, T2). LotM and ORV reached ch1-3 extraction only (`e2e_baseline_20261211`, "render skipped by owner"). The frontier baseline on the other novels is partial (LotM 5 of 8 attempted chapters complete, ORV 2 of 6, RI 3 of 6; RESULTS "Frontier Baseline"). So "ChatGPT-level on web novels" has one data point: three chapters of one xianxia.
- How it fails: a fine-tuned reader and director that win on RI ch21-35 (same translation voice, same names, same teacher) and fall apart on LotM or ORV, discovered only at the end. The repo has already seen this pattern: CHIMERA showed proxy gains "do not transfer reliably" (RESULTS "What Failed").

### A4. An 8B (or 9B) fine-tuned on about 20 chapters of one book is unlikely to generalise beyond the task format

- The honest caveat is already in README: observer QA 0.44 vs 0.45 passage-only (CharToM, n=100), coreference LEA 45.14 vs raw f-coref 57.84 (p=0.001), R2 AUC 0.650 vs 0.763. Three attempts at "persistent state helps an 8B" on real text, three non-wins (the one real win, spoiler-safe `state_of`, is a filter, not reasoning: leaks 31.57% -> 2.16%).
- WP13 (GBDT, cross-encoder, collective inference) and R2 were all "learned or smarter than the baseline" ideas and all failed their gates. Of the learned or model-side bets with a pre-registered or frozen gate this month (R2 H-pred, T1, T2, GBDT scorer, cross-encoder, collective inference), none cleared it. A prior of "this fine-tune will clear its gate" should start low.
- The R1 gates in `RND2_PROGRESS.md` for speaker/mention/identity/scorer are written but have no log rows; none of the trained components has a single result. D85 promotes the fine-tune to "main bet" before any trained-component evidence exists.
- Narrow task, narrow data: with about 740 speaker rows (533 utterance_attribution + 210 speech_attribution in RI gold) the student can learn RI's quotation style. Generalisation would have to be shown on a held-out novel, which is exactly what the plan does not include (test = RI ch21-35).

### A5. The renderer ceiling may make every upstream improvement moot, and it has not been probed

- Measured: Z-Image two-shots 0/8 and establishing shots 0/8, close-up / medium / over-the-shoulder 7-8/8 (RND2_PROGRESS R3a baseline; HANDOFF "Lesson: renderer ceiling"). The gate for the shot planner is to lift that to >= 3/8 on hard scenes. 3/8 is still a failure rate of 62% on the shots the frontier draws routinely (`RI/SUMMARY.md`: ch1 stand-off, crowd flinch, treasure/map montage).
- No automatic identity judge works on the art style: "CCIP rates the owner-flagged G06/G50/G61 0.96-0.98 same ... OpenCV SFace is no better" (HANDOFF resume block). So the biggest defect (27%, same face) cannot be measured automatically, and every identity gate falls back to one judge on 12 pairs (A6).
- The remaining untried lever is the image model itself. The repo's own feasibility note lists FLUX.2 klein 4B GGUF as "CONDITIONAL GO (probe)": Q4_K_M 2.60 GB, up to 3 references, Apache-2.0, and `diffusers 0.39` already installed (`candidate_feasibility.json`). It is waiting on "one VRAM probe on GPU when the render is done". That probe is a few hours at most and it could invalidate or confirm the whole premise that prompts and planning, not the model, are the problem. The plan spends its GPU time on 5,000-second T-trials instead. I could not verify klein's quality for manhwa two-shots; the point is that nobody has looked.
- How it fails: planning, guard and fine-tune all improve, the renderer still cannot draw two characters who look different, and the shot planner "fixes" it by cutting to single close-ups. That lowers the two-shot and subtext score (frontier wins on subtext 3.7 vs 2.0 by framing two faces, `RI/SUMMARY.md`) in exchange for lower flag counts. T1 already showed this: extra_faces went 22/40 -> 4/40 by removing crowds, and the viewer preferred the baseline.

### A6. The judge problem: one judge, leaked keys, a gate that passes by chance, a confounded baseline

- One judge for everything: the blind study (one Claude pass; "I inferred the mapping before opening the key and it was correct", `RI/SUMMARY.md`, "Honest limits"), T1 and T2 (one judge, a second agy judging of the same sheets exists for T2 only). Claude judging ChatGPT output has no self-preference advantage, but the judge is also the author of the comprehension key it grades against, and the same agent family builds and reviews the fixes.
- T2 states that "the pair 0 key row was glimpsed before judging" (`t2_identity_datapath.json`). The blinding already leaked on the one trial that failed narrowly.
- The preference gate (>= 8 of 12) is a bad test in both directions. Under no effect, P(X >= 8 of 12) = 0.194 (binomial, computed from the formula; ties make it worse). A variant that really wins 70% of the time passes it only 72% of the time. So the bar both lets noise through one time in five and rejects true improvements one time in four. The trials were designed as binary stop/go on this one number.
- What the data actually say are not "T1 and T2 failed on 12-pair preferences while flags improved" as one story:
  - T1 attempt 2: 0 variant vs 8 baseline, 4 ties. A two-sided sign test on 8 non-tie pairs gives p = 0.0078. The variant is credibly worse. T1 is a real negative.
  - T1 attempt 1: 3 vs 8, p about 0.23. Direction negative, not significant.
  - T2: 4 vs 6 with 2 ties (agy re-judge: 6 vs 6 with 0 ties). It is indistinguishable from no change. T2 is "no evidence either way", not "failed".
- The T2 baseline is confounded. T2 claims "same planner (`ministral-3:8b`, temperature 0.1, seed 0)" but T1 recorded "0/40 captions equal across two runs on the same inputs" and `v75` did not save `prompts.jsonl`. So T2 compares two different plans, not "fix on/off". Setting FAIL 2 -> 4 of 40 and prop 5 -> 2 are differences of 2-3 panels, well inside planner variance. The cast-cue baseline is "not measurable".
- The flag metrics are shaky. T1's own note: the 22 -> 4 extra_faces drop "measures fewer crowds, not better identity; the frozen metric also flags legitimate crowds". The gate's `extra_faces <= 14/40` is a number chosen before this was known, then missed in T2 (20/40) by a metric that cannot distinguish a good crowd from a bad duplicate. The T1 beat-coverage criterion "fails" on a numbering artefact (author's words), which the doc still records as a failure.
- Blind-study score weighting: the frontier has the highest severity-weighted defect score (65 vs 57 and 63) and also the highest mean (3.87). Craft/aesthetics alone is frontier 5.0 vs 3.0 / 2.0. Removing craft, the means are about 3.73 / 2.41 / 2.30 (my arithmetic from the table), so the gap is real and not just gloss, but the defect column and the quality column rank the systems in opposite orders and no one reconciled that. Comprehension-probe accuracy (24 / 26 / 24 of 30) is called out as "not a discriminator", so the one understanding metric that is not a judge's opinion was discarded.
- How it fails: a "win" on a 12-pair sheet is a coin flip with one in five odds of passing, then it is merged and deleted-around ("on an architectural shift the old version is deleted in the same change", D85).

### A7. The gates measure the wrong object, and some gates are attached to the engine's own judge

- The merge plan's golden check is "accept only if >= V7 (11/14 staging, 12/14 setting)" on the 14 sentinels. Those two numbers come from the same CLIP zero-shot staging and setting gates that are part of the V7 engine (`IMAGE_PIPELINE_MERGE_PLAN.md`, row "Staging gate and setting gate"; V7 re-rolls until the gate passes). Optimising an engine against its own gate and then using the gate as the acceptance test is circular. The owner's 2026-12-06 spot-check says "model labels too lenient" and images "mostly unusable" (memory), i.e. the gate has already disagreed with the human once.
- The only blind comparison of the two paths contradicts the premise of the merge. `RI/SUMMARY.md`: P1 (shipped CLI) 2.47, V7 (research harness) 2.27. V7 is worse on visual continuity (1.3 vs 2.0) and adaptation choices (1.7 vs 2.0). Step 7 of the merge plan deletes P1's drawing code and ships V7's pieces, i.e. it replaces the higher-scoring path with the lower-scoring one on the only blind measurement that exists, on the strength of an older hand-tuned sentinel metric and the owner's December comment "P1 is trash". The merge is also a refactor of 16.2k + 17.5k lines (merge plan "Problem"), with the staging check as its only quality acceptance. It cannot move the 3.87 vs 2.4 gap by itself because its own acceptance bar is "equals V7".
- The inter-stage loss audit fixed code the merge plan then deletes: `render/compiler.py`, `render/panels.py`, `render/staging.py`, `render/direction.py` (`8d15d8a9` stat) are P1 files; the merge plan's step 7 retires `compiler.py`, `staging.py`, `panels.py` prompt assembly. Effort and tests spent on code that is on the delete list.
- The continuity guard has no measurable target: it checks the plan against `state_of`, but "wrong face / wrong outfit" happens after the plan, in image space, where no verifier exists (CCIP and SFace fail on this art). It also inherits the 8B extraction error: CharToM 0.44 = no better than the passage. The guard and the plan read the same extracted facts, so their errors are correlated; a guard that agrees with the planner because both read the same wrong fact flags nothing.

### A8. The continuity guard may only flag what ChatGPT also gets right, and the template for it already shows the failure mode

- The reference design (`~/Desktop/StoryTrace/docs/ARCHITECTURE.md` section 6) records that a general "location changed" rule "was tried and reverted after tanking detection precision (1.000 -> 0.111 on a real eval run, since ordinary scene-to-scene movement looks identical to an unexplained jump at the SQL level)". It ships only "structurally safe patterns" (possession lost -> held, injury injured -> healed, city change) and then needs an LLM investigation agent (up to 6-8 tool calls) to adjudicate each candidate. StoryTrace's recall figure, 78.08% of 989 gold items (V2 spec), is about candidate generation on its own benchmark (screenplays and a corpus); nothing there shows it transfers to serial web-novel panels. In EchoTales' own repo, attribute and relation change detection is the exact thing R2 H-pred tried and lost on: wrong-link AUC 0.650 vs shipped-scorer confidence 0.763; "only 11 flagged links changed; fixed 5 / broken 3 per 335 flagged".
- What the guard would catch: clothing / injury / possession discontinuities in the plan that the text states. What the frontier already handles (`RI/SUMMARY.md`: frontier visual continuity 4.0, leads stay distinct, outfit colour coding). What the frontier gets wrong, invented plot facts, is a different check ("graph-grounded invention check", target 5 in the same summary) and is not what the guard is specified to do. If the guard is evaluated on ChatGPT-drafted truth, then the flags it raises are scored against the same drafts, which are blind to the errors the draft model shares with the extraction (inference).
- Cost-benefit: the guard is another layer on an extraction stack with 5 human-verified rows and no measured recall on appearance. It is most likely to be built, pass its unit tests, and have no effect on the blind score.

### A9. "Frontier quality, local only" as a claim, and the honest narrower claim

- Evidence against the broad claim in the repo itself: frontier 3.87 vs local 2.3-2.5 on the single measured study; five of six task groups in the unified scoreboard have a frontier cell of "not_run" (`RESULTS_2026-12.md`: coref, CharToM, OpenToM, spoiler, R2). So the scoreboard "local raw / local + harness / frontier" has exactly one populated frontier cell. A claim of parity or of a gap cannot be made on the other five.
- ChatGPT frontier output was produced interactively, rate-limited, "10/20 chapters complete (121 imgs)", with 32 prompts and 24 retries on gold import; there is no per-chapter wall time or cost column that could be compared to the local 15,929 s for three chapters (V7) or 8,580 s (P1). A comparison that excludes the human's time and ChatGPT's Plus subscription cost is not a cost claim.
- The defensible claims that the repo evidence does support:
  1. Spoiler-safe state reduces name leaks 31.57% -> 2.16% (n=1080/740) and 4/48 -> 1/48 on human gold. A real, narrow, measured property that a frontier chat does not have by construction.
  2. Cross-chapter fidelity and consistency: ChatGPT drafts each chapter in a fresh chat and, in the one study, invented plot facts and swapped a character's gender (`RI/SUMMARY.md`). The graph exists to prevent exactly that, but it has never been scored on it (all scored dimensions are single-chapter, ch1-3).
  3. Local, private, no per-use cost, with measured wall time and VRAM per stage.
- The honest narrower claim to state in the README and paper: "On 8 GB, locally, EchoTales produces comic pages 1.4 points below a frontier chat on a 5-point blind scale (one judge, 3 chapters), at about 0.8-1.5 GPU-hours per chapter; its advantage, to be demonstrated, is faithfulness and cross-chapter consistency, not visual craft."

### A10. Opportunity cost: the loop is slow, the budget is thin, and the owner has no showable result

- Time per GPU trial: T1 attempt 1 5,240 s, T1 attempt 2 4,599 s, T2 5,050 s: 14,889 s, about 4.1 GPU-hours for three results that moved nothing; each yields one 12-pair signal. The blind-study renders were 8,580 s (P1, 3 chapters) and 15,929 s (V7, 3 chapters). At 0.8 (P1) to 1.5 (V7) GPU-hours per chapter (8,580 s and 15,929 s for 3 chapters), the stated 199-chapter target is roughly 160-300 GPU-hours per full render, before any retry. At about 2 trials a day this is not a research loop, and the plan has no cheaper proxy.
- The agy quota is out until about 2026-12-15 (HANDOFF) and Claude subagents are the stated implementers for "important work" (memory: model routing, laptop load limits, usage endgame: scope was already cut once to a single RI chapter). D85 adds a QLoRA program (16 GB base download, training probe, GGUF LoRA conversion, an ollama ADAPTER path), a continuity guard, a shot planner, and a two-pipeline merge. That is four large work items on a thin quota, none with a demo at the end of it.
- Months in, the product answer to "what can I show" is a table of failures. The plan's first visible output (merged CLI at V7 parity) will look the same to the owner as today.

---

## B. Alternatives the plan under-weights, ranked by expected payoff per unit of effort

Scores are my judgement, not measurements. Effort in agent-days of work and GPU-hours.

| Rank | Alternative | Payoff | Effort | Why / what it does to the objections |
|---|---|---|---|---|
| 1 | **Fix lettering and composition: condense captions, one speaker line per balloon, no clipped balloons, no empty last page** | Removes 21% of weighted defects (rank 4) and the probe-inflating text dump. Directly visible on every page | Low, CPU, deterministic metrics (words per balloon, clipped-balloon count, text coverage), no judge needed | Frontier boxes are 8-12 words (`RI/SUMMARY.md`); source sentences are placed 79 of 79 verbatim (v6 notes). Pure code and a short condensation prompt; layout and balloons code is already "kept as is". The one defect class with a metric that cannot be gamed by a judge |
| 2 | **Run the FLUX.2 klein 4B GGUF probe now** (Q4_K_M, 1024px, 1-3 references; abandon above 7.5 GB or if it needs CPU offload) | Tells you whether the "renderer ceiling" is the model. If two characters with references work, upstream work is un-blocked; if not, you know the ceiling and stop building around it | One GPU session of 1-3 hours; `diffusers` and the GGUF recipe are already in `candidate_feasibility.json` | The cheapest experiment in the repo that can change the plan. Unverified: actual quality on manga/webtoon style and character fidelity |
| 3 | **Change the evaluation target to the one ChatGPT structurally cannot do: cross-chapter fidelity** (RI ch1-6: identity and outfit by chapter, invented-fact count against the graph, spoiler-safety) | Turns the repo's real strength into the headline; avoids losing a craft contest | Low-medium: the graph, `state_of`, and 3 chapters of ChatGPT output already exist; extend the existing defect list with a graph-checkable "invented fact" column | The frontier invented a gender, a clan, a rank and parents in 3 chapters (`RI/SUMMARY.md`); the deterministic part of that check needs no judge (name/gender/relationship facts versus the gold-supported graph). The only scoring plan where "local beats frontier" is plausible and measurable |
| 4 | **Frontier + harness arm (R3c "frontier + harness")**: feed `state_of`, character bible and outfit-by-epoch to ChatGPT chat and score invention and consistency vs ChatGPT raw | If it works, the contribution holds without any claim about 8B reasoning; the owner has the pack builders (`CHATGPT_BRIEF.md`, `arch_factorial` packs) and the browser driver | Low-medium; no GPU; per-chapter wall time of an interactive chat | Directly tests whether the graph adds value on top of a strong generator. It breaks "local only" only as a measurement arm (D84 says frontier is a measured opponent, never runtime). A product decision on a "bring your own ChatGPT" mode is the owner's call (also governance: automating a consumer ChatGPT UI through Chrome CDP is fragile and may violate its terms of use; I have not checked them) |
| 5 | **One chapter at 90%: a hero RI ch1, owner-curated best-of-N through the existing candidates/redraw path** (HANDOFF "single-panel redraw and candidates (4.179)") | A showable, honest "this is what the stack produces when a human picks" within days; also yields owner preference labels for free | Low-medium; GPU for N candidates per panel; owner time is a vote per panel, not annotation | Matches the owner's own bar (blind sheet, one chapter) and reduces dependence on automatic judges, which do not exist for faces. It is a demo, not a method, so label it as such |
| 6 | **Per-character LoRA / identity pool** (fy_present dataset is 7 mixed images; `identity-pool` branch) | Addresses defect #1 (27%) directly if an identity can be locked | Medium-high: it needs the very consistent images it is meant to produce; no automatic same-face verifier exists | Worth doing only after #2: a multi-reference model may remove the need. Bootstrapping problem and an unmeasurable gate |
| 7 | **Fix hop 10 (age_band "adult" written for every persona body) and appearance by epoch in the packaged path** | Likely cuts "wrong age / wrong outfit" and the "mature faces for all" lead | Low-medium, but it needs the design decision the audit left open | It is the audit's top open HIGH and the root of defect #1. A data-path fix beats a fine-tune as a first move; verify with a blind sheet and per-panel age labels |
| 8 | **Reader fine-tune (the current main bet)** | Max about 3 points of speaker accuracy; appearance gain unknown | High (16 GB download, training probe, adapter serving) | Last of the list on payoff per effort. Keep only as a research arm after #1-#7, with a held-out novel in the test |

Two more worth a sentence each:
- Hybrid: keep the graph, state and continuity locally and make the image engine pluggable (local default, optional frontier). The code boundary already exists (`render_image_model`, `ECHOTALES_IMAGE_PROVIDER` override). It needs an owner decision because D71 removed hosted providers and a test (`test_no_api_clients.py`) fails if one returns.
- A different target the owner can win: not "match ChatGPT's picture" but "never contradict the book, and keep the same character the same across 20 chapters" (rank 3). This is where a persistent state should beat a chat window.

---

## C. Evaluation of the agy work, judged from commits and artifacts only

### C1. Inter-stage loss audit and fixes (`8d15d8a9`, `3cd97afa`, `03205e2d`, `74598990`; `docs/results/INTERSTAGE_LOSS_AUDIT.md`)

Solid:
- Several defects are real, specific and mechanical: `typical_attire` key vs `attire` (the DB rows exist under `typical_attire`, row 6); `except Exception: continue` dropping whole reader windows (row 7); `_context_for` jumping to the first occurrence of a mention (row 8); `CharacterBibleEntry.canonical_name` AttributeError (row 3). Each cites file and line and a reproducing artifact.
- The review pass reverted one false positive (Row 1: CLIP-77 overflow, `03205e2d`), which is good practice and shows the audit is not rubber-stamped.
- Shared helper `core/loss_audit.py` (164 lines) and 21 files touched with tests (`test_loss_audit.py`, 492-line `test_interstage_losses.py`).

Unverified:
- No fix has a before/after on any quality metric: nothing re-rendered, no sheet, no LEA rerun. The doc says "Full suite was intentionally not run per task constraints"; the later 124-test claim covers 12 chosen suites. The README's "7 fixed" is therefore "code changed and unit-tested", not "defect reduced".
- `resolve/runner.py` (48 changed lines, `_context_for` now uses block offsets) changes entity-resolution inputs on the core text path whose frozen results are quoted in RESULTS (LEA 45.14, wrong merges). Whether the frozen numbers or the P&P / LitBank runs still reproduce was not checked. "Production default (unchanged behavior)" is true of the telemetry, not of fixes 3, 6, 7, 8.
- Row 1 was a false positive, severity "HIGH", committed first and reverted later; the "9 HIGH" count is the agent's own labelling, not measured impact.
- Fixes landed mostly in P1 modules scheduled for deletion (A7).
- 8 hops "await design decisions" including the one that matches the top defect (row 10: `age_band="adult"` on every persona, "newborn/child reincarnations" included).

Possible loopholes:
- Tests built around constructed fixtures and the stub engine can pass without touching real data; `strict_loss_checks` (`MustKeepFieldDroppedError`) exists but nothing enables it in CI (`.github/workflows/ci.yml` runs plain pytest); CI "has never run on GitHub" (CLAUDE.md).
- Telemetry logs at WARNING, and `_fold_target` was lowered to DEBUG after spam; a log that nobody reads is not a guard.
- The Missed Hops list in the doc itself admits four unflagged sites in `scripts/ceiling` and the frontier driver.

### C2. Results builder and report (`548a229e`; `scripts/eval/build_results.py`, 1,613 lines; `docs/results/RESULTS_2026-12.md`)

Solid:
- It reads real artifacts (`scoreboard.json` 1,109 lines), is rerunnable on CPU, and has a test file (`test_build_results.py`, 227 lines). The negative results are stated plainly.

Unverified or wrong:
- The committed report is stale and contradicts HANDOFF and README. It says "T1 retry: `running_or_incomplete_no_summary`" and lists "Finish & score T1 retry" as next step 1, while T1 was rejected in commit `902abf76`, which came after the builder commit. The retry summary file now exists in `data/eval/rnd2/t1/`, so a rerun fixes it, but the committed file is what the README points to as "built by `build_results.py`".
- The header claims "Every number below is read from saved evaluation artifacts". The "What Worked / What Failed" and "Text Side" prose is hard-coded in `render_markdown` (numbers literally typed around lines 1502-1522) and an HTML KPI tile is a literal string (line 1309). A changed artifact will not change that text. That is a documentation-from-code loophole.
- The scoreboard's "Quality" column mixes units (a 0-5 judge mean, LEA F1, accuracy, AUC) and its Frontier cells are "not_run" for five of six task groups; the cost column compares "$0 (local)" with "subscription (not per-call)", and wall time is blank for the frontier. A scoreboard whose comparison column is empty is a ledger of local results, not a scoreboard.
- 1.6k lines to produce one table is a maintenance liability on a project that is trying to delete code.

### C3. Frontier gold driver and Studio import (`89673a15`, `e2bef2a6`, `ffbcbbe7`, `2995fcc0`; `scripts/eval/frontier_gold_driver.py`, `scripts/eval/frontier_chatgpt_driver.py`)

Solid:
- Good hygiene: zips are sha256-logged in `batches.jsonl`, the zip's own scripts are never executed, earlier rows must be unchanged, failed batches are kept in `zips/` with `FAILURES.md`, a second failure writes `HALTED.md`, status stays `machine_candidate`, `review_required: true`. Multi-novel Studio selector and supersede logic.

Unverified / loopholes:
- Quality of the labels is unmeasured: 12,558 RI machine rows vs 5 human rows (counted above). No sampled precision estimate exists, so "drafted references" have an unknown error rate. A 100-row random human audit would give a CI in an afternoon, and it has not been done.
- Evidence-span verification is existence, not correctness (A2).
- The label "`gpt-6.2`" is the model's self-report in chat; the prompt is a reconstruction.
- Reliability: RESULTS lists "32 prompts sent, 24 retries" for 5 batches, and the frontier visual driver reports 10/20 chapters complete, "rate-limited / stalled on ch4+ (RI/ORV) & ch6+ (LOTM)". Dependence on a consumer UI driven through Chrome CDP is a single point of failure for the gold that the main bet needs (and an account-terms question I have not checked).
- Governance: novel text is uploaded to an external service; D84 requires approval for that. PROVENANCE says it is the owner's own chat, so I assume approved, but the approval is not cited.
- The scripts live in `scripts/eval/` which is outside the CI testpaths (`pyproject.toml` testpaths are core and pipeline only), so their tests (`test_frontier_chatgpt_driver.py`, `test_build_results.py`) gate nothing.

### C4. Identity data-path fix (`4550b3ef`; `scripts/ceiling/test_identity_datapath.py`) and T2

Solid:
- The bugs are real and found by measurement: persona attributes are keyed by `persona.id` and were read by `self_entity.id`; planner labels like `Fang Yuan` were never resolved to cast ids (T1 smoke: 0/5 resolved, 0 persona rows reaching any prompt). After the fix 27/33 (81.8% strict) named panels carry their own cast block. That is a measured plumbing gain.

Unverified:
- No image-level effect is shown: preference 4 vs 6 vs 2 ties (agy: 6/6/0), setting FAIL 2 -> 4/40, extra_faces 22 -> 20/40. The baseline cast-cue figure does not exist because `v75` saved no `prompts.jsonl`, so "restores coverage" has no before.
- Open misses: `clan head` subjects unresolved in 4 panels; `fang_yuan` getting a Clan Head block in w04.
- The fix is in `scripts/ceiling` (not packaged, outside CI); the audit's row 10 equivalent in `persona/build.py` (the product path) is untouched.

Loopholes:
- The pre-registered gate had four criteria of which two (setting, extra_faces) are noise-dominated and one (cast-cue) has no baseline; the result was recorded as "FAILED all four" while two of them were never measurable before/after. Fair to record it as a gate failure, but the conclusion "renderer ceiling, not prompt wording, is the lesson" is a hypothesis these data cannot test: the planner varied between runs and the trial was a prompt-plumbing fix.

### C5. T1 (`171714a7` .. `902abf76`)

Solid:
- Pre-registration before the code, a stop rule (one retry, then reject) that was honoured, a corrected premise ("the bare prose, no style lead" belief was wrong; the harness already used the hand-written lead), the full numbers and resource logs saved, `prompts.jsonl` now persisted. This is the best process in the batch.

Unverified:
- "Rejected" rests on 12 pairs and one judge. T1 attempt 2 is a credible negative (0 vs 8, p about 0.008); attempt 1 (3 vs 8) is not significant on its own.
- The two attempts changed the token budget only; the diagnosed cause (crowd removal, anachronistic induced lead) was identified after attempt 2, so what was rejected is "short prompt with this induced lead", not "scene-state prompting".
- The extra_faces drop is the opposite of an improvement per the doc's own diagnosis. Leave it out of any "flags improved" claim.

---

## D. Recommended revised plan

Principles: (1) every item has a gate that does not depend on one judge or on the teacher; (2) the first deliverable is something the owner can look at in two weeks; (3) delete only what a blind measurement says is worse; (4) test on a held-out novel, not only RI.

### D1. Ordered work

1. **Pin the evidence the whole plan stands on (2 days, CPU, no owner time beyond one 20-minute review).**
   - Draw a random 100-row sample of the ChatGPT gold per layer (speaker, appearance, location, time) from RI ch1-20 and have the owner or a second independent source mark each correct/incorrect. This gives the teacher's precision with a CI.
   - Gate that cannot be gamed: report the CI; if teacher precision on speaker < 90% or appearance < 70%, the fine-tune is cancelled as designed (it would train on noise).
   - Re-run `build_results.py` so the committed report matches HANDOFF; remove the hard-coded prose (or label it as manual).
2. **Lettering and caption condensation (3-5 days, CPU + short prompt).**
   - Gate: on RI ch1-3 pages, median words per balloon <= 12, clipped-balloon count 0, no empty final page, the original text coverage of beats unchanged (graph-checkable). Deterministic counts, no judge.
   - Owner time: 10 minutes to look at 10 pages.
3. **FLUX.2 klein probe, one GPU session (0.5 day).**
   - Gate: peak VRAM <= 7.5 GB, no offload, plus a fixed set of 8 two-shot and 8 establishing prompts from the existing hard-shot list, scored by the same checklist used for Z-Image (0/8 each). Proceed to a 14-sentinel comparison only if >= 4/8 on two-shots with two distinct named characters and references. If klein fails, record "renderer ceiling confirmed" and stop trying to plan around it.
   - Owner time: 10 minutes on one contact sheet (A/B, randomised, key sealed by script not by the viewer).
4. **Fix hop 10 and the epoch age/outfit path in the packaged P1 render (3-5 days).**
   - Gate: per-panel labels, not preference: on RI ch1-3 and LotM ch1-3 (two genres), count panels where the character age band matches the text for that epoch (child vs adult Fang Yuan), verified against the graph's epoch table; no regression on the 14 sentinels' setting count. Report with the denominators.
5. **Cross-chapter fidelity evaluation (1 week, mostly CPU).**
   - Extend the blind study to RI ch1-6 for the local pages vs ChatGPT output where it exists; add a deterministic "invented-fact" column: name, gender, kinship, rank, place checked against the gold-supported graph. Add per-chapter identity consistency by per-character panel sets scored by two judges (different model families or the owner) on a 40-pair sample.
   - Gate: report invented-fact rate per chapter per system with counts; a win is local invented-fact rate lower than ChatGPT's on at least 5 of 6 chapters with the facts listed. If it is not, say so.
6. **Frontier + harness arm (3-5 days, no GPU).** Apply the existing pack to ChatGPT for RI ch1-3 and compare to ChatGPT raw on invented-fact and identity consistency.
   - Gate: invented-fact count lower with the pack, and no loss in the owner's blind preference on a 10-pair sheet. This tests whether the graph is useful at all, independent of the 8B.
7. **Merge decision, only after 3-6.** Run P1 and V7 blind on the same 3 chapters with two judges (the owner as one) and a held-out novel (LotM ch1-3); delete the loser, not the old one by default. If V7 does not beat P1 on the blind mean by >= 0.3, port only the individual pieces that show a per-defect gain (setting gate, outfit ledger).
8. **Fine-tune as a research arm, last and conditional.** Condition: item 1 passes. Scope: a speaker/appearance adapter for the model actually used (`gemma2:9b` if it is trainable at 8 GB, else the Qwen3-4B fallback from the feasibility note), seq <= 1,536. Test = a held-out novel's human-checked 100-row sample, not RI ch21-35 agreement. Gate: >= +5 points over the untuned model on that sample with CI excluding 0, and no loss on the other novel.

### D2. What to show the owner within 2 weeks

- Week 1 end: RI ch1 pages with condensed lettering (before/after sheet, same panels), plus the klein probe sheet (one A/B contact sheet). Five minutes to view each.
- Week 2 end: a RI ch1-3 invented-fact table (local vs ChatGPT vs ChatGPT + pack, with each flagged fact quoted) and a corrected-age/outfit sheet for the child/adult epochs.
- Owner time total: about 1 hour across two weeks (a 100-row check, two contact sheets, one preference sheet). No annotation project.

### D3. What I would cut or delete from the current plan

- Delete from the plan: "QLoRA fine-tune of the reader, then the director" as the main bet. Move it to a conditional research arm (item 8). Delete "then the director" entirely: it cannot be trained at the supported sequence length.
- Delete: "frozen test = RI ch21-35, agreement with ChatGPT" as an acceptance metric. Keep it only as a regression diagnostic labelled "agreement, not accuracy".
- Delete: the "owner-verified subset" as a training or test source until it has at least a few hundred rows.
- Delete: "merge the research harness into the shipped CLI and retire the old paths in the same change" as one step. Replace by item 7 (measure, then port the winners piece by piece). Do not delete P1 drawing code on a sentinel metric that the V7 engine itself computes.
- Delete: the continuity guard as a planned build until a verifier exists that can see the image (a face/outfit judge that passes the owner-flagged cases), or until klein-style multi-reference makes identity less of a plan-side problem. Keep the non-model part: `state_of`-derived attribute-by-epoch table used as input to the prompt (item 4).
- Delete: shot planning around renderer limits until the klein probe has run. If klein fails, ship the static table with its measured narrative-equivalence cost.
- Stop: hand-writing novel-specific leads for RI (A3). Make the induced lead the product path and measure it on two novels; the hand-written one stays only as an experimental control.
- Stop: 12-pair, single-judge, binary-gate trials. Minimum for any future visual gate: >= 30 pairs, two judges (one non-Claude or the owner), key sealed by a script the judge cannot read, and a pre-registered test that is significant at p < 0.1 for the direction claimed, and saved plans (`ECHOTALES_PLAN_DUMP` / `ECHOTALES_PLAN_FROM`) so baseline and variant share the same plan.
- Stop: adding repo-wide report generators and ledgers (1.6k-line results builder, component ledger) until the gaps they measure are being closed. The audit and the ledger are useful as maps; more of them are not progress.

### D4. One-line framing for the owner

The measured path to "ChatGPT-level" is not through a better reader: it is through the pages looking right (lettering, age/outfit, a model that can draw two distinct faces) and through winning on the one axis a chat window cannot match, consistency and fidelity across chapters. Do the cheap measurements that decide whether the plan survives (teacher precision, klein probe) before building anything on D85.
