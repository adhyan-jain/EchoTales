# Review fixes and externalized-reasoning demonstration — 2026-12-18

## Scope

Closes the six correctness findings reported against `69514b4f`, with audio limited to the minimum existing integration. The user's primary objective remains demonstrating better image adaptation through externalized reasoning with small local models. Future manga-to-anime work is planned in [the directing roadmap](../design/EXTERNALIZED_DIRECTING_AND_MANGA_ANIME_PLAN.md); it is not presented as an implemented anime system.

| Finding | Change |
|---|---|
| Embodiment bypassed observer/timeline/interval rules | Use core `StateResolver`, reader disclosure cutoff and certain intervals; consult explicit story-frame coordinates; retain ambiguity for unresolved ranges; return stable IDs rather than potentially revealing labels |
| Multi-actor B2 supplied unequal conditioning | Classify these runs as unmatched capability probes; exclude them from matched blind comparisons and successful sequence counts |
| B3 paired unrelated page content and discarded tails | Pair complete spans ending at shared page boundaries, preserving every panel and page; export comparison group identities |
| Failed disk verification reported success | Reject lock creation before replacement, preserve an existing freeze, return a failed CLI status; reject a recorded failure even without fresh disk verification |
| Model inventory lacked byte identity and runtime enforcement | Freeze text-model content digest, installed audio/ASR/CLIP snapshots and all their cached file hashes, Klein manifest digest and runtime package versions; validate active roles before inference; load TTS/ASR from those verified local artifacts |
| B2 sequence coverage counted incomplete groups | Enforce shot/sequence shortfall flags even without sequence IDs; count only complete, matched groups with at least two successful shots |

Also added interrupted-publication recovery tests across design, storyboard, sequence, manifest, spatial plan, lettering receipts and visual timeline, in addition to existing export/sequence/corrupt-image checks. These are synthetic stage-publication tests, not certification of forced process death at every possible instruction.

Pronunciation choices now have an explicit synthesis input, while original source text remains in the performance plan. The final chapter line records zero trailing gap. No live audio-model rendering was undertaken.

## Real local comic path

An original two-paragraph fixture was run through `scripts/eval/adaptation_smoke.py --backend zimage --qwen --quality preview` under a `MemorySwapMax=0` systemd scope with Hugging Face offline flags. An initial attempt outside that scope was refused by the runtime guard; the guard was retained.

Observed successful run:

- Qwen3 8B, no fallback, one director call, three source-linked panels.
- Qwen sampled device-wide peak: **6,168 MiB**.
- Z-Image sampled device-wide peak: **7,027 MiB**.
- Hardware total: **8,188 MiB**, admission ceiling **7,680 MiB**.
- Comic and webtoon exports completed; image hashes checked.
- Resume reused accepted renders and preserved their hashes.
- Run directory: `/tmp/echotales-reasoning-demo/run-kkecmpts/novels/smoke-lantern/adaptations/ch1/v1`.
- Operational log: `/tmp/echotales-live-reasoning-demo.log`.

These are sampled operational results, not a hardware quota or a visual-quality pass. Visual inspection found a concrete error: the third image depicts long hair and a hairbrush-like tool despite source short hair and an action of brushing hair away from clothing. It also treats the lantern flower as a literal lantern. The pipeline must improve action/object disambiguation and actual-image verification; successful source linking does not prove pixel fidelity.

## Reasoning comparison

`scripts/eval/reasoning_ablation.py` freezes a completed adaptation and replays the same renderer, final seeds, dimensions, reference images and controls with source-only text replacing compiled visual prompts. The freeze binds original source, accepted images, dispatch requests and conditioning hashes. The output contains sealed swapped-order blind sheets. It rejects altered supported images or conditioning.

This isolates compiled prompt/source allocation effects with shared conditioning. It does not isolate retrieval or reference-design benefits, and it does not constitute independent visual preference evidence. The six-scene four-configuration pilot in the roadmap is the broader test needed before asserting the core quality objective is achieved.

## Validation

- Affected production/model-lock/recovery/audio/B2/B3 suites: **97 passed**.
- New stage-publication/model-lock/scope and comparison regressions passed.
- Lint ratchet: **4 passed**, without raising its baseline.
- Final broad-suite and live comparison results are recorded below after completion.
