# Phantasia (formerly EchoTales)

Phantasia (formerly EchoTales) turns a web-novel volume into colour comic pages (webtoon exported from the same panels) and a full-cast audiobook,
driven by a **bitemporal narrative knowledge graph** that tracks who is who, and when, across the whole book.
Everything runs on your own machine; the stub modes need no GPU and no network.

## Goal (as of 2026-12-13)

- **The opponent is frontier LLMs**, not BookNLP (D84, 2026-12-11, [`docs/design/decisions.md`](docs/design/decisions.md)).
  Frontier models (ChatGPT Plus driven through Chrome) are measured baselines only, never runtime components.
- **Runtime budget:** 8 GB VRAM, no CPU offload, local models only, models of 8B or smaller (`gemma2:9b` is the one exception).
- **Target:** ChatGPT-level web-novel adaptation quality, comic pages first, audio next, anime later, using local models only.
  Where that is not reachable, the docs say so. It is not reached today (table below).
- **Research contribution:** the bitemporal graph and its evaluation against frontier models. Audio and visual are the demonstration surface.
- **Narrow claim, not a general one:** a general 8B model will not match frontier reasoning (observer QA 0.44 vs 0.45 for the passage
  alone, below). The bet is only that on specific tasks (speaker, appearance, scene state, spoiler-safe state) a fine-tuned 8B reader
  plus persistent state may reach frontier quality at about $0. That has not been tested yet.
- Retired by D84: no clustering, generic descriptors, precision over recall, and the high-precision part of non-negotiable 7.
  Kept: chapter is not time, self is not persona, retraction is not interval end, delivery markers, no tuning on test,
  no novel-specific rules, gold read-only, no novel text sent to external providers without approval.

## Status

| | What | Evidence |
|---|---|---|
| Works | Stub-mode pipeline end to end, no GPU; core+pipeline tests 3,810 passed on 2026-12-10 (not re-run after later commits) | `CLAUDE.md` Setup and testing |
| Works | Spoiler-safe `state_of`: name leaks 31.57% (341/1080) to 2.16% (16/740) on P&P; human gold n=48: 4/48 to 1/48 | `docs/results/RESULTS_2026-12.md` |
| Works | Speaker attribution, `gemma2:9b` reader: LotM 96.5%, RI 96.4%, ORV 89.7%, against model-drafted references, so regression numbers only | `data/eval/reader/bakeoff-gemma2-9b.json` |
| Gap | Blind visual adaptation, RI ch1-3 (one judge, 0-5): ChatGPT 3.87, shipped CLI 2.47, research harness 2.27. Local defects by share: same face, wrong age or outfit 27%; wrong setting 24%; static staging and invented panels 24%; verbatim text dumps 21% | `data/eval/adaptation_analysis/RI/SUMMARY.md` |
| Gap | Observer-specific QA (CharToM, n=100): EchoTales 0.44 vs the passage alone 0.45; target 0.85 failed | `docs/results/RESULTS_2026-12.md` |
| Gap | Coreference on the LitBank-20 holdout: raw f-coref LEA F1 57.84 vs ours 45.14 (p 0.001); fewer wrong merges per 100 links was the only win | `docs/results/RESULTS_2026-12.md` |
| Failed | R2 H-pred (hypothesis-error flags) rejected: AUC 0.650 vs 0.763 for the scorer's own confidence | `data/eval/rnd2/r2_hpred.json` |
| Failed | T1 short scene-state prompt rejected (blind preference 3/12 and 0/12) | `data/eval/rnd2/t1_short_scene_state.json` |
| Failed | T2 identity data-path fix failed its frozen gate (preference 4/12 against a bar of 8; extra_faces 20/40). Its bug fixes stay. The renderer ceiling (Z-Image two-shots 0/8, establishing 0/8), not prompt wording, is the lesson | `data/eval/rnd2/t2_identity_datapath.json` |
| Done | Inter-stage loss audit: 15 hops (9 HIGH), 7 fixed, 6 instrumented, 8 awaiting design decisions | `docs/results/INTERSTAGE_LOSS_AUDIT.md` |
| Done | Lettering condensation (`--condense-lettering`, default off): balloons split at clause boundaries; page-level check on RI ch2 (24 to 26 slices, balloons stay in frame); LotM ch1-3 not checked | `data/eval/q1/` |
| Measured | ChatGPT baseline dialogue fidelity: evidence quotes match the book 99% (RI ch1) but lettered image text matches closely on 17.5% of lines in ch1 vs 2.2% in ch2+, with no decline by chat position; cause leans to the compact prompt and image-text rendering (exploratory, OCR noise). Prompt v2 plan written, not applied | `data/eval/frontier_fidelity/`, `docs/research/FRONTIER_PROMPT_V2_PLAN.md` |
| Provisional | FLUX.2 klein 4B probe (Q2b): two-shot 4/8, establishing 6/8, peak VRAM 7,637 of 7,680 MiB, no offload; single judge, second-judge attempt with small local VLMs uninformative; reference-free Z-Image controls 7/8 and 3/8 (not comparable to the old 0/8) | `data/eval/rnd2/q2b_klein_probe.json` |
| Built | Epoch age/outfit traits (`--epoch-traits`, default off, chapter-based position only; flashback-safe needs a breakdown-producer field); invented-fact scorer (RI ch1-3 first run: local lower than ChatGPT on names and unmatched dialogue on 3/3 chapters, exploratory, 5-of-6 rule not evaluated); continuity detector (first run on RI ch1-3 flagged one extraction defect) | `docs/HANDOFF.md` section 22, `data/eval/q4/`, `data/eval/q6/` |
| Next | QLoRA fine-tune of the 8B reader, then the director, from ChatGPT-drafted references (dev RI ch1-20, frozen test RI ch21-35). Not started | `docs/HANDOFF.md` |
| Next | Continuity guard (attribute timelines, check each panel plan against `state_of`), shot planning that avoids shots the renderer cannot draw, merging the research harness into the shipped CLI and deleting the old render path | `docs/results/IMAGE_PIPELINE_MERGE_PLAN.md`, `docs/results/COMPONENT_LEDGER.md` |

