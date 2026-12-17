# Comic production architecture

Reviewed 2026-12-17 against Astra blueprint sections 18 and 23. Status: limited draft; this document is not release approval.

The packaged adaptation entry point is `packages/pipeline/src/echotales/pipeline/adaptation.py`. Source-backed storyboards flow through `storyboard/sequence.py`, design and spatial planning, protected semantic prompt compilation, `render/engine.py`, image observations, lettering, and comic/webtoon exports. `storyboard/schema.py` defines intended panels; accepted image receipts and `storyboard/visual_timeline.py` describe realized artifacts separately. Images do not establish source truth.

`render/engine.py` dispatches explicit `stub`, `zimage`, and `klein` backends. `workers_contract.py` defines worker requests; worker receipts bind prompts, model declarations, timing, references and resulting images. `runtime_policy.py` restricts production providers; `runtime/admission.py` verifies renderer files and admission prerequisites. Cooperative GPU leases and sampled monitoring do not establish a hard device-wide allocation quota.

Adaptation artifacts include `manifest.json`, `sequence.json`, `panel_plan.jsonl`, `design.json`, `spatial.json`, `attempts.jsonl`, lettering receipts and `visual_timeline.json`. Existing rendering, regeneration, CLI and Studio compatibility surfaces remain subject to regression checks; retaining compatibility code is not evidence that every legacy path has been retired.

## Open architecture acceptance

Verify all user entry points share the intended engine, and complete real interruption/recovery tests. Cross-chapter image-memory consumption requires verification beyond summary metadata. Semantic observations remain unverified unless separately supported. No claim of full production-path retirement or frontier quality follows from stub tests.

See [adaptation guide](../results/ADAPTATION_GUIDE.md), [contract](ADAPTATION_CONTRACT.md), and [release scorecard](../results/COMIC_RELEASE_SCORECARD.md).
