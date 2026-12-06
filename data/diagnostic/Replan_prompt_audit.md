# Replan Prompt Audit (v1 -> v2)

Comparison of `data/diagnostic/Replan_prompts.jsonl` (63 prompts: 14 RI + 7 LotM sentinels x 3 seeds, `ECHOTALES_REPLAN=1`) against `data/diagnostic/Replan_prompts_v2.jsonl`.

| Defect | Before (num/den) | After (num/den) | Notes |
|---|---|---|---|
| 1. Style lead leak (content/body-state/scene-time clauses) | 63/63 | 0/63 | Sanitised at prompt entry (`style_lock.sanitise_style_lead`) and rejected in `scripts/diagnostic/genre_profile.py` `validate_profile`. |
| 2a. Body-state contradictions (`clean unstained` + `wounded`, or `bloodstained` + `uninjured unmarked skin`) | 36/63 | 0/63 | Positive `blood`/`wounds` suppresses opposite clean phrases in `body_state.render_body_state_terms`. |
| 2b. `s09` elders false `wounded` | 3/3 | 0/3 | Negated mentions (`no visible wound`) no longer trigger `_WOUND_RE` in `body_state`. |
| 2c. Genre-specific `clean unstained robe` in LotM | 12/21 | 0/21 | Uses `clean unstained clothes` unless character attire text names `robe`. |
| 3a. `l07` mirror scene `hostile, facing focal subject` | 3/3 | 0/3 | Mirror/reflection forced solo; bare noun `corner` removed from hostile regex. |
| 3b. `s02` single woman `hostile ring` / `holding weapon` | 3/3 | 0/3 | Relation/formation gated on group >= 2 others; `ring` requires crowd; explicit pointing suppresses secondary holding. |
| 3c. `s12` `pair of eyes` -> `pair` formation | 3/3 | 0/3 | `pair` formation requires two people / conversing pair, not `pair of eyes`. |
| 3d. `s03` `clutching his side` -> `holding side` | 3/3 | 0/3 | Holding requires explicit non-body-part object noun. |
| 4. `s01` `one hand outstretched palm up` vs `hands apart, open palms up, separate hands` | 3/3 | 0/3 | Explicit single-hand / pointing pose in panel action suppresses conflicting `action_pose` / `staging_spec` hand clauses. |
| 5. LotM stacked style clauses (`full-bleed frame`, `visible cel-shaded linework`) | 21/21 | 0/21 | `style_lock.dedupe_style_lead` drops anchor-covered clauses while preserving donghua look terms (`donghua`, `painterly`, `cinematic`, `muted rich colour`). |
