# Architecture factorial: Bedrock budget plan (rev 2, 2026-12-11)

Status: **draft, awaiting owner approval. No paid call is made before approval.**

| Budget line | Amount |
|---|---|
| Target | $10–12 |
| Absolute cap, including retries, S3 and tax | $15 |

## 0. Facts to verify before any spend (free control-plane calls)
| Item | Current belief | Source | How it gets verified |
|---|---|---|---|
| Sonnet 4.6 on-demand price | $3 in / $15 out per Mtok (global) | AWS Marketplace listing; third-party blogs | AWS Pricing API `GetProducts` (free), written to `verified_pricing.json` |
| Sonnet 4.6 batch price | $1.50 in / $7.50 out per Mtok | AWS Marketplace listing | same |
| Regional vs global endpoint | regional is reportedly about 10% dearer | third-party blog | Pricing API; use the global cross-region profile (public-domain data only) |
| Batch support for Sonnet 4.6 in your region | likely, but sources conflict | blogs | `ListFoundationModels` / `GetFoundationModel` plus a `CreateModelInvocationJob` validation |
| Model and inference-profile id | probably `global.anthropic.claude-sonnet-4-6…` | — | `ListInferenceProfiles` |
| Minimum records per batch job | 100 per newer listings (1,000 in older ones), per model | AWS docs and quota tables | Service Quotas `ListServiceQuotas --service-code bedrock` |
| Prompt caching price | cache write 1.25× input, cache read 0.10× input, 5-minute TTL, prefix ≥1,024 tokens | Anthropic convention | Pricing API |
| Exact token counts | — | — | Bedrock `CountTokens` for Claude (free); if it's missing, a local tokenizer estimate ×1.10 |
| Flex tier, an alternative 50% discount with no S3 | exists for some models | Bedrock pricing page | Pricing API |
| Qwen3 (M tier) price and availability | unknown | — | Pricing API; if it's missing or costs more than $0.50 in total, M tier is dropped |
| Tax | unknown, so 18% is assumed as a conservative placeholder | — | owner sets `ECHOTALES_FRONTIER_TAX_RATE` |
| S3 batch input/output | a few MB, under $0.01 | — | files deleted after each job |

Any unverified price blocks submission. The estimator refuses to run on placeholder prices.

## 1. Batch vs on-demand with caching
On-demand with caching costs, per question, (1.25 + 0.10·(k−1))/k × $3/Mtok, where k is how many times a cached prefix of 1,024 tokens or more is reused within 5 minutes. That only beats batch ($1.50) when **k ≥ 3**.

| Workload | Prefix reuse k | Pick |
|---|---|---|
| E1 OpenToM (stories ~400 tok, under the cache minimum) | — | batch |
| E1 CharToM (~1.4k-token passages, about 2 questions each) | ~2 | batch |
| E2 disclosure dossiers (each case a distinct prefix) | 1 | batch |
| E3 coref (each doc or chapter block used once) | 1 | batch |
| Long-context probe (one book prefix, several questions per checkpoint) | ≥3 only if grouped | on-demand + cache **only if** the estimator shows k ≥ 3; otherwise batch |
| Calibration pilot (fewer than 100 records, needs results fast) | — | on-demand |

The estimator computes both prices for every workload and picks the cheaper. Both produce the same prompt and the same output limit, so the choice never changes the experiment.

## 2. Ways to cut tokens without changing semantics
- **One serialized prompt per item**, reused across tiers L, M and F and across the ChatGPT web-run. It is built once and stored as a pack, so the tiers see byte-identical inputs.
- **Equal-budget contexts:** the same contexts the local L runs used (OpenToM ~200–400 tokens, CharToM ~750–1,400). This is the matched-comparison regime.
- **Compact outputs:**
  - single-letter or short-enum answers with `max_tokens` 16–32 for QA;
  - coref as `m<idx>:E<id>` pairs over indexed candidate mentions, not span text;
  - dossiers capped at 200 words.
