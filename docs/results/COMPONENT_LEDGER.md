# Component ledger (R6 consolidation audit, 2026-12-12)

Analysis only: nothing here was deleted or changed. Sources: `config.py` Settings, `ECHOTALES_*` reads under `packages/` and `scripts/ceiling/`, `docs/results/NARRATIVE_RND_2026-12.md`, `docs/design/decisions.md` (D78-D84), `docs/HANDOFF.md`. Sizes in `data/eval/rnd2/complexity_baseline.json`. "Wired" means a production caller exists outside tests and `scripts/eval/`. Status key: keep, research-only (stays in tree, outside the product path), retire-candidate, merge-candidate. Where a gate failed the reason names the number; where no gate was ever run the row says so.

## A. Settings flags (`packages/pipeline/src/echotales/pipeline/config.py`)

| Name | Location | Default | Wired | Measured justification | Status | Reason |
|---|---|---|---|---|---|---|
| `collective_inference` | `anaphora/collective.py` (292 loc) | off | no (only `scripts/eval/wp13_*`) | `data/eval/replan/collective_inference_ablation.json`; D81; dev LEA -2.0 / +0.3, test 38.31 and 38.59 vs 39.45 | retire-candidate | Rejected by its own gate; no production reader of the flag |
| `learned_pronoun_scorer` (GBDT/logistic arm) | `anaphora/learned_scorer.py` (135) | off | no (`wp13_lib.py` only) | `data/eval/replan/scorer_comparison.json`, `wp13_frozen_configs.json`; AUC 0.751 vs 0.728, no LEA gain | retire-candidate | Operating-point shift only, D80/D81; keep one frozen model file if the logistic option is wanted, drop the flag |
| cross-encoder arm | `scripts/eval/wp13b_xenc.py`, `learned_scorer.py` branch | n/a | no | NARRATIVE_RND "Rejected": AUC 0.723 < 0.751, not frozen | retire-candidate | Dev loss by pre-declared rule (D81) |
| `hybrid_pronoun_proposals` | `anaphora/proposal_checker.py` (460) | off | no (docstring says "not wired into any job") | `hybrid_test_frozen.json`; checker gate 23.8% vs 25% needed | research-only | f-coref proposal source is the recommended direction (D78); checker may still be needed for it, so merge into one proposal path rather than delete |
| `provisional_chain_entities` | `anaphora/provisional_chains.py` (409) | off | no | `wp5_test_frozen.json`; loses 12.7 LEA to f-coref (D80) | retire-candidate | Own chain building lost to the mature baseline |
| `chain_nominal_attach` | `anaphora/chain_attach.py` (249) | off | no | `wp11_dev.json`; 10-12% wrong, 2% target unreachable (R032) | retire-candidate | Multi-source tier failed |
| `discourse_pronouns` | `anaphora/discourse.py` (724), `jobs.py:592` | off | yes (jobs.py, opt-in) | `pronoun_discourse_ablation_dev.json`: LEA 15.8 to 34.3 but links 55-75% accurate; D80 | keep (opt-in) | The only coref flag with a production caller; discourse module is shared by every proposal path |
| `frame_segmentation` | `segment/frames.py`, `segment/runner.py:82` | off | yes (opt-in) | `frame_suite.json` synthetic P 1.00; `frames_real_novels.json`; no real gold | research-only | Synthetic validation only; changes segment ids when on |
| `designation_typing` | `resolve/designations.py`, `resolve/continuity.py:211` | off | yes (opt-in) | Typed designations fill old rows (NARRATIVE_RND phase E); no measured gate | keep | Additive, harmless; typing is the ledger layer the design keeps |
| `continuity_proposals` | `resolve/continuity.py:215` | off | yes (opt-in) | `continuity_lotm_behaviour.json`; PROPOSED-only, no gate | research-only | No measured gate yet |
| designation retrieval channel | `resolve/channels.py` | in channel set | via retrieval | `event_neighbour_channel.json`/channel table: +0.04 points, zero leave-one-out | retire-candidate | Drop the channel from retrieval; keep the typed designation data |
| learned speaker (`anaphora/speaker_model.py` + weights JSON) | `anaphora/` | not in default path | via discourse/proposals only | `speaker_model_dev.json`; no LEA gain | retire-candidate | Weights file and module carry no measured benefit |
| E2 (killed) | HANDOFF `data/eval/e1_verification.json` note | n/a | no | HANDOFF: "E2 killed and excluded" | retire-candidate | Delete any residual E2 script/flag; E1 precision-tuned stays |
| `mentions_llm_may_propose` | config only | off | no (0 readers; docstring "NOT IMPLEMENTED") | none | retire-candidate | A reserved flag with no effect either way |
| `speaker_use_model_confidence` | `speakers/` | off | yes (1 reader) | not located | merge-candidate | Same idea as `facts_use_model_confidence`; one confidence policy |
| `facts_use_model_confidence` | config only | off | no (0 readers outside config) | none | retire-candidate | No reader |
| `reveal_ledger_repair` | config only | off | no (0 readers) | WP12 "OFF until measured on real volumes"; `repair_benchmark.json` is synthetic | retire-candidate | Dead flag; the repair code is exercised through `apply_revelation` tests |
| `storyboard_forward_cast_completion` | `storyboard/validators.py`, `critic.py`, `qa_audits.py`, `director.py` | off | yes (P2 only) | v68 Stage A baseline toggle, no measured win | merge-candidate | P2-only; fold into the packaged director or drop with P2 (see merge plan) |
| `storyboard_ledger_attire_injection` | `storyboard/qa_audits.py:200` | off | yes (P2 only) | none; P3 outfit ledger supersedes it | merge-candidate | Replaced by the P3 outfit ledger |
| `storyboard_location_hint_keywords` | `storyboard/director.py:336` | off | yes (P2 only) | none; keyword rule conflicts with D-rule "learn, don't hand-code" | retire-candidate | Hand-coded keywords, no measurement |
| `render_use_untrusted_loras` | `pages/storyboard_art.py`, `commands.py:1518` | off | yes | safety default | keep | Safety gate |
| `render_storyboard` | `render/` | off | yes | P2 route switch | merge-candidate | Disappears when P1/P2 are unified |
| `render_prompt_compiler` | `render/compiler.py`, `regen.py`, `panels.py:3079` | on | yes | P1 default | merge-candidate | Compiler is P1's; P3 builds its own prompt with `WORLD_STYLE_LEAD` first |
| `render_candidates`, `render_vision_model` | `render/panels.py`, `vision_pass.py` | 0, "" | yes | D61 local vision check | keep | Becomes the staging-gate hook point |
| `render_direction_first`, `render_image_model`, `render_panel_mode`, `render_director_model` | `render/` | set | yes | D71, image-model stack | keep | Product plumbing |
| `llm_*`, `model_backend`, `compute`, `low_compute_*`, `preview_scenes`, `full_scenes`, `llm_provider`, `image_provider`, `local_image_engine` | `compute.py`, `llm/` | set | yes | D70, D71, laptop limits | keep | Core runtime; `llm_provider` / `image_provider` are override-only after D71 (retire-candidate if no override use is found) |
| `voice_*` (narrator, LUFS, model, exaggeration, cfg, turbo dir, tone dir, true peak) | `voice/` | set | yes | D60-D68, narrator pick 2026-12-07 | keep | Audio is demonstration surface; `voice_turbo_dir` and `ECHOTALES_VOICE_TURBO_DIR` duplicate each other, merge |
| `mentions_detector`, `mentions_gliner_model`, `mentions_classifier_model`, `mentions_tau_high/low` | `mentions/` | set | yes | D69 bake-off | keep | Tau values still "provisional until D69"; confirm or freeze |
| `resolve_*` thresholds, `speaker_contextual_*`, `facts_confidence`, `escalation_*`, `max_escalations_per_run`, `window_size`, `conformal_alpha` | `resolve/`, `speakers/` | set | yes (`conformal_alpha`: 1 reader) | gate-ablation knobs; scorer diagnosis (max p 0.550 vs 0.80) | keep | Defaults equal old constants; ablation seams |
| `persona_prefix_causal` | `persona/` | on | yes | prefix-faithfulness work, leaks 23/289 | keep | Non-negotiable 2 |
| `enable_image_gen`, `enable_tts` | `commands.py` | on | yes | CLI toggles | keep | Also duplicated as env flags |
| paths: `db_path`, `sources_path`, `gold_path`, `lexicon_path` | | | yes | | keep | |

