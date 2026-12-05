| sentinel | baseline-v3 | C4 compiled (old code) | v4_step0 (new) | v4 fail codes |
|---|---|---|---|---|
| s01_accuser1 | FAIL | FAIL | FAIL | attire,extra_person,ident(CCIP) |
| s02_accuser4_female | PASS | FAIL | FAIL | attire,extra_person,ident(CCIP) |
| s03_fy_cliff_calm | PASS | PASS | PASS | - |
| s04_fy_laughing | FAIL | FAIL | FAIL | expression |
| s05_crowd_reaction_laugh | FAIL | FAIL | FAIL | expression |
| s06_energy_surge_boom | PASS | PASS | PASS | - |
| s07_clan_head_prayer | FAIL | FAIL | FAIL | extra_person,ident(CCIP) |
| s08_elders_kowtow | FAIL | PASS | PASS | - |
| s09_corridor_elder | FAIL | PASS | FAIL | ident(CCIP) |
| s10_bai_ning_bing_inset | PASS | FAIL | FAIL | attire,extra_person |
| s11_clan_head_window | PASS | PASS | PASS | - |
| s12_reborn_eyes_match_cut | FAIL | FAIL | FAIL | shot,attire |
| s13_young_palms_fist | FAIL | FAIL | FAIL | attire |
| s14_reborn_window | PASS | FAIL | PASS | - |
| RI total | 6/14 | 5/14 | 5/14 | |

| LotM sentinel | old code | new code | old fail codes | new fail codes |
|---|---|---|---|---|
| l01_waking_headache | FAIL | FAIL | gender,expression | expression |
| l02_desk_revolver_lamp | PASS | FAIL | - | missing_prop |
| l03_crimson_moon | FAIL | FAIL | extra_person,shot | extra_person |
| l04_mirror_zhou_linen | FAIL | FAIL | shot | shot |
| l05_hermes_notebook | FAIL | FAIL | no_panel | no_panel |
| l06_bloody_handprint | FAIL | PASS | missing_prop | - |
| l07_mirror_temple_wound | FAIL | PASS | shot | - |
| LotM total | 1/7 | 2/7 | | |

| step | seconds |
|---|---|
| step0 t2i ri | 399.5 |
| step0 controlnet ri | 196.3 |
| step0 detail ri | 281.0 |
| step0 t2i lotm_old | 202.7 |
| step0 detail lotm_old | 110.5 |
| step0 t2i lotm_new | 191.2 |
| step0 detail lotm_new | 0.0 |