- **Extended thinking off** for every tier. It is listed as a compromise below.
- **Short, shared system prompts**, so there is no per-item repetition of the instructions.
- **Reuse:**
  - local L results, extraction caches and BOOKCOREF/LitBank gold;
  - the f-coref and EGIS outputs from the replan;
  - frontier E3 output on LitBank doubles as the annotation-pilot machine candidates, at no extra cost.

## 3. Experiment budget (Sonnet 4.6 batch prices; estimates until the dry run replaces them)
Arms: **D** direct, **R** RAG/flat memory, **E** EchoTales, **N** no-context control (pretrained-knowledge contamination).

| # | Experiment | Items | Arms | Input tok | Output tok | Cost |
|---|---|---|---|---|---|---|
| P | Calibration pilot (dev splits only: OpenToM dev, CharToM dev, 4 E2 cases, 2 LitBank docs), on-demand | ~140 calls | all | 0.10M | 0.01M | $0.45 |
| 1 | E1 CharToM-QA (human gold), full eval 200 rows, plus frontier extraction for E | 200 | D R E N | 0.86M | 0.055M | $1.70 |
| 2 | E1 OpenToM (proxy), full eval 600 rows, plus frontier extraction for E | 600 | D R E N | 0.84M | 0.07M | $1.80 |
| 3 | E3 coref: P&P test ch 21–61 (primary, never tuned on), P&P dev ch 1–20, LitBank-80, plus one cross-block linking pass | 61 ch + 80 docs | D; E is the EGIS checker run locally on D's proposals | 0.55M | 0.20M | $2.30 |
| 4 | E2 spoiler dossiers, 48 adjudicated cases, 4k-token equal budget | 48 | D R E N | 0.63M | 0.04M | $1.25 |
|   | **Core subtotal (P+1–4)** | | | **2.98M** | **0.375M** | **$7.50** |
| 5 | Ceiling ladder F rung: reader/facts/claims passes on P&P dev, batched, using E3's coref for the cast | ~84 calls | — | 0.25M | 0.07M | $0.90 |
| 6 | Qwen3 M tier on E1, E2, E3 and the ladder (only if the price is verified) | same packs | D R E N | ~3.3M | ~0.45M | ~$0.80 |
| 7 | E4 MAVEN-Arg, validation subset of 300 | 300 | D E | 0.24M | 0.03M | $0.60 |
| 8 | Long-context native probe: 12 E2 cases with the full prefix (direct arm) | 12 | D-native | 0.72M | 0.01M | $1.10 |
| — | Annotation pilot (reuses E3 LitBank output) | 5 docs | — | 0 | 0 | $0 |
| — | Visual 2×2 | deferred | — | — | — | $0 (a frontier director for 24 scenes ~$0.30 if money is left) |
| | **Planned pre-tax** | | | **~4.2M Sonnet + 3.3M Qwen** | **~0.5M Sonnet** | **$10.85** |
| | + 18% tax placeholder | | | | | $12.80 |
| | + retry reserve (10% of core, held by the ledger) | | | | | $0.90 |
| | **Worst-case gross** | | | | | **$13.70, under the $15 cap** |

Items 5–8 run only if the remaining budget covers them after settlement. Item 8 goes first to be dropped, then 7, then 6.

## 4. If an experiment's estimate exceeds the money left
Deterministic stratified subsets, never silent shrinking:
- Items are ranked by `sha256(seed, item_id)` within strata:
  - E1: question type × story;
  - E2: novel × disclosure type;
  - E3: corpus × document.
- **One subset is shared by every arm and every tier.** L results are re-scored on the same subset, which is free.
- The subset size is the largest that fits. It is reported in the result with its power: CharToM n=200 detects about a 10-point paired difference at 80% power, and n=100 about 14 points.
- The order is fixed in `prereg.json` before any paid call.

