# Working state (read this first after a context reset)

One screen, rewritten in place. History goes to `docs/HANDOFF.md`; this file only holds what the next step needs.
Last updated: 2026-12-23.

## Goal
RI ch1, then LotM ch1, then ORV ch1 as colour manhwa the owner would show people. Local models only, 8 GB, no offload.

## Owner's current feedback (newest first)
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