## B. Env flags

| Name | Location | Default | Wired | Justification | Status | Reason |
|---|---|---|---|---|---|---|
| `ECHOTALES_REPLAN` (umbrella) | `scripts/ceiling/*` (6 modules) | off | P3 only | `test_replan_wiring.py`; replan visual track | merge-candidate | Umbrella over 5 flags below; V7 proof runs used the pieces ON, so they should become unconditional behaviour in the merged path |
| `ECHOTALES_STYLE_LOCK`, `_STAGING_SPEC`, `_BODY_STATE`, `_CROWD_VARIETY`, `_ACTION_POSE` | `scripts/ceiling/` | off | P3 only | V6/V7 sheets, `VERSIONS.md` v72/v73 (staging 11/14, setting 12/14) | merge-candidate | Fold in as always-on after one A/B on the merged path |
| `ECHOTALES_CONTINUITY` | `scripts/ceiling/continuity.py` | off | P3 only | no A/B in VERSIONS.md | research-only | Unproven |
| `ECHOTALES_FALLBACK_LADDER`, `_FALLBACK_TABLE` | `fallback_ladder.py`, `auto_panel_engine.py:1486` | off | P3 only | "until measured on a real chapter" | research-only | Unmeasured |
| `ECHOTALES_OUTFIT_LEDGER` | `auto_panel_engine.py:856` | on (0 disables) | P3 | HANDOFF 5 A/B | keep | Proven piece, promote to packages |
| `ECHOTALES_PLAN_DUMP`, `_PLAN_DUMP_ONLY`, `_PLAN_FROM` | `auto_panel_engine.py:481` | unset | P3 | debugging seam | keep | Cheap experiment seam, keep as a CLI flag |
| `ECHOTALES_READER_NARRATOR_CARRY`, `_SCENE_CAST`, `_PREV_SPEAKERS`, `_CROWD_RULE`, `_SECOND_CHANCE`, `_RECONCILE` | `reader/speakers_pass.py:305-812` | all on | yes | reader ablations; `data/eval/reader/v13-no-second-chance.json` | merge-candidate | Six ablation toggles that are all on; freeze as constants once the v13 ablation is read |
| `ECHOTALES_READER_MODEL`, `_STORYBOARD_MODEL`, `_STORYBOARD_SHOTS` | `llm/tasks.py`, `storyboard/prompts.py:173` | set | yes | D62 | keep | Model routing |
| `ECHOTALES_LOOK_BY_EPOCH` | `render/compiler.py:1227` | on | P1 | none located | retire-candidate | Ablation toggle that is always on |
| `ECHOTALES_ART_STYLE` | `persona/genre.py:75` | unset | yes | genre registry | keep | |
| `ECHOTALES_LLM_MODE`, `_MODEL_BACKEND`, `_LLM_PROVIDER`, `_IMAGE_PROVIDER`, `_COMPUTE` | `compute.py`, `llm/`, `engines/` | stub / local-low | yes | D70, D71, CLAUDE.md | merge-candidate | Five switches for one decision; `compute` should own the rest (D71 removed hosted providers) |
| `ECHOTALES_RENDER_IMAGE_MODEL` | `config.py` | unset | yes | | keep | |
| `ECHOTALES_IMAGE_WORKER`, `_ZIMAGE_DIR`, `_ZIMAGE_CONTROLNET`, `_ZIMAGE_LORA`, `_ZIMAGE_LORA_SCALE` | `workers_zimage.py`, `workers_*.py` | unset | yes | Z-Image stack | keep | ControlNet env is the hook the merge plan needs |
| `ECHOTALES_VIDEO_ENCODER`, `_VIDEO_PYTHON` | `hwaccel.py`, `video/` | auto | yes | NVENC, 4.189 | keep | |
| `ECHOTALES_ENABLE_IMAGE_GEN`, `_ENABLE_TTS` | `commands.py` | on | yes | | merge-candidate | Duplicates the Settings fields |
| `ECHOTALES_WEBVIEW_PASSWORD`, `_ALLOW_OPEN_BIND`, `_CORS_ORIGINS` | `webview_server.py` | unset | yes | | keep | Server hardening |
| `ECHOTALES_SHARE_*` (8 names) | `share.py` | unset | yes | community sharing is opt-in | keep | Opt-in only |
| `ECHOTALES_EVAL_ROOT` | `eval/` | unset | yes | | keep | |
| `ECHOTALES_VOICE_TURBO_DIR` | `config.py` | unset | yes | duplicate of `voice_turbo_dir` | merge-candidate | See voice row |
| `ECHOTALES_BEDROCK_*`, `_FRONTIER_*`, `_PRICE_MANUAL_OK` | `packages/research/backends/` | unset | research package only | Track B, `test_no_api_clients.py` guards core+pipeline | research-only | Must stay out of core and pipeline (D71) |

