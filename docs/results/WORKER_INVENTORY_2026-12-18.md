# EchoTales worker inventory · 18 December 2026

W is ECHOTALES_WORKERS, default 2 and clamped to 1–3. The tables count launches per call or pool, so repeated branches and sequential stages should not be summed. Linux slots cover the shared I/O pools, research CPU pools and admitted GPU sessions for a user in the same /tmp namespace. The Studio request server has its own thread limit. Monitoring threads, subprocess helpers, external tools and the Python resource tracker are listed separately from inference workers.

## Implicit and external launches

- `packages/pipeline/src/echotales/pipeline/__init__.py:11` sets TORCHINDUCTOR_COMPILE_THREADS to 1 before normal Torch initialization. The installed Torch implementation in `torch/_inductor/async_compile.py:147–148` otherwise creates a supervisor and compiler pool. The baseline sample included a group of 16 similarly sized child processes. After the cap that group disappeared.
- `scripts/art/train_character_lora.py:80` requests zero DataLoader subprocesses. No other explicit Python DataLoader pool, joblib Parallel or Gunicorn worker configuration was found in the runtime tree.
- Each managed Ollama server may launch one loaded-model runner. The three managed local launch paths set parallel requests and loaded models to one. Existing independently launched daemons are outside this budget.
- RI's entry script has no explicit process pool. It calls adaptation with three storyboard slots per batch. Rendering releases its GPU owner before embedding or factual vision checks. The Python spawn resource tracker is a single helper, and the VRAM monitor invokes one short-lived nvidia-smi at a time.
- This is a static inventory of Python call sites under packages, scripts, workers and eval, including research and diagnostics. Third-party native threads, shell installers and remote service internals are outside the scan.

## Runtime launches and pool callers

