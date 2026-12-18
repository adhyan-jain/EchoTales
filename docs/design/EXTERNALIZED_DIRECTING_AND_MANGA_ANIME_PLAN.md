# Externalized directing now; manga to anime next

Date: 2026-12-18. Planning review used native **gpt-6.3-astra**, not Antigravity/agy. No private novel text was provided to external services, and no Higgsfield generation was purchased or run.

## Objective

Move the reasoning that a large multimodal generator performs implicitly into inspectable work done by EchoTales: exact state, evidence retrieval, small-model interpretation, legal shot alternatives, sequence search, reference selection, bounded rendering, inspection and correction. The goal is improved accepted images and sequences under a fixed resource budget. More prompts, modules or agents are not themselves evidence of improvement.

**Novel text → manga/comic pages is the first milestone.** Do not start from existing manga or implement anime ahead of that run. Complete an owner-reviewed, canon-locked real novel chapter as a draft; the original-text miniature below is only an operational check.

Comic quality remains the first milestone. Audio only needs enough integration to demonstrate an aligned exchange. Manga-to-anime follows from the same approved narrative and visual records, rather than becoming a separate competing pipeline.

```mermaid
flowchart LR
    N[Novel evidence and state] --> B[Grounded beats and audience state]
    M[Manga panels and exact dialogue] --> B
    B --> D[Small-model shot alternatives]
    D --> S[Visibility, POV and sequence search]
    S --> G[Admitted local image renderer]
    G --> V[Image-bound checks and bounded repair]
    V --> S
    V --> C[Comic pages]
    V --> A[Timed animatic]
    A --> L[Limited animation]
    L --> I[Optional admitted I2V shots]
```

## What the current demonstrations teach us

