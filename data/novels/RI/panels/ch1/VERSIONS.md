# ch1 panel version index

**Purpose: render-output tracking only.** This is the *only* place a
render version number (`v44`, `v51`, `v54`, ...) gets recorded — never a
HANDOFF/EVOLUTION section number, and never assume a section number
identifies a render version or vice versa. If a version referenced
elsewhere isn't listed here as its own `## vN...` entry, that's a real
documentation gap to fix here, not evidence the version never existed
(render output is gitignored — check the actual directory on disk before
concluding a version doesn't exist).

Why this exists: `v10`-`v40` (31 directories) have bare numeric names with
no link back to HANDOFF.md's fix log, and HANDOFF itself only names a
version number in 5 of its 21 sections. Looking at the directory told you
nothing. This file is the missing link — what was tried, in enough detail
to know what you're actually looking at, and an honest verdict, blunt and
from a viewer's point of view, not a metric.

Going forward (adopted 2026-08-25): every new version directory gets a
short descriptive suffix like `v1`-`v9` originally had (e.g.
`v44_carry-forward-cast-fix`), and an entry gets added here at the same
time — not after. See CLAUDE.md's "Versioned output directories" note.

---

## v1_per-paragraph-89panels — 2026-08-13

**What was tried:** the first real generation run, before any panel-budget
logic existed. One image per paragraph-level block, no merging of
consecutive blocks into a single "beat."

**Verdict:** 89 panels for one chapter — a wall of near-duplicate images,
most of them showing the same moment a paragraph apart. This is the
concrete number HANDOFF cites as the reason `render/beats.py` (later
`render/scenes.py`) exists at all. Not worth opening unless you specifically
want to see the "no budgeting" baseline.

## v2_14panel-drama-weighted — 2026-08-15

**What was tried:** panel count cut to 14/chapter, with selection weighted
toward the most dramatic beats rather than one-per-paragraph.

**Verdict:** A real improvement in count, but this predates every director
and cast-scoping fix documented below — expect wrong or missing characters,
no `1boy`/headcount steering tags at all (that bug wasn't found until
v34/4.42), and appearance clauses that may not match canon. Judge it only
on "does the panel count/selection make sense," nothing else.

## v3_70panel-no-director — 2026-08-15

**What was tried:** the mechanical (non-LLM) prompt assembler at a
70-panel budget, LLM director explicitly off (`--no-director`).

**Verdict:** HANDOFF's own framing: grammatical prompts that are "about
nothing" — cast tags, a truncated slice of narration, a locale from a
keyword table, stapled together with no comprehension of what's actually
happening in the beat. This is the deliberate baseline the director path
was built to beat, not a candidate for "final" output.

## v4_scene-grouped-no-conditioning — 2026-08-15

**What was tried:** the first scene-grouping pass — multiple blocks
sharing cast/place/timeline collapsed down to fewer images instead of one
per block — but with no reference-image conditioning wired in yet.

**Verdict:** Right structural idea (this is the ancestor of today's
`render/scenes.py::group_scenes`), but expect a character's face/identity
to drift between panels since nothing is holding it consistent yet.

## v5_pre-mob-scene-fix — 2026-08-15

**What was tried:** nothing new — a snapshot taken deliberately just
*before* a crowd/mob-scene fix landed, kept as a before/after comparison
point.

**Verdict:** Expect the crowd bug this snapshot precedes to still be
present (a scene with a mob asserting "many people present" onto every
panel in it, not just a dedicated crowd cut — the same class of bug fixed
properly later in v35-v37/4.46). Not a fix in itself.

## v6_pre-solo-tag-fix — 2026-08-15

**What was tried:** same pattern as v5 — a before-snapshot, this time
ahead of a fix to how a single/solo character gets tagged in the prompt.

**Verdict:** A baseline marker, not an improvement. Don't judge the project
by this one; it exists specifically to show what came before the fix.

## v7_pre-appearance-fixes — 2026-08-15

**What was tried:** another before-snapshot, taken ahead of a round of
appearance-clause fixes (the work that eventually became the
citation-grounded extraction pipeline in `resolve/appearance_extract.py`,
fixed properly in v40/4.49).

**Verdict:** Appearance data here is likely wrong or missing outright —
this is "before," not "after."

## v8_long-character-clause — 2026-08-17

**What was tried:** a full, detailed appearance clause (hair, eyes,
build, attire, all of it) embedded per character in every panel prompt.

**Verdict:** Reverted one version later. CLIP's prompt budget is 77
tokens, and a long clause spent most of it on one face — crowding out
setting, lighting, and the scene's own locale. If a panel from this
version shows a correct-looking character against a blank or generic
background, this is why.

## v9_short-clause-scene-restored — 2026-08-17

**What was tried:** the direct fix for v8 — condensed the appearance
clause to only the most discriminating features (`condense_clause`),
freeing the tokens that setting/lighting/locale need, and restored the
scene context that got crowded out.

**Verdict:** The actual fix v8 was reaching for. This condense-and-budget
approach is still how the pipeline works today (`persona/prompt.py`).

## v10-v27 — 2026-08-17 — UNDOCUMENTED

**What was tried:** genuinely unknown. 18 separate version directories —
half the entire history of this chapter's renders — were generated in a
single day with **zero corresponding HANDOFF entry** (HANDOFF has no
section dated 2026-08-17 at all) and no descriptive filename to go on
either. `git log` doesn't help either: a render's version number is a
runtime artifact, not a commit, so there's no reliable way to tie a
specific `vN` directory back to a specific code state after the fact
without re-running old commits against this exact chapter and comparing
output by eye.

**Verdict:** Unknown, and I'm not going to guess a plausible-sounding
story to fill this gap — that would be worse than admitting it's missing.
If you genuinely need to know what changed across these 18 versions, the
honest path is a manual diff of the prompts/images themselves, because no
one wrote down what happened. This is the single biggest concrete gap in
the project's documentation, and the direct answer to "why do we have this
many versions of the same chapter" — for this stretch, nobody kept a log.

## v28-v32 — 2026-08-18 — HANDOFF 4.40

**What was tried:** root-caused the "the images are irrelevant" complaint
as structural, not a director or checkpoint failure. Panel slots were
being assigned by content type alone (narration → establishing shot,
dialogue → close-up), so a scene of any length produced at most three
images, each anchored to whichever block first claimed that slot.
Measured directly on this exact chapter: **22 panels covering 92 blocks,
with individual panels covering 12 and 16 consecutive blocks of
narration** — sixteen blocks' worth of audio playing over one static
picture of the scene's opening moment. Fixed by chunking a scene's blocks
into groups of `_MAX_BLOCKS_PER_PANEL=4`, each chunk getting its own
director call and its own beat-specific prose.

**Verdict:** A real, measured relevance improvement — the picture now
changes roughly as often as the audio actually moves the scene forward,
instead of holding on one frame for sixteen blocks. Casting was still
broken throughout this batch (see v33 immediately after) — a scene-wide
cast-scoping bug hadn't been found yet, so expect characters appearing in
scenes they're not actually in.

## v33 — 2026-08-19 — HANDOFF 4.41

**What was tried:** fixed the cast-leakage bug v28-v32 still had —
`get_panel_cast` was scoped to the whole scene's block range, and since
the protagonist appears *somewhere* in nearly every scene, a chunk of
clan elders gossiping about an unrelated third party got handed him as
cast, and the director dutifully wrote him into a scene he isn't in.
Cast/presence now resolves from the panel's own blocks, not the scene's.
Also fixed: panel filenames were ordered by lead block number rather than
play order (`block0021`/`block0026`/`block0047` interleaved across
scenes in a directory listing), and role words got faction-qualified.

**Verdict:** Fixes one specific, confirmed instance of "wrong character
shown in a scene they aren't in." But this render still has the
count-tag/gender bug live (fixed one version later, in v34) — expect
panels here to potentially render as the wrong gender regardless of what
the prose says.

## v34 — 2026-08-20 — HANDOFF 4.42/4.43

**What was tried:** found and fixed the count-tag bug — HANDOFF's own
words: **"the bug that invalidated most of this session's visual
output."** The director's prompt-composition path (`Direction.
to_image_prompt`) built its string from action/cast/setting/lighting/mood
with no Danbooru-style count tag at all, while the mechanical assembler
put `1boy, male focus` at the very front. These checkpoints weight count
tags far above English phrasing, so every director-written panel fell
back to the checkpoint's training prior — overwhelmingly female — no
matter how plainly the prose said "he." Fixed, then a deliberately small,
targeted bake-off: 5 real ch1 panels on NoobAI-XL vs. the then-default
two-pass `refined` engine.

**Verdict:** This is the fix line to remember — **any earlier version
that went through the LLM director path should be assumed to have this
gender bug**, independent of anything else that version got right.
NoobAI-XL came out of the bake-off looking better for single-character
shots specifically; crowd/establishing shots did not (a limitation that
took several more sessions to actually work around).

## v35-v37 — 2026-08-21 — HANDOFF 4.45/4.46

**What was tried:** one-panel-at-a-time verification (rather than a full
chapter) found the director's own composition collapsing to "stands
alone" under any multi-subject prompt — three separate prompt-engineering
attempts to fix multi-subject composition directly all failed; switching
to solo framing worked on the first try, confirming a checkpoint ceiling
rather than a wording problem. Separately, a second real bug: the
crowd-context clause ("many people present... surrounding him") had no
`is_crowd_cut` gate, so it was getting stapled onto *every* slot in a
mob scene, including the main solo-subject slot — the crowd was being
asserted twice, and the solo slot never got a chance to actually be solo.

**Verdict:** The double-injection bug is a real, verified fix. But 4.46 is
explicit that the *remaining* gap on this chapter's block 0 after the fix
is "the checkpoint ceiling working as expected, not a new bug" — this
version cannot yet compose a correct multi-character confrontation scene,
and that's expected, not a regression to chase further here.

## v38-v39 — 2026-08-21 — HANDOFF 4.47/4.48

**What was tried:** three more code fixes shipped this round; root-caused
a prompt-token-ordering bug where the style anchor (`STYLE_ANCHOR`, the
few words that decide "this is ink painting, not a 3D render") was
getting silently defeated by truncation when it wasn't placed first.

**Verdict:** Three open visual defects were still on record after this
round per 4.48's own scoping note — this is "improving, precisely
diagnosed," not "solved." Read 4.47 and 4.48 directly before trusting
anything specific about this version's output.

## v40 — 2026-08-22 — HANDOFF 4.49

**What was tried:** two things at once. First, the appearance-extraction
contamination fix — the old grounding check asked "does this word appear
anywhere in the 60 pooled passages," which let a bystander's "green eyes"
two sentences away get attributed to the actual target; verified on a
scratch DB copy that this brought `typical_attire` contamination from
16/16 characters down to 0. Second — and unplanned — actually running this
render surfaced a new, worse bug: the director inventing **Bai Ning
Bing**, a real character who isn't introduced for another 107 chapters,
as present and PRESENT-tagged in chapter 1, because nothing constrained
the director's naming to the beat's actual cast.

**Verdict:** Mixed, and don't treat this as clean. The attire fix is real
and verified elsewhere (not in this specific render — it used the
already-contaminated production DB). This render itself still has the
Bai Ning Bing hallucination in it; it's the version that *found* that bug,
not the one that fixed it.

## v41_stub-director-validation — 2026-08-23 — HANDOFF 4.50

**What was tried:** verification that the CAST-constraint prompt rule +
a post-call fabrication validator (built to fix v40's Bai Ning Bing bug)
actually works. Run with `--image-engine stub` deliberately —
**solid-colour placeholder PNGs, not real pictures** — specifically to
check the director's *text* output cheaply, with no GPU cost.

**Verdict:** Confirms the fix in text: 0 Bai Ning Bing occurrences across
21 panels' worth of final prompts, checked directly against the cached
prompt data, not just the log. But there is nothing to look at as an
image here — opening this expecting a picture is the wrong expectation,
and asking for it caused exactly that confusion the first time around.

## v42 — 2026-08-23

**What was tried:** an interrupted real (NoobAI) render, stopped mid-run
by an explicit kill before it finished loading/generating past its first
few panels.

**Verdict:** 3 real panels only, and not representative of anything —
purely an accident of a kill command landing after some output had
already been written to disk. Don't read anything into this one.

## v43 (deleted once, then reused) — 2026-08-25

**What was tried:** two separate things landed in this slot. First: a
repeat of the stub-only casting verification (32 placeholder panels,
same mistake as v41 — reused for speed without noticing that's not what
was being asked for) — this was deleted after the second complaint about
receiving placeholders instead of images. Then: a real, deliberately
small NoobAI render (`--block-range 0-15 --max-panels 2`) specifically
verifying the empty-cast carry-forward fix — beats with no PRESENT-mode
character mention no longer fall back to *any* mention in their own
blocks (the confirmed mechanism behind "every panel is Fang Yuan," since
he's referenced in dialogue constantly even in scenes he's not
physically in). Confirmed directly against the real mention data: the
specific blocks (0-3) that used to wrongly cast him via a dialogue-only
reference now correctly show no character.

**Verdict:** The real v43 (6 panels) is a small, honest before/after
check of one specific fix, not a finished-chapter render — open it
expecting exactly that scope, nothing more.

## v44_appearance-precedence-fix — 2026-08-26

**What was tried:** a prompt-composition audit (separate from the casting
fixes above) found the beat's static wiki-canon appearance clause
(`data/RI/canon/wiki-appearance.json`'s `typical_attire: "white robes"`)
was being restated unconditionally on every panel, even when the block's
own narration described a contradicting physical state — chapter 1 blocks
5/9/13 read "deep green robes... torn to shreds," "covered in blood,"
"disheveled hair," but the v43 prompts asserted pristine white robes
regardless. Fix: `character_looks` now splits the appearance clause into
an identity part (hair/eyes/build — never overridden) and a separate
attire/condition part built from the block's own narration when it states
a transient physical state, falling back to canon attire otherwise. The
two are threaded through as independent parts (`Direction.conditions`) so
`fit_to_budget` can drop one without the other.

**First attempt regressed, badly.** An interrupted subagent session (hit
its account session limit mid-task) left half-applied code that merged
the transient override into the *same* string as hair/eyes/build. That
single oversized part got skipped by `fit_to_budget` wholesale under
budget pressure — losing the character's identity entirely on 3/3 test
panels, worse than the original bug. Caught by direct inspection of the
cached prompts before shipping, not by the subagent (its work was never
verified against a real render). That broken intermediate output briefly
occupied this `v44`/`v45` slot and was deleted.

**What actually shipped, verified against a real NoobAI render
(`--block-range 0-15 --max-panels 2`) after fixing the regression:**
splitting identity and condition into independent, separately-droppable
prompt parts, shortening the newly-added `framing` clause (it does not
need to be a full sentence), and capping the condition clause's own
length — because giving `framing` and `conditions` a place in the prompt
at all (neither existed in v43) used up enough of CLIP's 77-token budget
that identity was the one being dropped, not condition, until reordered
and shortened. Verified: identity clause present in 6/6 real render
panels (was 0/3 in the broken intermediate v44/v45); all 6 final prompts
measured under 77 tokens with the real CLIP tokenizer (was 80/77 for one
panel pre-fix). The attire/condition override itself is genuinely
best-effort under the remaining budget: it survived in 1/3 target panels
(block 13's "gravely wounded") and was dropped in 2/3 (blocks 5, 9) when
the director's own action/layout text for that beat left no room.

**Verdict, looked at as images, not just prompts: the fix did not
achieve what was asked.** Blocks 5, 9, and 13 still render as
near-identical clean, undamaged portraits — same pose, same pristine
robes, no visible blood or tears in any of the three, including block 13
whose *prompt* does contain "gravely wounded." The prompt-composition
bug (canon overriding local narration) is real and is now correctly
fixed at the text level, but two things stand in the way of it showing up
on screen: the 77-token budget means the override text often doesn't
survive at all, and even the one panel where it did survive shows the
checkpoint not responding to "wounded" as a strong enough visual cue
against its own training bias toward clean formal robes. Fixing the
prompt was necessary but not sufficient — the next thread (not started
here) is either freeing more budget for the condition clause specifically,
or finding a stronger/differently-weighted way to cue visible damage on
this checkpoint (a dedicated negative-prompt term against "clean robes",
or testing whether Danbooru-style damage tags outperform plain English
the way `1boy` outperforms "male" for headcount).

## v45-v51 — 2026-08-26/27 — UNDOCUMENTED

**What was tried:** genuinely unknown, same gap as v10-v27 above. Seven
directories exist on disk (v45: 8 panels, v46: 2, v47: 1, v48: 7, v49: 48,
v50: 48, v51: 48; mtimes 2026-08-26/27) with no corresponding HANDOFF
entry and no descriptive suffix. v51 is the last of these and is real —
confirmed by direct file audit (48 real panels) during the SceneState
session (HANDOFF, session of 2026-08-29) after an earlier pass in that
same session wrongly concluded it didn't exist by checking only `git log`
(render output is gitignored, so absence from git history proves
nothing). v49-v51 sharing a full 48-panel count suggests they're
consecutive full re-renders of the same fix-in-progress, and v45-v48's
partial counts look like interrupted/small-range test runs, but this is
inference from file counts, not a documented record — treat it the same
as the v10-v27 gap: don't guess a plausible story, note that it's
missing.

**Verdict:** Unknown. If specific detail is needed, the honest path is
the same as v10-v27's: diff the prompts/images directly, because nobody
wrote down what happened here either.

## v52_scenestate-and-crowd-fix (2026-08-29) — INCOMPLETE, stopped at 3/48 panels

**What this was testing:** SceneState (scene-level location/crowd-mood/
condition floor persisted instead of recomputed per caller), the crowd/
layout contradiction fix, the invented-figure validator, and the block-75
subject-vanishing fix (see HANDOFF 4.52 for full detail on all of these).

**What actually happened:** stopped by explicit instruction after only 3
panels generated, on sight of the crowd panel (block 0) looking unchanged
from v51. Confirmed by file hash, not just eyeballing:
`p003_b0000_crowd.png` is byte-for-byte identical to v51's version, despite
a demonstrably different final prompt string between the two runs and a
genuinely freshly-generated file (not a disk-cache hit). Not root-caused.
The other two generated panels (p001, p002) did differ from v51, so this
looks specific to the crowd-slot path rather than a blanket cache bug.

**Verdict: do not treat this as evidence the crowd-template fix works or
doesn't.** The one panel checked returned an anomalous result that
contradicts basic diffusion determinism assumptions and needs its own
investigation before any of Section 4.52's fixes can be pixel-verified.
Next session: root-cause the byte-identical output first, then re-render
the full 48 panels and do the real pixel-by-pixel review this version was
supposed to produce.

## v54_crowd-solo-scenestate-fix (2026-08-30/31) — completed, 51/51 panels, pixel-reviewed

**What this was testing:** the byte-identical crowd panel root cause
(`is_crowd_cut` was discarding the SceneState-aware prompt and replacing
it with a fully static template -- fixed, HANDOFF 4.52 follow-up), the
`hostile_confrontation_modifier` siege-atmosphere clause, the solo-tag
front-load fix for `cast_tags()`'s silhouette fallback, and the
`_SOLO_COLLAPSE_PHRASES` Danbooru-tag-form fix.

**What actually happened:** full chapter rendered clean, 51 panels, no
crash. Pixel-reviewed a representative sample across all 5 crowd cuts
(blocks 0, 37, 45, 62, 68), the solo silhouette panels, several Fang Yuan
condition panels, block 75 (long-flagged vanishing subject), and two
others.

**Verdict: real, verified improvement.** All 5 crowd cuts carry the
hostile/mountain content with zero crowd/solo contradiction; two (blocks
37, 45) show a genuine mountain-path crowd seen from behind -- the
intended framing, and a first for this novel's crowd cuts, which had
been stuck on the ceremony-hall template since v10. Every sampled solo
silhouette panel renders exactly one figure (the invented-second-figure
defect is gone wherever `cast_tags()`'s silhouette-fallback branch actually
fires). Block 75 shows a visible subject at the window, holding Section
4.4's earlier fix. Fang Yuan's condition panels (torn robes, blood)
remain consistent.

**One new, unrelated defect found in this pass, not fixed here:** block
31 (`p014_b0031.png`) mis-casts "Qing Mao Mountain" -- a location -- as a
named character (attaching `black_hair, blood, wounded,
androgynous_person` to it) and renders two figures despite
`standing_alone` with no `solo` tag; this bypassed `cast_tags()`'s
silhouette fallback entirely because *something* upstream resolved a
"cast" from a place name. This is a persona/resolution bug (a location
entity leaking into character casting), not a prompt-construction or
crowd-contradiction issue -- see HANDOFF for the next-session pointer.

## v_r2_ri-cliff-scene-staging (2026-11-20) - scratch render, not in this folder
Panel-quality round 2 (EVOLUTION 4.140), written to `data/scratch/panel_quality/out_r2_ri_cliff/` (blocks 0-31, 13 panels), `out_r2_ri_full/` (blocks 0-90, 34 panels, made before the scene-break fix) and `out_r2_ri_reborn/` (blocks 79-85). Z-Image Turbo through the compiler, gemma2:9b director. Verdict from a viewer's side: the cliff scene no longer turns into a timber hall (12 of 13 cliff panels are on rock; panel 5 is a grassy slope), the cel style holds, faces are no longer a happy child. Still not donghua level: the crowd appears in only 3 of 13 cliff panels, the hero is mostly alone, gemma2:9b invents swords and armour, the rain night (b31) inherited the cliff's blood and a crowd.

## v56_e2e-20261122-fresh-ri
Fresh `echotales run --novel reverend-insanity --chapters 1` into `data/scratch/e2e_ri/ri_fresh.db` (current code, 592 s, reader 487 s), bible lock v1, then `render --image-engine noobai --tier full --skip-motion --skip-compose` (Z-Image compiled route, gemma2:9b director, ollama and image model never together on the GPU). 45 panels, VRAM peak 7817 MiB, 42 vision checks (31 passed first or after redraw, 11 still failing, 0 unchecked). Made 2026-11-22 as the e2e run; the later showcase run owns RI.
Verdict (viewer view, contact sheet `data/eval/e2e_20261122/sheet_ri_ch1_v56.png`): good. One recognisable long-haired lead in green then white robes across cliff, village ceremony and crowd scenes, with real shot variety (overhead ring of elders, profile, close-ups, crowd with pointing fingers). Faults: the reborn Fang Yuan is drawn as an adult in his twenties, not a 15-year-old; the torn-and-bloodied robe carries into the white-robe ceremony scenes; some background crowds are flat. No video made for this version (skipped on instruction).

- v58_director-v2-drama (2026-11-28): scene stage v5 (qwen3:8b thinking, cuts 31 and 80, prior loop seg 0) -> director v2 on qwen3:8b with knowledge cards -> `pages --storyboard --draw zimage` with drama FX, 81 panels, 63 webtoon slices in `ch1_storyboard/`, side-by-side vs the real manhua in `side_by_side_vs_manhua.png`. Gold check 16 of 22 (the cut at 80 not 79, so the withheld-eyes rule never fired). Verdict: coherent cold open, clan-head scene and village, but flat and samey next to the manhua: near-identical talking-head medium shots, the boy is drawn as an adult, extra people appear (a woman beside the clan head, a glowing ghost in the "eyes" panel), no real action or crowd faces. Not at manhua quality. No video made.
- v59_director-v2-overhaul (2026-11-29): Director v2 quality overhaul addressing the 6 breakdown failures from v58. Knowledge connected to `data/scratch/kb/reverend-insanity.db` (real whole-novel dossiers and future brief), propagating full appearance and xianxia attire facts to all character briefs. Code-side withheld detector (`_detect_and_mark_withheld`) catches clue blocks (b79 "a pair of clear eyes"), moving them across the cut to b79. Match cut transition inserted at scene 3 window reveal. Crowd individualized in both past siege (`crowd:righteous-cultivator`) and ancestral hall (`crowd:clan-elder`). Silent imagined inset for Bai Ning Bing synthesized with quote-verified white hair, silver hair, and blue eyes from the whole-novel dossier. Verse lines lettered as `LetterKind.POEM`. Shot variety repair rule enforces no more than 2 consecutive identical shots. Gold check: 24 of 24 pass (100%). Webtoon render generated in `ch1_storyboard/` (64 slices, `contact.png`, `layout.json`) and compared against the reference manhua in `side_by_side_vs_manhua.png`. Motion comic video compilation wired into CLI via `echotales anime --storyboard`, assembling multi-plane 2.5D parallax, manga onomatopoeia overlays, and dialogue audio into 1080x1920 vertical video reels.
- v68_baseline (2026-12-01, Stage A sentinel render): `qwen3:8b` storyboard (`82` panels, `7` scenes) with all A1 heuristic flags OFF by default (`storyboard_forward_cast_completion=False`, `storyboard_ledger_attire_injection=False`, `storyboard_location_hint_keywords=False`, `render_use_untrusted_loras=False`), sentinel-only Z-Image-Turbo render (`17` matched sentinel/card panels, `58` slices + `ch1.pdf`), evaluated via `echotales sentinel-eval` (`data/eval/v68_baseline/sentinel_report.json` + `sentinel_sheet.png`) side-by-side against `v66_phase1`. Eliminated v67's leaked `INDOOR HALL` card string, old-man reborn ending swap, and floating cicada, while surfacing `23` `unresolved:*` cast panels (`id=6/13`, `occ=1/14`, `vlm=28/30`, `cards=2/3`, `26` uncalibrated `UNVERIFIED` fields) ahead of Stage B.
- v69_v3-world-anchor (2026-12-02, copied from `sentinels_v3/detailed`): World-grounded v3 sentinels with ControlNet hall geometry lock and zero-LoRA Anchor Face Detailer. Verdict: strong lineart/detail and character identity on solo shots, but lacks scene-state staging (ritual rows, crowd separation, body state).
- v70_scene-staging (2026-12-07, copied from `sentinels_v4_staging`): V4 scene-state enum injection (`SceneState`) into v3 prompts. Verdict: text staging clauses alone did not hold layout on ritual rows (`s07`/`s08`), hostile standoff (`s05`), or background face suppression (`s09`).
- v71_image-staging (2026-12-08, copied from `sentinels_v5_image_staging`): V5 image-level staging gate (`staging_image_gate.py`) + synthetic depth layout ControlNet + `allied_behind -> solo` fallback. Verdict: image staging gate `10/14` (`s05`, `s07`, `s08`, `s09` failed); `s12`-`s14` failed CCIP identity margin (`+0.032` to `+0.049` < `0.05`) and repeated the same window framing three times.
- v72_world-facts-v6 (2026-12-08): V6 with induced `world_setting` style lead + tech-level negatives, rear-view pose ControlNet (`control_scale=0.55`) for `ritual_same_direction`, early `body_state`, `enforce_location_shot_variety`, and `solo_faceless_bg`-scoped fallback (`data/diagnostic/V6_sheet.png`). Verdict: staging `11/14` (`s05`, `s07`, `s09`, `s13` fixed; `s08` still drew 7 faces, `s12`/`s14` had a spurious 2nd person box), `s12`-`s14` identity margin improved to `+0.074`..`+0.078` (`overall=6/14`).
- v73_setting-pose-v7 (2026-12-09): V7 with fixes A-G (location clause preserved, trimmed style lead, artifact-to-tier `pre_industrial` tech induction, kneeling pose layout, faceless rule scoped to background people, CLIP zero-shot setting gate, CLIP near-duplicate re-roll; `data/diagnostic/V7_sheet.png`, `sec/shot=88.6s`, peak `6.80 GB`). Verdict vs v3/V6: `staging=11/14`, `setting=12/14`, `overall=8/14` (up from `6/14` in V6; gained `s06`, `s11`, `s12`; `s01` tripped setting gate `interior 0.51 vs exterior`, `s02`/`s05`/`s08`/`s09`/`s14` still fail).
- v74_e2e-baseline-20261211 (2026-12-11): e2e baseline, production defaults, local-high, ctx 4096, unedited, 44 panel PNGs (vision check 27 pass / 15 fail of 42); viewer verdict pending review.
- v75_v7-fullchapter-20261211 (2026-12-12): whole-chapter render with the research harness (`ECHOTALES_REPLAN=1 scripts/ceiling/run_autonomous_suite.py --chapter 1`: ministral-3:8b window breakdowns, v3 world style lead + cast_v2 anchor face detailer + ControlNet location lock + body/crowd/pose layers, minicpm-v QA retries; NOT the v73 sentinel script, so no SceneState/setting gate/dup re-roll). 40 panels from 8 block windows, 5784 s render, peak VRAM 7863 MiB (device-wide), final QA flags: extra_faces 22, prop 5, setting 2. Pages: comic `pages/ch1/v4_v7-comic-20261211` (11 pages), webtoon `v5_v7-webtoon-20261211` (4 strips), storyboard-grammar webtoon `v6_v7-webtoon-storyboard-20261211`. Viewer verdict pending review.
- v76_t1-short-scene-state (2026-12-12): T1 attempt 1, same 8 window breakdowns and render seeds as v75, `ECHOTALES_REPLAN=1 ECHOTALES_SHORT_SCENE_STATE=1`: short prompt (CLIP 77 budget) = generic cel-shade anchor + DB-persona/cue identity codes + shot/setting/action/time clauses, no hand-written RI lead or `WORLD_CHARACTER_SPECS`. 40 panel PNGs named `<window>_<panel_id>.png` (no lettered pages). QA flags extra_faces 4/40 (v75: 22/40), setting 1/40 (2), prop 0/40 (5), but the planner emitted different panels (0/40 captions equal) and blind pair preference was 3 variant, 8 baseline, 1 tie: the short prompt dropped crowd staging (8-face panels 12 -> 1, faceless panels 0 -> 7) and 16 of 40 panels got no identity code. Verdict: not better to a viewer; gate failed. Details `data/eval/rnd2/t1_short_scene_state.json`.
- v77_t1-budget120 (2026-12-12): T1 attempt 2, identical to v76 but `ECHOTALES_SCENE_TOKEN_BUDGET=120` (the short prompt keeps staging, gaze and the induced era phrase). 40 PNGs `<window>_<panel_id>.png`. extra_faces 7/40, setting 2/40, prop 1/40, collage 2/40; blind preference 0 variant, 8 baseline, 4 tie. Verdict: worse to a viewer than v75: the induced world_setting dress/era claims leaked as jade armour and iron chimneys/stoves into elders and clan-head panels (induced `tech_level` for RI is `early_industrial_steam`), and subjects fell back to close-ups of one face. Rejected.
- v78_identity-datapath-fix (2026-12-12): T2, same 8 window breakdowns/seeds/DB/planner as v75, `ECHOTALES_REPLAN=1`, short prompt OFF, with the persona-join and unconditional `resolve_subject_ref` fixes (4550b3ef). 40 PNGs, 5051 s, peak VRAM 7863 MiB. extra_faces 20/40 (v75 22), setting 4/40 (v75 2), prop 2/40 (v75 5); cast-cue coverage 27/33 named-subject panels (81.8%), `clan head` panels in w06/w07 still get no cast block. Blind preference 4 variant, 6 baseline, 2 tie. Verdict: Fang Yuan identity (green robes, long hair) is more consistent in many panels, but crowds and settings are no better and a viewer does not prefer it overall; frozen gate failed, no comic export. Details `data/eval/rnd2/t2_identity_datapath.json`.
- adaptations/ch1/v3_v3look-zimage-high (2026-12-21, scratch: `data/scratch/full_chapter_acceptance_2026-12-18/reviewed_planning/novels/RI/adaptations/ch1/`): shipped `ri_reviewed_render.py --backend zimage --quality high` after 4c87e2a7 (v3 detail tail as the neutral lead). Stopped by Claude after 10 panels. Verdict: worse than v69 on every beat checked (s01, s03): images come out as 2-3 sub-panel manga pages, greyscale/sepia, crowd in modern clothes, 512x768. Same-seed ablation (Claude scratch, not kept): dropping the negated `single_frame` clause removes the collages; a style lead that names a palette brings colour back; an era phrase from the induced world setting puts the crowd in period robes. Root gap: `bible/design.py` passes no world facts to `scene_style`, so no era, wardrobe or palette reaches the prompt. Fix is ticket 16.
- adaptations/ch1/v4_t16-profile (2026-12-21, same scratch tree as above): shipped runner after ticket 16 (357b7955), Z-Image high, 768x1152. Stopped by Claude after s03. Verdict: still worse than v69. The collages are gone on both beats checked (one full-bleed image each), but panels stay sepia/greyscale and the s01 crowd still wears modern shirts, because the world profile was rejected (`part_rejected`) and the run fell back to the neutral lead. Debug run: qwen3:8b returned only abstractions for world_setting ("garments associated with ceremonial practices", "a blend of ancient and modern elements") because the ported instruction forbade names, places and buildings; the valid visual_style part ("red and black", high contrast) was thrown away with it. Fix in progress (16b).
- adaptations/ch1/v5_t17-lead-faces (2026-12-21, same scratch tree): tickets 16 + 17 + owner-approved RI style lead (bible style v1) + personas rebuilt with ticket 07 (Fang Yuan body1/body2) + owner-approved cast_v2 faces registered for both bodies (bible lock v2, machine-reviewed diagnostic). Partial (17 panels), stopped twice for fixes. Verdict: first shipped-path run at the v69 bar on the protagonist: colour dark-donghua look, period robes, single frames, and the same Fang Yuan face, hair and torn green robes across p006/p012/p016/p017, matching the approved pick. Defects: a giant shadow figure looms behind him in 3 of 4 panels and wide panels drift grey, both from the fictional design label "silhouette: tall tapered outline, palette: blue silver charcoal" being pasted into scene prompts (fix 17c); s01 draws a Fang Yuan-like man in a crowd instead of v69's single accusing elder (storyboard says "besieging crowd speaks"; not fixed). Teen panels p068-p070 get no face before the body2 disclosure at block 83, by design.
- adaptations/ch1/v6_t17c-full (2026-12-21, same scratch tree; PDF `RI_CH1_CONSTRAINED_t17c-full.pdf`, 64 panels, 24 pages): full chapter after 17c (no fictional design labels). Verdict against v69 on the same 6 beats (Claude, directional): ties on s03/s04 (same Fang Yuan face, hair and robes, dark donghua cliff), losses on s01 (Fang Yuan in a crowd instead of the accusing elder), s07 (prayer hall washed crimson with an outdoor red sky), s08 (elders stand instead of kowtowing; sepia) and s09 (young men in white instead of the corridor elder). Far better than v2 12-18: colour, era, one consistent protagonist, and real manhwa pages with in-panel balloons and row layouts instead of a stacked text dump. Main remaining cause: the approved lead's crimson palette applies to every scene; v69 overrode it with a lighting grade per scene (amber candlelit hall, rainy night corridor). Also: a jade crown on every Fang Yuan panel (the lead's dress phrase), and narration is not yet shortened (run without --captions).
- adaptations/ch1/v7_t18-scene-light (2026-12-21, same scratch tree): ticket 18, the first version (591a1271): a per-scene lighting grade, with the approved lead split into medium, palette, era and dress. Stopped by Claude after 7 panels. Verdict: worse than v6. The lead split deleted the "uniform crisp sepia-black ink lineart" clause, collapsed the world sentence to "ancient", and added "Fang Yuan wears linen robes" over the reviewed torn green robes. The faces and line quality degraded. Fixed in 18b (60917836).
- adaptations/ch1/v8_t18b-lead-kept (2026-12-21, same scratch tree): 18b, with the lead's technique and world wording kept verbatim. Died after 7 panels (`render worker failed (exit -15)` at teardown under memory pressure; fixed in 8200f272). Verdict on the 7 panels: the crown was gone and the lineart was back, and s03 was closer to v69.
- adaptations/ch1/v9_t18c-full (2026-12-22, same scratch tree; PDF `RI_CH1_CONSTRAINED_t18c-full.pdf`, 64 panels): full chapter after 18b plus the worker fix.
  - Verdict against v69 (Claude, directional; the owner reviewed it and called the outputs wrong): s04 matches, crowns are gone, and the elders bow in s08.
  - But the crimson lead still washes the opening siege red. The hall scenes (s07-s09) moved outdoors into grey rain, because rain from the night village carried across the whole segment. "showing Ancestors" drew the ancestors as people behind the clan head, one standing on the altar. The tablets and incense reached only insert p031.
  - The 4 distinct accusers became one cloned crowd. Only Fang Yuan has a face reference; the other 47 cast panels use the model's default face, so the faces repeat.
  - Causes and the red-vs-blue plan are in HANDOFF (reader model). The fix started with R01a (9e251d96).
  - Same-seed style replay of 10 v9 panels (Claude scratch `style_arms*`, not kept): removing "crimson" from the lead removes the red wash with no other change. The owner rejected the ink looks and asked for full-colour dramatic art, with styles selectable.
- adaptations/ch1/v10_r02-colour-full (2026-12-22, same scratch tree; PDF `RI_CH1_CONSTRAINED_r02-colour-full.pdf`, 64 panels, peak 7,454 MiB): R01a scene objects, R02 scene frame, owner-approved colour manhua lead (style v2), and the reviewed `elders_older` render fact.
  - Verdict against v69 and v9 (Claude, directional; the owner has not reviewed it yet):
    - The red wash is gone.
    - The hall is finally a hall: red pillars, the tall black case with the layered tablets and a copper incense burner (p031), and the clan head kneeling and kowtowing before it (p030, p033).
    - The elders are old, grey- and white-haired in white robes, with varied faces (p032, p034, p035), and they bow toward the case in p034.
    - Rain shows only outdoors (p028 mountain lights) and through Fang Yuan's window (p068).
  - Still wrong:
    - The opening siege (p001-p003) is young, clean-faced men, not the text's old, young and injured mix with 4 distinct accusers (R03).
    - The clan head reads young in p030, without graying temples, and the case faces sideways in p032.
    - p038, p040 and p042 repeat one foreground elder in the same composition. The elders have no design sheets yet (ticket 09).
  - Best RI ch1 so far on setting and ceremony; still below v69 on the opening crowd.
- adaptations/ch1/v11_r03-crowd-slots (2026-12-22, same scratch tree; PDF `RI_CH1_CONSTRAINED_r03-crowd-slots.pdf`, 64 panels, peak 7,291 MiB): v10 plus R03 performer slots (7e068e1d).
  - Verdict against v10 (Claude, directional; the owner has not reviewed it):
    - The opening siege (p001-p003, p023, p024) is no longer one cloned crowd of young, clean-faced men. It mixes old and young, bearded and shouting faces, with a different speaker in front of each turn: a roaring bearded older man in p001, a grey-haired man in p024.
    - Wounds and fear barely show.
  - Elders only partly better: p042 and p057 vary, but p038 and p040 still repeat one foreground elder. A "different face" request alone does not separate them; that needs design sheets (ticket 09).
- adaptations/ch1/v12_r10b-text-wardrobe (2026-12-22, same scratch tree; 64 panels drawn on resume, manifest still `rendering`, so no PDF): v11 plus the elders' white ceremonial robes taken from the text (R10a).
  - Verdict (Claude, directional; the owner has not reviewed it): the robes are right, but nearly every elder is one of two men, a long white beard or a black goatee, and the siege's front row is mostly one handsome young man. Asking for "every face different" names no face, so it changes nothing.
- adaptations/ch1/v13_t09-portraits (2026-12-22): stopped by Claude during the portrait step, no panels. The per-speaker portraits were one man with four beards, because the text gave them only "older" or "young". Fixed in df9bf28a.
- adaptations/ch1/v14_t09-looks (2026-12-22): stopped by Claude in planning, no panels or portraits. It would have repeated v12's silent crowds; the owner had just asked for every background character to be distinct.
- adaptations/ch1/v15_n4-cast-pages (2026-12-22, same scratch tree): v14 plus the dealt background cast, page pass and captions. Stopped at 13 panels when another program took the GPU (manifest still `rendering`, no PDF).
  - Owner's verdict on the 13 panels, as recorded in HANDOFF "Owner verdict on v15": no consistency, poor detail, a cartoonish crowd, and a clan head and elders who look like beggars and do not match their later descriptions. Distinct faces alone were not enough.
  - A later owner comment (WORKING_STATE, 2026-12-22 late) says the distinct looks are good but everyone has the same emotion and quality and detail are below earlier work. The files do not tie that comment to v15.
- adaptations/ch1/v16_v3-colour (2026-12-23, same scratch tree; 69 images, complete, 28-page PDF `RI_CH1_CONSTRAINED_v3-colour.pdf`): the owner-chosen v3 look with scene light that names its colour, 1280x704 / 704x1280 panels, and a lone person named once. A local scene note says the hall lamps are lit (Claude's decision, from the text just before the scene steps inside).
  - Verdict (Claude, from page overviews; the owner has not reviewed it): the look is back. Red sunset cliff, warm lamplit hall, cool rain night, and the prayer faces stone tablets with incense indoors.
  - Still weak: elders stand in frontal rows in nearly every hall panel; one elder has neon red hair; one grins under a caption about worry; Fang Yuan alone on the cliff repeats for pages; long lines make tall balloons that cover speakers, and two hang outside their panels.
  - Wrong pictures: p033i is a cropped forehead before an altar with a cross; p065i has glowing gold eyes drawn twice; the kowtow (p033) is a standing bow; p067 is flat red, the one panel with no scene light.

- `v1-route-styleC` (2026-12-24, new comic route, style C): stopped after 8 pictures. Poor: lead looks different in each, stated green robe lost, every picture the same front-facing crowd.
- `v2-route-fixed` (2026-12-24, 45 pictures, 10 pages): style and the adult lead now consistent. Fails: young body drawn as an adult, lead in most pictures facing front, modern towers in the night village, jade crown on a fighting man, whole sentences in large boxes over the art.
