# EchoTales: from "generate each panel" to "run a studio" (stored plan, NOT yet implemented)

Status: stored 2026-12-05 at the owner's request. Do not implement until the owner says so.
Comes after the diagnostic fix-plan Phase 0-1 (see `data/diagnostic/J_root_causes_and_plan.md`); replaces the per-panel generation model.

## Why the reference clip looks seamless and ours doesn't

The vertical AI drama the owner shared has three things we don't. None of them is a bigger model.

1. **Pre-production is locked before any shot is made.** Every character is a fixed asset (face + costume + palette), designed to contrast with the others (blonde lady in white fur, dark-haired father in black, red-bearded warrior in armour, little girl in a cream cloak): distinguishable by silhouette and colour alone. The location (snowy castle courtyard) and its light are also fixed. Every shot is **assembled from these assets**, not invented from scratch.
2. **Continuity rules hold across cuts.** Same light, same grade, same background, consistent screen direction and eyelines, shot / reverse-shot, shots timed to the dialogue, continuous music and ambience under the cuts.
3. **Nothing faulty reaches the viewer.** Bad takes are discarded, weak moments hidden with shallow focus, cuts and close-ups.

Our pipeline generates every panel independently from text, re-inventing lighting, background and costume each time, and uses whatever comes out. That is the root of "something always catches the eye." The fix is a change of operating model:

> **Pre-production (assets) -> production (assemble shots from assets) -> post-production (grade, edit, sound) -> QA gate (no faulty frame ships).**

The diagnostic's Phase 0-1 fixes (prompt compiler, style lead, ctx, audio wiring) still come first.
Look target: stylized anime/manhwa, never photoreal. Constraints unchanged: 8 GB VRAM, 16 GB RAM, models <=8B (Gemma/Qwen slightly larger allowed).

## 1. Pre-production: the production bible (per novel, per arc)

Built autonomously from the SceneBreakdowns + census, approved by automated QA (optional owner veto sheet), saved in the graph, reused across chapters.

**1.1 Character model sheets**, one per (character, epoch, outfit):
- turnaround: front / three-quarter / profile / back
- expression sheet: calm, smile, laugh, anger, fear, grief, shock, eyes closed
- costume sheet: garment layers, colour swatches (hex), accessories, hair shape
- a **canonical costume string**, used verbatim in every prompt, never paraphrased (paraphrasing is how costumes drift)
- identity lock: character LoRA trained on the sheet (face and costume), checkpoint chosen by CCIP + prompt adherence

**1.2 Designed for distinctness.** Within any scene, no two characters share dominant colour + hair silhouette + headwear. Auto-checked: palette distance (from swatches), silhouette/hair class, CCIP relative identity. Text facts always win; designed facts fill gaps (provenance labels).

