# Persistent scene continuity: implementation and local evidence

## Outcome

Implemented persistent set/view contracts, exact background composition, optional CPU foreground extraction, explicit visible-cast selection, image-bound receipts and a pre-export pixel audit. A real local Z-Image experiment generated seven images. All three supported panels preserved the declared background region exactly. Rectangular composites were visibly unacceptable; a subsequent CPU matte pass removed their rectangular scenery patches without another diffusion generation.

This is a narrow engineering result. Character identity, costume details, contact shadows, new camera angles and full-chapter artistic acceptance remain unproven. No requested novel chapter has completed rendering. Do not describe this as frontier-model parity.

## What changed

- `render/continuity.py` loads a chapter's set/view contracts from `data_root/novels/<CODE>/continuity/ch<N>.json`. Sets are scoped by segment, narrative layer and first available source block. Creative set descriptions are recorded as art direction, not asserted as novel facts. Each view has a fixed camera, shot and content-hashed plate. Each panel has its own content-hashed editable mask.
- With `require_locked_backgrounds: true`, a missing drawable-panel binding is a planning error. Without a contract, panels are explicitly reported as `unconstrained`; there is no implicit consistency claim.
- Renderer dimensions must match the plate/mask exactly. Assets cannot escape the contract directory. Masks require binary grayscale pixels, with both protected and editable areas. Changed hashes, unknown views, future-scoped bindings, invalid visible cast, text-only bindings and withheld-identity panels fail closed.
- Composition copies the approved background outside the editable area exactly. Optional `extract_foreground` uses the already cached `skytnt/anime-seg/isnetis` ONNX model, running natively on CPU, before composition. The model and runtime versions are frozen in `config.models.lock.json`. No GPU model is offloaded and no weights are downloaded. The matting crop transform, checkpoint hash and alpha digest appear in execution receipts.
- Small figures were poorly detected by full-frame matting. The implementation now processes the explicitly authored actor region at a useful scale. Missing subjects and substantial matte overlap with protected holes cause a refusal. Parts outside the inference crop are not observed; a successful matte does not prove all limbs or props survived.
- Visibility uses an explicit subset of the scene cast for rendering and character references, while retaining the original storyboard's scene participants and dialogue. It does not infer off-camera speakers automatically.
- Fixed views survive sequence replanning. The duplicate-image retry can change its seed, but cannot request a new camera framing for a locked view.
- Z-Image can use the plate for img2img before composition. Klein can consume scoped character references and the final room reference separately. Fixed-room instructions do not ask the model to copy a character reference's pose.
- Fixed a real dispatch regression: Klein references must not set Z-Image's `anchor` flag. Tightened receipt checks for consumed Klein references.
- The final background pixel audit runs before page export. A failed locked region prevents export. This audit does not certify faces, story semantics, perspective or lighting.
- CLI recovery and rendering now share one adaptation digest function. A continuity change cannot silently reuse an old request or force unnecessary source replanning because the two digest implementations disagree.
- Added durable validated directing-call checkpoints. Cache keys include source identity, prompt, system/kwargs, schema, task profile, model identity and content digest. Corrupt or truncated entries are not reused. Cache hits cost zero current inference tokens and are reported separately. All final source gates still run. Unexpected worker termination now reports its exit code and preserves those checkpoints for retry.

## Image experiment

Open `data/eval/local_review/window-continuity-2026-12-18/index.html` locally.

Original synthetic scene: a short-haired adult in a blue coat beside a timber-room window at night. Three actions: standing toward the window, raising a hand, turning toward the camera.

| Variant | New diffusion generations | Finding |
|---|---:|---|
| Empty room plate | 1 | Reusable four-pane window, ridge and three amber lights |
| Independent prompt-only panels | 3 | Background design and exterior positions vary |
| Plate img2img + rectangular composition | 3 | Zero changed pixels in the protected region; obvious wall/floor seams, rejected as an art solution |
| CPU matte refinement of retained composites | 0 | Removed rectangular scenery patches; protected-region mismatches remain zero in all three outputs |