ChatGPT-drafted annotations are `machine_candidate`, not truth: the owner reviews them in the Annotation Studio
(`data/gold/frontier_gpt/PROVENANCE.md`). Audio listening quality has never been tested blind.

## Links

[`docs/HANDOFF.md`](docs/HANDOFF.md) (current state, "Pick up here") |
[`docs/results/RESULTS_2026-12.md`](docs/results/RESULTS_2026-12.md) (scoreboard, built by `scripts/eval/build_results.py`) |
[`docs/design/decisions.md`](docs/design/decisions.md) |
[`docs/design/master_plan.md`](docs/design/master_plan.md) |
[`docs/EVOLUTION.md`](docs/EVOLUTION.md) | [`docs/README.md`](docs/README.md) (index)

## Quick start (no technical background needed)

1. Run `scripts/setup.sh` once. It checks your graphics card, tells you what it will download, and asks first.
2. Run `make serve`, then open http://127.0.0.1:8787 and press **Make a story**.
3. Paste your story (or drop a `.txt` / `.epub`), choose **Comic**, **Audiobook** or **Both**, and wait. The page tells
   you in plain words what it is doing, and you can download everything as one ZIP when it finishes.

| Your graphics card memory | What to expect |
|---|---|
| 8 GB (for example RTX 4060) | limited synthetic GPU admission has been measured; full-chapter capacity and quality depend on the route and settings |
| 12 GB or more | may offer more headroom; chapter performance has not been established here |
| under 6 GB or no card | the page says so; comics need a card, text-only steps still run |

Sharing is **optional and off by default**. Nothing leaves your computer unless you add these lines to `.env` and then
 tick "I have the rights to share the source and generated files" and press Share on the result page:
`ECHOTALES_SHARE_BUCKET` (any S3-compatible storage), plus optional
`ECHOTALES_SHARE_ENDPOINT` and `ECHOTALES_SHARE_PUBLIC_URL`. The AWS SDK's
normal credential chain (profiles, SSO, roles, or environment credentials) is
used by default; `ECHOTALES_SHARE_ACCESS_KEY` and
`ECHOTALES_SHARE_SECRET_KEY` remain optional for compatible deployments.
Sharing also needs `pip install boto3`.