| File and line | Call | Count |
|---|---|---|
| `packages/core/src/echotales/worker_budget.py:92` | `ThreadPoolExecutor` | W maximum, implementation of the pools above |
| `packages/core/src/echotales/worker_budget.py:99` | `ProcessPoolExecutor` | W maximum, implementation of the pools above |
| `packages/pipeline/src/echotales/pipeline/adaptation.py:191` | `ctx.Process` | 1 spawned child |
| `packages/pipeline/src/echotales/pipeline/comic/build.py:244` | `subprocess.Popen cmd` | 1 child per launch |
| `packages/pipeline/src/echotales/pipeline/comic/fetch.py:645` | `io_pool` | max(1, min(3, concurrency)) requested, capped at W |
| `packages/pipeline/src/echotales/pipeline/jobs.py:1145` | `threading.Thread` | 1 thread per invocation |
| `packages/pipeline/src/echotales/pipeline/render/episode.py:388` | `subprocess.Popen cmd` | 1 child per launch |
| `packages/pipeline/src/echotales/pipeline/render/episode.py:592` | `subprocess.Popen cmd` | 1 child per launch |
| `packages/pipeline/src/echotales/pipeline/runtime/admission.py:257` | `threading.Thread` | 1 thread per invocation |
| `packages/pipeline/src/echotales/pipeline/runtime/render_pool.py:60` | `ctx.Process` | 1 spawned child |
| `packages/pipeline/src/echotales/pipeline/runtime/vision_audit.py:164` | `ctx.Process` | 1 spawned child |
| `packages/pipeline/src/echotales/pipeline/runtime/vision_audit.py:58` | `subprocess.Popen ['ollama', 'serve']` | 1 child per launch |
| `packages/pipeline/src/echotales/pipeline/storyboard/production.py:244` | `subprocess.Popen ['ollama', 'serve']` | 1 child per launch |
| `packages/pipeline/src/echotales/pipeline/storyboard/production.py:423` | `multiprocessing.get_context('spawn').Process` | 1 spawned child |
| `packages/pipeline/src/echotales/pipeline/video/local.py:195` | `subprocess.Popen cmd` | 1 child per launch |
| `packages/pipeline/src/echotales/pipeline/video/local.py:206` | `threading.Thread` | 1 thread per invocation |
| `packages/pipeline/src/echotales/pipeline/video/ltx_worker.py:160` | `threading.Thread` | 1 thread per invocation |
| `packages/research/src/echotales/research/experiments/correction_leverage.py:208` | `cpu_pool` | config default 8 requested, capped at W |
| `packages/research/src/echotales/research/experiments/ideal_listener.py:297` | `cpu_pool` | config default 8 requested, capped at W |
| `scripts/ceiling/klein_probe.py:186` | `threading.Thread` | 1 thread per invocation |
| `scripts/chimera/pd_confirm_claude.py:76` | `io_pool` | CLI default 4 requested, capped at W |
| `scripts/chimera/pd_confirm_mine.py:242` | `io_pool` | 14 requested, capped at W |
| `scripts/chimera/pd_confirm_mine.py:273` | `io_pool` | 14 requested, capped at W |
| `scripts/chimera/pd_confirm_mine.py:305` | `io_pool` | 14 requested, capped at W |
| `scripts/chimera/pd_confirm_run.py:120` | `io_pool` | 12 requested, capped at W |
| `scripts/chimera/pd_confirm_run.py:189` | `io_pool` | 12 requested, capped at W |
| `scripts/chimera/pd_confirm_run.py:242` | `io_pool` | 12 requested, capped at W |
| `scripts/chimera/pd_confirm_run.py:273` | `io_pool` | 12 requested, capped at W |
| `scripts/chimera/pd_confirm_select.py:113` | `io_pool` | 4 requested, capped at W |
| `scripts/chimera/pd_e2_stories.py:65` | `io_pool` | CLI default 4 requested, capped at W |
| `scripts/chimera/pd_olmo_corpus_check.py:67` | `io_pool` | 6 requested, capped at W |
| `scripts/chimera/pd_remote_run.py:125` | `io_pool` | CLI default 12 requested, capped at W |
| `scripts/chimera/pd_rf_e2e.py:130` | `io_pool` | 8 requested, capped at W |
| `scripts/chimera/pd_rf_e2e.py:341` | `io_pool` | 8 requested, capped at W |
| `scripts/chimera/pod_router.py:134` | `uvicorn.run` | 1 server, 0 additional workers |
| `scripts/chimera/pod_router.py:74` | `subprocess.Popen command(name)` | 1 child per launch |
| `scripts/demo/run_demo.py:120` | `threading.Thread` | 1 thread per invocation |
| `scripts/diagnostic/part_f.py:107` | `threading.Thread` | 1 thread per invocation |
| `scripts/diagnostic/part_f.py:455` | `subprocess.Popen ['ffmpeg', '-y', '-loglevel', 'error', '-f', 'raw` | 1 child per launch |
| `scripts/diagnostic/part_h.py:59` | `threading.Thread` | 1 thread per invocation |
| `scripts/diagnostic/tts_adapters/_proc.py:52` | `subprocess.Popen [str(self.py), self.module_file, '--worker']` | 1 child per launch |
| `scripts/eval/local_source_build.py:58` | `subprocess.Popen ['ollama', 'serve']` | 1 child per launch |
| `scripts/eval/resources_new_stages.py:107` | `subprocess.Popen [sys.executable, __file__, 'stage', stage]` | 1 child per launch |
| `scripts/eval/resources_new_stages.py:116` | `threading.Thread` | 1 thread per invocation |
| `scripts/eval/ri_chapter_run.py:31` | `adapt_board` | 0 direct children, lazy render stage uses 1 |
| `scripts/eval/ri_memory_probe.py:48` | `threading.Thread` | 1 thread per invocation |
| `scripts/eval/ri_memory_probe.py:53` | `render_stage` | 0 direct children, lazy render stage uses 1 |
| `scripts/eval/ri_pickups.py:68` | `render_stage` | 0 direct children, lazy render stage uses 1 |
| `scripts/eval/run_monitor.py:98` | `subprocess.Popen cmd` | 1 child per launch |
| `scripts/eval/state_qa_compare.py:153` | `threading.Thread` | 1 thread per invocation |
| `scripts/prefix_audit/run_pd_audits.py:39` | `io_pool` | 4 requested, capped at W |
| `scripts/prefix_audit/run_v2_audits.py:46` | `io_pool` | 4 requested, capped at W |
| `scripts/prefix_audit/sweep_anchored.py:41` | `io_pool` | 4 requested, capped at W |
| `scripts/prefix_audit/synthetic_oracle.py:197` | `io_pool` | 3 requested, capped at W |
| `scripts/review/annotation_studio/server.py:610` | `_BoundedServer` | up to W request threads |