**1.3 Location sets:** per recurring location, a master plate (establishing, reverse angle, 2-3 detail angles), people removed (person-detect then inpaint-out, since guidance 0 means negatives don't work), with a depth map.

**1.4 Colour script:** per scene, a lighting key (time of day, light direction, colour temperature, palette) and a **reference grade frame**, so every panel in the scene gets the same light.

**1.5 Outfit ledger:** costume changes only when the text says so (or at a scene/time change the breakdown records). Each panel's cast entry carries an outfit ID.

## 2. Production: assemble shots from assets

**2.1 Shot planning with film grammar** (planner output, validated):
- establishing -> medium -> close progression per scene
- shot / reverse-shot for dialogue, fixed screen side per character from the blocking map (180-degree rule)
- eyelines match the blocking
- match cuts where the text sets them up
- only renderer-reliable shot types (single CU/MS, OTS, soft crowds, plates), per diagnostic D3

**2.2 Rendering recipe per shot:**
1. background from the location plate (ControlNet depth/tile at low weight, or composite)
2. character(s) via LoRA + canonical costume string + the scene's lighting key; pose via ControlNet from the blocking when needed
3. **per-person face detailer with that person's LoRA** (diagnostic D2: 40/40)
4. hand/detail pass (hand detector then inpaint at higher resolution)
5. **colour-match to the scene's reference grade frame** (deterministic colour transfer)
6. hi-res refine pass at low denoise to unify the image

**2.3 Best-of-N:** N=4 normal shots, N=8 hero beats; keep the best by QA score (section 4).

## 3. Post-production

**Manhwa:** consistent lettering style per genre profile; bubble tails pointing at the speaker (5/9 wrong today); gutters used for time (long gap before reveals); page rhythm from beat intensity.

**Motion comic / anime:**
- limited animation (tier 1: blinks, lip flaps on TTS, breathing, hair/cloth sway, weather particles), tier 0 camera moves with easing; true video only for <=1 hero shot per ~12
- **edit for flow:** cut on dialogue; hold length from audio duration; J-cuts and L-cuts; camera moves inside the same plate instead of hard cuts where possible
- **sound for flow:** one music bed per scene running under the cuts, continuous room tone and ambience, SFX on actions, mastered to -16 LUFS
- subtitles in one consistent style, timed to the voice

## 4. The zero-defect QA gate ("nothing catches the eye")

Every frame must pass all checks, or the next candidate is used, or the fallback ladder applies.

| check | method |
|---|---|
| identity | CCIP relative identity vs the epoch's ref (margin >= 0.05) |
| costume | VLM yes/no on key garments + colour histogram of the clothing region vs costume swatches (deterministic) |
| people count | person/head detector count == planned cast (no extras) |
| hands / anatomy | hand detector + defect scorer |
| face quality | face detector confidence + detail at the face crop |
| baked-in text / artifacts | OCR + artifact scorer |
| must_not_show / genre leaks | VLM yes/no per item |
| lighting continuity | colour statistics vs the scene's reference grade frame |
| style continuity | style-embedding distance to the scene centroid |
| expression / action | calibrated VLM yes/no |

**Fallback ladder** (if a beat's shot fails after N candidates, swap to a safer staging that tells the same beat; never ship a faulty frame):
- laugh fails -> head thrown back in silhouette against the light + voiced laugh + SFX lettering
- two-shot fails -> OTS, or two singles cut together
- crowd fails -> single subject with a soft-focus crowd behind
- extreme close-up fails -> crop of a high-res close-up
- still failing -> reuse the previous good frame with a camera move + voice carrying the beat

Every fallback is logged so the report shows what was hidden and why.

## 5. Image model: test before assuming

The diagnostic froze Z-Image-Turbo Q4_K_M, 9 steps, guidance 0 (no negative prompts). Before building on it, bake off on the 14 sentinels + D3 shot types + the QA gate, 3 seeds each:
- A. Z-Image-Turbo Q4_K_M (current)
- B. Z-Image-Turbo at higher precision (Q8 / fp8 with offload) for final renders: Q4 may be costing faces and hands
- C. An anime-specialised SDXL model (Illustrious / NoobAI family, ~2.6B): anime faces and hands, real CFG with negative prompts, mature LoRA / ControlNet / reference-adapter ecosystem, fits 8 GB
- D. Two-stage: Z-Image for composition (best prompt adherence; two-person binding 40/40) then C as a low-denoise style/face refine

Pick by QA pass rate + owner blind score + time per shot. Keep **one** look per series, whatever wins.

## 6. Order of work

1. Fix-plan Phase 0-1 (compiler, style lead, ctx, audio wiring, mastering, short direct prompts).
2. Image model bake-off (section 5).
3. **Vertical slice: RI ch1 scene 2 (corridor) + scene 3 (reveal)**, about 60-90 s, through the whole studio pipeline: bible, assets, shots, QA, manhwa page + voiced motion comic. Bar: zero QA failures in shipped frames, plus an owner blind comparison against the reference clip on "nothing catches the eye" and "flows smoothly."
4. The same slice for LotM ch1 (mirror and moon scenes) and one K3 genre, with zero code changes.
5. Only then: full chapters, then series runs.

## 7. Definition of done for "commercial-feeling"

- 0 shipped frames failing the QA gate; fallbacks logged
- every recurring character recognisable by silhouette + colour alone (owner test with faces blurred)
- costume and lighting continuous within every scene
- cuts timed to voice; continuous music/ambience; -16 LUFS
- owner blind test: slice rated >= 4/5 on "nothing catches the eye" and "flow" next to the reference clip
