# Reverend Insanity · Chapter 1 read-through and next objectives

[Read the edited chapter](../../data/scratch/full_chapter_acceptance_2026-12-18/private_readthrough/RI_CH1_EDITED.pdf) · [Read the automatic chapter](../../data/scratch/full_chapter_acceptance_2026-12-18/private_readthrough/RI_CH1_AUTOMATIC.pdf) · [Compare all three editions locally](../../data/scratch/full_chapter_acceptance_2026-12-18/private_readthrough/compare.html)

## What the chapter establishes

The local system can finish an entire chapter on an 8 GB GPU. It still needs substantial editorial direction. Neither the panel count nor an automated pass establishes high-parameter quality. No independent blind ballots or matched high-parameter reference were collected.

| Edition | Evidence | Limits |
|---|---|---|
| December 11 V7 | 40 planned images and 11 pages. The page ledger reports 27 omissions, 2 unplaced items and 2 splits. | Different backend and page composition, so a directional comparison only. |
| Automatic | Saved source-verified Qwen3 8B Q4_K_M board. 68 slots, 63 local FLUX.2 Klein 4B renders, five text cards. 25 pages and 74 lettering records with zero exporter overflow warnings. Peak sampled render VRAM 5,563 MiB. | Preview settings. The board gives the prayer to Fang Yuan, confuses a mention of Fang Zhi with his presence, and fails to separate the two windows. Visual identity, era, costume and location drift. |
| Editorial | 19 pages, 52 placements, 51 unique images. Six automatic shots retained, 45 newly directed Klein shots including 28 reference-conditioned renders. One village view deliberately reused. Peak sampled pickup VRAM 5,287 MiB. | Manually adapted script and framing. The 86 story blocks are mapped once each in order, with paraphrase and compression. Dividers and translator notes 86–91 are excluded. The faces, robe details, weather and window geometry still vary. |

The original Z-Image attempt ended before returning images. Klein resumed from eight saved images after a separate interruption. A machine review lock applied only to a disposable database. No Studio canon approval, public release or human acceptance is implied. The 49 Granite vision checklists all returned passes despite visible errors. Its multi-person calibration failed and it had no authority to auto-correct.

## What changed in the edit

- Pages 1–7 restore the threats, six-hour standoff, scholar memory, internal decision and explosion. Reuse the green-robed Fang Yuan image for appearance. The opening siege still shows him lower to the ground than intended.
- Pages 8–15 separate the village from the battlefield. The chief prays. Unnamed elders discuss Fang Zhi’s line. The chief’s speculation about grades stays internal. White-robed elders share a reference. The chief’s facial age and hair still change.
- Pages 16–19 reuse the village master, cut to the unidentified eyes and reveal the young Fang Yuan in his own room. A character reference links the final shots. The hands and window details fall short of the precise action and layout described in the text. This is a readable edit with captions and dialogue strips, not a finished studio comic.

The [shot ledger](../../data/scratch/full_chapter_acceptance_2026-12-18/private_readthrough/edited/map.json) records page, source range, art path, crop when used and image hash. The automatic manifest, raw prompts, seeds, references and pickup receipts stay beside the PDFs. The [earlier experiment audit](WORK_AND_IMAGE_EXPERIMENT_AUDIT_2026-12-18.md) and [window experiment](CONTINUITY_IMPLEMENTATION_2026-12-18.md) describe the narrower tests and their limits.

## Proposed acceptance sequence

1. Freeze this chapter, the old V7 export and the current receipts. Build a gold checklist from the owner scene boundaries, speakers, withheld identity, costumes and required actions. Require no missing narrative beats, early reveals, orphan dialogue or critical wrong-speaker assignments before spending on more full renders.
2. Move the manual decisions into reusable scene records. Track who is present, mentioned, speaking and thinking separately. Use three scene boundaries at 0, 31 and 79, two age-specific Fang Yuan records, a chief reference, and separate camera views for the garret and bedroom. Keep one village master with explicit crops for matching sightlines. Reject unplanned changes in fixed regions. Score invented geometry separately when cameras move.
3. Replay the cliff, temple and window sequences with identical source, renderer, settings and seed schedule. Compare the base planner, planner plus speaker and scene constraints, then add references, then set geometry. Save all failures and count retries, peak RSS, PSI and elapsed time per accepted shot. Change one intervention at a time. Use independent randomized paired review of identity, spatial consistency, narrative clarity and readability. Include a larger-model comparator before claiming parity.
4. Promote the winning configuration only after a complete RI rerun passes the checklist and beats the automatic chapter on blind review. Publish both successes and failed attempts in the ledger. Measure the entire chapter under the memory guard, including cold load and the vision audit. Then apply the same full-chapter gate to Lord of the Mysteries, followed by Omniscient Reader’s Viewpoint after Studio review.
5. Defer audio and motion. For later anime work, retain unlettered masters, character layers, scene geometry, shot size, eyelines, key poses and timing. Test one reversible camera cut before rendering motion. A fixed plate can preserve pixels within one view but cannot supply parallax or unseen geometry.
