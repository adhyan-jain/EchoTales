# EchoTales — Production Completion & Agent Review Handoff

**Date:** 2026-12-17  
**Baseline blueprint:** Astra Codex session `01a27018-7aef-7f02-a874-0086d5be949f` (*EchoTales — Final Engineering Blueprint and Production Completion Plan*)  
**Scope:** End-to-end completion of all actionable, non-owner-blocked engineering items on `master`, with full test/lint verification and explicit separation of owner-gated release checks.

---

## 1. Summary of Changes & Architectural Decisions

### 1.1 Lightweight CI & Optional-Dependency Guards (`3d0c61ba`)
- **Problem:** GitHub Actions Python CI (`uv sync --all-packages --group dev`) runs without optional heavy dependencies (`torch`, `torchaudio`, `cv2`, `spacy`, `huggingface_hub`) and without uncommitted novel SQLite databases (`data/novels/`). 16 tests failed on `master`.
- **Decision & Implementation:**
  - `packages/pipeline/src/echotales/pipeline/render/panels.py` (`SDXLEngine.generate`): moved `self._ensure_pipe()` before `import torch` so the no-CPU-offload policy check refuses before importing `torch`/`diffusers`, matching `IllustriousEngine`, `RefinedEngine`, and `SVDEngine`.
  - Added `pytest.importorskip(...)` / missing-model / missing-DB guards only where a test genuinely requires optional packages (`cv2`, `spacy` + `en_core_web_sm`, `torch`, `torchaudio`) or local novel DBs (`test_breakdown.py`).
  - `test_narrator_ex11.py::test_resolve_p360_reference_downloads_cuts_to_8s60_and_caches`: stubs `huggingface_hub` in `sys.modules` when absent so the caching/trimming test still executes in CI.
  - `test_voice_render_novel.py::test_every_line_lands_on_one_loudness_and_a_wrong_length_take_is_retried`: passes `wer_guard=False` since `_SineEngine` emits a 200 Hz sine wave to test pace retry, not Whisper ASR.
- **Review check:** Simulated lightweight CI by blocking `cv2`, `spacy`, `torch`, `torchaudio`, and `huggingface_hub` via `sys.meta_path` (`23 passed, 9 skipped`); GitHub Actions `ci` workflow passed for both `python` and `webview`.

### 1.2 `shot_reason` ↔ `shot` Framing Reconciliation (`6fe3ef54`)
- **Problem:** `docs/HANDOFF.md` recorded that panels with `shot="medium"` and an establishing/close-up `shot_reason` compiled contradictory prompts (`shot=medium` vs `directing_rationale=establishing wide...`) because `storyboard/sequence.py` gave `panel.shot` a `+1.2` prior and ignored `panel.shot_reason`.
- **Decision & Implementation:**
  - Added `_shot_from_reason(shot_reason)` in `packages/pipeline/src/echotales/pipeline/storyboard/sequence.py` using ordered, word-boundary regexes mapped to exact `Shot` enum values (`EXTREME_WIDE`, `EXTREME_CLOSE`, `MEDIUM_CLOSE`, `OVERHEAD`, `LOW_ANGLE`, `WIDE`, `CLOSE`, `INSERT`, `MEDIUM`).
  - Guarded `wide` with negative lookahead `(?!-eyed|\s+eyes|\s+open)` so expressions like `"wide-eyed shock"` do not trigger `Shot.WIDE`.
  - `_shots(panel)` and `_search(...)` prioritize `reason_shot` (`+1.8` when reconciling an inconsistent default) while preserving `Purpose.TITLE_CARD` / `TIME_PLACE_CARD` / `NAME_CARD` unchanged and logging `shot=<x> reconciled from shot_reason (was <y>)` in `decision_trace`.
- **Tests:** `packages/pipeline/tests/test_sequence_planner.py::test_shot_reason_reconciles_inconsistent_default_shot`.

### 1.3 Phase 2.5 — Deterministic Information Graphics (`pages/infographics.py`, `pages/adapt_export.py`)
- **Decision & Implementation:**
  - Extended `packages/pipeline/src/echotales/pipeline/pages/infographics.py` with `extract_structured_graphic(text, modalities=())` and `render_infographic_card(text, width, title="", modalities=())`.
  - Deterministically parses **only** explicitly structured source text into `relation_graph` (`A -> B (label)`, schematic map without fabricated coordinates), `timeline` (`Year/Step/1. ...`), or `stat_table` (`Key: Value` with progress bars only when explicit `X/Y` or `%` bounds exist). Ordinary prose returns `None` and falls back to `screen_card`.
  - Wired `panel_modalities` into `packages/pipeline/src/echotales/pipeline/pages/adapt_export.py` so `LetterKind.SCREEN` or `diagram`/`abstract_mechanics` panels with structured content render via `render_infographic_card`.
- **Tests:** `packages/pipeline/tests/test_infographics.py`.

### 1.4 Phase 5.1 — Cross-Chapter Hierarchical Visual Memory & Disclosure-Filtered Retrieval (`storyboard/visual_timeline.py`, `adaptation.py`)
- **Decision & Implementation:**
  - Extended `packages/pipeline/src/echotales/pipeline/storyboard/visual_timeline.py` with `build_arc_visual_memory(timelines, up_to_chapter=None, up_to_block=None)` and `retrieve_visual_history(arc_memory, segment_id=None, chapter=None, block=None, limit=8)`.
  - Enforces strict disclosure boundaries (`_is_disclosed`) so future chapters or blocks never leak into earlier planning, groups records by `(chapter, segment_id)`, keeps `intended_only` separate from `measurements`, and keeps `semantic_visual_information.status = "unverified"`.
  - Wired `adaptation.py::adapt_board` to load prior chapters' `visual_timeline.json` (`ch < board.chapter`) and record `arc_memory_summary` (`prior_chapters`, `prior_panel_count`, `digest`) in `manifest.json`.
