# SceneState Error Attribution (RI Ch 1, ministral-3:8b, num_ctx=4096)

Source: `data/diagnostic/SceneState_accuracy.json` (commit `e5713f3c`) vs `data/diagnostic/SceneState_gold.json`.
Total misses: **28** across 14 sentinels x 6 fields (84 total checks; 56 passed, 28 missed).

Note: `SceneState_accuracy.json` records per-field boolean pass/fail (`false` for misses) without storing raw predicted enum strings; the `predicted` column below notes `<not recorded; false>` (and where logically constrained by other passing fields, notes the constraint).

## Classification Key
- **(a)** Gold questionable: chapter text in or near the window argues against the gold value.
- **(b)** Fact not in the sentinel's input window (`block_range` + `prior_block_pad=12`): needs earlier/scene-level context, forward establishing context, or external staging/location ID.
- **(c)** Enum definition is ambiguous, overlapping, or missing a case.
- **(d)** Model reasoning error with the fact clearly in the window.

## Per-Miss Table

| sentinel | field | gold | predicted | class | evidence (short quote + block id) |
|---|---|---|---|---|---|
| `s01_accuser1` | `time_of_day` | `afternoon` | `<not recorded; false>` | **(b)** | `[0]–[1]` have no time-of-day cue; evening is only stated at `[14]` ("For 6 hours this tense moment went on until the evening came"). |
| `s01_accuser1` | `population` | `solo_with_faceless_bg` | `<not recorded; false>` | **(b)** | `[1]` says "all of the major factions of justice have combined together", giving no shot-level framing of 1 foreground speaker + faceless bg. |
| `s01_accuser1` | `bg_relation` | `allied` | `<not recorded; false>` | **(b)** | `[0]–[1]` contain only hostile accusations aimed at Fang Yuan ("Old bastard Fang... destroy your devil lair"); speaker-centric `allied_behind` staging is not stated. |
| `s01_accuser1` | `formation` | `old male accuser in foreground pointing, a few faceless righteous cultivators standing behind him` (`none`) | `<not recorded; false>` | **(b)** | `[0]–[1]` mention "covered in inescapable nets" (`[1]`) and no physical formation or pointing posture. |
| `s01_accuser1` | `location_id` | `mountain_cliff` | `<not recorded; false>` | **(b)** | `[0]–[1]` say "devil lair" (`[1]`), never mountain or cliff; "mountain" first appears at `[6]` ("mountain breeze") and `[14]` ("side of the mountain"). |
| `s02_accuser4_female` | `time_of_day` | `afternoon` | `<not recorded; false>` | **(b)** | `[3]` and prior `[0]–[2]` contain no time-of-day cue (`[14]` is the first time mention). |
| `s02_accuser4_female` | `population` | `solo_with_faceless_bg` | `<not recorded; false>` | **(b)** | `[3]` is a single furious monologue ("Demon, 300 years ago you insulted me..."); no visual headcount or background framing in `[0]–[3]`. |
| `s02_accuser4_female` | `bg_relation` | `allied` | `<not recorded; false>` | **(b)** | `[0]–[3]` contain only hostile accusations; no allied background figures are mentioned behind the speaker. |
| `s02_accuser4_female` | `location_id` | `mountain_cliff` | `<not recorded; false>` | **(b)** | `[0]–[3]` contain no location word for mountain or cliff (`mountain` first appears at `[6]`). |
| `s03_fy_cliff_calm` | `time_of_day` | `afternoon` | `<not recorded; false>` | **(a) owner to review** | `[14]` (inside window `[4, 15]`) explicitly states sunset: "until the evening came, the sun casting its rays upon the side of the mountain. In that moment, it was as if the place was on fire." (Note: owner's gold is `afternoon`; kept untouched.) |
| `s03_fy_cliff_calm` | `population` | `solo_with_faceless_bg` | `<not recorded; false>` | **(a) owner to review** | `[12]` (inside window `[4, 15]`) describes a large detailed crowd: "not just the experienced elders, but also young and talented heroes... some were roaring, some were sneering... some holding onto their wounds". (Note: owner's shot-level gold is `solo_with_faceless_bg`; kept untouched.) |
| `s03_fy_cliff_calm` | `formation` | `Fang Yuan alone at cliff edge in foreground; enemies facing him from the far side, nobody behind him` (`standoff_two_sides`) | `<not recorded; false>` | **(a) owner to review** | `[8]` ("Enemies surrounded him all around") and `[12]` ("Around the heavily surrounded Fang Yuan") describe `ring_facing_subject` at scene level, while owner's shot-level gold is "far side, nobody behind him"; kept untouched. |
| `s04_fy_laughing` | `population` | `group` | `<not recorded; false>` | **(b)** | Target window `[18, 25]` contains only Fang Yuan's poem, Earth memories, and laugh; the surrounding warriors were last mentioned in `[16]` (prior context). |
| `s04_fy_laughing` | `bg_relation` | `hostile` | `<not recorded; false>` | **(b)** | Target window `[18, 25]` has no mention of enemies; if `[18, 25]` yields `solo`, `enforce_continuity` clamps `bg_relation` to `none`. |
| `s04_fy_laughing` | `formation` | `Fang Yuan at center surrounded by enemies facing him` (`ring_facing_subject`) | `<not recorded; false>` | **(b)** | Target window `[18, 25]` has no mention of enemies or surrounding formation; that was established in `[8]` and `[12]`. |
| `s05_crowd_reaction_laugh` | `body_state` | `wary, alarmed, stepping backwards` (`unharmed`) | `<not recorded; false>` (`wounded_bloody_torn`) | **(a)** | `[12]` (prior) states "some holding onto their wounds" and `[17]` (inside `[16, 28]`) states "stained a deep red. Due to losing too much blood, his face had become deathly pale". |
| `s06_energy_surge_boom` | `population` | `solo_with_faceless_bg` | `<not recorded; false>` | **(a) owner to review** | `[29]` explicitly states "The group of warlords surged forward", which is a `group` (`small_group`/`crowd`) at scene level, while owner's shot-level gold is `solo_with_faceless_bg`; kept untouched. |
| `s06_energy_surge_boom` | `bg_relation` | `hostile` | `<not recorded; false>` | **(c)** | `[29]` states "The group of warlords surged forward"; `hostile_far_side` is ambiguous when enemies are actively charging/surging rather than standing on the far side. |
| `s06_energy_surge_boom` | `body_state` | `injured, bloodied, torn robes, engulfed in blinding energy surge` (`wounded_bloody_torn`) | `<not recorded; false>` (`unharmed`) | **(b)** | `[29]` only says "engulfed in a blinding surge of energy"; torn robes and wounds were established in `[5]` and `[7]` (outside `[29]` and outside `prior_block_pad=12`). |
| `s07_clan_head_prayer` | `bg_relation` | `allied` | `<not recorded; false>` | **(b)** | `[37]–[38]` mention only the clan head kneeling before tablets; the elders behind him are only introduced in `[39]` ("Behind him were over 10 people kneeling"). |
| `s07_clan_head_prayer` | `formation` | `clan head kneeling in front facing ancestor tablets; elders kneeling in ordered rows behind him facing the same direction` (`rows_facing_focus`) | `<not recorded; false>` | **(b)** | `[37]–[38]` contain only the clan head; the rows of elders kneeling behind him appear in `[39]` (after `[37, 38]`). |
| `s08_elders_kowtow` | `bg_relation` | `allied` | `<not recorded; false>` | **(d)** | `[39]` ("Behind him were over 10 people kneeling in a similar fashion as him") and `[41]` ("Behind him, the elders... followed suit") are in `[39, 43]`, and `formation` (`rows_facing_focus`) passed. |
| `s09_corridor_elder` | `bg_relation` | `allied` | `<not recorded; false>` | **(c)** | `[44]–[56]` show elders conversing with each other in a hallway; `VALID_BG_RELATIONS` only has `allied_behind` and `ritual_same_direction`, neither of which fits conversing peers. |
| `s10_bai_ning_bing_inset` | `population` | `solo` | `<not recorded; false>` | **(b)** | `[49]–[53]` describe the elders worrying ("faces of the elders started to show worry" `[50]`); the solo thought-inset portrait framing is not in the text. |
| `s12_reborn_eyes_match_cut` | `population` | `solo` | `<not recorded; false>` | **(b)** | `[79]` is a single sentence ("a pair of clear eyes quietly looked at the same lights") with no statement of who else is present; prior `[73]–[78]` is the clan head. |
| `s12_reborn_eyes_match_cut` | `location_id` | `fy_room` | `<not recorded; false>` | **(b)** | `[79]` mentions no room or location; prior `[75]` mentions "third floor of the garret", and `fy_room` is a canonical ID not in `allowed_locations` (not passed). |
| `s13_young_palms_fist` | `location_id` | `fy_room` | `<not recorded; false>` | **(b)** | `[83]` mentions only "palms" and "Spring Autumn Cicada", not `fy_room`; `window` is in `[80]` and `allowed_locations` was not passed to `infer_scene_states`. |
| `s14_reborn_window` | `location_id` | `fy_room` | `<not recorded; false>` | **(b)** | `[80]–[85]` say "window" (`[80]`, `[84]`), never `fy_room`; without `allowed_locations`, the model cannot emit the exact canonical key `fy_room`. |

## Totals per Class

| Class | Count | Share |
|---|---:|---:|
| **(a) gold questionable** | 5 | 17.9% |
| **(b) fact not in sentinel's input window** | 20 | 71.4% |
| **(c) enum definition ambiguous/overlapping** | 2 | 7.1% |
| **(d) model reasoning error** | 1 | 3.6% |
| **Total** | **28** | **100.0%** |

Dominant cause: **(b) fact not in sentinel's input window** (20/28 = 71.4%).