## Synchronous commands and probes

| File and line | Call | Count |
|---|---|---|
| `packages/pipeline/src/echotales/pipeline/assets/character_ref.py:422` | `subprocess.run ['ollama', 'stop', 'qwen2.5vl:3b']` | 1 synchronous child |
| `packages/pipeline/src/echotales/pipeline/compositor/engine.py:151` | `subprocess.run cmd_h` | 1 synchronous child |
| `packages/pipeline/src/echotales/pipeline/compositor/engine.py:293` | `subprocess.run cmd` | 1 synchronous child |
| `packages/pipeline/src/echotales/pipeline/compositor/engine.py:352` | `subprocess.run cmd` | 1 synchronous child |
| `packages/pipeline/src/echotales/pipeline/compositor/engine.py:377` | `subprocess.run cmd_bgm` | 1 synchronous child |
| `packages/pipeline/src/echotales/pipeline/eval/ner_spans.py:525` | `subprocess.run ['git', 'rev-parse', 'HEAD']` | 1 synchronous child |
| `packages/pipeline/src/echotales/pipeline/eval/persist.py:56` | `subprocess.run ['git', 'rev-parse', '--short', 'HEAD']` | 1 synchronous child |
| `packages/pipeline/src/echotales/pipeline/eval/persist.py:68` | `subprocess.run ['git', 'status', '--porcelain']` | 1 synchronous child |
| `packages/pipeline/src/echotales/pipeline/gpu.py:38` | `subprocess.run ['nvidia-smi', '--query-gpu=name,memory.used,memo` | 1 synchronous child |
| `packages/pipeline/src/echotales/pipeline/hwaccel.py:74` | `subprocess.run ['ffmpeg', '-hide_banner', '-loglevel', 'error', ` | 1 synchronous child |
| `packages/pipeline/src/echotales/pipeline/jobs.py:675` | `subprocess.run command` | 1 synchronous child |
| `packages/pipeline/src/echotales/pipeline/llm/client.py:56` | `subprocess.run ['nvidia-smi', '--query-gpu=memory.total', '--for` | 1 synchronous child |
| `packages/pipeline/src/echotales/pipeline/pages/export.py:102` | `subprocess.run [gs_bin, '-sDEVICE=pdfwrite', '-dCompatibilityLev` | 1 synchronous child |
| `packages/pipeline/src/echotales/pipeline/persona/reference_gen.py:706` | `subprocess.run [sys.executable, _img2img_worker.__file__, reques` | 1 synchronous child |
| `packages/pipeline/src/echotales/pipeline/render/anime.py:198` | `subprocess.run ['ffprobe', '-v', 'error', '-count_frames', '-sel` | 1 synchronous child |
| `packages/pipeline/src/echotales/pipeline/render/compose.py:190` | `subprocess.run ['ffmpeg', '-y', '-loglevel', 'error', *args]` | 1 synchronous child |
| `packages/pipeline/src/echotales/pipeline/render/episode.py:418` | `subprocess.run ['ffprobe', '-v', 'error', '-show_entries', 'form` | 1 synchronous child |
| `packages/pipeline/src/echotales/pipeline/render/episode.py:421` | `subprocess.run ['ffmpeg', '-y', '-loglevel', 'error', '-i', str(` | 1 synchronous child |
| `packages/pipeline/src/echotales/pipeline/runtime/admission.py:156` | `subprocess.run ['nvidia-smi', '--query-gpu=memory.used,memory.to` | 1 synchronous child |
| `packages/pipeline/src/echotales/pipeline/runtime/gpu_worker.py:88` | `subprocess.run command` | 1 synchronous child |
| `packages/pipeline/src/echotales/pipeline/storyboard/blocking_3d.py:153` | `subprocess.run [blender_bin, '-b', '-P', tf_path]` | 1 synchronous child |
| `packages/pipeline/src/echotales/pipeline/video/clip_gate.py:123` | `subprocess.run cmd` | 1 synchronous child |
| `packages/pipeline/src/echotales/pipeline/video/clip_gate.py:170` | `subprocess.run cmd` | 1 synchronous child |
| `packages/pipeline/src/echotales/pipeline/video/qa.py:63` | `subprocess.run cmd` | 1 synchronous child |
| `packages/pipeline/src/echotales/pipeline/video/qa.py:89` | `subprocess.check_output cmd` | 1 synchronous child |
| `packages/pipeline/src/echotales/pipeline/voice/export.py:132` | `subprocess.run cmd` | 1 synchronous child |
| `packages/pipeline/src/echotales/pipeline/voice/export.py:204` | `subprocess.run cmd` | 1 synchronous child |
| `packages/pipeline/src/echotales/pipeline/voice/export.py:254` | `subprocess.run cmd` | 1 synchronous child |
| `packages/pipeline/src/echotales/pipeline/voice/pitch.py:44` | `subprocess.run ['ffmpeg', '-hide_banner', '-filters']` | 1 synchronous child |
| `packages/pipeline/src/echotales/pipeline/voice/pitch.py:50` | `subprocess.run ['ffmpeg', '-y', '-loglevel', 'error', '-i', str(` | 1 synchronous child |
| `packages/research/src/echotales/research/datasets/visual_beats.py:158` | `subprocess.run ['nvidia-smi', '--query-gpu=memory.used', '--form` | 1 synchronous child |
| `packages/research/src/echotales/research/datasets/visual_beats.py:210` | `subprocess.run [sys.executable, '-m', 'echotales.research.datase` | 1 synchronous child |
| `packages/research/src/echotales/research/provenance.py:22` | `subprocess.run ['git', *args]` | 1 synchronous child |
| `scripts/art/train_character_lora.py:133` | `subprocess.run full` | 1 synchronous child |
| `scripts/art/train_character_lora.py:93` | `subprocess.run ['nvidia-smi', '--query-gpu=memory.free', '--form` | 1 synchronous child |
| `scripts/ceiling/auto_panel_engine.py:63` | `subprocess.run [exe, 'stop', name]` | 1 synchronous child |
| `scripts/ceiling/klein_probe.py:130` | `subprocess.run ['nvidia-smi', '--query-gpu=memory.used', '--form` | 1 synchronous child |
| `scripts/chimera/md_to_docx.py:96` | `subprocess.run ['soffice', '--headless', '--convert-to', 'docx:M` | 1 synchronous child |
| `scripts/chimera/pd_confirm_claude.py:34` | `subprocess.run ['claude', '-p', '--model', 'sonnet', '--tools', ` | 1 synchronous child |
| `scripts/chimera/pd_e2_stories.py:45` | `subprocess.run ['claude', '-p', '--model', 'sonnet', '--tools', ` | 1 synchronous child |
| `scripts/diagnostic/audio_measure.py:22` | `subprocess.run ['ffmpeg', '-nostats', '-i', str(wav), '-af', 'eb` | 1 synchronous child |
| `scripts/diagnostic/b6_bakeoff.py:88` | `subprocess.run ['nvidia-smi', '--query-gpu=memory.used', '--form` | 1 synchronous child |
| `scripts/diagnostic/part_c_local.py:48` | `subprocess.run ['ollama', 'stop', MODEL]` | 1 synchronous child |
| `scripts/diagnostic/part_f.py:112` | `subprocess.run ['nvidia-smi', '--query-gpu=memory.used', '--form` | 1 synchronous child |
| `scripts/diagnostic/part_f.py:568` | `subprocess.run [sys.executable, str(worker), '--job', str(d / 'j` | 1 synchronous child |
| `scripts/diagnostic/part_f.py:621` | `subprocess.run ['ffmpeg', '-y', '-loglevel', 'error', *ins, '-fi` | 1 synchronous child |
| `scripts/diagnostic/part_g_mix.py:54` | `subprocess.run ['ffmpeg', '-nostats', '-i', str(path), '-af', 'e` | 1 synchronous child |
| `scripts/diagnostic/part_h.py:589` | `subprocess.run ['ffmpeg', '-y', '-loglevel', 'error', *ins, '-i'` | 1 synchronous child |
| `scripts/diagnostic/part_h.py:593` | `subprocess.run ['ffmpeg', '-y', '-loglevel', 'error', '-i', str(` | 1 synchronous child |
| `scripts/diagnostic/part_h.py:596` | `subprocess.run ['ffprobe', '-v', 'error', '-show_entries', 'form` | 1 synchronous child |
| `scripts/diagnostic/part_h.py:64` | `subprocess.run ['nvidia-smi', '--query-gpu=memory.used', '--form` | 1 synchronous child |
| `scripts/diagnostic/part_k1_local.py:91` | `subprocess.run ['ollama', 'stop', MODEL]` | 1 synchronous child |
| `scripts/diagnostic/part_k1_split.py:162` | `subprocess.run ['nvidia-smi', '--query-gpu=memory.used', '--form` | 1 synchronous child |
| `scripts/diagnostic/part_k1_split.py:175` | `subprocess.run ['ollama', 'ps']` | 1 synchronous child |
| `scripts/diagnostic/part_k1_split.py:300` | `subprocess.run ['ollama', 'stop', model]` | 1 synchronous child |
| `scripts/diagnostic/tts_bakeoff.py:106` | `subprocess.run ['ffmpeg', '-nostats', '-i', str(path), '-af', 'e` | 1 synchronous child |
| `scripts/eval/art_bakeoff_v3.py:145` | `subprocess.run ['flock', LOCK, *cmd]` | 1 synchronous child |
| `scripts/eval/art_drama_bakeoff.py:143` | `subprocess.run [sys.executable, str(worker), str(spec)]` | 1 synchronous child |
| `scripts/eval/art_drama_bakeoff.py:199` | `subprocess.run [sys.executable, __file__, '--phase', ph]` | 1 synchronous child |
| `scripts/eval/frontier_gold_driver.py:207` | `subprocess.run cmd` | 1 synchronous child |
| `scripts/eval/ner_realdata_compare.py:60` | `subprocess.check_output ['nvidia-smi', '--query-gpu=memory.used', '--form` | 1 synchronous child |
| `scripts/eval/ner_realdata_compare.py:63` | `subprocess.check_output ['ollama', 'ps']` | 1 synchronous child |
| `scripts/eval/reader_ablation.py:133` | `subprocess.check_output ['git', 'rev-parse', '--short', 'HEAD']` | 1 synchronous child |
| `scripts/eval/reader_ablation.py:152` | `subprocess.check_output ['git', 'rev-parse', '--short', 'HEAD']` | 1 synchronous child |
| `scripts/eval/reader_ablation.py:197` | `subprocess.check_output ['git', 'rev-parse', '--short', 'HEAD']` | 1 synchronous child |
| `scripts/eval/reader_ablation.py:91` | `subprocess.check_output ['git', 'rev-parse', '--short', 'HEAD']` | 1 synchronous child |
| `scripts/eval/resources_new_stages.py:92` | `subprocess.run ['nvidia-smi', '--query-compute-apps=pid,used_mem` | 1 synchronous child |
| `scripts/eval/run_monitor.py:29` | `subprocess.run ['nvidia-smi', '--query-gpu=memory.used,memory.to` | 1 synchronous child |
| `scripts/eval/state_qa_compare.py:158` | `subprocess.run ['nvidia-smi', '--query-gpu=memory.used', '--form` | 1 synchronous child |
| `scripts/eval/wp11_freeze.py:51` | `subprocess.check_output ['git', '-C', str(ROOT), 'rev-parse', 'HEAD']` | 1 synchronous child |
| `scripts/eval/wp11_lib.py:219` | `subprocess.check_output ['git', '-C', str(ROOT), 'rev-parse', 'HEAD']` | 1 synchronous child |
| `scripts/eval/wp13_freeze.py:54` | `subprocess.check_output ['git', '-C', str(ROOT), 'rev-parse', 'HEAD']` | 1 synchronous child |
| `scripts/maintenance/lint_ratchet.py:56` | `subprocess.run cmd` | 1 synchronous child |
| `scripts/paper/supp_rev4_tables.py:76` | `subprocess.run ['git', 'check-ignore', '-q', rel]` | 1 synchronous child |
| `scripts/prefix_audit/llm_audit.py:40` | `subprocess.run ['nvidia-smi', '--query-gpu=memory.used,memory.to` | 1 synchronous child |
| `scripts/prefix_audit/llm_audit.py:45` | `subprocess.run ['pgrep', '-f', 'ollama runner']` | 1 synchronous child |
| `scripts/prefix_audit/run_llm_when_free.py:45` | `subprocess.run ['ollama', 'ps']` | 1 synchronous child |
| `scripts/prefix_audit/run_llm_when_free.py:49` | `subprocess.run ['ollama', 'stop', parts[0]]` | 1 synchronous child |
| `scripts/prefix_audit/run_llm_when_free.py:62` | `subprocess.run [PY, str(HERE / 'llm_audit.py'), '--novel', nid, ` | 1 synchronous child |
| `scripts/prefix_audit/run_pd_audits.py:30` | `subprocess.run cmd` | 1 synchronous child |
| `scripts/prefix_audit/run_v2_audits.py:37` | `subprocess.run cmd` | 1 synchronous child |
| `scripts/prefix_audit/sweep_anchored.py:31` | `subprocess.run [PY, str(WT / 'scripts/prefix_audit/audit.py'), '` | 1 synchronous child |
| `scripts/prefix_audit/synthetic_oracle.py:190` | `subprocess.run [sys.executable, str(Path(__file__)), '--p-anchor` | 1 synchronous child |
| `workers/runpod/lora_trainer/handler.py:102` | `subprocess.run ['python', 'run.py', str(cfg)]` | 1 synchronous child |