Matched diffusion arms use the same prompts, seeds and 768×512 dimensions. The supported arm combines img2img and composition; it does not isolate either intervention. The matte refinement uses the retained composites rather than raw img2img outputs. Receipts and hashes are in `report.json` and `matte_refinement_report.json`; the original blind-pair package remains sealed and has no human ballots.

Sampled device peaks: 6,191 MiB for the plate batch, 6,193 MiB for prompt-only panels and 5,493 MiB for the plate-conditioned batch, on an 8,188 MiB device, inside zero-swap scopes. Sampling can miss transient peaks. CPU matting is separate native CPU inference.

Unblinded inspection still finds varying coat/collar/hood details and unreliable contact shadows. Repeated fixed-camera backgrounds are now controllable, but this does not establish multi-angle geometry, identity consistency or studio-quality animation. Pixel mismatch counts are not artistic quality scores.

## Whole-chapter progress

- RI chapter 1: current source build completed, 52 local 8B calls, sampled 6,178 MiB. Complete source-verified plan: 68 panels, 25 pages, 86 story blocks from 92 raw blocks. A fresh local review packet is `data/scratch/full_chapter_acceptance_2026-12-18/current_ri_review_v2/index.html`. It includes the full story text, coverage links, complete panel plan and the full speaker audit queue; no human labels or lock are fabricated.
- LotM chapter 1: current source build completed, 18 local 8B calls, sampled 6,178 MiB. The full planning attempt produced a rejected first draft and entered the bounded smaller-window retry, then the worker terminated before completion. It is not an accepted plan. Rejected drafts are retained under `data/scratch/novels/LOTM/storyboard_failures/`.
- ORV chapter 1: current source build completed, 29 local 8B calls, sampled 6,178 MiB. Full planning has not yet completed.
- Canonical source databases remain unchanged. The scratch builds have no human-reviewed canon lock. Full novel rendering remains gated by source/canon review; no lock was fabricated to produce a success screenshot.

## Using a contract

Each `sets` entry provides `set_id`, `segment_id`, `layer`, `available_from_block`, `art_direction` and `views`. Each view provides `view_id`, `camera`, `camera_axis`, `camera_pitch`, `shot` and `plate: {path, sha256}`. Paths are relative to the contract directory. The `panels` map binds a storyboard panel ID to `set_id`, `view_id`, `editable_mask: {path, sha256}`, optional `visible_cast` entity IDs and optional `extract_foreground: true`.

Use a different view/plate for a different physical camera setup. Do not treat unrelated generated angles as a geometrically verified set. A story event that changes the room needs a new set state and appropriately scoped bindings. Shared plates, masks and clean art can later support anime framing and limited animation; this implementation does not generate anime or reinterpret all manga panels into film shots.

## Validation

Focused checks passed: 75 continuity, matting, model-lock, CLI, adaptation and interruption tests; then 61 checks after tightening Klein dispatch; 21 checkpoint/production tests. These sets overlap and must not be added into one total. Ruff passes for the changed modules and scripts.

The first broad run was restricted by the filesystem/network sandbox: 4,002 passed, 18 failed, 272 errors, 9 skipped, 1 xfailed. Most errors were denied localhost sockets; it also exposed the CLI resume regression fixed above. A subsequent unrestricted run terminated with exit 143 before completion. A final run uses a separate process group with localhost access; its result must be read from `/tmp/echotales-continuity-final-suite.log` before claiming full-suite success.

## Remaining acceptance work

1. Review source ambiguity and lock RI's current canon in Studio; apply the window mechanism through the full chapter rather than substituting this synthetic test for it.
2. Complete and review LotM/ORV full plans. Retry directing with durable checkpoints; do not discard failed runs or silently shrink chapter coverage.
3. Evaluate character-reference conditioning, costume continuity, shadows and action/prop correctness alongside environment preservation.
4. Establish a shared geometric set for genuinely different camera views; a fixed plate is insufficient for that case.
5. Obtain independent complete-sequence judgments against a matched baseline before a quality promotion. Keep novel→manga first; anime remains a subsequent production branch.
