# Working state (read this first after a context reset)

One screen, rewritten in place. History goes to `docs/HANDOFF.md`; this file only holds what the next step needs.
Last updated: 2026-12-22.

## Goal
RI ch1, then LotM ch1, then ORV ch1 as colour manhwa the owner would show people. Local models only, 8 GB, no offload.

## Owner's current feedback (newest first)
1. 2026-12-22 late: images are better and "them being different looking is pretty good", but **everyone has the same
   emotion**, **quality and detailing are below what was shown before**, and we must **extract world-level knowledge
   and understand the power system**.
2. 2026-12-22: crowd must be a scenario-based, rageful coalition of sects and veterans, not cartoon yellers. Clan head
   and elders must match their later descriptions; they looked like beggars.
3. Owner is busy for about two weeks: Claude decides and logs it as Claude's decision. Batch what needs human eyes.

## Decisions made by Claude (not owner-approved, reversible)
- Locked faces, `data/scratch/cast_first/out/`: clan head `cast2_clan_head_5202.png`, Chi Lian `cast2_chi_lian_5202.png`,
  Yao Ji `cast2_yao_ji_5202.png`, academy elder `cast_academy_elder.png`.
- Which elders stand in the ch1 hall is an inference: the text only says "over 10 elders".
- Style B ("fine detailed lineart, painterly shading, embroidery, adult proportions, restrained colours") beat the approved
  style A on 6 panels at equal seeds, by Claude's eye only. It is passed per run with `--style-file
  <root>/novels/RI/render_facts/style_fine.txt`. The owner-approved style in the store is unchanged.

## Built, in the worktree (merge state: `git log master..reader-r01`)
- Cast roster and locked faces, a different expression per person, crowd gear from the scene.
- Staging pass (`storyboard/staging.py`): talking-head panels get an action and a feeling from the text, plus close-ups.
- Glossary rank ladders (`knowledge/glossary.py`): found by shape, no model. Not yet run with the model on a real
  novel, and nothing reads the ladders yet.

## Open work, in order
1. Draw and view staged panels, then the full RI ch1 render, one review sheet for the owner.
2. Glossary build with the model on RI and one more novel; feed what a power looks like and costs into staging.
3. Directing: accusers with visible powers, soft backdrops in dialogue, one colour and accent per scene, a reaction
   after each peak, an opening hook and closing question, less repetition in the five window shots (p068-p072).
4. Full tests, merge, push one by one.
5. LotM ch1, then ORV ch1.

## Commands and traps
- Worktree `/home/adhyan/Desktop/EchoTales-wt-reader`, branch `reader-r01`; fast-forward into `master`.
- Render from the main tree: `ECHOTALES_WORKERS=2 PYTHONPATH=scripts/eval systemd-run --user --scope -q -p
  MemorySwapMax=0 .venv/bin/python scripts/eval/ri_reviewed_render.py --out-suffix X`.
- One GPU job at a time. No full test suite and no pipeline merge during a render (the run digest hashes the source).
- Z-Image has no negative prompt: say what is there. "comic" draws balloons. Sizes above 1.1 Mpx shrink silently.
- Commits: no Claude trailer, no emoji, no novel text or novel art in git.