## Test harnesses

| File and line | Call | Count |
|---|---|---|
| `packages/pipeline/tests/_anime_helpers.py:54` | `subprocess.run ['ffmpeg', '-y', '-v', 'error', '-f', 'rawvideo',` | 1 synchronous child |
| `packages/pipeline/tests/test_anime.py:49` | `subprocess.run ['ffprobe', '-v', 'error', '-show_entries', 'form` | 1 synchronous child |
| `packages/pipeline/tests/test_autonomous_manhwa_quality.py:360` | `threading.Thread` | 1 thread per invocation |
| `packages/pipeline/tests/test_comic_build.py:116` | `subprocess.run ['ffprobe', '-v', 'error', '-show_entries', 'form` | 1 synchronous child |
| `packages/pipeline/tests/test_comic_fetch.py:70` | `threading.Thread` | 1 thread per invocation |
| `packages/pipeline/tests/test_comic_fetch_surfaces.py:54` | `subprocess.run ['git', 'check-ignore', '-q', 'data/raw/comics/x/` | 1 synchronous child |
| `packages/pipeline/tests/test_corrections_concurrency.py:129` | `threading.Thread` | 1 thread per invocation |
| `packages/pipeline/tests/test_corrections_concurrency.py:147` | `ctx.Process` | 1 spawned child |
| `packages/pipeline/tests/test_count_panels_cv.py:38` | `subprocess.run [sys.executable, str(SCRIPT), str(tmp_path), '--o` | 1 synchronous child |
| `packages/pipeline/tests/test_episode.py:196` | `subprocess.run ['ffprobe', '-v', 'error', '-show_entries', 'form` | 1 synchronous child |
| `packages/pipeline/tests/test_export_attested_facts.py:28` | `subprocess.run [sys.executable, '-m', 'scripts.eval.export_attes` | 1 synchronous child |
| `packages/pipeline/tests/test_export_attested_facts.py:32` | `subprocess.run [sys.executable, '-m', 'scripts.eval.export_attes` | 1 synchronous child |
| `packages/pipeline/tests/test_frontier_verify.py:75` | `subprocess.run [sys.executable, 'scripts/eval/frontier_verify.py` | 1 synchronous child |
| `packages/pipeline/tests/test_ltx_worker.py:102` | `subprocess.run [sys.executable, '-c', code]` | 1 synchronous child |
| `packages/pipeline/tests/test_ltx_worker.py:64` | `subprocess.run [sys.executable, str(local.WORKER_PATH), *args]` | 1 synchronous child |
| `packages/pipeline/tests/test_ltx_worker.py:68` | `subprocess.run [sys.executable, '-c', code]` | 1 synchronous child |
| `packages/pipeline/tests/test_ltx_worker.py:74` | `subprocess.run [sys.executable, '-I', str(local.WORKER_PATH), '-` | 1 synchronous child |
| `packages/pipeline/tests/test_mine_page_decisions.py:28` | `subprocess.run [sys.executable, str(SCRIPT), str(source), '--out` | 1 synchronous child |
| `packages/pipeline/tests/test_mine_page_decisions.py:49` | `subprocess.run [sys.executable, str(SCRIPT), str(source), '--out` | 1 synchronous child |
| `packages/pipeline/tests/test_panel_regen.py:114` | `threading.Thread` | 1 thread per invocation |
| `packages/pipeline/tests/test_reader_cast.py:133` | `threading.Thread` | 1 thread per invocation |
| `packages/pipeline/tests/test_reader_delivery.py:138` | `subprocess.run ['ffprobe', '-v', 'error', '-show_chapters', '-of` | 1 synchronous child |
| `packages/pipeline/tests/test_reference_images_http.py:62` | `threading.Thread` | 1 thread per invocation |
| `packages/pipeline/tests/test_render_compose.py:104` | `subprocess.run ['ffprobe', '-v', 'error', '-show_entries', 'form` | 1 synchronous child |
| `packages/pipeline/tests/test_render_compose.py:131` | `subprocess.run ['ffprobe', '-v', 'error', '-show_entries', 'form` | 1 synchronous child |
| `packages/pipeline/tests/test_research_demo.py:268` | `threading.Thread` | 1 thread per invocation |
| `packages/pipeline/tests/test_review_gate.py:161` | `threading.Thread` | 1 thread per invocation |
| `packages/pipeline/tests/test_security_studio.py:167` | `threading.Thread` | 1 thread per invocation |
| `packages/pipeline/tests/test_security_studio.py:46` | `threading.Thread` | 1 thread per invocation |
| `packages/pipeline/tests/test_setup_script.py:34` | `subprocess.run [str(bindir / 'bash'), str(SCRIPT), '--dry-run', ` | 1 synchronous child |
| `packages/pipeline/tests/test_studio_wiring_routes.py:79` | `threading.Thread` | 1 thread per invocation |
| `packages/pipeline/tests/test_video_engine.py:177` | `subprocess.run ['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-` | 1 synchronous child |
| `packages/pipeline/tests/test_video_engine.py:95` | `subprocess.run ['ffmpeg', '-y', '-f', 'lavfi', '-i', 'testsrc=si` | 1 synchronous child |
| `packages/pipeline/tests/test_webview_review_items.py:63` | `threading.Thread` | 1 thread per invocation |
| `packages/pipeline/tests/test_webview_server_jobs.py:95` | `threading.Thread` | 1 thread per invocation |
| `packages/pipeline/tests/test_webview_server_static_thumbs.py:224` | `threading.Thread` | 1 thread per invocation |
| `packages/pipeline/tests/test_webview_server_static_thumbs.py:347` | `threading.Thread` | 1 thread per invocation |
| `packages/pipeline/tests/test_webview_server_static_thumbs.py:36` | `threading.Thread` | 1 thread per invocation |
| `packages/pipeline/tests/test_webview_server_studio_routes.py:29` | `threading.Thread` | 1 thread per invocation |
| `scripts/ceiling/test_klein_probe.py:18` | `subprocess.run [sys.executable, str(script), '--dry-run']` | 1 synchronous child |
| `scripts/ceiling/test_klein_probe.py:19` | `subprocess.run [sys.executable, str(script)]` | 1 synchronous child |
| `scripts/ceiling/test_klein_scene_render.py:44` | `subprocess.run [sys.executable, '-c', code, '--prompts', str(pro` | 1 synchronous child |
| `scripts/diagnostic/test_dump_stages.py:16` | `subprocess.run [sys.executable, '-m', 'scripts.diagnostic.dump_s` | 1 synchronous child |
| `scripts/diagnostic/test_replan_eval.py:58` | `subprocess.run [sys.executable, '-c', code]` | 1 synchronous child |
| `scripts/eval/test_review_packet.py:54` | `subprocess.run ['node', '-e', script]` | 1 synchronous child |
| `scripts/review/test_annotation_studio.py:198` | `threading.Thread` | 1 thread per invocation |
| `scripts/review/test_annotation_studio.py:316` | `threading.Thread` | 1 thread per invocation |
| `scripts/review/test_multi_novel_studio.py:73` | `threading.Thread` | 1 thread per invocation |