## C. Pipeline components (per subpackage, LOC from the baseline JSON)

| Name | Location | Default | Wired | Justification | Status | Reason |
|---|---|---|---|---|---|---|
| ingest, spans, segment, mentions, resolve (core), knowledge, bible, reader, speakers | `pipeline/*` | on | yes (`run`) | D69, D62, Phase A; EGIS ledger works (NARRATIVE_RND "What works") | keep | The research contribution |
| anaphora (proposal checker, f-coref evidence, discourse) | `pipeline/anaphora` (4152 loc) | partial | partly | D78 recommends f-coref proposals + EGIS state | merge-candidate | Reduce to discourse + f-coref proposal + checker; drop the five retire rows above (about 1,200 loc plus weights) |
| eval | `pipeline/eval` (9829 loc) | n/a | CLI | | keep | Large; split fair-comparison and benchmark code from product eval later |
| P1 render | `pipeline/render` (16202 loc; `panels.py` is the packaged `render`) | on | yes (`render`, `jobs`) | Owner 2026-12-06 spot-check: images mostly unusable; "trash" next to P3 V7 | merge-candidate | Candidate for replacement by P3 pieces, see `IMAGE_PIPELINE_MERGE_PLAN.md` |
| P2 storyboard + pages (`--draw zimage`) | `pipeline/storyboard` (5318), `pipeline/pages` (4466) | on for `pages` | yes | `v68` Stage A-G; webtoon layout is good, drawing is not | merge-candidate | Keep layout/lettering (`pages/composer`, `lettering`, `export`); retire the storyboard art path |
| P3 ceiling engine | `scripts/ceiling` (17452 loc, 51 files) | off | never imported by packages | V3 world+anchor, V7 sheets; staging 11/14, setting 12/14 | merge-candidate | Proven, but outside the packaged path; the merge plan moves it in |
| persona, assets, keyframes, screenplay, world | `pipeline/` | on | yes | appearance bible, prompts | keep | `persona/prompt.py` CLIP budget path overlaps P3 prompt builder; reconcile in merge |
| voice, compositor, video | `pipeline/` | on | yes | voice D60-D68 | keep | Demonstration surface |
| comic, webview, webview_server, jobs, review, corrections | `pipeline/` | on | yes | Studio / API | keep | `webview_server.py` 3263 loc is the largest file; split later |
| `packages/research` | 6895 loc | off | research only | import direction test | research-only | |
| `packages/ecrdt` | 1535 loc | off | no | "frozen during Stage A-G" | research-only | Candidate to move out of the monorepo |
| `scripts/diagnostic` (`part_d/e/k3`, `step0_rerun`) | `scripts/diagnostic` | off | no | 2026-12-05 run, `data/diagnostic/J_root_causes_and_plan.md` | retire-candidate | Historic one-offs; reference WORLD_STYLE_LEAD constant that P3 later replaced |

## D. Top retire / merge candidates (summary)

1. `collective_inference` + `anaphora/collective.py` (D81)
2. `learned_pronoun_scorer` GBDT arm and cross-encoder (D81, scorer_comparison.json)
3. `provisional_chain_entities` + `chain_nominal_attach` (D80, WP5/WP11 gates)
4. Designation retrieval channel (+0.04 points)
5. Learned speaker model (no LEA gain)
6. Dead flags: `mentions_llm_may_propose`, `facts_use_model_confidence`, `reveal_ledger_repair`, `storyboard_location_hint_keywords`
7. P1 `render/` drawing path (merge into P3 pieces)
8. P2 storyboard art path + its three storyboard flags
9. The `ECHOTALES_REPLAN` umbrella and five sub-flags (make always-on in the merged path)
10. Six `ECHOTALES_READER_*` always-on ablation toggles and `ECHOTALES_LOOK_BY_EPOCH`
