# Working state (read this first after a context reset)

One screen, rewritten in place. History goes to `docs/HANDOFF.md`; this file only holds what the next step needs.
Last updated: 2026-12-28.

## Current work: hand-over to Codex (2026-12-27)
Owner: "we have a thorough plan left to be implemented, use codex to work on it, claude usage is about to end". The owner's plan is D94 in
`docs/design/decisions.md` (evidence: `docs/EVOLUTION.md` 4.213 to 4.223); status table: `docs/design/PRD.md`. Everything below this section is older.

**Rules for Codex:** never open anything under `data/` and never send novel text or pictures to an outside service (the owner has not
approved that). Start GPU jobs only through the scripts below, one at a time. Never stop a program you did not start. Commit only finished
achievements, with the owner as the only author. Update EVOLUTION, decisions, PRD and architecture in the same step as the work. Chapters 34, 110,
141 and 185 of the first novel stay unread until step 9.

**One pull request for the owner's ultra review** (owner, 27 December: "make a PR when you are done with a bulk of changes so i can get it reviewed
all at once"). Open it from `sprint-ri` into `master` once the full test run passes on it. The card is not available, so the pull request says
plainly that the Test 2 memory fix and the style sheet are not yet tried on the card (Claude's decision, 28 December). Do not merge it. Give the owner the number; they start `/code-review ultra <number>` themselves.

**Owner, 28 December: "use codex to continue implementation, dont use gpu, other things are working on it".** Start no drawing and no local
model until they say the card is free. Work that needs neither goes on. To resume drawing: `scripts/story_test/sketch_night.sh` (20 sketches with one
try left each, then the director's), then `night.sh`.

**Do the first unfinished step, then tick it here.**
- [x] 1. Reviewed and merged `ci-green` into GitHub `master` at `7e92c83e`. [Python CI passed](https://github.com/adhyan-jain/EchoTales/actions/runs/52078695675) with 4,624 passed, 60 skipped and 1 xfailed. The local source checkout still serves the active sketch render.
- [x] 2. Test 1 sketches for `text` and `best` are drawn and judged by Claude: 62 of 93 kept, 31 to redraw (`redraws.json`, `judgements.md`).
- [ ] 3. Reviewed. Test 2 started at 15:13 on 27 December and STOPPED at 15:18 in its own memory check, no shot drawn. The fix is merged into `sprint-ri`
      (EVOLUTION 4.226), not yet tried on the card. Restart `night.sh` when the card is free. Was: review the tools in `../EchoTales-sprint/scripts/` (`draw_test/night.sh`, `story_test/pick.py`), then start `night.sh` as a user service. It
      draws Test 2 by itself, about 3 hours.
- [x] 4. Merged into `sprint-ri` with `origin/master` (`75304347`). Was: review branch `lost-info` (checkout `../EchoTales-lost-info`): five information-loss fixes, useful whatever the tests say.
- [ ] 5. User service `echotales-redraws` (`scripts/story_test/sketch_night.sh`) is stopped. 73 of 93 sketches are picked, 20 have one try left (`redraws.json`); then the director's sketches. Then pick the tries:
      `pick.py sketches`, then `pick.py finals`. Claude does this by looking. Then draw the director's sketches:
      `sketch.py ri1.director ri47.director orv3.director lotm3.director lotm5.director`, and pick those too.
- [x] 5b. One editable style sheet per novel, with the test tools, is merged into `sprint-ri` (EVOLUTION 4.228). Two older regressions found by the
      full test run are fixed (4.229). First use of the sheet with the real text model still waits for the card.
- [ ] 6. `layout.py`, then the owner's blind comparison: `viewer.py` on 127.0.0.1:8777, about 20 minutes. Then `viewer.py --tally`.
- [ ] 7. Apply the rule. Test 1 passes with best over text in 5 or 6 of 6 scenes; 4 means six more scenes; 3 or fewer is a fail. Test 2 passes with
      22 of 24 usable shots for its best way, and the owner would keep reading. Never fill in the owner's picks for them.
- [ ] 8. Only if both pass, build in this order, one reviewed branch each:
      (a) story director for both formats: a local 8B model answers small choose-one questions; choosing moments, order and view are separate, checked
      steps; it knows the whole volume, and a separate check stops spoilers and inventions;
      (b) page rules per format: manga gets one big panel a page and reveals after a page turn; vertical gets empty space for time and a closing hook;
      (c) the look: a picture sheet per person, a fixed background per returning place, one style sheet per series; the prompt names period and dress;
      (d) one full chapter in both formats with nobody helping.
- [ ] 9. The held-out chapters, then the volume.

**Early checks while the sketches run:** Steps 3 and 4 have preliminary review evidence. `night.sh` passed syntax and dry-run checks,
and all 25 synthetic story and drawing tests passed. The finals tally checks 22 usable shots out of 24 and the owner must separately record
whether they would keep reading. The Test 2 runner stopped in its memory check.
The focused tests on `lost-info` passed. Fixed in `6d1aa946`: bind the world-card checkpoint to its source. A temporary test
database with a chapter-1 checkpoint of unknown origin skipped extraction and reported 1 of 1 chapters. The resume file identifies rows by
chapter number alone, so reusing `--out` can now publish the wrong facts into a different novel's store.

Only Test 1 passes: change the drawing tool or the look first. Only Test 2 passes: build no director, use the winning picture set-up. Both fail: stop and ask.
Already known: the small model repeats one view when it plans picture by picture (4.222), and sketches come out in modern dress when the prompt names no period.

## Goal (owner, 2026-12-24)
All of Reverend Insanity volume 1 (chapters 1-199) as coloured manga at human level: one PDF and one webtoon per chapter,
no hand-written input for any chapter, local models only, 8 GB, no offload. Days of running are fine.

1. **World knowledge** of all 199 chapters, checked against the hand facts of chapter 1 and 100 random quotes.
2. **Learning rounds:** two pages from each of chapters 1, 3, 13, 28, 47, 84, 129 and 149. List the faults by cause, fix
   the prompts or the pipeline, never a single panel, and repeat. Chapters 34, 110, 141 and 185 are held out: never tuned on.
3. **Lock the recipe** when the held-out pages pass the checklist. The owner approves the main faces once.
4. **Run the volume** in story order, resumable, about 40-45 pictures per chapter. Every chapter is viewed.

Page checklist: right person, look and era; right place and time of day; right speaker on every balloon; the action and
the feeling of the text are visible; a reader can follow without the novel. A wrong person, place or speaker fails the
page. At most 1 panel in 20 may show a visible drawing fault.

## Owner's current feedback (newest first)
0. 2026-12-24: the two elders looked like they were hugging and bowing to each other; many pictures make no sense as a
   story; the surrounded lead was drawn alone every time. Judge pictures in story order against the real manhua, not one by one.
1. 2026-12-22 late: images are better and "them being different looking is pretty good", but **everyone has the same
   emotion**, **quality and detailing are below what was shown before**, and we must **extract world-level knowledge
   and understand the power system**.
2. 2026-12-22: crowd must be a scenario-based, rageful coalition of sects and veterans, not cartoon yellers. Clan head
   and elders must match their later descriptions; they looked like beggars.
3. Owner is busy for about two weeks: Claude decides and logs it as Claude's decision. Batch what needs human eyes.

## RI look (owner, 2026-12-22)
The owner chose v3 over trial style B: "decent but the style for reverend insanity is better in v3 world + anchor. it is good progress nonetheless". Style B (`style_fine.txt`) is retired. The content gains (distinct faces,
staging, close-ups, redraw) stay. The approved-style table is unchanged; runs pass the v3 text with `--style-file`.

## Decisions made by Claude (not owner-approved, reversible)
- 2026-12-25, after a code review, tested without pictures: a failed model answer is asked three times and then the passage
  itself is drawn, so one bad answer cannot stop a chapter; a chapter with an unread part is not saved as read; words of a
  folded beat are still lettered; a remembered age no longer makes a grown person young; after 64 undescribed people, faces
  repeat (told apart by hair, age and dress). The image model loads with about 3 GB less RAM (checked on the GPU).
- 2026-12-25: places that are no place ("sky and earth") are refused and asked again; a crowded indoor scene alternates the
  camera side. Not yet seen on a reread or a redraw of chapter 1.
- 2026-12-25: read from the prompts, not yet seen on pictures (run `v8-whole-chapter`). A scene with no stated hour takes it
  from its own words or the scene before it; clothes last from scene to scene; a view of kneeling rows names what stands in
  front of them; remembered moments wear their own world's dress; six more ways of speaking replace "mouth open"; the lead's
  pale skin is a casting choice; nobody is drawn behind a person who is alone.
- 2026-12-24: lettering reads strictly downwards or sideways, and a balloon that would cover a large face goes under the
  picture. A face shorter than 12% of the picture counts as part of a crowd and may be covered. A picture with more than
  26 words gets a full row and, when they are spoken, is drawn wide. Checked on all five pages of `v7-clean-directions`.
- 2026-12-24: when the narration of a scene says a person is wounded, every picture of them in that scene shows blood.
- 2026-12-24: looks from behind and close shots of the eyes are written by code; the 8B director's own sentences for them
  drew the same person twice and a hand instead of the eyes. Check on pictures: run `v8-whole-chapter`.
- 2026-12-24: lookalike limit for the comic route's portraits raised from 0.79 to 0.955, and a twice-refused face is kept.
  On 25 portraits two pictures of one person score 0.95-0.98 and different people 0.72-0.97, so no limit separates them
  cleanly; 0.79 left 10 of 12 people with no steady face. The face pass is now also told each picture's expression.
  Not yet seen on real pictures: run `v6-faces-and-places` (chapter 1, opening scene) is the check.
- 2026-12-24: no second model pass over the world facts. Tried on 4 chapters: it removed 14 of the 112 facts the plain
  rules keep, some of them good, and would cost about 330 calls for 66 chapters. Facts that only repeat their subject
  are now dropped by code.
- Every drawn panel gets a light: stated later in the same segment and place, else a plain low key.
- Clan head: the beard, the silver crown and the exact age "fifty" are design choices taken from the v3 look; hair,
  sideburns, middle age and white robes are from the text. Portrait candidates await Claude's pick.
- Locked faces, `data/scratch/cast_first/out/`: clan head `cast2_clan_head_5202.png`, Chi Lian `cast2_chi_lian_5202.png`,
  Yao Ji `cast2_yao_ji_5202.png`, academy elder `cast_academy_elder.png`.
- Which elders stand in the ch1 hall is an inference: the text only says "over 10 elders".
- The reviewed youth clause says fifteen (ch3, ch14 and ch28 state the age).
- The portrait paste in the face redraw was removed: faces are redrawn from the actor's words.
- Model routing (owner, 2026-12-23): agy writes the code, in its own worktree without `data/`; Opus judges pictures.

## Built (merged from `reader-r01`; details in `docs/HANDOFF.md` section 27)
- Cast roster and locked faces, a different expression per person, crowd gear from the scene.
- Staging pass (`storyboard/staging.py`): talking-head panels get an action and a feeling from the text, plus close-ups.
- Object close-ups lead with the thing and carry no clothing, face, wardrobe or book words about people.
- Glossary rank ladders (`knowledge/glossary.py`): found by shape, no model. Not yet run with the model on a real
  novel, and nothing reads the ladders yet.

## Latest run
Chapter 1 on the new comic route, all four scenes: `v8-whole-chapter` in `data/scratch/sprint/RI/novels/RI/adaptations/ch1/`,
started 2026-12-24, log `data/scratch/sprint/comic_ch1_v8.txt`. Before it, on the old route:
RI ch1 `v16_v3-colour` is complete (28 pages) and was sent to the owner on 2026-12-23; no verdict yet. Honest notes are in
`data/novels/RI/panels/ch1/VERSIONS.md`. Fixed backgrounds, body-part close-ups, repeated shots and rank ladders in staging
are briefed for agy and not started: the owner paused that work.

## Open work, in order
0. From v16: long balloons cover speakers or hang outside panels; p067 has no scene light; the kowtow is a bow.
1. Elder shots p038 and p042: staged in depth instead of a frontal line-up, white robes taking the scene's light,
   natural dark-red hair instead of neon, no blob tears.
2. Body-part close-ups should not carry the place clause: p033i (forehead) drew a sleeping face, and p065i (eyes) drew
   a street across the forehead.
3. Fang Yuan still looks about twenty in p071.
4. Then glossary and power system, the full RI ch1 render with one review sheet for the owner, LotM ch1, ORV ch1.
   Directing items still open: accusers with visible powers, soft backdrops in dialogue, one colour and accent per
   scene, a reaction after each peak, an opening hook and closing question, less repetition in p068-p072.

## Commands and traps
- Worktree `/home/adhyan/Desktop/EchoTales-wt-reader`, branch `reader-r01`; fast-forward into `master`.
- Render from the main tree: `ECHOTALES_WORKERS=2 PYTHONPATH=scripts/eval systemd-run --user --scope -q -p
  MemorySwapMax=0 .venv/bin/python scripts/eval/ri_reviewed_render.py --out-suffix X`.
- One GPU job at a time. No full test suite and no pipeline merge during a render (the run digest hashes the source).
- Z-Image has no negative prompt: say what is there. "comic" draws balloons. Sizes above 1.1 Mpx shrink silently.
- Commits: no Claude trailer, no emoji, no novel text or novel art in git.
