# D4 live features (read from code at d98c0137; "executed" = reachable in `run_autonomous_suite` ri_ch01_full / lotm_ch01_full)

| feature | built? | wired? | executed in last run? | code path |
|---|---|---|---|---|
| Character LoRAs (body1/body2 files exist in data/novels/RI/loras) | yes | parameter exists, never passed | NO: `run_autonomous_suite.py` has no `mc_lora_path` argument (grep: 0 hits) so `use_mc` is False | `auto_panel_engine.py:863-864,934-949,1038-1059` |
| Anchor face detailer (zero-LoRA, DetailJob) | yes | yes | yes | `auto_panel_engine.py:~971-993`, `zimage_runner.render_face_detail_batch` |
| Best-of-N + rerank | no | no | no: one render per panel plus at most one QA retry | `_needs_retry` `auto_panel_engine.py:1016-1062` |
| Check-and-reroll (VLM QA) | yes | yes | yes, one retry only; gates: prop/setting/collage/scale/border/baked text/extra faces | `auto_panel_engine.py:1016-1063` |
| CCIP identity check-and-redraw | helper only | no | no: `ccip_utils.ccip_sim` used by `derive_fy2.py` and reports, not by the render loop | `ccip_utils.py:104-112` |
| Epoch binding | partial | prompt: `epoch_override` picks the ref (`:981-983`) and cues (`:255-330`) | partial: DB attributes skipped for multi-epoch (d98c0137) but `merge_fact_cues` still injects unscoped facts | `auto_panel_engine.py:212,255-330,570-575`; `run_autonomous_suite.py:205` |
| Attire isolation per person | partial | own-garment regex + colourless era attire | partial, text-level only; no per-person region or detailer | `auto_panel_engine.py:~734-745` |
| must_not_show image check | planner/prompt/scrub only | partly | NO per-item VLM check on the image | `auto_panel_engine.py:404,922`; QA keys at `:1016` have no must_not_show |
| World-bible prefix | yes | yes | yes (colourless attire, interiors, light sources) | `auto_panel_engine.py:155,418-422` |
| Style lock (STYLE_ANCHOR, v3 style lead) | yes | yes | yes | `compile_autonomous_prompt` |
| ControlNet / blocking geometry lock | yes | yes | yes | `auto_panel_engine.py:956-969`, `zimage_runner.render_controlnet_batch` |
| Crowd planner (GROUP cast) | partial | `GROUP:` traits exist (`:354`) | partial: groups are drawn as one prompt, no per-person layout | `auto_panel_engine.py:354,697,888` |
| POV discovery staging | yes | yes | yes | `prop_ledger.py`, `plan_autonomous_panels` (dae374fd) |
| Prop interaction ledger | yes | yes | yes | `scripts/ceiling/prop_ledger.py` |
| Regional prompting / per-person inpaint | no | no | no | none |