Higgsfield is a platform with models and agent integrations, not a locally runnable anime engine. Its [Kling documentation](https://higgsfield.ai/creator-hub/help-center/ai-models/how-do-i-use-kling) describes story-to-shot generation, optional first/end frames, and a draft-to-final workflow. That means some directing and temporal inference occurs inside Kling itself. A viral video cannot isolate the contribution of Astra, the prompts, the generator, manual editing or discarded attempts.

Useful repositories and sources:

| Source | What to learn | What it does not establish |
|---|---|---|
| [Official Higgsfield skills](https://github.com/higgsfield-ai/skills) | Tool orchestration, references, job tracking and editing workflow | Local model weights or an 8 GB implementation of Kling |
| [Community anime-action skill](https://github.com/pixelab-ch/higgsfield-skills/blob/main/skills/08-anime-action/SKILL.md) | Explicit reference-first motion instructions | The Astra/Kling demo's exact recipe; this skill routes to different models |
| [Shotblock](https://github.com/shanghaicellcenter/shotblock) | Camera coverage, axis warnings, spatial planning, animatics | A proven automated adaptation model |
| [Manga OCR](https://github.com/kha-white/manga-ocr) | Japanese text crop recognition | Panel detection, order or trustworthy speaker attribution |
| [Magi](https://github.com/ragavsachdeva/magi) | Joint panel, character and dialogue linkage architecture | Admission, licensing suitability or accuracy on our materials without checking |
| [LTX-Video](https://github.com/Lightricks/LTX-Video) | Existing small video-model integration reference | Our strict memory/no-offload admission or studio-quality action |

At least one creator example discloses `#higgsfieldpartner` ([example](https://www.youtube.com/watch?v=PRCOjkkFOAY)); Higgsfield documents [partner benefits and paid campaigns](https://higgsfield.ai/creator-hub/help-center/business/how-do-i-join-a-partnership-or-creator-program). Specific payment for any particular post is unverified. Treat these as demonstrations, not controlled evidence of one-take success or general studio parity. Learn observable shot structure, timing, framing, reference handling and revision patterns. Do not infer private weights or hidden reasoning from the output, or treat generated demonstrations as licensed training data by default.

## Immediate comic milestone: six controlled three-shot scenes

Use six original or authorized scenes: dialogue reversal, withheld identity, clue insert, silent reaction, matched action and timeline switch. Each scene has three shots and explicit source facts, required disclosures, forbidden reveals and reference identities. Freeze cases and seeds before evaluation. Keep held-out scenes separate.

Compare four configurations on the same admitted renderer:

1. Source-only visual prompts.
2. Current EchoTales planning and compilation.
3. Add explicit visibility, POV and continuity state.
4. Add narrow verified feedback and one bounded repair.

Use two frozen seeds per scene. The four configurations cap initial generation at 144 panels; the final configuration permits at most one repair per scene/seed (12 more). Report reference creation separately, cap it before the study, and record every discarded candidate. Stop after this pilot and decide before adding more components.

The new `scripts/eval/reasoning_ablation.py` supplies an initial dispatch-level comparison for a completed run: it freezes source and receipts, preserves final seeds, sizes, references and controls, and replaces compiled visual prompts with full source text. Its scope is deliberately narrower than the four-arm study: it cannot isolate retrieval, reference-design or sequence-search benefit. It produces swapped-order sheets; it does not score its own artistic success.

Evaluate complete matched sequences, not unrelated page numbers. Record mandatory evidence, forbidden reveals, swaps, eyelines, action/prop continuity, readability, blind preference, latency, GPU peak and retries. Keep a proposed addition only if it wins at least four of six pilot scenes and introduces no critical fidelity violation. This is an engineering pilot, not a statistical frontier-parity claim. Report all failures and abstentions.

## Work package 1: separate scene, speech and visual framing

Reuse `Segment.present_cast`, `referenced_cast`, `Panel.cast` and `Letter.speaker_id`. Add optional framing to the existing panel and local-model schemas. Absent framing preserves current behavior; do not reinterpret existing cached boards.

For explicit framing retain all participants and mark each as full, partial (with visible region), or off camera (with reason and source/approved-shot evidence). Keep three concepts separate:

- Focalizer: whose knowledge and emotional alignment guides the beat.
- Optical viewpoint: where the camera looks from, including a character's eyes.
- Speaker: who owns the exact source-linked dialogue.

Carry camera owner/type, gaze target, screen side, axis, crop-safe regions, mandatory visible evidence and forbidden reveals. Reader disclosure is always enforced. A subjective belief is not a canonical fact, and a camera can show a clue that its focalizer misinterprets.

Create one validated render projection used by design, references, spatial planning, dispatch and QA. A shoulder-only participant receives no face anchor. An off-camera speaker does not force an extra visible person or a balloon tail aimed at the listener. OTS still needs two distinct participants. Explicit visibility cannot silently remove a source-mandated actor or reveal an identity.

Touch points: `storyboard/schema.py`, the local-model panel schema, `director.py`, `validators.py`, `critic.py`, `bible/design.py`, `bible/references.py`, `render/spatial.py`, `adaptation.py` and factual audit inputs. Keep original source records and speaker attribution unchanged. Include validated framing in cache identity.

Acceptance case: A speaks; B reacts silently while A is off camera; the next panel shows B's optical view of a clue. Preserve A's line exactly once, show only B in the reaction, exclude B's face in the optical POV and preserve the clue's reveal position.

### Source-grounded action and object disambiguation

Before pixel generation, have the admitted small director describe actor, body part, movement, target, required tool/prop and visible consequence in existing beat/spatial records. Link each to its source span and mark inference. Do not convert a verb into an invented tool, a metaphor into a literal object, or a hand gesture into a familiar but incorrect pose. Source-grounded alternatives must survive semantic packing and be checked on actual images. The live original-text smoke's short-hair/brush/lantern-flower errors are development reproductions for this work, not novel-specific correction rules.

## Work package 2: deliberate sequence choices with actual-image feedback

Extend the existing bounded beam, rather than adding a new planner service. Propose at most three legal framings per beat. Track axis side, eyeline, prop holder, disclosure state and intentional visual holds. Choose combinations across a three-panel window instead of treating every attractive image independently.

After that window renders and exits its GPU worker, inspect image-bound observations before final export. Separate `render_locked`, `verified` and `abstained`; pixel readability cannot verify cast, pose or meaning. The failed Granite observer remains advisory. Calibrate any new automatic criterion per task before using it as a rejection gate.

Permit one targeted correction inside the existing retry budget. Preserve the original candidate, image hash, observation evidence, reason and outcome. A generated image may update realized visual memory, never novel canon. Fail back to the faithful accepted candidate or mark the result for review; do not repeatedly optimize to an unreliable judge.

Acceptance: no future observations enter earlier planning; a forced duplicate or missing required subject is detected by an authorized check or remains explicitly unverified; retry and resume preserve causal order and references.

## Work package 3 (later, after the novel-to-manga run): reuse approved comics as an animatic

For EchoTales-produced comics, reuse clean art, source-linked letters and exact panel order. Do not OCR our own exports. For authorized scans, reuse `comic/ingest`, `panels`, `understand`, `bubbles` and `to_graph`. Preserve page hashes, panel polygons, crop transforms, reading direction, bubble IDs, OCR text/confidence, tail geometry and candidate speakers. Ambiguous reading order and speaker assignment remain unresolved instead of becoming destructive masks or wrong voices.

Current XY-cut and tail-color clustering have limited evidence, especially for overlapping panels and monochrome casts. Improve those consumers before assuming manga understanding is solved. Check any imported detector/OCR model's license and hardware requirements before adoption.

Extend the existing shot/screenplay records with source image hash, integer frame span, crop A/B, motivated camera path, action region, frozen regions, start/end prop state, transition and exact-duration fallback. Build one **6–8-shot, 15–25-second, 24 fps** original animatic. Use a single optional voiced exchange, exact subtitles and minimal sound cues. Preserve source order and zero missing/duplicated lines; total timing error must be at most one frame.

Replace alternating generic push/pull moves with beat-driven holds, reveals, reactions and cuts. Do not infer every camera move from image aspect ratio. Avoid sibling-image or first-matching-audio fallbacks; every asset must be selected by explicit identity.

## Work package 4: limited animation before generative motion

Add only motion that approved layers and masks can support: camera moves, foreground/background parallax, authored eye/mouth cels, small breathing/sway, particles, held action poses and deliberate impact frames. Protect frozen faces, costume details, hands holding important props and reveal-concealing crops.

Existing `compositor/layers.py`, `comic/parallax.py`, `keyframes`, `live2d_rig.py` and the video compositor are reuse candidates. Their approximate masks/overlays are scaffolding, not evidence of production-quality rigging. Require artifact inspection before automatic reuse.

Acceptance: the sequence improves over the approved animatic, preserves identities and causal beats, has no unexpected body/prop motion and can resume without rebuilding accepted shots. Keep the animatic if animation reduces fidelity.

## Work package 5: one strictly admitted I2V experiment

Reuse the existing LTX 2B path before considering another model. Existing scaffolding and cached weights do not establish compliance. Do not use 14B configurations, CPU offload, disk/block swapping of active GPU weights or unmeasured multi-model residency to claim an 8 GB result.

Separate text encoding, VAE input encoding, denoising, decoding and verification into sequential GPU phases where feasible. Persist intermediate tensors/artifacts, not offloaded active weights. Every phase must use the admission lease, zero-swap cgroup, offline content-pinned models, placement checks, load/inference/decode sampling and baseline recovery. The ceiling is **7,680 MiB device-wide** on the 8,188 MiB device; sampled peaks are evidence, not a hard memory quota.

Try one 41-frame atmospheric shot at 24 fps and an explicitly admitted resolution, then at most one additional shot. Avoid multi-character combat as the first experiment. Check intermediate frames for identity drift, forbidden reveals, frozen props, regional motion and endpoint continuity. CLIP similarity alone is not an identity verifier; frame interpolation is not action understanding.

Kill the experiment on placement failure, any ceiling violation, swap, uncontrolled motion or no clear benefit over the animatic. Fall back to an exact-duration hold/limited-animation shot; do not loop a failed action clip. A failed admission is a result, not permission to relax the constraint.

## Completion order and stop conditions

| Order | Deliverable | Exit condition |
|---|---|---|
| Now | Correct comparison/lock/recovery machinery; original-text smoke, then the chosen canon-locked real novel chapter | Verified dispatch, traceable source, complete draft pages, honest comparison scope |
| Next | Six-scene visibility/POV/sequence study | No critical fidelity regressions; useful matched-sequence preference |
| Then | One manga/clean-panel animatic | Complete reading order, grounded dialogue, stable timing and legal crops |
| Then | Limited-animation version | Improvement over animatic without identity/prop failures |
| Last | At most two admitted I2V shots | Fits all runtime constraints and outperforms the fallback |

Keep audio at demonstration level until the comic reasoning study closes. No fresh broad model tournament, sequence-transformer training, hosted runtime dependency or promise of studio-quality fights is part of this plan. Frontier comparisons may be development-only and require separately authorized data and spending. Report the actual quality ceiling, including where better reasoning cannot compensate for the local generator's limits.
# Continuity and public workflow research update — 2026-12-18

The window example is a release-blocking continuity case: a change in camera can change the projection of an exterior, but cannot change its geography without a story event. Current production `render/scene_state.py` persists location, crowd mood and physical-condition floor; `render/spatial.py` conservatively derives actor screen slots and optional mannequin controls. These do not establish persistent room geometry or a calibrated exterior. Do not describe them as solving environment continuity.

Implementation priority before spending more full-chapter render attempts:

1. Persist a source-bounded set record: stable set ID, room/window/door landmarks, exterior landmark arrangement, lighting/time, and character/prop world positions. Distinguish source facts from approved creative completions; unknown details are not novel canon. A state change requires a source event or recorded staging decision.
2. Approve a reusable background plate for repeated camera setups. Composite characters or edit masked regions rather than regenerate unchanged surroundings. New views should derive from a common simple set/blockout and reference assets, not independent descriptions. A single plate does not supply unseen geometry; outpainting alone does not guarantee it.
3. Define camera and visibility per shot separately from world state: camera side, view direction, lens/framing, visible landmarks and off-camera speakers. View changes must preserve world relationships and intentional screen direction. Keep clean art and crop transforms independent of lettering/page layout.
4. Use the Fang Yuan window scene as a targeted sequence acceptance case: repeated framing, closer framing, reverse view, exterior POV, then return to the original view. Check window structure, exterior landmarks, character/outfit, eyeline, illumination and prop state across the sequence. Compare independent generation against plate reuse and shared-set conditioning with a fixed retry budget. No quality win is established until actual reviewed outputs pass; this experiment is proposed, not executed.
5. Only then apply the mechanism through the complete RI chapter, followed by LotM and ORV. Full-chapter coverage remains mandatory; the short sequence is a diagnosis/regression case, not a substitute deliverable.

For later anime, retain one common scene/shot representation with two presentation branches: manga panel crop/page layout and anime camera/duration/motion. Manga panels are evidence and keyframes, not mandatory one-to-one video shots. Reframe from clean art with safe crop/outpaint review; animation needs temporally related motion, occlusion and state transitions, not independent images at higher FPS. On the 8GB target, test plates, masks, compositing, simple geometry and limited animation before local image-to-video; GPU admission is still required. No cloud model's quality or speed is implied by its orchestration repository.

Public sources inspected (read-only; no skills installed or paid jobs executed):

- https://github.com/beshuaxian/higgsfield-seedance2-jineng — prompt/skill collection for directing cloud video; useful camera vocabulary and time-structured shot briefs, not local video weights.
- https://github.com/pixelab-ch/higgsfield-skills/blob/main/skills/08-anime-action/SKILL.md — requires a supplied reference frame and Higgsfield image-to-video calls, with primary/fallback model routing. Useful explicit reference and execution contracts; generation remains cloud-backed.
- https://github.com/higgsfield-ai/skills — official agent integration source; distinguish service automation from open rendering models.
- https://github.com/diegochagas/image-skills — comic workflow tooling including editable lettering and cloud/local components; repository is archived and points to a successor. Assess individual components and licenses before reuse.
- https://github.com/Akihisa-Watanabe/awesome-astra — demo index, including Higgsfield/Blender and Astra/Fable examples; not a reproducible manga-to-anime implementation or independent benchmark.
- https://higgsfield.ai/creator-hub/help-center/tools/how-do-i-use-cinema-studio — product documentation describes reusable character/location/prop Elements, camera controls and AI Director shot assistance. Thus Higgsfield includes orchestration/planning features as well as generation; these claims do not establish our local model capability.
- https://higgsfield.ai/blog/how-to-turn-manga-into-anime-with-ai — vendor demonstration prepares/color-corrects panels, removes lettering, expands aspect ratio and supplies ordered panels to cloud multi-frame video. Its four-panel 15-second example reports three takes; it is not evidence of an unattended full-chapter adaptation.
- https://higgsfield.ai/creator-hub/help-center/tools/how-do-i-use-mangaka — vendor describes an agent-based script-to-comic planner/generator. Useful comparison of workflow stages; consistency claims are not independently verified here.

Search found relevant skills and demo indexes, but did not establish a reproducible Astra6.3/Fable manga-to-anime repository with local 8GB execution. Borrow explicit state, references, shot contracts and selective editing; do not substitute a cloud demo for the project's local reasoning experiment.

