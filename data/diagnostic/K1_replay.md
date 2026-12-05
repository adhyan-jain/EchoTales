# K1 replay: local-model genre profile induction

Result: **0 of 4 runs produced a valid profile** (2 models x 2 novels, each with the built-in one re-ask). The Sonnet profiles in `K1_genre_profile_{ri,lotm}.json` validate; local ones do not at ctx 4096.

Setup: `scripts/diagnostic/part_k1_local.py`, `genre_profile.induce()` unchanged, Ollama /api/chat, num_ctx 4096, temperature 0.1, JSON format, think off, keep_alive 0, one model at a time and `ollama stop` after. Excerpt = an even sample of chapter blocks, 3.9k chars (about 1.1k prompt tokens) so the profile JSON fits. The Sonnet profile saw the whole chapter, so this is a smaller-input comparison and the local models are not tested on the same text. Excerpt text is not committed (blocks and hash are in the JSON). Per-run files: `K1_local_{ri,lotm}_{qwen3_8b,qwen3.5_9b}.json`; derived numbers: `K1_local_analysis.json`. Raw model output is in gitignored `data/scratch/diagnostic/K1_local/`.

| Run | Accepted | Schema errors (final attempt) | Quotes verbatim in chapter | Quotes over 40 chars | Leak terms |
|---|---|---|---|---|---|
| RI qwen3:8b | no | 16 | 5/6 | 6/6 | cell phone, electric light, modern warfare |
| LotM qwen3:8b | no | 16 | 5/6 | 5/6 | smartphone, electric light, modern architecture |
| RI qwen3.5:9b | no | 14 | 6/6 | 1/6 | Spring Autumn Cicada, Gu Yue Village |
| LotM qwen3.5:9b | no | 14 | 6/6 | 2/6 | manager, work |
| Sonnet (RI, LotM) | yes | 0 | machine-checked | 0 | 6 terms each, none in source |

Findings
- **Validity.** Every run fails on the same shape error: 11 `model_type` errors, because the sub-fields of visual_style, shot_grammar, lettering and voice come back as plain strings instead of `{value, evidence, confidence}` claims, plus 2-3 `list_type` errors and 1-2 quotes over 40 chars. The second attempt, given the violation text, returned the same errors on all four runs (the re-ask did not repair anything).
- **Evidence pass rate.** Only 6 of 13 claims per profile carry evidence at all (genres only). The quotes that exist are mostly real text (5/6 to 6/6 verbatim in the full chapter) but the 40-char cap fails for 1-6 of 6. So local models quote honestly and ignore the length rule. This is a rule-following failure, not fabrication.
- **Leak list.** qwen3:8b proposes plausible anachronisms (smartphone, electric light) and none occur in the source; overlap with the Sonnet list is 0/6 on RI and 1/6 on LotM (smartphone), Jaccard 0.0 and 0.12. qwen3.5:9b misreads the field as "terms from the text" and lists words that do occur in the chapter (Spring Autumn Cicada, manager, work), which the validator forbids; agreement 0/6 on both. Exact-term agreement is a harsh metric (cell phone vs smartphone), but the semantic gap is real for qwen3.5:9b.
- **Attribution.** Gate (validate_profile) is working: it rejected all four. The failures are in the model, and partly the prompt: the schema is long to follow in one shot at 4096.

Caveats
- One excerpt per novel, one run per model, temperature 0.1: no variance estimate.
- No 8192 run (owner limit is 4096), so a larger window might change the outcome.
- Salvage was not attempted: no coercion of strings into claims, since that would hide the failure the diagnostic is measuring.
- Not tested: ministral-3:8b for K1; per-section induction (one small call per schema section) which would likely fit ctx 4096 and the claim shape better.