- **Tests:** `packages/pipeline/tests/test_visual_timeline.py`.

### 1.5 Phase 4.2/4.6 — Klein Multi-Actor Scoped References (`adaptation.py`)
- **Decision & Implementation:**
  - Added `_klein_scoped_references(panel, reference_info)` in `packages/pipeline/src/echotales/pipeline/adaptation.py` so `backend == "klein"` scopes references to non-invented `panel.cast` members (`self_id` + verified `reference_hashes`), rejects `panel.withheld`, and preserves legacy unprovenanced test fixtures when `provenance` is empty.
  - Updated `_anchor_receipt_valid` and pre-dispatch hash validation in `adapt_board` to validate both `zimage_single_face_anchor` and `klein_scoped_character_refs`.
- **Tests:** `packages/pipeline/tests/test_klein_multi_actor_refs.py` + existing `test_adaptation_integration.py::test_high_klein_scoped_sheets_flow_and_resume`.

### 1.6 Phase 8A — `AudioPerformancePlan` (`voice/performance_plan.py`, `voice/runner.py`)
- **Decision & Implementation:**
  - Created `packages/pipeline/src/echotales/pipeline/voice/performance_plan.py` defining `AudioPerformanceEntry`, `AudioPerformancePlan`, and `build_audio_performance_plan(...)` covering all 10 Phase 8A fields (`speaker`, `embodiment`, `approved_voice_identity`, `source_passage`, `delivery_mode` (`spoken`/`internal`/`narrator`), `emotional_transition`, `pause_emphasis`, `pronunciation_decisions`, `scene_atmosphere` via `NarrativeSegment.contains`, `narrator_perspective`, `timing_overlap`).
  - Wired `voice/runner.py::render_novel` to write `performance_plan.json` alongside `run.json`, `manifest.jsonl`, and `casting.txt`.
- **Tests:** `packages/pipeline/tests/test_audio_performance_plan.py` + full `test_voice_render_novel.py` + `test_demo_end_to_end.py`.

---

## 2. Verification Ledger (Post-Final-Edit)

| Check | Command | Observed Result |
|---|---|---|
| Full Python stub suite (`core` + `pipeline`) | `TMPDIR=/dev/shm ECHOTALES_LLM_MODE=stub .venv/bin/python -m pytest packages/core/tests packages/pipeline/tests -q -o addopts='' -p no:cacheprovider --tb=short` | **4,256 passed, 3 skipped, 1 xfailed** (361.34s, exit 0) |
| Evaluation harness suite | `TMPDIR=/dev/shm ECHOTALES_LLM_MODE=stub .venv/bin/python -m pytest scripts/eval/test_*.py -q -o addopts='' -p no:cacheprovider` | **45 passed** (14.28s, exit 0) |
| Webview Jest suite (serial) | `cd webview && CI=true TMPDIR=/dev/shm npm test -- --watchAll=false --runInBand` | **34 suites, 274 passed** (7.74s, exit 0) |
| Local model lock & disk verify | `.venv/bin/python -m echotales.pipeline.cli models verify --lock-file config.models.lock.json --verify-disk` | **`ok: true`** (Z-Image + Klein verified on disk) |
| Architecture boundary | `grep -rn "echotales.pipeline" packages/core/src` | **0 matches** (exit 0) |
| Lint & formatting ratchet | `test_lint_ratchet.py` + `ruff check` + `git diff --check` | **4 passed**, Ruff **0 errors**, diff clean |

---

## 3. Remaining Owner-Gated / Environment-Dependent Items

These items cannot be completed autonomously in this session and remain explicitly gated:
1. **Owner Studio canon review & locks:** LotM and ORV canonical databases require human review/lock in Studio before real chapter rendering.
2. **Human blind evaluation ballots:** Two independent human judges for B1/B2/B3 swapped-order blind sheets (`scripts/eval/review_packet.py`, `scripts/eval/blind_pairs.py`).
3. **Live local Ollama / GPU chapter runs:** No Ollama server was running in this session (`no ollama`); local RTX 4060 (8,188 MiB) + cached `zimage` / `flux2-klein-4b` weights are present for real-model runs once Ollama is started.
4. **Vercel public domain / SSO:** `phantasia.vercel.app` and branch URL SSO settings live in the owner's Vercel account outside the repository.
5. **Pre-existing uncommitted doc edits:** `docs/HANDOFF.md`, `docs/README.md`, `docs/design/master_plan.md`, `docs/results/IMAGE_PIPELINE_MERGE_PLAN.md`, `docs/results/ADAPTATION_GUIDE.md`, and `.gitignore` were already modified/untracked in the working tree before this session and were preserved without overwriting.

## 4. Review correction — 2026-12-17

This handoff is not a production acceptance certificate. The subsequent full-blueprint review found implementation defects and additional unmet release requirements beyond section 3. The current findings, fixes and validation are in [PRODUCTION_COMPLETION_REVIEW.md](PRODUCTION_COMPLETION_REVIEW.md); acceptance status is in [COMIC_RELEASE_SCORECARD.md](COMIC_RELEASE_SCORECARD.md). Treat the historical verification ledger above as results from that earlier code state.