## 5. Execution order
1. **Free, owner:** set the AWS profile and region and confirm the tax rate.
2. **Free, me:** run the control-plane checks in section 0, then write `verified_pricing.json` and `verified_bedrock.json`.
3. **Free, me:**
   - build every pack (the same packs feed the ChatGPT web-run);
   - write `prereg.json` with subsets and hashes;
   - run `arch_factorial.py estimate`, which counts actual serialized prompts with CountTokens at worst-case `max_tokens`;
   - report it to the owner. **Approval gate.**
4. Calibration pilot (~$0.45): compare measured tokens to the estimate, check JSON parse rate and abstain rate, then re-estimate.
5. Batch round 1: E1 extraction (OpenToM, CharToM), E1 D/R/N, E2 D/R/N, E3 per-block coref.
6. Batch round 2: E1 E-arm (needs round-1 extraction), E2 E-arm, E3 linking pass, ladder passes.
7. Score locally and apply the pre-registered decision rule (does E lose to D or R on F? if so, run the free local component ablation).
8. If the budget allows: M tier, then E4, then the long-context probe.
9. Write-up. Visual 2×2 stays deferred unless money remains.

Batch turnaround is up to 24 h per round, so 2–3 rounds take about 1–3 days of wall time.

## 6. Implementation changes (all in `packages/research` + `scripts/eval`; the pipeline stays local-only)
- **`backends/bedrock.py`:**
  - batch mode: JSONL records `{recordId, modelInput}` uploaded to S3, then `CreateModelInvocationJob`, poll, download and parse per-record `usage`, then delete the S3 objects;
  - on-demand Converse with `cachePoint`;
  - Flex tier if it is verified cheaper.
- **`pricing.py`:** Pricing API fetch to `verified_pricing.json`, with a timestamp and SKU. The estimator refuses placeholders.
- **`tokens.py`:** Bedrock CountTokens, falling back to a local estimate ×1.10.
- **`ledger.py`:** append-only `spend_ledger.jsonl` under a file lock. Entry states are estimated → reserved → settled → released.
  - A reservation is the worst case (counted input + `max_tokens` × records) × (1 + tax) + retry share.
  - A submission is rejected if settled + reserved + new would exceed $15.
  - Settlement uses actual `usage`. The owner reconciles against the AWS bill at the end; Cost Explorer API calls cost money, so it isn't polled.
- **`arch_factorial.py`:** `verify | packs | prereg | estimate | pilot | submit | collect | score | report`.
  - `report` regenerates every table from cache with no calls.
- **Arms:** a no-context N arm for E1 and E2.
- **Packs:** exported with `task, arm, tier-agnostic prompt, schema, max_tokens`.
  - The ChatGPT web-run answers go to `answers/gpt/`, are labelled `web-run`, and never touch the ledger.

## 7. Scientific compromises
1. **Matched-budget contexts are small** (~0.2–1.4k tokens per QA item). The frontier's long-context advantage is only probed (item 8, 12 cases), not measured in full.
2. **No extended thinking** on any tier, which understates the frontier ceiling a little.
3. **E3 mention detection is fixed** to a shared candidate set, so it measures linking, not detection.
4. **E3 includes P&P dev and LitBank-80**, where EGIS was tuned. That favours EGIS, so P&P test is the primary split and LitBank-20 stays spent.
5. **E2's E-arm uses the existing local extraction state.** Running frontier extraction over whole novels costs too much. The ladder on P&P measures the effect of extraction quality instead.
6. **Pretrained knowledge of the classic texts can't be removed,** only measured by the N arm.
7. **OpenToM is LLM-generated** (proxy). CharToM-QA is the human-gold anchor, with n=200.
8. **Qwen3 M tier and E4 depend on leftover budget** and verified prices.
9. **Visual 2×2 is deferred.**
10. **The ChatGPT web-run is uncontrolled** (no temperature control, possible memory) and is reported separately.