## Install and run

```bash
scripts/setup.sh      # detects your GPU, lists each model and its licence, asks before downloading
make demo             # stub-mode demo on a sample book, no GPU
make serve            # the studio, at http://127.0.0.1:8787
```

`scripts/setup.sh --dry-run` shows the hardware preset it would pick (`laptop-8gb`, `desktop-24gb` or `cloud`)
and changes nothing. A CUDA Docker image is available through `docker compose up`.
`uv run echotales engines --commercial-safe` lists every engine whose licence has been checked as allowing
commercial use; engines whose licence has not been checked are left out, not guessed.

In the studio (http://127.0.0.1:8787): create a project, upload an EPUB, then use the five-step "Make the
audiobook" panel. The experimental Pages **Adapt a chapter** panel and `echotales adapt` command have separate prerequisites and verification limits; see the [adaptation guide](docs/results/ADAPTATION_GUIDE.md). Language models run locally through ollama; speech and image generation need a GPU. The stub
modes (`ECHOTALES_LLM_MODE=stub`) run everything without one.

Pages & Sentinels: `echotales pages` lays panels out as a vertical **webtoon** strip by default (`--format manga` or `comic` for paged layouts) and places speech/caption lettering deterministically off faces when detected (EVOLUTION 4.185). With `--storyboard` and `--draw zimage`, `--sentinels auto` draws only the gold sentinel panels in `data/gold/sentinels/*.yaml`, and `echotales sentinel-eval` scores face identity (YOLO + CCIP), calibrated VLM coarse checks, face occlusion, and place cards side-by-side against `v66_phase1` (`docs/design/v68_plan.md`). `--look bw` gives a black-and-white screentone look and defaults the format to right-to-left `manga` (unit-tested only, EVOLUTION 4.188).

Comic input: `echotales comic ingest|build` read a folder, `.cbz` or `.pdf`; `echotales comic fetch <chapter-url>` (or the
Studio's "Paste a chapter link") downloads a chapter's page images into `data/raw/comics/<id>/` first. It is generic, with no
per-site adapters, and refuses private addresses, protected or login-gated pages and oversize downloads. You are responsible
for having the right to use what you download (EVOLUTION 4.191). `comic fetch` also takes a browser-saved page (`.html` plus its `_files` folder) or a folder of images and reads it from disk with no network (EVOLUTION 4.196).

## Measured results

Every number below comes from a committed record and names it. Where nothing was measured the cell says so.
This table compares EchoTales' own options. The comparison with a frontier model is in Status above and in
`docs/results/RESULTS_2026-12.md`; the public benchmark (below) still needs other people to fill it in.

| What | Result | Measured on | Source |
|---|---|---|---|
| Speaker attribution, reader on `gemma2:9b` | Lord of the Mysteries 96.5% (167/173), Reverend Insanity 96.4% (81/84), Omniscient Reader 89.7% (130/145) | the reference chapters of each volume (rerun 2026-11-20), against **model-drafted** silver references; the 8 GB card spills about 21% of the model to CPU at the reader's context, so a run is slow | `data/eval/reader/bakeoff-gemma2-9b.json`, `docs/design/decisions.md` D62, `docs/EVOLUTION.md` 4.171 |
| Image model, Z-Image Turbo vs NoobAI XL | Z-Image better in 11 of 12 scene categories; 32.3 s vs 21.7 s per image, peak 5.78 vs 5.42 GiB | 24 briefs, 160 images, 8-GB laptop GPU; scored by one reviewer by eye | `docs/EVOLUTION.md` 4.165 |
| Local video, LTX-Video 2B distilled | about 12 s denoise plus 6 s decode per 4 s clip, 7.0 GB peak (torch) with the model warm; 27-70 s per clip with reloads | 512x768, 97 frames, 8-GB laptop GPU | `docs/EVOLUTION.md` 4.146 |
| Speaker attribution on the public benchmark | not measured yet | Pride and Prejudice, Sherlock Holmes | `data/eval/benchmark/` holds the references |
| Audiobook listening quality | not measured: nobody has listened blind | | `docs/HANDOFF.md` "Pick up here" |

The speaker references behind the first row were drafted by a model, not checked by a person, so those
percentages are regression numbers, not accuracy claims (see "Known limitations").

### Public benchmark

`python -m eval.run_benchmark public status` (or `uv run echotales benchmark status`) lists the references in
`data/eval/benchmark/`: speaker attribution and scene fidelity on Pride and Prejudice and Sherlock Holmes
(public domain), cross-panel identity and scene fidelity on two Pepper&Carrot episodes (CC BY 4.0). They hold
offsets and hashes only, never book text, and **every item is still a model's draft** (`checked_by_human: false`).
`echotales benchmark check` walks a file so a person can accept or edit each item; `score` prints a banner saying
NOT human-verified until that is done. Scoring is deterministic; run `lines` to get what to attribute from your own
copy of the book.

## How it works

The graph answers one query:

```
state_of(target, timeline, position, observer=READER)
  -> {aliases, attributes, relationships, persona, certainty}
```

(`StateOfResult` also carries a `truth_status` field, defaulted to `TRUE`,
but `state_of()` never assigns it from the underlying fact — as of the
2026-09-24 validation pass it is inert on every call. `certainty`, which
*is* set from the accepted facts, is the field that actually distinguishes
"we know this" from "this is the best reading available".)

Everything downstream — voice selection, prosody, reference images, panel
casting — consumes that query. **The graph is the research contribution.** Audio
and visual are demonstration surface.

The pipeline, in order: EPUB to chapters and blocks, spans, mentions (name list plus NER), identity resolution
(incremental, with evidence accumulation; the earlier "no clustering" rule was retired by D84), a reader pass for speakers and appearance facts, personas
(a body or identity, kept apart from the self), panel direction and image generation, voice casting and synthesis,
then a per-chapter video. Each engine in it is declared once, with its licence, memory need and measured speed, in
`packages/pipeline/src/echotales/pipeline/engines/registry.py`; adding a model is one entry there.

See [`docs/HANDOFF.md`](docs/HANDOFF.md) for current status and open defects,
[`docs/design/architecture.md`](docs/design/architecture.md) for the model, [`docs/design/details.md`](docs/design/details.md)
for per-file detail, and [`docs/design/plans.md`](docs/design/plans.md) for the full specification.

## Why this is hard

The target content is translated Chinese and Korean web fiction, where naming
is volatile in ways Western-fiction tooling does not anticipate:

- One character carries dozens of surface forms, and the set *shifts* over the
  story. Two mentions may share no characters yet denote one person; two may be
  textually identical yet denote different people.
- Titles transfer between holders. The same title at chapter 20 and chapter 300
  is frequently a different person.
- Chapter number is not a time coordinate. A chapter may hold present action, a
  dream replaying a third party's past, and past-life memory.
- Identity is revealed, faked, and retracted. A retraction ("was never true") is
  a different operation from an interval end ("stopped being true").

## What this is, and is not

**High-precision automation with a bounded, measurable review queue.** The
escalation rate — the share of decisions routed to human review — is a
*reported metric*, not a failure mode.

This deliberately replaces an earlier "full automation, no human in the loop"
framing, which contradicted the correction interface, the DEFER queue, active
learning from correction behaviour, and translator-handoff confirmation — all of
which are part of the design. A system that quantifies and bounds its review
burden is a stronger claim than one that pretends to need none.

The identity resolver is honestly characterised as **a hand-tuned rule system
with a learned tiebreaker over five dense features** — not a learned model. The
rare, high-precision signals (explicit identity declarations, exact matches on
confirmed aliases) are hard pre-filters, because they would never accumulate
enough gold instances for a fitted weight to mean anything.

## Scope

| | Scope |
|---|---|
| **Primary novel** | Reverend Insanity Vol. 1 (ch 1–199) — carries the headline results |
| **Spot-checks** | LOTM and ORV, 5 chapters each, for generalisation only |
| **Gold set** | ~200 hard decision points across a full volume, plus 3×5 dense chapters for MUC/B³/CEAF |
| **Audiobook** | Primary novel only (~21,000 spans) |
| **Visual** | **3-chapter showcase** (~40 panels), chosen to demonstrate temporal reference sheets |

Multi-novel breadth is deliberately sacrificed. Hard-case accuracy across one
full volume demonstrates the contribution better than three shallow novels.

## Layout

```
packages/core/       models, store, state_of()  (imports nothing from pipeline)
packages/pipeline/   ingest -> spans -> mentions -> resolve -> knowledge -> persona ->
                     storyboard -> assets -> render/pages -> voice -> compositor/video -> eval;
                     webview_server.py is also the job / correction HTTP API
packages/research/   research arena (imports core+pipeline, never imported back)
packages/ecrdt/      standalone research prototype (frozen during Stage A-G)
webview/             React review and production UI
eval/                benchmark harness; eval/public/ is the public benchmark (python -m eval.run_benchmark public)
scripts/             diagnostic/ (2026-12-05 run, results in data/diagnostic/J_root_causes_and_plan.md), eval/, paper/, review/, maintenance/ (incl. the lint ratchet), reproduce_results.sh, setup.sh
docs/                README.md is the index: HANDOFF (current v68 state), EVOLUTION (history),
                     design/ (incl. v68_plan.md), results/, status/, paper/, archive/
data/                README.md is the map. The parts you touch:
  db/<novel-id>.db     each novel's database (run of record)
  novels/<CODE>/       everything generated for one novel: panels/, video/, audio/, ...
  gold/ eval/          reference sets (incl. gold/sentinels/*.yaml) and measured results
  scratch/             disposable: reruns, test databases, debug output
```

Every default output path comes from `packages/pipeline/src/echotales/pipeline/paths.py`;
nothing else in the code names a folder under `data/`.

`core` importing `pipeline` is a CI failure, because "generation pipelines do
not need to understand the novel" is a claim the paper makes.

## Setup

```bash
uv sync --python 3.12          # 3.12 exactly: ML wheels lag newer; installs librosa (the voice quality check, `voice/qa.py`); pyyaml is a dev dependency
uv run pytest
make verify                    # tests, then the ruff and mypy ratchet (a count may fall, never rise)
```

## Configuration

Copy `.env.example` to `.env`. The pipeline runs against a stub by default, so
the whole thing is testable with no GPU and no network:

```
ECHOTALES_LLM_MODE=stub        # stub | local | api | hybrid
ECHOTALES_MODEL_BACKEND=stub   # stub | ollama | anthropic
```

Per-task model selection lives in `packages/pipeline/.../llm/tasks.py`. No call
site names a model, so switching development (ollama) to production (API) is one
config value.

## Cloud (optional, off by default)

Local stays the default; with no cloud settings nothing changes. Optional hosted engines (RunPod video and multi-reference
keyframes, a character-LoRA job, ElevenLabs speech) are built and tested against mocks only, never run for real. They
read their keys from `.env` (see `.env.example`), and every call is estimated and recorded in a spend ledger that
refuses before sending past `ECHOTALES_CLOUD_BUDGET_USD` (default 9). `echotales cloud estimate --kind video` and
`cloud lora --dry-run` print a cost and send nothing; `echotales cloud ledger` prints the total. ElevenLabs uses your own
key and a library or your own uploaded voice; do not use it to clone a real person's voice without their consent.

## Run on RunPod (optional, costs money)

Nothing here has run for real; the worker packages in `workers/runpod/` are contract-tested against the client only (EVOLUTION 4.180). **Hard stop: the spend ledger refuses any submit that would take the total past `ECHOTALES_CLOUD_BUDGET_USD` (default 9) before anything is sent.** The figures it uses (`ECHOTALES_CLOUD_GPU_USD_PER_HOUR=0.8`; `JOB_SECONDS` video 150, edit 25, lora 1800) are assumptions; set the rate to your endpoint's real price. Read each `workers/runpod/<name>/README.md` first (licence, VRAM, unverified points).

1. **Build and push** from the repo root (`REGISTRY` is your Docker Hub or GHCR name; images are large, so pushing takes a while):

   ```bash
   docker build -f workers/runpod/wan_video/Dockerfile -t REGISTRY/echotales-wan:1 . && docker push REGISTRY/echotales-wan:1
   docker build -f workers/runpod/qwen_image_edit/Dockerfile -t REGISTRY/echotales-qwen-edit:1 . && docker push REGISTRY/echotales-qwen-edit:1
   docker build -f workers/runpod/lora_trainer/Dockerfile -t REGISTRY/echotales-lora:1 . && docker push REGISTRY/echotales-lora:1
   ```

   Before the LoRA build, pin `AI_TOOLKIT_REF` to an ai-toolkit commit that supports Z-Image (see its README).
2. **Create three Serverless endpoints** in the RunPod console, one image each: Min workers 0, Max workers 1, execution timeout 1800 s (LoRA 3600 s). GPU: wan 24 GB (A5000 / 4090) or 48 GB; qwen-edit 80 GB (A100 / H100), or 48 GB with env `QWEN_OFFLOAD=1`; lora 24 GB (4090) or 48 GB. Copy each endpoint id.
3. **`.env`** (gitignored; see `.env.example`):

   ```
   ECHOTALES_RUNPOD_API_KEY=...
   ECHOTALES_RUNPOD_VIDEO_ENDPOINT=<wan endpoint id>
   ECHOTALES_RUNPOD_EDIT_ENDPOINT=<qwen-edit endpoint id>
   ECHOTALES_RUNPOD_LORA_ENDPOINT=<lora endpoint id>
   ECHOTALES_CLOUD_BUDGET_USD=9
   ECHOTALES_CLOUD_GPU_USD_PER_HOUR=<your endpoint's $/h>
   ```
4. **Estimate; this sends nothing** (20 clips is an example, count your own):

   ```bash
   echotales cloud estimate --kind video --units 20
   # {"kind": "video", "units": 20, "estimated_usd": 0.6667, "spent_usd": 0.0, "budget_usd": 9.0,
   #  "would_exceed": false, "assumed_seconds_each": 150.0, "submitted": false}
   echotales cloud lora --character "Elizabeth Bennet" --references <approved-references-dir> --dry-run
   ```
5. **Real run.** Only `cloud lora` has a CLI; the video and keyframe engines are not wired into `anime` / `render` yet (EVOLUTION 4.174), so smoke-test them from Python. Cheapest first, ledger check after each:

   ```bash
   echotales cloud lora --character "Elizabeth Bennet" --references <approved-references-dir>
   python -c "import base64,sys; from echotales.pipeline.video.runpod_video import RunPodVideoEngine as E; from echotales.pipeline.workers_contract import VideoWorkerRequest as R; r=E().generate(R(keyframe_b64=base64.b64encode(open(sys.argv[1],'rb').read()).decode(), prompt='slow camera push', num_frames=49, fps=24)); open('clip.mp4','wb').write(r.video_bytes)" panel.png
   ```
6. **Watch and cancel.** `echotales cloud ledger` prints spent, remaining and every call (an estimate counts until it is settled with the billed execution time). To stop: cancel the job, or set the endpoint's Max workers to 0 in the console; a client timeout also cancels its job. RunPod's billing page is the authority; replace the assumed rate and seconds with its figures after the first run.

## Security

The Studio is a single-user tool for your own machine, and it assumes that.

- **Localhost only by default.** `webview-server` listens on 127.0.0.1. With no `ECHOTALES_WEBVIEW_PASSWORD` set there is
  no login, so the server refuses to start on any other address (`--host 0.0.0.0` exits with an error) and answers only
  requests whose `Host` is `localhost`, `127.0.0.1` or `::1` (a defence against DNS rebinding). The Docker image opts out
  of the bind check because `compose.yaml` publishes the port on the host's 127.0.0.1 only.
- **To share it on a network, set a password.** `ECHOTALES_WEBVIEW_PASSWORD=...` turns on a login (`Authorization: Bearer
  <session token>`, 12-hour sessions, five wrong passwords per minute then HTTP 429). Use HTTPS in front of it (a reverse
  proxy): the password and token travel in clear text otherwise. Media tags cannot send headers, so output files and
  the companion page also accept `?access_token=`; treat those URLs as secrets.
- **Cross-site requests.** Writes require the request's `Origin` to match the page the server serves (or a localhost
  dev server, or `ECHOTALES_CORS_ORIGINS`); there are no cookies, so there is nothing for another site to ride on.
- **Uploads are untrusted.** EPUBs, comic archives, voice clips, pictures and `.etpack` files are size-capped,
  archive paths are never used to write, and job parameters cannot name server folders. Files served back from a
  project (`output/file`) are sent `nosniff`, and HTML or SVG among them is sandboxed. A pack can still carry bad
  prompts or review decisions: import packs from people you trust.
- **Keys** (`.env`: RunPod, ElevenLabs, Anthropic) are read from the environment only, sent only as request headers,
  and never written to logs, errors, the cloud ledger or API responses.

Found something? Open a private security advisory on the repository rather than a public issue.

## Source texts

Source novels are **not** committed. Place your own copies in `data/raw/` and
register them in `data/sources.toml`.

`data/gold/` stores character offsets and short evidence snippets rather than
chapter text — the CoNLL/OntoNotes convention — so annotations can be shared
with collaborators without redistributing the novels.

## Languages

EchoTales is English-only for now. The name gazetteer, the speaker rules and the dialogue-quote handling were
built and measured on English text, and a book in another language would build without an error and be wrong
without saying so. The Studio upload screen shows the same statement (the upload reply carries a `language` field).
Other source languages will be added in the order people ask for them.

## Known limitations

Stated here because they are load-bearing, not incidental.

- **Exchangeability violation in conformal prediction.** The gazetteer is
  designed to make decisions easier as the volume progresses; that is the
  compounding contribution. It also breaks the exchangeability assumption
  standard conformal prediction requires. **Not yet mitigated**: `resolve/
  gate.py` implements standard (non-Mondrian) conformal calibration — a
  single global `alpha` over the whole score distribution, not a
  class-conditional split keyed on `alias_type` (see `docs/HANDOFF.md`'s
  "Architecture-review items not yet implemented" item 4, "not started").
  The residual violation is unmitigated, not merely residual, and is
  reported as an open limitation.
- **There is currently no confirmed gold set at all.** Every file in
  `data/gold/` is draft coverage — model-drafted, `confirmed: false` — and
  the one file that previously read `confirmed: true` (RI ch1-60, 6,952
  records) was retracted 2026-09-23: it was built by reading the
  pipeline's own resolved output back out of its database, so scoring
  against it measured the system against itself (`docs/EVOLUTION.md` 4.74).
  It is quarantined at `data/gold/_unusable/`. Full-volume draft coverage
  exists for all three novels; two small files
  (`reverend-insanity-c1-c5.jsonl`, `reverend-insanity-hardcases.jsonl`)
  are independent of pipeline output but still unconfirmed. No standard
  coreference metric or long-span hard-case result in this repository is
  currently anchored to human-reviewed ground truth.
- **The "independent" RI silver set is also trivially easy, for a second,
  unrelated reason.** Measured 2026-09-24:
  `reverend-insanity.jsonl`'s silver subset is 1,816 mentions over only 23
  distinct surface strings, 100% recoverable by grouping on the literal
  surface — no coreference resolution required to score well on it.
  `reverend-insanity-c1-c5.jsonl` is 100% recoverable too, over 308 scorable
  mentions and 34 surfaces. Scoring
  it reproduces exactly the B³ P=100.0/R=94.6/F1=97.2 that `docs/EVOLUTION.md`
  4.74 already retracted for a different reason (gold drafted from the
  pipeline's own output). `reverend-insanity-hardcases.jsonl` (63.6%) is the
  only evaluation set in this repository that measures anything. An
  automated check (`eval/validate_gold.py::_surface_triviality`) now fails
  any gold file that scores ≥99% recoverable this way.
- **No global collision-free voice assignment.** In a long cultivation novel the
  co-occurrence graph over principals is near-complete, so the chromatic number
  exceeds any archetype-appropriate palette. Colouring runs within archetype
  buckets and residual collisions between non-co-occurring minor characters are
  accepted and logged.
- **Visual pipeline is a 3-chapter showcase**, not a volume-scale system.
- **Phase 6 thresholds are untuned.** See `docs/HANDOFF.md` Section 4.1.
- **Copyright.** Code is Apache-2.0 (see `LICENSE`, `NOTICE`). Source texts are
  not redistributed by this repository and must be supplied by the user.
