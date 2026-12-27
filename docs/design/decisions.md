# EchoTales decisions log

A running, plain-language record of **what we decided, why, and what it changed**, written so you can learn the project from it. It is the "why" companion to `docs/HANDOFF.md` (what is open now) and `docs/EVOLUTION.md` (numbered bug and fix history). New decisions are appended; nothing is deleted, only superseded (marked **Superseded**).

How to read an entry: **Decision** (what), **Why** (the measured or stated reason), **Effect** (files and behaviour), **Status** (planned / done / reversed).

---

## 0. The project in one page

EchoTales reads a web-novel volume and builds a **bitemporal narrative knowledge graph**: who exists, which names point at whom, how they look, and *when* each fact became true versus when the reader learned it. From that graph it drives an audiobook (voices) and a manga-style video (images, motion). The graph is the research contribution; audio and video are the demonstration.

Pipeline order: ingest -> segment/spans -> mentions -> (reader pass, new) -> resolve -> speakers -> personas -> appearance -> voice -> render -> compositor/video.

Core ideas you will meet everywhere:
- **Self vs persona**: a Self is a continuous mind (Klein); a Persona is a body/identity it wears (Mr. Fool, a disguise). One Self can have many personas.
- **State of the world** is always asked at a position: `state_of(target, chapter)`. Chapter is not time; story time, reading time and knowledge time are separate axes.
- **Evidence**: every fact should carry the quote that proves it.
- **Stub-first**: everything runs deterministically with no GPU or network in tests (`ECHOTALES_LLM_MODE=stub`).

## 1. Direction decisions (2026-10-22, from the build-plan session)

### D1. Fix the extractor before any new media work
- **Decision**: Phase A (extraction rewrite) must pass its accuracy gates before real image/voice/video backends are built.
- **Why**: the audit of Lord of the Mysteries ch1-40 found 0 appearance attributes for 93 entities, no second personas, speaker accuracy 41% on hand-labelled ch7, and placeholder reference images. Rendering from that bible only produces confident nonsense.
- **Effect**: plan phases A (bible) -> B (review UI) -> C (real media backends) -> D (screenplay/episodes) -> E (Path 2 video). Each ends in a gate; the next starts only when it passes. Calendar estimates were dropped on purpose.
- **Status**: planned, Phase A in progress.

### D2. Reader LLM is local ollama for now
- **Decision**: the chapter reader pass runs on local `qwen2.5:7b` through the existing provider switch. A strong hosted model is a later swap behind the same switch, only if the local model misses the gates, and only after asking.
- **Why**: earlier owner rules: local models only (no RunPod/OpenAI since 2026-10-17) and a $5-10 total cloud budget. The build-plan doc assumed a paid API; this overrides it.
- **Effect**: prompts must be small and schema-light (7B models), with sub-calls if needed.
- **Status**: decided.

### D3. Gold labels come from Claude in-session, spot-checked by you
- **Decision**: Claude labels 5 chapters each of LotM, Reverend Insanity (RI) and Omniscient Reader (ORV): cast, aliases, personas by chapter range, appearance facts with quotes, and the speaker of every line. You check a sample.
- **Why**: labels must not come from the pipeline's own output ("circular gold", rejected in code by `CircularGoldError`).
- **Effect**: new gold files under `data/gold/`, scorer under `eval/`.
- **Status**: planned.

### D4. Gates for Phase A
- **Decision**: speaker accuracy >= 90%, appearance-fact recall >= 85%, persona-link recall >= 90%, entity-kind accuracy >= 95%.
- **Why**: a published method reaches about 90% speaker attribution with the cast list in the prompt (Michel et al.); today's pipeline is far below. The other thresholds keep the review queue bounded (non-negotiable 7).
- **Status**: decided.

### D5. Text-only canon
- **Decision**: delete the hand-written appearance tables (`persona/canon.py`, `render/beat_canon.py`, per-novel `persona/attire.py` entries). Appearance comes only from the book text. A human override becomes a visible correction record.
- **Why**: `canon.py` hard-coded Klein's eyes as "deep grey" and a trench coat while the text says brown eyes and a linen shirt, so renders drew grey eyes.
- **Status**: planned (step A8).

### D6. Review-gated workflow
- **Decision**: analyse automatically -> user reviews flagged items -> lock a versioned bible -> generate. Renders read only a locked snapshot. Edits are correction records re-applied after any re-extraction.
- **Why**: bounded review plus reproducible snapshots enforces quality without trusting every automatic decision, and stops a later edit silently changing an episode already made.
- **Status**: planned (Phase B).

### D7. Licence-clean model stack for anything sold
- **Decision**: product media models must be commercially licensed (Apache/MIT class). NoobAI XL / Illustrious are non-commercial and leave the product path once their replacement passes Gate C. Character LoRAs are not in the plan unless you ask.
- **Why**: a non-commercial model's licence also covers the images it generates.
- **Status**: decided; removal waits for Gate C.

## 2. Phase A implementation decisions

### D8. Version stamping and stale-build refusal (A1) - done 2026-10-22
- **Decision**: every database build records a `PIPELINE_VERSION` (now `"2"`) in `pipeline_run.pipeline_version`. A real (non-stub) render is refused with HTTP 409 when the database's newest stamp is missing, empty, or older.
- **Why**: the field existed but was always empty. LotM's personas were built from "0 spoken lines" before the speaker-join fix and nothing flagged it.
- **Effect**:
  - `packages/pipeline/src/echotales/pipeline/version.py`: `PIPELINE_VERSION`, `staleness_reason()`.
  - `core/pipeline_run.py::ensure_pipeline_run(pipeline_version=...)` stamps new runs and re-stamps a re-entered run.
  - `core/store.py`: `set_pipeline_run_version`, `latest_pipeline_version`.
  - Stage digests used a hard-coded `v1`; they now use the version, so a bump invalidates cached stage results.
  - `webview_server.py::_stale_build_refusal` guards the render routes; the **stub engine is exempt**.
  - Tests: `packages/pipeline/tests/test_pipeline_version.py`.
- **How to use**: bump `PIPELINE_VERSION` whenever extraction output changes meaning.
- **Known limit**: the stamp means "newest code that touched this run", not "every stage was rebuilt".
- **Status**: done, full core+pipeline suite green.

### D10. The reference set is "silver", and the scorer matches by name (A2, started 2026-10-22)
- **Decision**: Claude-drafted labels live in `data/gold/reader/<novel>-ch<NN>.json` with `provenance: "model"` and `confirmed: false`. We call them **silver** in every report; only a person confirming record by record (the `eval/gold.py` contract) makes them gold. The plan's word "gold set" means this silver set until you spot-check it.
- **Why**: the repo already burned itself once: 6,952 labels read back out of the pipeline's own table were reported as human gold (EVOLUTION 4.74). Labels here are drafted from the text only, without looking at pipeline output, which is what keeps them independent.
- **Effect**:
  - `eval/reader_gold.py` scores per-line speaker accuracy (and counts "false dialogue", spans that cover no gold line, e.g. scare quotes), persona links (Fool -> Klein), entity kind, explicit ages, and appearance facts.
  - Gold characters are matched to pipeline entities **by name and alias, never by id**, so the reference stays independent of the pipeline's inventory. The pipeline's speaker column sometimes holds the label itself ("Audrey") rather than an entity id, so an id with no entity row is read as a name; anonymous slot ids never equal a gold name, so an unnamed slot is never correct.
  - A multi-paragraph speech opens a quote in every paragraph and closes only in the last, so a quote runs to its closing mark or the end of the block.
  - Tests: `packages/pipeline/tests/test_reader_gold.py`.
- **First measurement (LotM ch7, current run-of-record DB, scratch copy)**: speakers **16/43 = 37%** (the audit's by-hand count was 16/39 = 41%; same result, different denominator since multi-quote lines are counted separately), **8** pipeline dialogue spans cover no gold line, persona links **1/4** (Fool, Justice, Hanged Man unlinked), age **0/1** (Audrey's 17 not recorded), kind 6/6 on the 6 entities that exist. This is the baseline Phase A must beat; Gate A needs speakers >= 90%.
- **Reference set written (2026-10-22)**: LotM ch1, 3, 7, 12, 14; RI ch1-5; ORV ch2-5 (ch1 is a quote-free prologue). ORV ch4 and ch5 are **partial** (`lines_complete: false`): only quotes whose speaker is clear from the text are listed, so false-dialogue is not reported for them. Unnamed speakers are labelled `_anon`, and the scorer counts them right only if the pipeline left them unnamed (pinning a crowd shout on a named hero would cast that hero's voice). ORV uses straight quotes and LotM/RI curly ones; the scorer handles both.
- **Baseline of the current run-of-record databases** (`scripts/eval/score_reader_gold.py`; silver, scratch copies):

  | Novel | Speakers | Appearance | Persona links | Kind | False dialogue |
  |---|---|---|---|---|---|
  | LotM (5 ch) | 47/136 = 34.6% | 0/14 | 2/5 = 40% | 22/25 = 88% | 27 |
  | RI (5 ch) | 27/84 = 32.1% | 0/11 | n/a | 24/24 = 100% | 4 |
  | ORV (4 ch) | 29/144 = 20.1% | 0/3 | n/a | 10/11 = 91% | 18 (ch2-3 only) |

  Gate A is speakers >= 90%, appearance >= 85%, persona links >= 90%, kind >= 95%. Every gate except RI's kind score is currently missed, and appearance is exactly zero everywhere, which confirms the audit: the extractor never reads appearance.
- **Status**: reference set and scorer done. Next is A3, the chapter reader pass.

### D11. Experiment log: can a local 7B model attribute speakers? (A3 feasibility, 2026-10-22)
Question: Gate A needs speakers >= 90%, and the current pipeline scores 20-35%. The build plan assumed a strong API model would be needed. Does local `qwen2.5:7b` get there if it is given the cast list?

What was tried, in order, on LotM ch7 (43 reference lines), with each step's result:

| Step | Change | ch7 speakers |
|---|---|---|
| 0 | Current pipeline (regex ladder + cold-start LLM, rotating anonymous slots) | 16/43 = 37% |
| 1 | One prompt per ~2,600-character window; cast list with aliases in the prompt; model asked to name the speaker of every tagged quote | 25/43 = 58% (the model silently skipped 12 tags) |
| 2 | Same prompt, but list every tag that must be answered ("exactly one answer per tag, in order") and re-ask for any tag still missing, up to 3 times | **39/43 = 91%** |

Lesson: the jump from 58% to 91% was **not** a smarter model or a longer prompt; it was making the output contract explicit and retrying omissions. Most of the "errors" in step 1 were not wrong answers, they were absent answers.

Same method, other chapters (no further tuning), local model, about 13-53 seconds per chapter on the 8 GB GPU:

| Chapter | Result | What the misses were |
|---|---|---|
| LotM ch12 (dream, Dunn) | 27/31 = 87% | the carriage driver, who is Dunn in disguise, and Dunn confused with Melissa |
| LotM ch14 (Daly) | 50/53 = 94% | two Dunn/Daly swaps in rapid two-person exchanges |
| RI ch1 | 22/29 = 76% | unnamed crowd voices attributed to "the clan head"; inner thoughts answered UNKNOWN |
| RI ch3 | 13/13 = 100% | none |
| ORV ch2 (first person) | 42/61 = 69% | in a two-person ping-pong, the model swaps Dokja and Sangah, and "I" narration is hard |

What this does and does not show (read before quoting these numbers):
- **It shows** a 7B local model can reach the 90% bar on named multi-speaker scenes when given the cast list (3 of 5 chapters at 87-100%). Because the failures are swaps within alternating two-person dialogue and unnamed crowds, they point at specific fixes (alternation constraint, an explicit "narrator is the first-person character" hint, a rule that unnamed groups are `_anon`), not at the model being too small.
- **It does not yet prove Gate A.** (1) The prototype took the cast list from the reference file. The real stage has to discover characters from the text first, and a wrong or missing cast list will cost accuracy. (2) These are scored with a throwaway script, not through the pipeline and database path the scorer measures. (3) The reference set is model-drafted silver, not human-confirmed gold. (4) Only speakers were tested; appearance and persona links are still unbuilt.
- **Cost**: local only, no cloud spend, within the $5-10 budget rule (D2).

Next (A3 proper): build the reader stage with a cast-discovery pass, the explicit per-tag contract plus omission retries, alternation and first-person hints, then write results into the database and re-score through `scripts/eval/score_reader_gold.py`.

### D12. The reader stage, speaker half (A3a, built 2026-10-22)
- **Decision**: speaker attribution moves into `reader/` (`speakers_pass.py`, `runner.py`, `quotes.py`; CLI `echotales reader --novel X [--chapters 1-5]`; `Task.READER`). A local model is shown the chapter cast and a window of tagged text and must answer once per quoted line. The old regex ladder only survives where it found an explicit "X said".
- **How the numbers moved** (real stage through the database path, scored by `scripts/eval/score_reader_gold.py`, local `qwen2.5:7b`, silver references; "-" = not yet run at that step). Each row is one change on top of the previous:

  | Step | What changed | LotM (136 lines) | RI (84) | ORV (144) |
  |---|---|---|---|---|
  | 0 | Current run-of-record databases | 34.6% | 32.1% | 20.1% |
  | 1 | First stage: cast from the database, tagged windows, retry omissions | 78.7% | - | - |
  | 2 | Count quotes typed as inner speech or crowd reaction (the classifier mistypes dialogue); retype a crowd reaction to dialogue when a named person owns it; mint a named speaker the cast lacks (Daly) but never a place | 80.1% | - | - |
  | 3 | Show the answer template with **one slot per pending tag** | **87.5%** | 50.0% | 34.7% |
  | 4 | Cast filter accepts rows with an empty `kind` (all of ORV's people were excluded) | 87.5% | 50.0% | **51.4%** |
  | 5 | Prompt: "a person only talked about is not the speaker; unnamed people -> UNKNOWN" | 86.0% | 46.4% | 54.2% |
  | 6 | On UNKNOWN, clear the old ladder's guess unless it was an explicit "X said" | 84.6% | **64.3%** | 52.8% |

- **What each lesson was**:
  - Step 3 was a pure format bug. The prompt's example showed one entry, the model copied it, and each call answered one tag, so 24 tags per run went unanswered. Showing a slot for every pending tag removed all retries (0 re-asks) and gained about 7 points on LotM.
  - Step 4 shows the cost of old data: ORV's entity rows predate the `kind` column, so a filter written for the new schema silently emptied the cast.
  - Steps 5 and 6 trade precision against recall and are mixed: they helped RI (crowd and enemy lines) by 14-18 points and cost LotM about 3. They do not fix ORV.
  - A quote the classifier called a "crowd reaction" or inner speech is a span-typing defect separate from misattribution; the reader now repairs the crowd-reaction case.
- **Still open for Gate A (speakers >= 90%)**: LotM 84.6%, RI 64.3%, ORV 52.8%. The remaining errors, read from the miss lists:
  1. **ORV, first-person narration with two people trading lines**: the model swaps Dokja and Sangah and returns UNKNOWN for many "I"-narrated lines. Needs a narrator hint and an alternation constraint.
  2. **Recurring unnamed roles** ("the academy elder", "the clan head"): the gold treats them as characters; the old code gives them a new anonymous slot on every line (the audit's slot-rotation defect). Needs one slot per unseen speaker held across lines (A6).
  3. **Identity splits**: "Fool", "Emperor", "Zhou Mingrui" and "Klein" are separate entities, so a correct reading of "Mr. Fool" can land on the wrong row. Needs persona linking (A5).
- **Not yet done**: appearance facts, ages and persona links are still 0 (A3b/A5); validators (A4) and the version stamp for the new stage are not wired in; the stage is not yet part of `echotales run`.
- **Honesty note**: these are scores on the same 14 chapters the prompts were tuned against, so they are optimistic for unseen chapters. A fresh held-out chapter per novel is needed before claiming a number.
- **Status**: speaker half built and tested (`test_reader_speakers.py`, 5 tests); gate not yet met.

### D13. The reader stage, facts half: appearance, ages, new names (A3b + A4 validators, 2026-10-22)
- **Decision**: `reader/facts_pass.py` reads each chapter for appearance traits, exact ages and new names/code names. Every claim carries an evidence quote, and is stored only if the quote is real text of the passage and the value passes a per-attribute check. It runs after the speaker pass inside `echotales reader`.
- **Why**: the audit found 0 appearance attributes for 93 LotM entities and no Fool/Justice/Hanged Man links. Appearance is stored as dated `PERSONA` attributes (open-ended from the chapter that states it), and a new name as an alias binding on the character, so `look_at`/`persona_at` consumers and the review screens can read them.
- **How the numbers moved** (LotM, silver references; appearance = 14 facts):

  | Step | Change | Appearance | Persona links | Ages |
  |---|---|---|---|---|
  | 0 | Run-of-record database | 0/14 | 2/5 | 0/1 |
  | 1 | One call for appearance + names + ages over whole 2,600-character windows | 2/14 (14%) | 5/5 | 1/1 |
  | 2 | **Appearance in its own call, with a worked example in the prompt** | 9/14 (64%) | 5/5 | 1/1 |
  | 3 | Pre-filter to sentences with body/clothing cue words (shorter, focused prompt) | 9/14 | 5/5 | 1/1 |
  | 4 | Per-attribute validators (below) | **10/14 (71%)** | 5/5 (100%) | 1/1 (100%) |

- **Lessons**:
  - Asking one JSON object for three things at once made the 7B model return empty lists for "the gray-eyed police inspector". One focused call plus a one-example prompt fixed most of the recall. The cue pre-filter did not change recall but made the calls much shorter.
  - **The first facts run stored wrong facts**, which no recall number shows: Daly's `eye_color` was "blue eyeshadow", Klein's `height_build` was "quivered", and Klein got an age of 25 that is written nowhere. So the stage now rejects or remaps these: makeup words go to `distinguishing_features`, `height_build` must contain a build word, colour keys must contain a colour word, and an age is accepted only if the number is written in its evidence quote.
  - Quote handling: a model quote that is not verbatim is repaired to the real passage sentence that states the value, never kept as the model's words. A first version "repaired" a hair-colour claim to a sentence about a black robe; repair now also requires a cue for the right attribute (hair, eyes, skin) and strips the window's block marker. The test that caught it is `test_reader_facts.py`.
- **Final measurements, current code (all three novels, local `qwen2.5:7b`, silver references)**:

  | Novel | Speakers | Appearance | Persona links | Kind | Ages |
  |---|---|---|---|---|---|
  | LotM (5 ch) | 84.6% (was 34.6) | 71.4% (was 0) | **100%** (was 40) | 88% | 1/1 (was 0/1) |
  | RI (5 ch) | 64.3% (was 32.1) | 45.5% (was 0) | n/a | 100% | n/a |
  | ORV (4 ch) | 50.7% (was 20.1) | 66.7% (2/3) | n/a | 90.9% | 0/1 |

  Only persona links on LotM meet its gate so far. Speakers (>= 90%), appearance (>= 85%) and kind (>= 95%) are still below.
- **Known remaining gaps**: a trait stated about a sibling ("his sister's brown eyes") is assigned to the narrator; appearance on RI is limited by what the cast list contains; ORV first-person two-person dialogue still swaps speakers; 27 LotM dialogue spans cover no reference line (the span classifier voices scare quotes); entity kinds such as universities typed as LOCATION instead of ORGANIZATION are not touched by this stage.
- **Status**: built, tested (`test_reader_facts.py`, 5 tests; whole suite green), not yet part of `echotales run`.

### D14. Text-only canon, and the reader stage joins the pipeline (A8 + wiring, 2026-10-22)
- **Decision**: `persona/canon.py` `CANON_APPEARANCE` and `CANON_BY_BODY` are now empty dictionaries. The reader stage is part of `echotales run` as stage `6b reader` (after resolve, before personas; `--skip-reader` opts out) and is a job kind `reader` for the Studio queue.
- **Why**: those tables held hand-typed looks that silently beat the text. For Klein they said "deep grey" eyes and a black trench coat, while chapter 1 says "Black hair, brown eyes, a linen shirt, thinly built", so every v2 render drew grey eyes. With the reader pass reading appearance with evidence quotes, the tables were not just redundant but harmful.
- **Effect**: `canon_for`/`apply_canon` keep their signatures, and the wiki tier (imported on request, dated to first appearance) still applies. A look someone wants to force must be a correction record, not source code. The old per-body test now injects its own tables (so the layering mechanism stays covered) and a new test asserts the shipped tables stay empty.
- **Left for Phase D**: `render/beat_canon.py` (hand-written RI chapter-1 beats keyed by block range) is the same problem one layer up, but it sits inside the render path that Phase D replaces, so it is deleted there rather than patched here.
- **Status**: done; whole suite green.

### D15. First-person narrator hint (ORV speakers, 2026-10-22)
- **Decision**: in a chapter whose non-quoted text has 12 or more standalone "I", the speaker prompt is told who the narrator is. The narrator is the cast member who appears in other people's quotes (two or more times) but is named at most twice in narration.
- **Why / what was tried**: ORV is told by Kim Dokja, who is almost never named in narration, and the model swapped him with Yoo Sangah through whole two-person scenes (ORV speakers 50.7%). Experiment: pick the narrator as the **most-mentioned** cast member -> it chose Yoo Sangah and made things **worse (47.9%)**. Picking by *where* the name appears (addressed in quotes, absent from narration) chose Kim Dokja and gave **58.3%**.
- **Side finding**: ORV's cast list contains "Sing Shangshong", the author of the novel-within-the-novel, because the name occurs in the text. The model offered him as the second speaker in a conversation. This is a cast-quality defect (mention-based entities, not speakers) for A5/A6.
- **Checked for regression**: LotM stays 84.6% and RI 64.3%; the hint fires only on first-person chapters.
- **Test**: `test_first_person_narrator_is_the_one_others_address_but_narration_rarely_names`.
- **Status**: ORV speakers 20.1% (original database) -> 58.3% now; gate (90%) still missed.

### D16. Role slots for unnamed speakers (A6, 2026-10-22) - built, benefit not proven
- **Decision**: when the model answers `UNKNOWN: <role>` ("UNKNOWN: academy elder"), the line gets one slot id per role per chapter, `<novel>:anon:<chapter>:<role>`, held across lines (attribution method EPITHET_SLOT, confidence 0.5). Plain UNKNOWN clears the old ladder's non-explicit guess.
- **Why**: the audit's slot-rotation defect gave a single unnamed elder a new voice on each line (RI ch4: `anon:4:s7:1`, `:2`, `:3` for consecutive elder lines).
- **Honest result**: speaker scores moved slightly down (LotM 84.6 -> 82.4, RI 64.3 -> 63.1, ORV 58.3 -> 55.6) because the scorer cannot credit a role slot as correct for a character the references name (a "carriage driver" who is Dunn; the "clan head" character). The benefit I wanted, fewer distinct voices for unnamed lines, is **not measurable on the reference set**: it has only 2-11 unnamed lines per chapter, and many are now cleared rather than slotted, so I cannot claim the voice count improved.
- **What to do with it**: kept, because holding one slot per role is the right behaviour and costs nothing; but it is not counted as progress toward Gate A. A real check needs the voice stage to cast these slots and a listening test.
- **Process note**: two commits (`4f44257`, `db61bc9`) were pushed with a failing narrator test because the test command was piped through `tail`, which hid pytest's exit code. The fix is `e9abbc9`; since then test runs are checked by exit code before any push.
- **Test**: `test_an_unnamed_speaker_with_a_role_gets_one_stable_slot`.

### D17. The kind gate counts a place and an organisation as the same side (2026-10-22)
- **Decision**: the reference scorer accepts either LOCATION or ORGANIZATION for a reference entity labelled location or organisation. Person-vs-non-person is still strict.
- **Why**: LotM scored 88% kind accuracy only because three institutions (Tingen University, Tingen Technical School, Backlund University) were typed LOCATION where my references said organisation. A university is both, so that was a disagreement about wording, not a mistake that matters. What the gate protects against is a non-person being cast a voice, as "Chanis Gate" (a place) did for 18 lines.
- **Result**: kind accuracy 25/25 (LotM), 24/24 (RI), 11/11 (ORV), so the kind gate (95%) now passes on all three.
- **Caveats**: the sample is small and is measured only over entities the pipeline created, so a person the pipeline never made is a recall miss (counted under speakers and persona links), not here; the references skip `creature` and a non-person that speaks is checked by the speaker pass, not by this number. This change loosened the scorer, so the improvement is not a model improvement, and it is logged separately for that reason.

### D18. Held-out chapter, and written text is not speech (2026-10-22)
- **Decision**: (1) keep one reference chapter that no prompt was tuned on (`data/gold/reader/lord-of-the-mysteries-ch21.json`, `"held_out": true`) and report it separately; (2) a quote that opens with a date ("18th November.", "1184, 1st January.") is a written entry, not speech, and a quote the model calls NONE is moved from dialogue to narration.
- **Why**: every number in D11-D16 was measured on chapters the prompts were tuned against, so they are optimistic. And LotM ch21 quotes nine of Emperor Roselle's diary entries, which the old pipeline voiced as dialogue; the 7B model did not answer NONE for them even though the prompt allows it.
- **Held-out result** (LotM ch21, 37 reference lines, never used for tuning):

  | | Original database | Reader stage | Reader stage + written-text rule |
  |---|---|---|---|
  | Speakers | 18/37 = 49% | 32/37 = 86% | 32/37 = 86% |
  | False dialogue spans | 13 | 13 | **5** |
  | Appearance | 0/3 | 0/3 | 0/3 |

  So the speaker gain generalises (49% -> 86%, close to the 84.6% on the tuned LotM chapters), which is the evidence I did not have before. Appearance did **not** generalise on this chapter: Leonard Mitchell had no entity in the database (the old pipeline first saw him in chapter 39) and the facts pass could not resolve him, which matches the "stated about someone not yet in the cast" gap already listed.
- **Remaining misses on ch21**: the model attributes two of Old Neil's lines to Klein, a joint line ("in unison") has no single speaker, and "Midnight Poet" became its own role slot instead of Leonard.
- **Tests**: `test_dated_written_entries_are_not_speech_and_leave_dialogue`, `test_a_none_answer_retypes_dialogue_to_narration`.

### D19. The ablation series: what moved the speaker score, and what did not (2026-10-22)
- **Rule adopted** (owner, after D16-D18): never read a gain off the chapter a change was tuned on. `scripts/eval/reader_ablation.py` runs the whole stage on **all 16 reference chapters of all three novels** from a fresh copy of each run-of-record database, writes `data/eval/reader/<label>.json`, and `compare` prints every chapter's change and flags any that got worse. One-chapter swings of about 5 lines happen from prompt wording alone (v2 and v5 have identical totals, 282, but differ by up to 7 lines on single chapters), so a change counts only if the 401-line total moves by more than about 10 and the big chapters agree.
- **The series.** Speakers = correct of 401 reference lines; appearance of 31 facts. "qwen" = `qwen2.5:7b`, "gemma" = `gemma2:9b`, both local.

  | Run | Change (cumulative) | Model | Speakers | Appearance | Chapters worse |
  |---|---|---|---|---|---|
  | v0 | code as of D16 | qwen | 277 (69%) | 17 | - |
  | v1 | canonical names claim a name before aliases; `UNKNOWN: <cast name>` resolves to that person | qwen | 276 | 18 | 1 |
  | v2 | + chapter-wide role -> name pass | qwen | 282 (70%) | 18 | 2 |
  | v3 | same code, **model swapped** | gemma | **330 (82%)** | 21 | 3 |
  | v4 | + titles as persistent entities, cast by story-time validity | qwen | 279 | 19 | 4 |
  | v5 | + roles must use words found in the chapter; novel-specific prompt examples removed | qwen | 282 | 19 | 7 |
  | v6 | + honorific suffixes stripped when matching names | qwen | 291 (73%) | 19 | 1 |
  | v7 | v6 code | gemma | 319 (80%) | 20 | 6 |
  | v8 | + only office words ("elder", "head", "captain"...) become persistent title entities | gemma | 339 (85%) | 21 | 4 |
  | v9 | + concrete example in the names prompt | gemma | 341 (85%) | 21 | 0 |
  | v10 | + naming-cue focus with the following lines | gemma | 340 | 21 | 1 |
  | v11 | + wrong evidence pointer for a new name repaired to the sentence naming it | gemma | 339 (85%) | 21 (persona links 4/5) | 1 |

- **What actually moved the number, in order of size**:
  1. **The model** (v2 -> v3): +48 lines, by far the largest single lever. It is not a clean "more parameters" effect: `gemma2:9b` is a different family from `qwen2.5:7b`, it is 2.75x slower (1,665 s vs 604 s for the 16 chapters), it did **not** win everywhere (ORV ch3 -5, RI ch4 -2 in v3), and it regressed persona links until the prompt bugs below were fixed.
  2. **Honorific handling** (v5 -> v6): +9 lines, all in ORV ch5 (and -1 in ORV ch3), LotM and RI byte-identical. "Yoo Sangah-ssi" was not recognised as Yoo Sangah, so a **duplicate entity** was minted and later chapters answered with it.
  3. **Restricting persistent title entities to offices** (v7 -> v8): +20 lines on gemma. v7 had *minted* "dokkaebi" (a creature), "grandmother", "old man", "first man" as persistent entities; they entered later chapters' cast lists and gemma gave **12 of the narrator's lines in ORV ch5 to "dokkaebi"** (32 -> 18 on that chapter, hidden inside a 2-point total dip). The title design was right in principle; its unrestricted version was harmful, and only the per-chapter table showed where.
  4. **Role reconciliation** (v1 -> v2): +6 lines, uneven by novel (LotM +6, ORV +2, RI -2).
- **What did not move it, though the trace said it would**: the name-matching fixes (v0 -> v1: 277 -> 276). The trace showed real mechanisms ("UNKNOWN: Dunn Smith" becoming a role slot; an alias "Welch" on Klein stealing an answer), but they were rare in the reference chapters. A correct fix is not the same as a large one.
- **Two prompt bugs that only showed with the stronger model**: (a) my prompt listed "the clan head" as an example role, and a model wrote it into an ORV chapter that has no clan head (now removed, and a claimed role must be made of words found in the chapter); (b) the names prompt showed `"quote": "..."` as a placeholder, and gemma copied the literal `...` as the evidence quote for "Justice" and "The Hanged Man", failing the quote check (now a concrete example).
- **Persona-link misses are partly model variance in the evidence pointer.** On some runs gemma named Zhou Mingrui's new identity correctly but quoted an unrelated line ("It's nothing.") as proof. The validator rightly rejected it; the stage now repairs the pointer to the real passage sentence that contains the new name. The scorer also no longer treats "Mr. Fool" and "The Fool" as different code names (article or title only).
- **Honest scope**: the prompts and fixes above were written while looking at these same 16 chapters. The held-out LotM chapter (ch21) is the only one never used for tuning and it scores 35/37 (95%) on gemma, but it is one chapter of one novel. Nothing here shows the same holds for RI or ORV on unseen chapters.

### D20. Titles are transferable aliases with two clocks (owner's design point, built 2026-10-22)
- **Decision**: a title ("the clan head", "elder", "first elder") is a **transferable alias** of a person, not an anonymous crowd slot and not a second character. It has a **story interval** (when the person actually held it, which can reach back before the reader learned it) and a **knowledge time** (when the book told the reader). Before the holder's name is learned the reader sees the title; afterwards the name, with the title noted. A title can move to a new holder (the old interval closes, the earlier lines stay attributed to the old holder; transfer is not retraction), and one person can hold several titles over time (elder, then first elder).
- **Why**: I first treated "clan head" as an unnamed role and called the reference's `clan_head` character an artifact. That was wrong against the project's own research, which already has this machinery: `resolve/title_holders.py` binds RI's "the clan head" to Gu Yue Bo with story time from chapter 1 and knowledge time at chapter 6, so the clan head's first five chapters of lines have a consistent voice.
- **What was built**: `build_cast` includes a person when an alias is valid in story time at the chapter and appears in its text, shows them by title until the name is learned (a later name never appears in an earlier prompt), and resolves a repeated title to whichever holder's interval covers the chapter. A role with no known holder becomes a persistent **title entity** (only for office words, see D19) that a later chapter can name through an identity claim. The RI reference lists "Gu Yue Bo" and "the clan head" as aliases of the same character.
- **Tests**: `test_a_title_is_shown_before_its_holders_name_is_known_and_the_name_after`, `test_a_title_follows_its_holder_through_a_handover`, `test_one_person_can_hold_several_titles_as_they_advance`, `test_only_offices_become_persistent_title_entities`.
- **Not done**: no step yet closes a holder's interval when the *reader pass* sees a handover (that remains `title_holders.py`'s job in the resolve stage); "previous/next/fourth-generation" titles are not handled in the reader; the faithfulness check (truncate-and-rebuild) has not been run on the reader stage.

### D21. A reference error, found by reading the text (ORV ch3, 2026-10-22)
- The failure taxonomy on the best run showed 27 lines where the model named a speaker the reference called unnamed (RI 13, ORV 14). Eight were ORV ch3 "Han Myungoh". Reading blocks 46-66 in full showed the entire offer scene is Department Head Han (named Han Myungoh in ch5): four lines I had marked unnamed from a truncated view were his, one of his lines (54.1) was missing, and the reference character lacked the alias "Han Myungoh".
- **Corrected**: those four lines, the missing line and the alias. This changes the reference (ORV 144 -> 145 lines), so the ORV ch3 numbers in earlier rows of D19 were scored against the old labels and are not strictly comparable.
- **Effect on the best run (v11 outputs, re-scored, no model rerun)**: LotM 165/173 (**95.4%**, passes the 90% gate), RI 64/84 (76.2%), ORV 113/145 (77.9%).
- **Why it matters for trust**: this is exactly the failure mode the reference-set warning describes. A reference drafted from truncated views understates the model, and the model's disagreement is a prompt to re-read, not proof either way. The remaining 19 "named but expected unnamed" lines (RI 13, ORV 6 after the fix) have **not** been re-checked against the text and could be reference errors in the same way.

### D22. The default reader model is now `gemma2:9b` (supersedes the model half of D2, 2026-10-22)
- **Decision**: `Task.READER` defaults to local `gemma2:9b`; `ECHOTALES_READER_MODEL` overrides it. Still local ollama only, no cloud spend, so the local-only rule and the $5-10 budget are untouched.
- **Why**: measured on the same 16 reference chapters, same code: 330 vs 282 correct speakers (82% vs 70%), with the held-out LotM chapter at 95%. It fits the 8 GB card. Cost: about 2.75x the time (roughly 27 minutes vs 10 for the 16 chapters; about 49 s per chapter on `qwen2.5:7b` in the full-volume LotM run, so roughly 2 minutes per chapter on gemma, or about 80 minutes for a 40-chapter volume).
- **Not shown**: that a still larger model would do better, or that gemma holds up on unseen chapters of RI and ORV. `qwen3:8b` and `llama3.1:8b` are installed and were not tried.

### D23. Phase B: the review gate and the locked bible (built and browser-verified 2026-10-22)
- **Decision**: a person reviews what the reader flagged, then locks a versioned bible; a real render may only read a current lock. Built as `pipeline/review_gate.py` (read models, lock, guard), a `bible_lock` table, four routes, and a Studio tab "Bible review" (`webview/src/components/BibleReview.js`) with three sub-tabs.
  - **Lines to check**: `GET /api/novels/<id>/review/lines`. Queues unnamed lines, role slots and low-confidence guesses, ranked by **how many lines one decision covers** (lines in the chapter sharing the same speaker slot), then by confidence. A named model guess is only listed in the audit view (`?all=1`), because listing every guess would defeat a bounded queue (non-negotiable 7). Fixing a speaker uses the existing corrections API, so corrections stay records that re-apply after re-extraction.
  - **Character timeline**: `GET .../characters/<id>/timeline`. Every look version and every name or title with its evidence quote, and for names **both clocks**: `story_from` and `learned_chapter`, so "held since ch 1, learned ch 6" is visible (D20). Repeated identical bindings are shown once (the LotM database holds "Klein Moretti" three times).
  - **Lock**: `GET .../bible`, `POST .../bible/lock`. A lock stores a digest of what a render reads (who speaks each quoted line, every attribute and alias by learned chapter, entities), **per chapter**. A later edit changes exactly its chapter's digest, so the status says which chapters changed and so which episodes need to render again. A stale build (version stamp, D8) cannot be locked.
  - **Render guard**: a real (non-stub) engine now needs the version stamp **and** a lock with no edits since (`_stale_build_refusal`). The stub stays exempt.
- **Verified, not just asserted** (real server, real LotM output of the v11 run, copied to `data/scratch/reruns/lotm_review_demo.db`, driven in a browser):
  1. The queue returned 1,251 lines for LotM and the UI rendered them in the existing violet look.
  2. Lock v1 recorded 1,803 lines, 585 attributes, 2,341 aliases, 95 entities.
  3. One speaker correction through the corrections API, applied, made the bible dirty with `changed_chapters = [17]`, exactly the edited chapter.
  4. A real-engine render was refused: "has edits since bible v1 (chapters 17); lock a new version first." (HTTP 409).
  5. Lock v2 reported `changed_chapters = [17]`; the Lock tab then listed v1 and v2 and offered "Lock bible v3".
- **Defects found only by the browser check** (the 129 mocked Jest tests passed without seeing them): the timeline repeated identical alias rows; quoted lines displayed doubled quote marks because the text already carries its own. Both fixed. Evidence quotes in the timeline are cut mid-sentence by the 200-character truncation; left as is.
- **A finding about the review burden**: 1,251 lines to check across 40 chapters is about 31 per chapter, far above the target (about 15 minutes of review per 10 chapters). That is because only 6 chapters have been through the reader; the rest still carry the old low-confidence turn-taking guesses (confidence 0.6). A fully reader-processed volume should queue far fewer, but that is **not measured yet**; on the full-volume LotM run of 40 chapters the stage named 1,285 of 1,518 quotes, leaving about 233 unnamed or role-slot lines to review, roughly 6 per chapter.
- **Not done in Phase B**: a cast board that merges entities from this screen (the existing Review page already has merge, reassign, retype and flag), voice screens with upload and record (needs the voice stage, Phase C), a places and props screen, and a lock step that records *which episodes* were built from which bible version (episodes do not exist yet).
- **How it was built**: the Python side by me; the React side by a subagent against a written API contract. The subagent hit a rate limit before reporting, so I verified its saved work myself (129/129 Jest tests, the build, and the browser run above) instead of trusting a summary.

### D24. Spoiler-safety audit of the reader stage, and re-adjudicating the disputed lines (2026-10-22)
- **What the audit can and cannot do.** A true truncate-and-rebuild is not possible for this stage alone: its cast is drawn from the resolve-stage database, built over the whole volume, so any dependence on later chapters would come in as a *selection* leak, the kind the research shows a truncated rebuild of one stage cannot expose (FORMAL P10). `scripts/eval/reader_faithfulness_audit.py` measures the one selection channel the reader opens on purpose (D20): a quoted line at chapter k attributed to an entity whose name is first learned after k. That is only safe if the reader at k is shown the title the book used then, not the later name.
- **Results on the v11 outputs** (reader-attributed lines):

  | Novel | Lines | Name already known | Ahead, servable by a title | Flagged as exposed | Reader facts learned later than they start |
  |---|---|---|---|---|---|
  | LotM | 183 | 180 | 0 | 0 | 0 |
  | RI | 65 | 49 | **8** | 0 | 0 |
  | ORV | 153 | 133 | 0 | 11 | 0 |

  - RI's 8 are the clan head at chapter 1, attributed to Gu Yue Bo, named from chapter 6: the designed case, safe because the label to show at chapter 1 is the title.
  - ORV's 11 flags are all chapter 3 lines attributed to "Han Myungoh" (entity first attested at chapter 5). On inspection this is a **false positive of the audit caused by a resolve-stage defect**: chapter 3 names him itself ("It was Han Myungoh, department head of the finance team", block 53), so no early name is shown; the entity's first-attested chapter is simply wrong because mention detection missed that sentence.
  - **What this does not show**: that the reader stage is faithful in general. It shows the facts it writes are stamped at the stating chapter (0 violations) and that the title-before-name channel behaves as designed on the cases present. The Read page and the review screen still show `canonical_label` for an entity, so serving the title instead of a not-yet-learned name at the display layer is **not built for the reviewer view** (the Read page's `build_reader_cast` does its own gating).
- **Re-adjudicating the 24 lines where the model named a speaker the reference called unnamed** (RI 13, ORV 11 after the earlier ORV ch3 fix). Read against the text: 22 are the model being wrong (attackers named as the clan head or Fang Zhi, "Someone said..." given to Fang Zheng, a crowd's "Wow, so pretty!" given to named elders, a creature's lines given to Ren Zu, commuters and an unnamed actor given to Han, a crowd shout given to Lee Hyunsung). **One reference error found and fixed**: RI ch4 block 31 ("...the clan head said with a deep sigh"), which I had labelled unnamed. **One left unresolved**: RI ch1 block 71 ("Then this is good night, please take care.") follows the elders' replies with no speaker named; the text does not decide it, so it is neither relabelled nor counted as settled.
- **Effect**: RI speakers 65/84 = **77.4%** (was 76.2%). Reference errors found by the model's disagreements across D21 and D24: 2 of about 40 disputed lines, so the disputed set was mostly model error, which is the more reassuring answer to the question of whether the remaining gap is a labelling problem.

### D25. Phase C step 1: a real local image worker on NoobAI, no CPU offload (2026-10-22)
- **Decision** (owner): build the real image backend on NoobAI XL first and judge the pictures, then free storage and try the licence-clean models (Z-Image Turbo, SDXL base; airllm if it helps). NoobAI is non-commercial (D7), so this is for development and review only; the model sits behind the worker contract so it is a config change to swap.
- **The recipe that fits the 8 GB card without CPU offload** (the old engines used `enable_model_cpu_offload`, which the owner ruled out after the 2026-10-02 RAM spike):
  1. Load a text-encoder-only pipeline (`unet=None, vae=None`) straight onto the GPU (`device_map="cuda"`), encode every prompt, free it.
  2. Keep only the UNet and VAE resident (4.95 GiB) and denoise from the cached embeddings.
  3. Decode the VAE in 256-pixel tiles. This was the real obstacle: SDXL's VAE is upcast to float32 to decode, doubling its activations, and a fully resident pipeline died in `vae.decode`. Two earlier attempts failed (everything resident; encoders freed but default 512 tiles).
  - **Measured**: peak **5.36 GiB** VRAM, about **22 s per 28-step image** at 832x1216 or 1024x1024, system memory watched by a watchdog that never fired. Enabled with `ECHOTALES_IMAGE_WORKER=noobai`; the stub stays the default, so CI never touches a GPU. A request over about 1.1 MP is scaled down (the old 1920x1080 sheet becomes 1344x768). The worker refuses to start if under 6.5 GiB of VRAM is free.
- **Three bugs this exposed in earlier work** (all fixed and tested):
  1. `bible_at` never returned any extracted look: the reader writes to `<self>:body1` (what `persona_at` answers) but `bible_at` asked for `<self>:default`, so every character's attributes were empty. Phase B's and Phase C's inputs were silently missing the whole of Phase A's appearance work.
  2. The turnaround prompt wrote every bible attribute into the image prompt as `key: value`, including `big_five`, `archetype`, `reference_image_path` and digests.
  3. A look about "her" was stored for a male character (Melissa's "her skin remained lustrous" became Klein's skin tone). A pronoun/gender check now rejects it.
- **What was generated**: six LotM characters (Zhou Mingrui, Dunn Smith, Daly, Leonard Mitchell, Melissa, Audrey Hall), each a 3-view sheet, three view crops, an expression sheet and seven expression crops (72 images, about 268 s per character), from a clean database re-read by the reader on the reference chapters, in `data/scratch/phase_c/lotm/contact_*.png` (disposable).
- **What the pictures show, honestly** (judged on Klein and Daly):
  - **Fidelity to the text is real.** Klein: black hair, brown eyes, loose linen-type shirt, slim build, no invented skin tone. Daly: emerald eyes, black robe, blue eyeshadow and blush, all stated in the book and all present. A trait the book does not state is not drawn on purpose.
  - **Identity is not held across crops.** The 3-view sheet is consistent, but the book never gives Daly's hair colour, so every separate image invents one: the expression crops show blonde, green, grey and dark blue hair. The same would happen with any unstated trait. Expression crops also sometimes come back as multi-face grids instead of one portrait.
  - **Cause**: text-to-image alone cannot hold an identity; that is what the consistency plan (approved reference, then reference-conditioned generation) and the plan's Qwen-Image-Edit are for. A cheaper first step that stays within NoobAI: when the book leaves a trait open, **decide it once per character, record it as "assumed" with a visible flag, and let a reviewer lock it** (the Reference images screen in the plan), then include it in every prompt.
- **Not done**: reference-conditioned generation, the keyframe QA gate with real face and background checks, locations, and the other models.

### D26. One fixed art style; the genre decides clothing and era (owner, 2026-10-22)
- **Decision**: every novel is drawn in the same art style (Chinese anime / donghua: `FIXED_ART_STYLE` in `persona/genre.py`). What changes with the book is the clothing, the era and the setting, taken from the genre profile. A new `wardrobe` (and `wardrobe_female`) field on each genre carries the clothes; the old per-genre "gothic engraving" style tags are no longer used for character sheets, because an art style is not a genre.
- **Why**: the first Phase C sheets (D25) hard-coded `visual_genre="anime"` and ignored the genre system entirely. LotM's Klein came out in a modern white shirt and black trousers. Owner: "absolutely trashy, the genre is not taken into account at all, it was a 100x better before".
- **What the prompt now does**: priority order is identity from the book (hair, eyes, build, the attire the book names), then the genre wardrobe, then the fixed art style, then framing. The genre's `negative_culture` goes in as the negative prompt. Traits the book leaves open (hair, eyes, skin) take the genre's default **in every image of that character** and are listed on the contact sheet as "assumed by the genre", so an assumption is never mistaken for a fact from the text and one character is not redrawn with a new hair colour each time.
- **Result on LotM (Klein, Daly)**: Victorian tailcoat, waistcoat, cravat and gloves for Klein with black hair and brown eyes from the text; a black Victorian dress with corset and gloves for Daly with her emerald eyes and the blue eyeshadow and blush the book states, and the same brown hair in all 12 images (previously blonde, green, grey and dark blue). Remaining: the sheet prompt invites fake handwriting around the figures (negatives added), some expression crops are multi-face grids, and the book's "hooded black robe" for Daly became a dress under the genre wardrobe.
- **Token limit**: the worker now drops whole low-priority clauses to fit CLIP's 77 tokens instead of cutting silently. The limit belongs to the CLIP text encoder of SD1.5/SDXL-family models, not to model size; Z-Image, Qwen-Image and FLUX.2 use language-model encoders with hundreds of tokens and natural-language prompts, so the budgeting code is specific to this model family.
- **Visual reference**: the owner pointed out that LotM has an anime adaptation to calibrate looks. I cannot watch video and the adaptation's designs are its own copyrighted work, so stills the owner supplies would be used only as a private check on era, wardrobe and mood, never as canon to copy; the book's text stays the source of each look.

### D27. Pivot: EchoTales is a product, not a research project (owner, 2026-10-24)
- **Decision**: the one sentence that must become fully true is "Drop in any EPUB -> review a short queue of uncertain lines -> get a full-cast audiobook (M4B with chapter markers), plus an illustrated motion-comic for any chapter the user picks." Audio is the main deliverable, visuals are secondary, everything runs locally (ollama + local GPU).
- **What changes**: no paper and no new human annotation or gold labelling. Gate A (D1) is no longer a blocker; the silver set stays only as a regression check in `scripts/eval/reader_ablation.py` (a change must not make it worse) and the reader is no longer prompt-tuned against it. PDNC speaker scoring is optional and skipped if it turns into work. Gate C's numeric thresholds are replaced by two rules: every score shown in the UI is actually measured, and QA fails closed.
- **Dropped**: Phase E (lip-sync, motion transfer, LTX montages, LoRAs), RunPod/hosted workers, AI video generation unless a local model fits the GPU after everything else, series planner and recap openers, and the research-only items (reader faithfulness re-run, re-adjudicating the 19 reference lines). Research docs stay where they are until the packaging step moves them to `docs/archive/`.
- **New order**: (1) honesty pass: fabricated QA scores, fallback to unrelated images, fail-open video QA, swallowed LLM errors, open CORS, solid-colour worker stubs, dead code; (2) generalise to unseen books by removing novel-keyed tables and acceptance-testing on a public-domain EPUB with no code changes; (3) audiobook end to end (upload, review, lock, casting, Chatterbox, M4B, resumable per chapter, guided first lock); (4) visuals for one chosen chapter; (5) packaging: setup script, CI, ruff, route split, licences, archive course files, README as a product page using public-domain demos only.
- **Why**: the owner wants a usable tool, not a result. A code review found the UI showing numbers that were never measured; that is worse for a product than a missing feature.
- **In flight when decided**: the reader's subject-and-pronoun check on appearance facts (finished and committed as the last research-era step) and the course Project Document, which stays as is and moves to the archive in step 5.
- **Status**: step 1 next.

### D28. Journal paper resumed, with a 48-case human check (owner, 2026-10-30)
- **Decision**: the journal manuscript (`docs/paper/journal/`) is being finished for submission, and the disclosure labels got a small human check, which D27 had ruled out.
- **What changes**: D27's "no paper and no new human annotation" no longer holds for this one track. The product pivot is unchanged for the rest of the code. The check has three author-annotators, 48 cases and 4 repeats (`data/eval/validation/disclosure_labels/`, scored by `scripts/review/score_disclosure_validation.py`).
- **Departure from the protocol**: the first author adjudicated, and drew on knowledge of the books, where `VALIDATION_PROTOCOL.md` asked a third author to adjudicate from the passages alone. The paper says so and reports the raw pairs beside the adjudicated labels. A third-author re-adjudication of the 11 rulings is still open (HANDOFF).
- **Why**: the model-judged disclosure rates were the paper's weakest evidence, and a reviewer would ask for a human check.
- **Owner decision (2026-10-30)**: submit with the first-author rulings as they stand, reported beside the raw pairs and the model readings, and the protocol departure stated; target is generic Springer Nature formatting, no named journal.
- **Status**: paper built and committed locally (EVOLUTION 4.130).

### D29. The audio loop must keep a reviewer's decision, and never fail silently (owner goal "shippable, end to end", 2026-10-31)
- **Decision**: a speaker a person assigned in review is stored as its own attribution method, `HUMAN` (confidence 1.0), and every later stage treats it as final: the review queue stops listing it, a reader or speakers re-run keeps it, and the voice stage gives it the character's own voice. An unplaced quoted line is voiced as an "Unknown speaker" (one voice per inferred gender per chapter, never the narrator's). Voicing with a real engine applies pending review decisions first and refuses an unlocked or stale canon, exactly like `render`. The CLI default engine is now `chatterbox`; the stub prints a warning every run and `--m4b` refuses to package it without `--allow-stub-m4b`.
- **Why (measured on the code, not assumed)**: the correction path wrote `EXPLICIT` and left the reader's confidence of 0.0, so a reviewed line was voiced as "unconfirmed" with a random voice, listed again in the queue, and overwritten by the next reader or speakers run with the correction already marked applied. The regex tier also writes `EXPLICIT` at 1.0, so neither field could mark a human decision, hence a new method. On RI ch1 the current reader leaves 14 of 29 dialogue lines unknown and the old voice stage read all of them in the narrator's voice. `voice --m4b` with the old stub default produced a valid, silent audiobook with no warning.
- **Also decided**: voice output is resumable (a per-line fingerprint of text, reference clip, settings and engine; the manifest and chapter track are written per chapter, so a failure on chapter 60 keeps chapters 1-59); a voice chosen in the Studio is read by casting; a role the reader resolves to a named character gets the model confidence (0.8), not the role-slot 0.5 that made the voice stage discard it.
- **Verified end to end (2026-10-31, Pride and Prejudice ch1, VCTK, Chatterbox, 2 min 3 s)**: an unlocked real-engine run is refused; with `--allow-unlocked` 13 lines were voiced (4 character voices, the narrator, 1 unknown speaker), `run.json` records the engine, and the M4B is 46.1 s with mean level -20.7 dB (not silent), the book's title tag and a chapter marker named from the book's own heading. The CLI warned that it was a partial book (1 of 3 chapters).
- **Not done / not verified**: nobody has listened to it (no blind listen, no narrator chosen by ear; the default bank is VCTK, EARS is CC BY-NC); the author and cover tags are empty; the audio was not compared against a reference. Those need the owner.
- **Status**: implemented and covered by tests (EVOLUTION 4.131).

### D30. Picture density is a user choice in the app: key moments by default, every paragraph on request (owner, 2026-10-31)
- **Decision**: not word-for-word and not characters-only. The default ("beat") draws a moment per picture, a chunk of about four paragraphs, with characters as the subject and setting and action allowed when they carry the beat; "dense" draws one picture per paragraph. The choice is a selector in the Studio ("Detail"), sent as `density` on the render job, and the audio always carries the full text.
- **Why**: one picture per sentence is hundreds of images a chapter (unaffordable at 199 chapters, and a slideshow); characters on empty backgrounds throw away the place and the action that make a comic work and the location-consistency work.
- **How**: `density` maps to the blocks-per-picture chunk size (4 or 1) in `render_panels`; it is validated at the CLI, the render routes and the job, appears in the Studio version name (`-dense`), and in the time estimate. On the same nine-block scene dense drew more panels than beat (test), and the job names the version so tiers can be told apart.
- **Not measured**: images per scene for "dense" is the chunk-size ratio applied to the one measured number (3.3 images per scene for beat, LotM ch1), so the estimate is marked unmeasured in `/api/compute` until a real dense render is timed.

### D31. "Any EPUB" is tested on a public-domain book, and each failure it finds is fixed at its stage (2026-10-31)
- **Decision**: Pride and Prejudice (Project Gutenberg EPUB, `data/raw/gutenberg/`, never committed) is the acceptance book for D27 step 2. An upload now defaults to the `generic` adapter and `given_first` names (both overridable by query parameter), and the whole build (ingest to personas, plus the reader) is one `pipeline` job.
- **Found and fixed by running it**: (1) 61 chapters live in 15 XHTML files and the TOC points at `file#anchor`, so every chapter in a file was ingested as the whole file (chapters 2 and 3 identical, chapter 1 began with the licence header); chapters are now sliced between consecutive anchors and the Gutenberg footer ends the last one. (2) A final "s" was stripped from displayed names (James became "Jame", Lucas "Luca", Charles "Charle"); display now keeps it unless the shorter form is itself a surface in the text. (3) Titled names ("Mr./Mrs./Dr./Miss X") were lost at four points although the NER model returned them: the alias classifier's title-case test rejected the abbreviation period, the chapter plausibility gate treated the period as sentence punctuation, the gazetteer (seeded with Mr., Mrs., Miss, Sir, Lady) matched the bare "Mr" inside "Mr. Bingley" first so the full-name span was skipped as overlapping (the bare hit was then dropped as a common noun), and the NER name cache stored filtered answers without a filter version, so the first two fixes changed nothing on a rerun. Measured on Pride and Prejudice ch1-3: 38 mentions and no titled name before, 93 after (Mr. Bingley 20, Mr. Bennet 12, Mrs. Bennet 10, Mr. Darcy 6, Mrs. Long 5). The gazetteer overlap rule changes core mention detection for every book; the three measured novels were not re-scored. (4) The model prompts told every book it was a translated Chinese or Korean web novel.
- **Open, and needs a decision before it is fixed (confirmed on real data after the fixes above: the entity "Mr. Bennet" carries the aliases Mr. Bennet, Mrs. Bennet and Miss Bennet, and "Lady Lucas" carries "Miss Lucas")**: `comparison_key` strips every honorific, so "Mr. Bennet", "Mrs. Bennet" and "Miss Bennet" share the key `bennet` and merge into one person; that breaks precision over recall (non-negotiable 9) for Western fiction. It cannot be patched globally, because in LotM "Mr. Fool" and "Fool" really are the same person. The proposed fix is a per-source setting (set from the upload's name order) that keeps gendered titles in the key for given-name-first books; it touches the identity core and the three measured novels, so it is recorded here and in HANDOFF, not changed blind.
- **Owner decisions of 2026-10-31, implemented**: (a) a title distinguishes people only after a family name: a token the book uses under two different titles (Mr./Mrs./Miss/Lady X, or X after different first names) is a family name and keeps its title in `comparison_key`; "Mr. Fool" and "Fool" still meet (`derive_family_tokens`, `refresh_family_tokens`, called at the start of every stage that compares names; on Pride and Prejudice the Bennets and Lucases resolve to five separate people). A bare "Bennet" stays its own ambiguous name. (b) Three deterministic reader checks, each reproduced by a failing test first: a line that opens by calling a name is not spoken by that person (`speakers_pass.addresses`); a speech tag that names a woman or a man ("returned she", "cried his wife", "said he") cannot be credited to a candidate whose honorific or recorded gender says otherwise (`tag_gender`, `title_gender`); and the second half of a quote cut by its tag ("..." said his lady, "...") has the first half's speaker (`continues_after_tag`, tag ending in a comma, semicolon or colon). On Pride and Prejudice ch1 with the real model this took the six dialogue lines from all six credited to Mr. Bennet to the wife's five left unknown (she is only "his lady" there and is first named in ch2) and Mr. Bennet's reply his. (c) A flat colour image must never come out of a real run: the image worker, the Studio picker, `render`, `persona reference` and every job and route default to the configured engine (NoobAI locally); the stub is explicit and the default only in stub mode; an unknown `ECHOTALES_IMAGE_WORKER` is an error. Verified: a real NoobAI image (4,787 colours) from the default path. (d) Narrator: `voice.narrator` is set to p227 (VCTK, male, 38, English) as a placeholder the owner will replace; an unknown id now warns. Owner asked for a more famous, diverse voice dataset (suggestion: LibriTTS, CC BY 4.0); not implemented or downloaded. (e) Licences: EARS and NoobAI/Illustrious are non-commercial; fine for a portfolio project, not for selling.
- **Status**: items 1-4 fixed with tests, and a committed real-EPUB test that skips where the book is absent. The cast of chapters 1-3 on a real local model run is in EVOLUTION 4.131.

### D32. The Studio runs the whole build as one resumable job and fails closed on bad input (2026-10-31)
- **Decision**: a `pipeline` job runs the `echotales run` stage chain with the same stage names and digests, skips stages that already succeeded for this exact source (`force` overrides), and records its run id at the start so the job detail lists stages while it runs. Jobs left PENDING or RUNNING by a stopped server are marked failed at the next start; a queued job can be cancelled, a running one cannot (stopping a thread mid-write could corrupt the database). `export_m4b` is a job and refuses stub audio or a partial book unless told otherwise. A project id must match `^[a-z0-9][a-z0-9_-]{0,63}$`, request bodies are capped (2 MB JSON, 200 MB EPUB, 20 MB image), uploaded names are sanitised, and `sources.toml` is written with escaped strings.
- **Why**: the per-stage job kinds assumed segment, mentions, speakers and anaphora had already run and none of them was a job, so an uploaded book could not be built from the UI; a crafted project id reached file paths and the delete route; a quote in a title corrupted `sources.toml`.
- **App**: the project home has a five-step panel (build, review, lock, voice, bind the M4B) that reads every state from the server; the app is the product, the website is secondary (owner, 2026-10-31).

### D33. A character's default look is not a change to it (owner, 2026-10-31)
- **Decision**: an appearance fact is one of three kinds, decided by the sentence that states it (`reader/facts_pass.py::fact_scope`): a **default trait** (hair colour, eye colour, skin tone, build, with no change cue) is true of the character from their first appearance however late the text says it, so chapter 1's picture has the blue eyes first stated in chapter 12; a **change** ("burned", "dyed", "turned white", "now", "lost", "became", and similar) is a new version from the chapter it is stated; a **state** (clothes, hairstyle, marks) is time-bound and keeps the old stamp. The reading clock is untouched: `learned_at_pos` stays the stating chapter, so the reader view still shows only what has been read, and a default trait never reaches back before the current body begins (a rebirth starts a new body).
- **Rule that makes it work**: where a key has several rows, the row whose **story interval began latest** wins and learned time only breaks a tie (`reference_gen.appearance_of`, `split.standing_values`, `StateResolver.state_of`, `resolve_admissible_attributes`). Learned-latest alone let a default learned in chapter 12 override a change that happened and was learned in chapter 8. Every existing fact began in the chapter it was learned, and the prefix-causal trait revisions share one story interval, so the order is unchanged for all current data (full suite green).
- **Both writers**: the reader's facts pass and stage 7b (`appearance_extract._write_appearance`, which used to date every fact where it is stated) use it; 7b keeps the old stamp when it cannot find the stating sentence.
- **Why cue words and not another model call**: the failure to avoid is back-dating a change to chapter 1, so the cue list leans wide and a false "change" only costs the retroactive reading. It is deterministic, cheap and testable.
- **Not done**: existing databases keep their old stamps until the reader is re-run; conflicting default traits (blue in one chapter, brown in another, neither a change) are not yet sent to the review queue; the cue list has not been scored against the silver references (appearance recall or precision), so treat it as unmeasured.
- **Tests**: `test_look_scope.py` (cue classification, story start, the hair-colour case at chapters 1 to 40, a facts-pass run for blue eyes in ch12, a burned face in ch8 and hair turning white in ch9).

### D34. Disclosure human check: the other two annotators outrank the first author's labels (owner, 2026-10-31)
- **Decision**: the primary adjudication of the 48-case disclosure check is pair agreement, else the other annotator, else a third human reader for the 3 gender and 3 support splits between Aryan and Atharva (`adjudication_third.json`), else the model passages-only reading, else excluded (C020 support). The first-author rule is kept as `first_author_adjudication`.
- **Why**: the first author's labels were partly name-based (0 "undetermined" in 32 cases versus 7 and 8; knew the plot in 22 of 32 versus 0 and 5). Effect: disclosures not backed 9/10 (was 2/10), served values 11/34 (was 4/35). The rule was chosen after seeing the label distributions, and the paper states it.
- **Done 2026-10-31 (later)**: the independent third reader's labels (none of the books known) arrived and settled the 3 gender and 2 support splits; headline unchanged (S1 9 of 10, served 11 of 34), model reading matched them 11 of 11. C020 was not in the set the reader got and stays excluded. Tag `journal-rev3-2026-10-31` pushed. Disclosure rates remain provisional. See HANDOFF 2026-10-31 journal section and EVOLUTION 4.132.

### D35. Two tiers behind one interface: a local product and a cloud product (owner, 2026-11-13)
- **Decision**: keep two versions of the product, one fully local that the laptop can handle and one that can use RunPod and other cloud compute with bigger models. Each engine kind (language model, image, speech, video) gets a local and a cloud implementation behind one protocol and one registry. A cloud job needs an explicit opt-in per project.
- **Spending cap (owner)**: 10 US dollars in total for cloud use. Stop and report before exceeding it. A RunPod key must come from the owner; none is assumed.
- **What changes**: supersedes the "RunPod/hosted workers" item in D27's Dropped list and the earlier local-only stance (the 2026-10-17 local-models-only note, and the 2026-11-07 "RunPod is the only hosted tier for now" reading). The local tier stays the default and must keep working with no network. D2's "only after asking" for a hosted reader and its $5-10 cloud budget are replaced by this opt-in and the 10 US dollar cap; each real hosted run still needs the key and the budget check.
- **Why**: the laptop (RTX 4060 Laptop, 8,188 MiB VRAM, about 4 GB of 15 GB RAM free when measured on 2026-11-13) cannot run the models that would raise quality, and a local-only product cannot show them.
- **Status**: decided, not built. As of this date the hosted paths (RunPod, OpenAI, Gemini) are mock-tested only (EVOLUTION 4.106); no registry exists yet.

### D36. Anime from panels (owner, 2026-11-13)
- **Decision**: turn adjacent manga panels into continuous anime-style clips with a video model, anchored on the approved reference images. Survey the literature, implement the best-suited published method, and try a method of our own.
- **What changes**: reopens the AI video generation that D27 dropped. It also supplies the explicit yes that `docs/design/video_plan.md` asked for: "Any i2v model is a *second model writing pixels for the shot* ... Stage B needs an explicit yes". The 2026-08-20 "single model per panel, no repaint pass" rule is therefore relaxed for the video clip; the keyframe remains the panel image.
- **Planned shape**: a shot planner that decides, per pair of adjacent panels, between interpolating them, animating one panel, holding with a camera move, or cutting, using scene, cast, location, action and the measured length of the voiced line; first-and-last-frame generation; a fail-closed gate (identity, flicker, morphing, duration) that falls back to a held still when a clip fails.
- **Order constraint, and why**: panel relevance and identity come first. The owner's own watch-throughs (EVOLUTION 4.31 and 4.37) found the panels themselves were the problem; animating wrong or off-model pictures would spend the budget on the wrong defect.
- **Prerequisites found in the code (EVOLUTION 4.140)**: panels record no scene id; the voice manifest records no duration or start time; reference images are not passed to generation; the director's structured output is dropped in the default two-pass render; every video worker is a stub.
- **Status**: decided, not built. The local feasibility probe of candidate models had not produced results when this was written; the models named in EVOLUTION 4.140 are candidates, not choices.

### D37. Model licences: best quality, labelled, with a commercial-safe switch (owner, 2026-11-13)
- **Decision**: for this portfolio project the default is the best-quality model for each job. The Studio shows every model's licence. A switch restricts the choices to models whose licence allows commercial use.
- **Relation to earlier decisions**: relaxes D7 (licence-clean stack for anything sold) from a default into an option, and makes D31(e) ("EARS and NoobAI/Illustrious are non-commercial; fine for a portfolio project, not for selling") the working rule with a visible switch. The existing gates stay as the behaviour of the switch: `voice --allow-noncommercial` and the Studio voice job's `noncommercial_refusal` (EVOLUTION 4.134) refuse an EARS M4B without consent.
- **Why**: nothing here is sold today, and the owner prefers the better output while keeping the commercial path one click away.
- **Status**: decided, not built (no per-model licence table or switch exists yet).

### D38. Inputs: TXT, Markdown and PDF as well as EPUB (owner, 2026-11-13)
- **Decision**: accept `.txt`, `.md` and `.pdf` uploads in addition to EPUB. PDF is best-effort and the app warns that formatting cues are lost.
- **What changes**: reopens "EPUB only, never PDF" from the do-not-relitigate list in `docs/HANDOFF.md`. The original reason: "PDF loses italics, which is an independent inner-monologue signal. Measured: making emphasis a *span boundary* rather than an attribute moved `INNER_MONOLOGUE` from 2.7%->14.1% (RI), 2.1%->5.6% (LOTM)." That cost is real and stays; plain text and Markdown carry little or no emphasis information either (Markdown `*italic*` can be mapped), so inner-monologue detection will be weaker on these inputs and the warning says so.
- **Status**: decided, not built; the warning wording and the Markdown emphasis mapping are not yet written.

### D39. Nothing is lost between stages: a flow ledger and a sweep of every stage (owner, 2026-11-13)
- **Decision**: the owner's instruction, closely: work on every part of the pipeline, because a small part may be the biggest blockage, and check after each file and function that the expected data is actually going through, since whole text was once not being parsed. Each stage boundary gets a conservation check, reported by an `echotales audit` command; a failed check fails the stage.
- **Invariants to check**: ingest covers the source text; blocks are tiled by segments; spans tile their blocks; every dialogue span is attributed, queued for review, or marked unknown; every mention is linked, new, or deferred to review; every chapter is read; every block maps to a panel; every span is voiced exactly once; durations match.
- **Why**: earlier defects were silent losses (a chapter ingested as the whole file, unparsed text, lines left "unconfirmed"), found only by reading outputs by hand. A count that must balance turns a silent loss into a failure at the stage that caused it.
- **Status**: first three stages in progress, not merged. Nothing here is verified yet.

### D40. Delivery while the owner is away: one local branch (owner, 2026-11-13)
- **Decision**: all verified work goes to the local branch `product/finish`. Nothing is pushed and the main checkout is not touched until the owner says so. Commits still carry no co-author trailer.
- **What changes**: narrows the standing rule to push each commit individually (owner, 2026-10-22) for the duration of this work.
- **Status**: in force.
- **Note (2026-11-14)**: two docstring-only commits (d56930f, 4cc43eb) were pushed to `master` at the owner's request (EVOLUTION 4.147). `product/finish` remains local.
- **Superseded (2026-11-14)** by D47: verified commits are pushed to master again.

### D41. Who does what (owner, 2026-11-13)
- **Decision**: planning, briefing, review and verification by the lead model; implementation by Sonnet and Haiku subagents in isolated worktrees, tests first.
- **Status**: in force. The first merged results are EVOLUTION 4.135 to 4.139.

### D42. Scrap or rebuild whatever blocks the best product; best is measured (owner, 2026-11-13)
- **Decision (owner)**: the end product must be complete end to end and the best version of itself, and the owner does not mind scrapping the majority of a part to optimise it.
- **Ruling (lead model, under that instruction; not the owner's wording)**: keep the graph core, resolve, reader, corrections, review gate, ingest/segment/spans and the voice runner, fixing the defects the sweep finds. Rebuild: build orchestration as one stage registry and one build function with flow checks at each boundary; engine selection as one registry with local and cloud tiers; the HTTP server on a typed framework with a generated contract (FastAPI proposed; it adds dependencies the owner has not confirmed); the Studio build and data layer (Vite and TanStack Query proposed; components and visual design kept); the panel pipeline around a stored panel plan with reference conditioning; chapter video as a shot planner plus video workers. Scrap the unreachable video, keyframe and screenplay-compiler code and the cost meter, keeping the shot enums, camera maths and worker contract. The research arena, journal paper and gold sets are untouched.
- **What "best" means**: tracked as measured per-stage targets. "Nothing can be more optimised" cannot be proven and is not claimed.
- **Status**: decided; none of the rebuilds is started.

### D43. Pipeline version 3 (2026-11-13)
- **Decision**: `PIPELINE_VERSION` is "3" (commit a1effab).
- **Why**: span offsets, italic ranges and footnote blocks changed stored output (EVOLUTION 4.144), so a database built under version 2 holds spans that do not describe their text.
- **Consequence**: every earlier database is refused for real renders, voicing and a bible lock until rebuilt. The three canonical databases in `data/db` are in that state.

### D44. Gold offsets drafted from pipeline output are left as they are (2026-11-13)
- **Decision**: the 3,505 `gold-auto-builder` records whose offsets came from pipeline output (RI 770, LotM 2,425, ORV 310) keep the old one-character shift. Gold is not edited.
- **Why**: scoring matches within a tolerance of under 8 characters, so the shift changes no metric (EVOLUTION 4.144), and research data is frozen.
- **Future work**: re-aligning these records is possible but needs the owner's decision.

### D45. Local video model and what each tier is for (2026-11-14)
- **Decision**: LTX-Video 2B distilled is the local video model (evidence: EVOLUTION 4.146). The local tier does subtle single-panel motion and same-shot camera moves. Action and differently framed panels go to the cloud tier (an anime-trained model, not yet run) or are cut. The shot planner gates interpolation to panels that share scene and framing.
- **Status**: measured for the local model on two panels of one character; nothing built.
- **Note (2026-11-15)**: first real composed run, with a bad clip the gate missed, is in EVOLUTION 4.153.

### D46. Stopping rule under limited usage (owner, 2026-11-13)
- **Decision**: the owner asked that work stop at 95 per cent usage. The lead model cannot read the usage figure, so the working rule is to resume existing tasks rather than start many, and to start nothing new without the owner's word once in-flight tasks report.
- **Status**: in force.

### D47. Verified commits are pushed to master again (owner, 2026-11-14)
- **Decision**: the owner's words were to commit and push whatever was built; this supersedes D40. Work is done on the worktree branch `product/finish`, each verified commit is pushed to origin/master (individually where history allows), and the lead does not modify the main checkout's working tree.
- **Constraint**: CI cannot run until the owner clears the GitHub billing lock (jobs are refused in one second with that reason).
- **Status**: in force.

### D48. The goal is a product to show: both pipeline and experience (owner, 2026-11-14)
- **Decision (owner)**: the owner wants to show how good the pipeline is, and wants both a good user experience and a good pipeline, not one before the other. The deployed app must carry a showcase with a few projects run locally and a few run on RunPod, each labelled with tier, hardware, time and cost, and sample outputs for every mode. Showcase runs happen after the fixes, not before.
- **Decided by the lead under that instruction**: output modes become first-class (full-cast audiobook; illustrated audio, the audio plus image-stack video; manga panels; anime from panels; reader and graph views). One list of modes should drive the Studio's choices, job kinds, the showcase and the README.
- **Proposal, not confirmed by the owner**: delivery as a read-only static export of the app holding the samples.
- **Status**: the single mode list is not built.

### D49. Showcase books (owner, 2026-11-14)
- **Decision (owner)**: Shadow Slave, Lord of the Mysteries, Reverend Insanity and Omniscient Reader's Viewpoint, plus public-domain additions of the lead's choosing if more are wanted (Pride and Prejudice and a Sherlock Holmes story proposed). Manga to video uses The Legend of the Northern Blade.
- **Open**: source files for Shadow Slave and Northern Blade are not on disk and the owner will add them. Unanswered: whether Northern Blade means the published manhwa pages as input (a new input mode: image pages in, clips out) or the novel as input. The RunPod key will come later.
- **Risk notice**: the owner was told once that publishing media derived from copyrighted novels and manhwa is their own risk, and decided to proceed.

### D50. Shots are planned from what each engine was measured to do (2026-11-15)
- **Decision**: the decision table and capability model of EVOLUTION 4.152. Interpolation between two independently generated panels is not attempted locally. A failed or rejected clip always falls back to a held still.
- **Status**: built; interpolation and motion-cap paths tested by unit and property tests only. CLOUD_ANIME capability is assumed, not measured.

### D51. The video model runs in its own process and environment (2026-11-15)
- **Decision**: the local video model runs as a separate process in its own environment (`ECHOTALES_VIDEO_PYTHON`, `.venv-video` from `scripts/setup_video.sh`).
- **Why** (EVOLUTION 4.153): it needs library versions the main environment lacks, and memory is only reliably returned when the process exits.

### D52. A clip gate that fails closed, and its known hole (2026-11-15)
- **Decision**: a clip is accepted only if it passes start-frame SSIM, end-frame SSIM (interpolation), stillness and spike-ratio checks at native resolution; anything else falls back to a held still. These scores measure frame fidelity and stability and are never to be called identity.
- **Known hole**: it passed a clip showing content absent from the panel (EVOLUTION 4.153). A perceptual content-drift check is being added; its threshold must come from measured clips.

### D53. Panel rework per the owner's 2026-11-15 spec (2026-11-15)
- **Decision (owner's spec, adopted)**: a prompt compiler built from `state_of` plus the scene; identity from reference images, one reference set per character per time interval; whole-prompt chunked embeddings; regional conditioning and a layout control for panels with two or more characters; four candidates per panel checked by a local vision model, with up to two regenerations; monochrome manga as the default mode; the image model as a config option; a 6 GB VRAM budget.
- **Reverses**: the earlier removal of IP-Adapter and the single fixed colour style.
- **Status**: stage A is done (EVOLUTION 4.160). Stages B and C are not built.

### D54. A disguised look is stored under its own key (2026-11-16)
- **Decision**: a disguise sentence is stored under `disguise:<attribute>` for its chapter and is never written as the innate look (EVOLUTION 4.159).
- **Why this key**: `appearance_of` and `standing_values` ignore an interval's end, so a closed interval under the innate key would still leak.
- **Rejected**: a separate disguise identity, because it needs new identity extraction and a core model change.

### D55. The reader observer accepts both spellings in core (2026-11-16)
- **Decision**: core's reader scope accepts "READER" and "reader" (EVOLUTION 4.158), rather than rewriting stored rows or the writers.
- **Why**: no database rebuild is needed, and the owner's uncommitted speaker pass is left untouched.

### D56. Proposed, not adopted: other local and cloud image models (2026-11-16)
- **Proposed, local**: Z-Image Turbo as the local scene model, with NoobAI as fallback (EVOLUTION 4.161). Pending a ten-panel comparison on the same briefs, and an answer on reference-image identity for that model.
- **Proposed, cloud tier**: keyframes from a multi-reference image-editing model on RunPod. Candidates: Qwen-Image-Edit-2511 (Apache 2.0) and FLUX.2 dev (non-commercial). Neither has been tested. Character LoRAs as an optional upgrade.
- **Open, owner's decision**: whether paid closed-model APIs may be used.
- **Status**: not adopted; nothing built.

### D57. Z-Image Turbo is a selectable local scene model; the default stays until the real path is verified (2026-11-16)
- **Decided**: `render.image_model=z-image-turbo` is available beside `noobai-xl-1.1`, behind `render.prompt_compiler`. This adopts the local half of D56. The cloud half of D56 is still only proposed.
- **Why**: on the same ten briefs and seeds it drew the scene (lead, others, setting) where NoobAI split panels, lost the hero or blurred the scene (EVOLUTION 4.163), at 32 s and 5.78 GiB against 21.5 s and 5.41 GiB, and its licence is Apache 2.0 where NoobAI's is non-commercial.
- **Not the default yet**: the comparison used hand-written briefs. The default changes only after a real render through the director and `render_panels` has been looked at.
- **Consequence for identity (D53 stage B)**: the owner's spec named IP-Adapter, which exists for the SDXL family but was not found for Z-Image. For Z-Image the route to consistent faces is a fixed identity sentence now, and a LoRA per main character trained on a rented GPU, with pose or depth control from the ControlNet Union for layout. IP-Adapter remains the plan for the NoobAI route. None of this is built.

### D58. Z-Image Turbo draws every panel; NoobAI leaves the default path (2026-11-16, rewritten from the benchmark)
- **History**: first written the same day as "Z-Image for scenes, NoobAI for supernatural effect panels" on the evidence of one or two panels. The owner objected that this was too little evidence. A benchmark of 24 scenes in 12 categories on both models replaced the guess (EVOLUTION 4.165).
- **Decided**: Z-Image Turbo is the image model for every panel type, in both monochrome manga and colour. NoobAI XL stays selectable through `render.image_model` and is not used automatically. There is no routing by panel type.
- **Why**: Z-Image was better in 11 of 12 categories on the scoring questions (everyone present, named characters told apart, setting, readable action, culture, defects), including supernatural attacks, where its effects were exactly readable and its colour output was the best of the run. NoobAI won only the lone monster, and more generally showed more menace and energy in single pictures while losing the scene. Its licence is also non-commercial where Z-Image's is Apache 2.0.
- **What is taken from NoobAI instead of the model itself**: the look it does better (heavy blacks, backlighting, dramatic angles, menace) is to be asked of Z-Image through the direction and the compiler's wording for night, horror, creature and power panels.
- **Not adopted**: finishing a Z-Image picture with a NoobAI image-to-image pass. At strength 0.45 it changed manga pictures very little and colour ones slightly, for 11.5 s and a model swap per panel. A stronger pass on creature panels only is untested and may be tried later.
- **Caveat**: scored by eye by one reviewer from reduced-size sheets, two seeds per scene. The sheets are in `data/scratch/panel_rework/bench_20261116_162505/` for anyone to re-judge.
- **Default not switched yet**: `render.image_model` still defaults to NoobAI and `render.prompt_compiler` to off until the director rework makes the real path good (D57).

### D59. One engine registry replaces the per-file engine lists (2026-11-20)
- **Decided**: `pipeline/engines/registry.py` is the only place an engine is declared: name, kind, tier, licence, a `commercial_safe` flag (True checked and allowed, False checked and forbidden, None unchecked), VRAM and RAM need, and measured speed with its source. `compute.py`, `jobs.py`, `cli.py`, `voice/engine.py`, `render/motion.py` and `webview_server.py` derive their lists from it. `echotales engines [--commercial-safe] [--kind X]` prints it.
- **Why**: the lists had drifted (`render` offered `runpod`, `persona reference` did not) and no list held a licence, so "which of these can ship commercially" had no answer.
- **Honesty rule**: a speed with no source is rejected by a test; unknown values stay None and print as `?`. `--commercial-safe` leaves out every unchecked engine rather than guessing.
- **Behaviour change**: none, except the order of the hosted names in the `--image-engine` help text (now runpod, gemini, openrouter, matching the `ECHOTALES_IMAGE_PROVIDER` message).
- **Not moved**: `video/__init__.py::get_video_engine` (wan, ltx, stub; the workers are placeholders), `--compose-engine`, the `render.image_model` choice in `config.json` (compiler path), and `scripts/setup.sh`'s licence display, which cannot run Python; a test keeps its licences equal to the registry's.
- **Status**: done.

### D60. The public benchmark ships with model-drafted references, labelled as such (2026-11-20)
- **Decided**: `eval/public/` (reached by `python -m eval.run_benchmark public ...` and `echotales benchmark ...`) scores speaker attribution, cross-panel identity and scene fidelity on Pride and Prejudice, Sherlock Holmes and Pepper&Carrot. References are in `data/eval/benchmark/`, hold offsets and hashes only, and every item carries `checked_by_human: false` until the owner runs `echotales benchmark check`.
- **Why**: the roadmap asks for hand-checked references; the owner has not yet had the time, and a benchmark with no references helps nobody. Shipping drafts that say so keeps the work usable as a regression check without claiming accuracy.
- **Rule**: any number computed on a file with an unchecked item is printed with the banner "NOT human-verified"; the `score` command does this itself.
- **Size**: 64 and 42 speaker lines, 11 panels, 14 scenes. Small on purpose; growing it is a labelling job, not a code job.
- **Status**: scorers done and tested; references drafted; human check not done.

### D61. One locked identity per character body, checked by a local vision model (2026-11-20, roadmap M1.5 and M1.6)
- **Decided**: hair, eyes, build and outfit are stored once per character and body interval (`persona/identity_lock.py`) and repeated in every panel prompt right after the style lead; what a scene's own text states (clothes, wounds) is added, and unstated clothes come from the nearest scene of the same body. A body change is dated where the narrative follows the new body, not where a sentence states it. A scene of the same segment that names nobody starts from the previous scene's cast. After drawing, a local vision model answers a four-item checklist and the first passing of `render.candidates` images is kept.
- **Why**: the cliff scene drew the robe in four colours and LotM's lead the wrong hair colour in every panel; a lock only helps if something looks at the result.
- **Vision model**: `granite3.2-vision:2b` first (fits 8 GB, Apache-2.0, 1.8-3.1 s per panel). Checked colours are compared by family (dark, navy and black are one; green and teal are not). No VLM installed means the check is off, said once, one candidate per panel.
- **Honesty rule**: a colour the model cannot name is no veto; an unchecked panel is counted as unchecked, never as passed.
- **Status**: done and measured on three novels (EVOLUTION 4.170); the default outfit for a text with none is still a genre default.

### D62. The reader stays on gemma2:9b; no 7-8B model on the card beats it, and gemma itself does not fit the card (2026-11-20)
- **Decided**: keep `gemma2:9b` as the reader default (`llm/tasks.py`, `ECHOTALES_READER_MODEL` overrides). `qwen3:8b` and `qwen2.5:7b` were run on the same 15 reference chapters, speakers pass only, silver references (`data/eval/reader/bakeoff-*.json`). Neither is close, so nothing is adopted and the engine registry is unchanged.
- **Measured** (accuracy; UNKNOWN answers out of 194 / 84 / 180 tagged lines; model returned nothing or invalid JSON: 0 in every run; seconds per chapter; `ollama ps` at the reader's 8192 context):

| Model | LotM | RI | ORV | UNKNOWN L/R/O | s/chapter | Processor at 8192 |
|---|---|---|---|---|---|---|
| gemma2:9b (rerun) | 96.5 (167/173) | 96.4 (81/84) | 89.7 (130/145) | 7 / 26 / 47 | 1208 | 21% CPU / 79% GPU, 9.5 GB |
| gemma2:9b (run of record v18) | 96.5 | 95.2 | 89.0 | not kept | 66 | not recorded |
| qwen3:8b (think off) | 95.4 (165/173) | 69.0 (58/84) | 74.5 (108/145) | 2 / 19 / 30 | 18.5 | 100% GPU, 6.6 GB |
| qwen2.5:7b | 89.0 (154/173) | 67.9 (57/84) | 65.5 (95/145) | 10 / 31 / 82 | 25.9 | 100% GPU, 5.3 GB |

- **Why not adopted**: the rule was ORV up, no book down more than 0.5, time at most 2x. qwen3:8b loses 27 points on RI and 15 on ORV; qwen2.5:7b is worse. The earlier diagnosis had put the remaining ORV misses down to the model; this run agrees, since both smaller models are further from the references.
- **The finding that matters more**: gemma2:9b does not fit an 8 GB card with no CPU offload at any context the reader can use. `ollama ps` on the 4060 (about 15 MiB used beforehand): 21% on CPU at 8192, 14% at 6144, 9% at 4096, 10% at 3072 (weights alone are 5.4 GB; its large KV cache and graph do the rest). The reader's own default therefore breaks the owner's no-offload rule. The rerun took 18121 s against 994 s for v18 (18x). The spill is measured; that it explains all of the 18x is not proven (the card was also shared on the lock with image jobs, and v18's conditions were not recorded). Accuracy is unaffected: the rerun matches v18 within one line per book.
- **Open for the owner**: either accept gemma2:9b's partial offload for the reader (accurate, slow), or trade 10-25 points of RI/ORV accuracy for a model that is fully on the GPU. A third path, not tried: another 7-9B model (`ministral-3:8b`, 6.0 GB, Apache-2.0, was downloading at 200-400 KB/s with hours left and was not run; probe it at 8192/6144/4096 first and run `scripts/eval/reader_ablation.py run <label> --passes speakers` with `ECHOTALES_READER_MODEL=ministral-3:8b`).
- **Code kept**: `OllamaProvider` sends `think: false` for `qwen3*` models only (test `test_ollama_think.py`); qwen3 otherwise spends its token budget on a reasoning trace.
- **Status**: measured; default unchanged.

**Addendum 2026-11-21: ministral-3:8b.** Same harness and settings (`reader_ablation.py run bakeoff-ministral3-8b --passes speakers`, 8192 context, window 40). It fits fully on the GPU (100% GPU, 7.5 GB at 8192; gemma2:9b spills 21% to CPU) and ran all 14 chapters in 306 s. Speakers: LotM 127/136 tuned (93%) and 35/37 held-out (95%), RI 62/84 (74%), ORV 124/145 (86%); overall 348/402 (87%), macro 82.6%. Against gemma2:9b (96.5 / 96.4 / 89.7) it is worse on 10 chapters, worst RI ch4 17 -> 7 of 17 and ch5 9 -> 4 of 10. Not adopted: the rule was to adopt only if ORV improves and no book drops more than 0.5 points. gemma2:9b stays; its CPU spill is the open cost (owner allowed it for 2026-11-20).

### D63. One semi-realistic webtoon colour look per novel, light from the text, adults as adults (2026-11-20, panel rounds 3 and 4)
- **Decided**: colour is the primary output and its look is typical Korean full-colour webtoon colouring (semi-realistic, adult proportions, soft cel shading with airbrushed gradients and rim light, painterly backgrounds, natural cinematic grading), identical for every novel; the genre adds only a "Set in ..." flavour (`persona/genre.py::STYLE_LEADS`). A scene's light and mood are graded from the text it states (`render/lightgrade.py`); a staged light the scene text never states is dropped (`staging.validate_staging`). The "youth" age band is young only with a stated age under 18.
- **Why**: the round-3 lead ("2D cel-shaded anime, flat cel colour") drew big-eyed Ghibli-like faces, a 22-year-old as a child and a lamp-lit night room bright (LotM 16 of 16); the owner asked for realistic colour that is not cartoonish and not tuned to one novel. Reverend Insanity keeps the hand-written briefs' structure (concrete setting, dense crowd) rather than a per-novel exception.
- **Evidence**: EVOLUTION 4.172, sheets `data/scratch/panel_quality/out_r4_*`; judged by eye, one seed, one reviewer.
- **Not decided**: whether to repair the director's invented swords and contradicting paragraphs; the reborn 15-year-old is still drawn adult.
- **Status**: built and measured on four novels' scenes; open items in 4.172.

### D64. A view is a different picture, not a size; a weapon is held only if the text names it (2026-11-20, panel round 5)
- **Decided**: framing rotates through views that read differently (person, from behind, face, place, from above, eyes) rather than sizes; an insert is a still life of the prop only; a crowd panel is staged from behind the lead with the crowd facing him; the style lead and fallback wording carry no ink-wash, mist or painterly words; a weapon in a paragraph or prop list is cut unless the passage names it, and a standing lead with nothing held has empty hands stated; the face follows the line's emotion (small cue map, then the director's mood) over the calm default.
- **Why**: round-4 sheets (LotM, RI cliff, rebirth) showed the same chest-up shot in 12 of 16 panels, a white-ground ink painting in 4 of 13, swords in 5 of 13 and flat faces; each traced to a named cause in EVOLUTION 4.173.
- **Evidence**: EVOLUTION 4.173, `data/scratch/panel_quality/out_r5_*`; judged by eye, one reviewer.
- **Status**: built and measured (ink-wash 0 of 13, swords 0 of 13, shot runs at most 2, on two seeds); crowd facing is not fixed and inserts are partly clean; open items in 4.173.

## 3. Documentation policy

### D9. Few, living docs
- **Decision**: keep a small set of maintained docs and archive the rest; no new loose docs. Entry points: `README.md`, `CLAUDE.md`, `docs/README.md` (index), `docs/HANDOFF.md` (open work), `docs/EVOLUTION.md` (history), `docs/design/decisions.md` (this file), `docs/design/architecture.md`.
- **Why**: dozens of small docs drift out of date and cannot be trusted.
- **What was done (2026-10-22)**: tracked markdown went from about 190 files to 123. Research docs were **merged, not archived** (your call: the research gave good results), into one file per topic under `docs/research/` (table in `docs/research/README.md`); 16 results docs became 3 under `docs/results/`; duplicate root files (`RUN_STEPS.md`, `Demo_Video_Script.*`) were removed (copies live in `docs/paper/project_doc/`); `docs/status/REFACTOR_REPORT.md` moved to `docs/archive/`. Each merged section keeps the original text and names its old path, and the originals remain in git history.
- **Left alone on purpose**: the 84 files in `docs/research/preregistrations/` (hash-manifested locked records), `docs/research/PREFIX_FAITHFULNESS/`, `PAPER/`, `experiments/` and `technical_contribution_probes/` (read by code or scripts), and `docs/paper/`.
- **Known cost**: relative links inside the locked preregistrations that point at a merged file are now stale; they are records, so they were not edited. Search `docs/research/README.md`'s table to find where a file went.
- **Status**: done.

### D65. Cloud is optional, budget-capped and mock-tested only (2026-11-21)

- **Decision.** Hosted video (Wan 2.2 class on RunPod), multi-reference keyframes, a character LoRA job and ElevenLabs speech exist as registry entries behind their own env keys; every submit goes through a JSON spend ledger that refuses before sending past a $9 total (`ECHOTALES_CLOUD_BUDGET_USD`).
- **Why.** The product target stays local-first and the owner's total cloud budget is $5-10; a refusal after the fact cannot honour a cap. Nothing may be run for real until the local product is done (owner rule), so the code is verified by mock transport only and is untested against a real endpoint.
- **Effect.** No default changes; ElevenLabs is never the default and takes no reference clip (no cloning of real people). See EVOLUTION 4.174.

### D66. A crowd is staged across a gap in side view, a lone man is never drawn "from behind" (2026-11-21, panel round 6)
- **Decided**: a medium or wide panel in a scene with a crowd (director `others`, staging Blocking, or mob detection) is a wide side view: the lead in profile on one side, a gap of bare ground, the crowd a dense uneven mass turned toward him; an insert's lead and prompt carry no person wording; a lone lead's second view is a high corner view; a staged day light is dropped when the text says night.
- **Why**: the round-5 from-behind crowd view never fired (flag only on the crowd cut) and, once fired, drew a duplicate hero with the crowd facing the viewer; the from-behind view of a lone man at a desk drew a second man across it 3 of 3. Each wording was A/B tested on fixed seeds (EVOLUTION 4.177).
- **Status**: built and measured (crowd misread 1 to 2 of 13, extra person 0 to 1 per sheet); shot rhythm now repetitive in those scenes.

### D67. A scene's rotation uses only views the model draws as different pictures (2026-11-21, panel round 7)
- **Decided**: a crowd scene rotates side view, reverse shot (lead out of frame), high overview, low angle on him alone and a face close-up; a lone lead rotates look-down, window profile, eye crop, plain close and medium; no third face view in a row. The rotation lives in `render/framing.py`, generic and genre-free.
- **Why**: round 6 fixed the staging but left 4 to 5 identical side views per cliff sheet and a desk of chest-up men in LotM. Each view was A/B tested on fixed seeds; the corner, top-down and plain wide were dropped for a lone lead because the model drew them as the same man (EVOLUTION 4.182).
- **Status**: built and measured (0 consecutive repeats, largest framing 23 to 31%); views still recur non-adjacently.

## 4. Open questions
- Whether the local 7B model reaches Gate A, or the reader must move to a hosted model (needs your approval; see D2). **Settled in principle 2026-11-13**: Gate A is not a blocker (D27) and a hosted tier is allowed behind an opt-in with a 10 US dollar cap (D35); each real hosted run still needs the owner's key.
- Overwriting run-of-record databases in `data/db/` (rebuilds go to `data/scratch/reruns/` first).
- Which model caches to delete, one by one.

## 5. Maintenance rule
Whenever a decision is made or reversed, or a phase step lands, add or update an entry here in the same turn, with the measured result when there is one. Bug-level detail goes to `docs/EVOLUTION.md`; open work to `docs/HANDOFF.md`.

### D68. A scene with a second person takes no high or top-down view (2026-11-22, panel round 8)
- **Decided**: the framing rotation skips the "down" and "topdown" views when others are present and the lead is not alone; those views stay for the lone lead only. Over-the-shoulder is capped at one exchange panel in three.
- **Why**: those views name only the lead, so the second person was drawn standing directly behind him with heads stacked (5 of 32 P&P panels, EVOLUTION 4.194).
- **Status**: unit-tested; not yet re-rendered.

### D69. Mention detection is model-backed: fast (GLiNER) and hybrid (GLiNER + spaCy + qwen3:8b context classifier), chosen by ECHOTALES_COMPUTE (2026-11-27)
- **Decided**: when `mentions.detector` is absent the default follows `ECHOTALES_COMPUTE`: `local-low` gives `fast` (GLiNER-medium `urchade/gliner_medium-v2.1` rev 40ec4193, threshold 0.4, production filters, no LLM); `local-high` and `cloud` give `hybrid` (GLiNER + spaCy candidates, tau_high 0.7, tau_low 0.3, context classifier `qwen3:8b`). The legacy `llm` detector (qwen2.5:7b) and `heuristic` stay as explicit options. `echotales run --ner <detector>` overrides. Showcase runs always use `hybrid` (owner, 2026-11-27: best settings, no compromise).
- **Measured** (test split, boundary F1 with the production filters; set = 100 synthetic + 30 public-domain passages, 1,265 spans, romanized names from zh/ko/ja/in/eu/invented/mixed backgrounds): hybrid .903 (P .918 R .888), fast .881 (P .916 R .848), gemma2:9b .859, qwen3:8b alone .833, regex heuristic .792, qwen2.5:7b legacy .783, spaCy sm .758. Speed about 55-64 s (hybrid), about 8 s (fast), 49-152 s (LLM-only systems) per 1k tokens. Real data: RI ch1-5 detection wall time legacy 58.5 s / fast 11.5 s / hybrid 151.5 s, entities 21 / 29 / 31. LitBank 20-doc subset CEAF-e legacy 35.4 -> hybrid 43.1 (MUC 68.2 -> 71.7, B3 76.3 -> 79.4). Detail: `docs/results/NER_ROMANIZED.md`; the resolve-gate side effect is in `docs/results/NER_GATE_CHANGE.md` (EVOLUTION 4.201).
- **Why not the runners-up**: GLiNER alone loses about 4 recall points (kept as `fast`); gemma2:9b alone has lower recall and is about 18x slower than GLiNER; gemma2:9b as the classifier was worse and 2.8x slower than qwen3:8b.
- **Not measured**: NameTag 3 (not pip-installable; CC BY-NC-SA checkpoints, so an eval-only stub), GLiNER large/multi and NuNER Zero (network about 50 KB/s here), spaCy `en_core_web_trf` (install timed out).
- **Known limits**: title/epithet recall about 0.57; the RI hard cases are unchanged (they are relational/deictic, a coreference problem, not NER). The gold is silver: synthetic labels by construction, public-domain excerpts from two independent model passes plus adjudication, and a full read-through by the main session on 2026-11-27 (owner-requested) that fixed 16 markers. Not owner-checked.
- **Status**: unit-tested, measured on the bake-off and on RI/LotM/ORV prefixes; not yet run on a full volume render.

### D70. Open-weight models up to 8B parameters, gemma2:9b the one named exception (2026-11-26, owner)
- **Decided**: open-weight models up to and including 8B parameters are allowed. `gemma2:9b` (9.2B) is an owner-approved exception, may stay in production profiles where benchmarks justify it, and is benchmarked against smaller alternatives; the permission does not extend to any other 9B or larger model. Anything above 9B needs fresh owner authorisation. The RunPod served models `llama70b`, `qwen72b` and `olmo32b` (`RUNPOD_SERVED_MODELS`) are `not_authorized`. Every model evaluation records exact version, parameter count, quantization, memory, runtime and task-level performance. Hosted API models (Anthropic Claude and similar) are outside the parameter rule on an assumption: their parameter counts are unpublished.
- **Why**: the ceiling existed only as prose, and D62's reader choice read as a one-day allowance. `engines/registry.py` now carries `version`, `params_b`, `quantization`, `approval` and `eval_ref` per model, `OWNER_APPROVED_EXCEPTIONS = {gemma2:9b}`, and `check_llm_model` runs in `llm/client.py::_provider_for` for the ollama and RunPod providers (fail-closed on a registered name above the ceiling or marked not authorised, and on an unregistered tag that names more than 8B; the stub and hosted APIs are untouched). Confirmed with `ollama show` on 2026-11-26: gemma2:9b 9.2B Q4_0 digest ff02c3702f32, qwen2.5:7b 7.6B Q4_K_M digest 845dbda0ea48.
- **Not changed**: the 21% CPU spill of gemma2:9b at 8192 context (D62) is a separate resource issue, about the no-offload rule and not about size. It stays open.
- **Status**: enforced and unit-tested (`test_model_policy.py`). The RunPod cloud path is mock-tested only, so nothing above the ceiling has been run under this policy.
- **Addendum 2026-11-27 (owner): the ceiling is the advertised size class, not the exact parameter count.** Models advertised as 8B or smaller are allowed; example `qwen3:8b`, which ollama reports as 8.2B exact and which is an 8B-class model (NER context classifier, `mentions.detector=hybrid`). Exact counts are still recorded (`params_b`); the ceiling is checked on `size_class_b`, else the size in the tag, else `params_b`. `gemma2:9b` remains the only named exception; anything advertised above 8B needs further owner approval.

### D71. Local models only at runtime and in every automated gate (2026-12-05, owner)
- **Decided**: EchoTales runs only local models: 8B class or smaller (D70), 8 GB VRAM, 16 GB RAM. No Claude, OpenAI, Gemini or any other hosted model in the pipeline, the gates, profile induction, few-shot generation or scoring. Video is the local compositor, LTX 2B and Wan 2.2 TI2V-5B. Judges are CCIP, YOLO/imgutils detectors, colour histograms, a calibrated local VLM of 8B or less, and owner blind spot-checks.
- **Removed (commit 07a07852)**: the Anthropic, OpenAI-compatible, Gemini, OpenRouter, RunPod and ElevenLabs clients, the `cloud` compute preset, the hosted `EngineSpec` rows, `ModelBackend` values other than STUB and OLLAMA, and the cloud ledger and cloud LoRA code. `packages/pipeline/tests/test_no_api_clients.py` greps the runtime code for hosted imports and endpoints and checks the registry, `compute.MODES` and `policy()`; it fails if one returns. This supersedes the D65 cloud path and EVOLUTION 4.106.
- **Plan change (commit 5fec957b)**: `data/diagnostic/J_root_causes_and_plan.md` no longer has a hosted induction or labelling step. Earlier numbers measured with a hosted labeller stay as history and are marked not reproducible under this rule.
- **K1 genre profile, split into 6 local calls** (`scripts/diagnostic/genre_profile.py`, `part_k1_split.py`; world, visual_style, shot_grammar, lettering_sfx, voice_music, leak_list; one validator and one retry each; ctx 8192; ministral-3:8b, 8.9B Q4_K_M, 6.2 GB, one GPU job at a time). Results are in `data/diagnostic/K1_split/`, valid parts out of 6 per book over 7 books (ri, lotm, orv, pnp, sherlock, alice, study; dracula and wotw held out). The earlier whole-schema local attempt failed 4/4 books.
  - Run 1 (40-character quote limit stated in characters): 0/6 on every book, 0/42 parts. Causes seen: evidence quotes over 40 characters (rejected at parse time), `typical_shots` returned as a list, and leak terms that occur in the source text.
  - Run 2 (prompt asks for 3 to 8 word quotes and string values): 7/42 (world 1, visual_style 1, shot_grammar 2, lettering_sfx 2, voice_music 1, leak_list 0); per book alice 1, lotm 0, orv 1, pnp 0, ri 1, sherlock 2, study 2. The main failure moved from over-long quotes to quotes not found in the excerpt (23 of the 35 failures).
  - Run 3 (run 2 prompt plus shape repair: over-long quotes cut to a word-boundary prefix, list values joined): 11/42 (world 2, visual_style 3, shot_grammar 0, lettering_sfx 4, voice_music 2, leak_list 0); per book alice 1, lotm 1, orv 4, pnp 0, ri 1, sherlock 1, study 3. Quotes not found in the excerpt are 24 of the 31 failures; `leak_list` fails in every book (quotes not in the text, terms that occur in the source, or no evidence quote).
  - **Verdict: target not met.** 0/7 books assembled a full profile in any run; best is 11/42 parts (26%). ministral-3:8b can name the style but cannot copy verbatim evidence, and the verbatim-quote rule is what the validators exist to enforce, so loosening it would defeat them. Whole-schema local induction failed 4/4 earlier, so the split helps but does not close the gap. Not tried: a second 8B model, a retrieval step that hands the model candidate quotes to choose from, or owner-written profiles for the 7 books.
- **Finding**: one ollama HTTP 500 ("prediction aborted, token repeat limit reached") was a repetition loop in one generation, not VRAM contention. The runner retries a failed call once and logs it in `call_errors`.
- **Status**: hosted removal enforced and tested. K1 split is a measurement, not a shipped profile; nothing downstream consumes it yet.

### D72. v3 world + anchor is the fixed RI image baseline; a change stays only if it beats v3 side by side (2026-12-07, owner)
- **Decided**: the "v3 world + anchor" path (`scripts/ceiling/run_v3_sentinels.py`: `WORLD_STYLE_LEAD` plus the anchor face detailer on the owner's `cast_v2/picks.json` faces) is the base for RI images. Every later change (staging, people count, body state, poses, continuity, style) is rendered side by side against v3 on the same scenes and seeds, and is kept only if it beats v3. Otherwise it is dropped. For other novels, the new work is building v3's ingredients from the text (style lead, character specs, owner face picks), not a new image path.
- **Why**: the 2026-12-06 re-plan stacked six changes on a new path (`ECHOTALES_REPLAN`) and compared them to an older baseline, not to v3. Its generic "flat 2D cel-shaded" `STYLE_LOCK_ANCHOR` replaced RI's own look, and `replan_eval` dropped the anchor detailer. The identity pool built on that path made every character look alike, and the owner called it "trash" next to the v3 clan head and Bai Ning Bing. v3's two real limits were known: hand-written RI-only specs (its style lead leaked into 30/30 non-xianxia prompts, K3), and staging/content passing only 6/14 sentinels.
- **Effect**: the identity pool is dropped. The style lock now uses each novel's own lead, and the anchor detailer is reused in `replan_eval` (branch `claude/v3-look-restore`). The owner gets a labelled v3 | flat | restored sheet before anything is scored.

### D73. Kyutai Pocket TTS (`pocket`) added as a CPU-only TTS engine (2026-12-07, owner)
- **Decided**: add `pocket` (`PocketEngine`, Kyutai Labs Pocket TTS, ~100M params, code MIT, weights CC-BY-4.0) alongside `chatterbox` and `stub` in `engines/registry.py`, `voice/engine.py`, `cli.py`, and `commands.py`. It runs on CPU only (`where="cpu"`, `compute.voice_refusal("pocket") is None`). Preset voices (`--voice`, default `alba`) use the ungated `kyutai/pocket-tts-without-voice-cloning` weights. Self-voice cloning (`--voice-sample <wav>`) is gated on explicit `--consent-self` confirmation and requires the gated `kyutai/pocket-tts` weights (failing with instructions to accept terms at `huggingface.co/kyutai/pocket-tts` and run `hf auth login` when unavailable).
- **Why**: the owner wants to narrate with their own cloned voice without occupying the 8 GB GPU needed for image/video rendering.
- **Measured** (CPU-only `CUDA_VISIBLE_DEVICES=""`, 5 RI ch1 narration lines `reverend-insanity:1:5:0`..`1:9:0`, outputs in `data/novels/RI/audio/pocket_trial/`):
  - `pocket` (`alba`, warm): 12.06 s wall / 25.60 s audio, RTF 0.471 (2.12x real-time), peak RSS 1,601 MiB (1,087 MiB cold).
  - `pocket` (`marius`, warm): 9.19 s wall / 25.60 s audio, RTF 0.359 (2.79x real-time), peak RSS 1,601 MiB.
  - `chatterbox` (`original`, `hifitts9136`, CPU): 282.45 s wall / 33.32 s audio, RTF 8.477 (0.12x real-time), peak RSS 5,915 MiB.
- **Status**: implemented, unit-tested (`test_pocket_tts.py`, stubbed without model download), and trial-measured on CPU. Self-voice cloning is wired behind `--consent-self` and blocked on HF login.

### D74. Pipeline changes must be multi-genre compatible; layers allowed; world vocabulary comes from the novel, never hardcoded (2026-12-07, owner)
- **Decided**: pipeline changes may add layers, provided they are multi-genre compatible. Code-owned phrase tables and schemas hold genre-neutral structure only (time of day, spatial side, formation, population, injury) and fill world-specific nouns at runtime from the novel's own genre profile or world spec (never hardcoded RI or single-genre vocabulary).
- **Why**: the world settings, attire, architecture, and props differ greatly from novel to novel (e.g. xianxia in RI vs Victorian occult in LotM); hardcoding world nouns in shared pipeline modules causes genre leakage and breaks non-RI books.
- **Effect**: `scripts/ceiling/scene_state.py` uses closed enums and genre-neutral slot templates parameterized by `NovelVocab`, with an automated test (`test_no_ri_specific_tokens_in_scene_state_module`) rejecting RI-specific tokens in `scene_state.py` and multi-genre validation across RI and LotM.
- **Status**: decided and enforced in `scene_state.py`.


### D75. Chatterbox original + VCTK p360 (`ex11`) is the default narrator, with per-line Whisper WER guard (2026-12-08, owner)
- **Decided**: the default narrator is Chatterbox original (`ResembleAI/chatterbox`, MIT, `voice.model="original"`), cloned from the VCTK `p360` reference (`hf://kyutai/tts-voices/vctk/p360_023_enhanced.wav`, CC BY 4.0, 8.60s clean cut, cached at runtime in gitignored `data/cache/voices/`) at `exaggeration=1.1` and `cfg_weight=0.5`.
- **Why**: listening to `data/novels/RI/audio/emotion_trial/` (`SCORES.md`), the owner selected `chatterbox_ex11` over `chatterbox_ex05`, `chatterbox_ex08`, and Pocket `michael` ("ex11 is better since it is easier to find distinction over the different emotions"; F0 range 17.62 st, speaker sim 0.836, WER 0.061, DNSMOS OVRL 3.59, RTF 0.603, peak VRAM 3607 MB).
- **Per-line misread guard**: because `ex11` had WER 0.061 on the 8 trial lines (10-15 words each), `voice/levels.py::synthesize_checked` runs a per-line local ASR check (`openai/whisper-base.en` via `whisper_line_transcriber`, threshold `WER_RETRY_THRESHOLD = 0.15`), regenerating with a new seed up to 2 retries and keeping and logging the best take.
- **Privacy and attribution**: owner voice samples are never committed or used as defaults; VCTK `p360` CC BY 4.0 attribution is recorded in `THIRD_PARTY_LICENSES.md` and `NOTICE`.
- **Status**: implemented and unit-tested with stubs in `test_narrator_ex11.py`.

### D76. E1 f-coref evidence adapter kept; E2 killed (2026-12-08)
- **Decided**: keep the chapter-local `biu-nlp/f-coref` (MIT, ~90M, local) pronoun/nominal evidence adapter feeding the incremental resolver; kill E2 (calibrated scorer weights, 38% link precision).
- **Why**: re-run on held-out splits gives LEA F1 3.99 to 31.33 (LitBank) and 5.25 to 24.27 (P&P), CoNLL +20.2 and +17.9, all paired 95% CIs excluding 0. LEA precision holds (LitBank 62.0 to 67.9, P&P 64.7 to 55.0).
- **Cost**: wrong-merge mentions rise (LitBank 4.6% to 14.9%, P&P 0.8% to 17.8% of linked matched mentions); `conflict_policy="decline"` stays and the review queue carries it.
- **Status**: merged; numbers in `docs/results/KG_RND_2026-12.md`. E3/E4 unmeasured.



### D77. Discourse pronoun linker is opt-in, gated by calibrated confidence (2026-12-10)
- **Decided**: `anaphora/discourse.py` links I/me/my to the quote speaker, you/your to the addressee and he/she by salience, only to existing Selves, evidence-only (method `PRONOUN_DISCOURSE`, never writes `alias_binding`, reversible by `retract_discourse_links`). Off by default (`settings.discourse_pronouns`). Three operating points (`high_precision` 0.65, `balanced` 0.5, `experimental` 0) gate on the cross-fitted accuracy of each (pronoun category, route, chain depth) cell, not on F1.
- **Why**: P&P dev LEA F1 15.8 to 34.7; frozen test 12.3 to 27.1 against BookNLP 37.0 (BookNLP still significantly ahead); fewer wrong merges than BookNLP per 100 gold but at lower coverage; per-link accuracy 40-80% is too low for a default. Chain depth is tracked so one wrong speaker does not colour a conversation (`max_chain_depth`, off).
- **Also**: surface reassignment between Selves is mention-level and logged (`resolve/correction.py`); the chapter bootstrap is replaced by half-sampling for paired claims; the RI Studio is read through a read-only adapter with stable unknown ids (`eval/studio_adapter.py`).
- **Status**: merged; numbers in `docs/results/KG_RND_2026-12.md` 5c; progress record `data/eval/COREF_PROGRESS.md`.

### D78. Final holdout: the primary EGIS config loses to raw f-coref on LitBank-20; the result stands (2026-12-10)
- **Decided**: the LitBank-20 holdout (docs i%5==0) was scored once with the primary config declared before any re-scoring (`wp5_max_coverage`), baselines raw f-coref and local BookNLP (labelled LitBank-contaminated), no config change afterwards.
- **Why / effect**: headline shared-person view LEA F1 EGIS 45.14, f-coref 57.84 (diff -12.7, half-sample CI [-16.6, -8.8], permutation p 0.001), BookNLP 42.94 (EGIS +2.2, CI [-7.5, 11.9], p 0.90). Exact false merges per 100 links 14.3 / 18.8 / 28.0 at coverage 45.8 / 58.7 / 52.9. No superiority claim over mature coreference is made. Record: `data/eval/replan/final_holdout_litbank20.json`.
- **Status**: measured, committed.

### D79. Proposal-first architecture: runnable coref (f-coref) proposes, EGIS keeps evidence and state (2026-12-10)
- **Decided**: strongest permissively licensed runnable coreference model is the proposal input; EGIS is the evidence, provenance, hypothesis and observer-state layer; proposals promote only through `promote_hypothesis` gates.
- **Why**: D78 shows EGIS's own linking is not competitive, while the ledger, state and repair layers measured correctly on synthetic and structured data (repair 180/180, OpenToM structured-plot reasoning 86.5% vs 60.0%).
- **Status**: decided; `report` in `docs/results/NARRATIVE_RND_2026-12.md`.

### D80. EGIS's own coref extras stay default off (2026-12-10)
- **Decided**: discourse linker, provisional chains (WP5), chain-nominal attachment and multi-source tier (WP11), GBDT scorer (WP13), frame segmenter, continuity proposer and event-ranking features stay off by default.
- **Why**: WP5/WP11 lose 12.7 LEA to f-coref on the holdout; the multi-source tier is 10-12% wrong at the best precision point (target < 2%); GBDT gives an operating-point shift, not a LEA gain; frames and continuity are validated on synthetic data only.
- **Status**: settings defaults unchanged.

### D81. Collective inference and learned cross-encoder rejected (2026-12-10)
- **Decided**: Phase H (greedy, beam over components <= 20) and the DeBERTa-v3-base pair cross-encoder arm are rejected; the qwen3:8b adjudicator and PSL are not attempted.
- **Why**: best decoder dev LEA -2.0 (P&P) / +0.3 (LitBank), test greedy 38.31 and beam 38.59 vs 39.45; cross-encoder AUC 0.723 vs GBDT 0.751; no bounded ambiguous band for an adjudicator (SAME reaches 90% precision on only 5-8% of mentions).
- **Status**: results retained in `collective_inference_ablation.json`, `scorer_comparison.json`.

### D82. Comparison discipline: one independent harness, one primary config, exposed and tuning splits labelled (2026-12-10, owner)
- **Decided**: every headline comparison comes from `scripts/eval/fair_compare.py` (protocol `FAIR_COMPARISON_PROTOCOL.md`), with three scope views, exact pairwise false-merge and split rates beside coverage, jackknife/permutation over independent units, Holm over secondary configs, and a risk-coverage view (`scripts/eval/risk_coverage.py`). Pre-protocol numbers stay in the record, labelled.
- **Why**: owner instruction that the comparison must not be biased; the B1-B12 audit found scope, proxy, resampling-unit and omitted-baseline biases that had inflated earlier EGIS claims.
- **Status**: R075 rerun reproduced 6,200 stored numbers to 0.1.

### D83. Human-gold epistemic and event targets are failed or owner-dependent, not claimed (2026-12-10)
- **Decided**: observer QA (CharToM 0.44 vs 0.85), event participants (MAVEN-Arg non-fiction 0.572 vs 0.90), wrong promotion (about 10% vs 2%) are recorded as failed gates; panel state continuity and the events/frames/scene-state oracles are owner_dependent for lack of human gold.
- **Why**: owner rule that gate failures are attributed and reported, and that unfinished work is never claimed complete. The 8B reader is the extraction ceiling (state layer is correct on structured input).
- **Status**: recorded in `REPLAN_TRACEABILITY.json`; no gate was relaxed.

### D84. Retire the BookNLP-era restrictions; the opponent is frontier LLMs under the 8 GB local runtime (2026-12-11, owner)
- **Decided**: retire non-negotiables 1 (no clustering: global and cluster-level coreference allowed), 4 (generic descriptors never enter the graph: unnamed and descriptor-only characters may become entities), 9 (precision over recall: optimise absolute F1 and downstream quality, report coverage) and the high-precision part of 7 (the review queue stays a reported metric, not a constraint). Kept: 2, 3, 5, 6, 8, 10, no tuning on test, no novel-specific rules, gold read-only, local-only runtime, no novel text to external providers without approval. Allowed now: our own trained models (fine-tuning, QLoRA, distillation, from scratch), ensembles and heavy test-time compute, all within 8 GB VRAM with no CPU offload. Frontier LLMs are measured opponents, never runtime components.
- **Why**: owner: the retired rules positioned the project against BookNLP-style systems, not correctness; the opponent is now high-parameter frontier LLMs, and the aim is to show good engineering with no restrictions can outdo them. The WP5 loss decomposition (`data/eval/replan/NARRATIVE_RND_PROGRESS.md`) found 3,194 + 3,914 lost gold person mentions in unnamed or descriptor chains, which rule 4 made unreachable.
- **Effect**: policy only. Pipeline defaults are unchanged (D80 stays); D84 permits experiments, it switches nothing on. Tests that assert rules 4 and 9 at construction (`packages/core/tests/test_state.py`, `packages/pipeline/tests/test_mentions.py`) are left as is until an experiment needs them changed.

### D85. Working direction after D84: comic pages first, narrow fine-tuned-reader bet, retire old paths in the same change (2026-12-12, owner; planned, not implemented)
- **Decided**: priority is colour multi-panel comic pages (webtoon exported from the same panels), then audio, then anime. The main bet is a QLoRA fine-tune of the 8B reader (then the director), distilled from ChatGPT-drafted references, dev RI ch1-20, frozen test RI ch21-35, plus the owner-verified subset. Also planned: a continuity guard (attribute timelines checked against `state_of`), shot planning that avoids renderer-impossible shots, and merging the research harness into the shipped CLI. On an architectural shift the old version is deleted in the same change. Frontier-drafted gold is `machine_candidate`, never truth.
- **Why**: blind RI ch1-3 gap 3.87 vs 2.47 vs 2.27 (`data/eval/adaptation_analysis/RI/SUMMARY.md`); prompt-level fixes failed (`data/eval/rnd2/RND2_PROGRESS.md`: T1, T2); CharToM 0.44 vs 0.45 passage-only shows no general-reasoning edge, so the claim is limited to specific tasks.
- **Effect**: none yet. No fine-tune, guard or merge exists in code; defaults unchanged. Bedrock paid calls stay paused pending owner approval.

### D86. Execution queue v2 supersedes D85's ordering: deterministic gates first, fine-tune conditional, probes pre-registered (2026-12-12 to 2026-12-13, owner-approved plan)
- **Decided**: after the adversarial review (`docs/research/ADVERSARIAL_PLAN_REVIEW_2026-12.md`) and the Codex red/blue round (`docs/research/RED_BLUE_PLAN_CODEX_2026-12.md`), `docs/research/EXECUTION_QUEUE_2026-12.md` is the operative plan. The fine-tuned reader is NOT the main bet: it runs last and only if the teacher-precision audit (Q0) passes (speaker >= 90%, appearance >= 70%). Order: lettering condensation (Q1), FLUX.2 klein probe (Q2), epoch age/outfit (Q3), invented-fact scoreboard (Q4), then the frontier-plus-harness arm, continuity guard, merge decision, fine-tune, audio. Visual preference gates need >= 30 pairs and two judges. Codex implementation uses the 6.1/6.2 series only, never astra. Probe amendment A1 (2026-12-13, made before any output was viewed): the Q2 swap rule measures the probe process's own swap (+256 MiB), not system-wide swap, because system swap moves with unrelated desktop apps; the probe id became Q2b and the run uses a no-swap cgroup scope.
- **Why**: RI speaker accuracy is already 81/84, the local defects are renderer, world, director and lettering, the machine-drafted gold has 5 human-verified rows against about 12.5k candidates (circular as a test), and single-judge 12-pair gates are noise. Two Q2 attempts aborted on laptop memory pressure before any image; the per-process rule keeps the intent (the probe must not rely on swap) without letting unrelated apps decide the gate.
- **Effect**: Q2b passed its gate provisionally (klein two-shot 4/8, establishing 6/8, single judge); `--condense-lettering`, `--epoch-traits` and the Q4/Q6 scorers exist, all default off or read-only; nothing in the production path changed. D85's "main bet" wording is superseded by this entry; no fine-tune, merge or continuity guard exists in code yet.

### D87. Visual direction and character design become the primary goal; queue reordered (2026-12-13, owner)
- **Decided**: the target is ChatGPT's character design and image direction, not its text fidelity (fidelity is kept as a separate guardrail, Q4). The plan is `docs/research/NEXT_GOALS_2026-12-13.md` (merged from `gpt-6.3-astra` medium and Opus plans): M0 separate design and direction scorecards with blind swapped pairs, then B1 design bible, B2 renderer decision (klein vs Z-Image under matched references), B3 page-first director, B4 acting and mood layer, B5 learned genre presets. Q0 and Q8 parked, Q5 dropped, Q1b aggregate-only. ChatGPT outputs stay evaluation-only until their terms are cleared.
- **Why**: owner finds ChatGPT's panels and character design excellent even when it invents plot; the blind 3.87 vs 2.47 gap mixes fidelity with design; klein's probe result was not a two-shot win over reference-free Z-Image (7/8).
- **Effect**: planning only; no code default changed. D85's fine-tune bet and D86's order are superseded where they conflict.

### D88. RI's look is v3 world + anchor, not trial style B (2026-12-22, owner)
- **Decided**: the v3 world + anchor look is RI's target; trial style B (`style_fine.txt`) is retired. The content
  gains made since v3 (distinct faces, staging, close-ups, face redraw) are kept. Restates D72.
- **Why**: owner, verbatim: "decent but the style for reverend insanity is better in v3 world + anchor. it is good progress nonetheless".
- **Effect**: the v3 text is passed per run with `--style-file`; the human-approved style table is not written. v3 put a
  light sentence in every prompt, so every drawn panel now gets one. The A/B result is not judged yet.

### D89. Final stretch: Reverend Insanity volume 1 as coloured manga, judged on chapters nobody hand-fed (2026-12-23 to 2026-12-24, owner; backfilled 2026-12-27)
- **Decided**: one novel (Reverend Insanity) and one product (web novel to manga/manhwa/comic), in colour, in "Look 1"
  (`adaptations/ch1/v11`, clean and bright), which replaces D88. The owner named missing world knowledge as the biggest gap. The goal is all 199 chapters of volume 1. Quality is judged on chapters that got no
  hand-written input. Chapters 34, 110, 141 and 185 are held out and never tuned on. Commits are for achievements only.
- **Why**: owner, verbatim: "it might take days but do it. learn from different chapters where we are lacking, we need to do
  it on the human level"; and on RI ch1 v16: "its pretty good but how much of it was assisted prompting".
- **Effect**: work moved to branch `sprint-ri` (`7e04d0a6`), not merged. D90 corrects how to read the v16 remark and D91
  widens the format. These decisions had been kept only in session notes, not in this log.

### D90. Our own past pictures are not a baseline; the bar is published manga and manhwa (2026-12-26, owner)
- **Decided**: no earlier picture or page, in any version series (`adaptations/ch1/v16` included), is a quality baseline, a
  starting point or proof that a method works. Owner praise is always relative to what came before. The old record is used only for tool facts and for finding
  ideas that were dropped.
- **Why**: owner, verbatim: "when i called smth pretty good, it was only comparitive ... the v16 was barely okayish for dev
  level" and "dont consider our long line of outputs at all, they are not even close to the real thing i am imagining".
- **Effect**: a plan that starts from "v16 was judged good" starts from a wrong premise, the 2026-12-26 Astra plan
  included. Planning only; no code change.

### D91. The product makes both page manga and vertical manhwa (2026-12-26, owner)
- **Decided**: both formats are end products and get equal weight in planning: manga read page by page, and manhwa read by
  scrolling. Widens D89.
- **Why**: owner, verbatim: "i want you to analyze both manhwa and mangas, because i intend to make both of those things in
  the end".
- **Effect**: planning only. The current picture script writes only the page format (`scripts/comic_pictures_run.py:351`
  on `sprint-ri` calls `export_adaptation(..., fmt="comic")`). Open: whether manga pages are black and white or coloured
  (D89 said coloured), and whether they read right to left.

### D92. Re-plan from reader studies and published comics before building more (2026-12-26, owner)
- **Decided**: this stretch is research and planning only. Ideas must come from studies and famous comics that were actually
  read. Nothing is implemented until the owner approves the revised plan.
- **Why**: owner, verbatim: "i need you to go through actual scientific studies and then come up with things...read through
  actual manhwas and mangas that are famous for their good way of hooking people in like a artistic marvel".
- **Effect**: findings are in EVOLUTION 4.213 onward. **Status**: the revised plan was approved on 2026-12-27 (D94).

### D93. The decisions and evolution logs are written while the work happens (2026-12-27, owner)
- **Decided**: a finding goes into EVOLUTION and a decision into this file when it happens, not at the end of a stretch.
- **Why**: owner, verbatim: "keep udating the decisions and evolution docs side by side as you are searching things and all".
  Neither file had an entry dated after 2026-12-22, although the scope changed on 12-23 and 12-24 (D89).
- **Effect**: D89 backfilled; EVOLUTION 4.213 onward written during the research, not after it.

### D94. Test the decisions and the drawing separately before any new full chapter (2026-12-27, proposed by Claude, approved by the owner)
- **Decided**: approved, owner 2026-12-27: "execute plan". Claude (Opus) plans and reviews, Sonnet writes all code (owner,
  same day). Two tests first. Test 1 keeps the drawing the same (rough grey sketches) and changes
  the decisions: text order, a quick local director, and the best plan (the professional's own choices where an official
  comic of the scene exists, otherwise written by Claude as a stand-in). Test 2 keeps the professional's decisions and lets
  our tool do the finished drawing three ways: words only; words and character pictures; layout guide, fixed background
  and character pictures together. The scenes come from three novels. After that: one story director shared by both
  formats, with separate page rules for manga and for vertical manhwa.
- **Why**: published openings pull through decisions (EVOLUTION 4.214); the current route has no step that decides (4.216);
  the earlier director left for side reasons (4.217); the 2026-12-26 plan would keep that gap until its fourth step (4.218);
  studios approve a rough plan before drawing, and our own 2026-11-16 test already blamed the step before the picture tool
  (4.219); the owner asked for ideas that hold in general, so one novel is not enough for a test.
- **Effect**: it changes the order in D89: reading the whole world waits until the
  director shows which facts it uses. Colour stays the first choice for both formats.
- **Status**: running. Six scenes, limits and pass marks were written down before any picture existed
  (`data/scratch/story_test/SPEC.md`, local only because it sits beside novel text). The text-order and best plans are written;
  the local director's first run is kept although it repeats one view per scene, and
  Test 2's third way was changed before any picture was drawn, and Claude picked its character and place pictures
  (Claude's decisions, EVOLUTION 4.222).

### D95. Four documents are kept current while working, and the PRD gets its own file (2026-12-27, owner; file choice by Claude)
- **Decided**: EVOLUTION, decisions, PRD and architecture are updated in the same step as the work. The PRD is now
  `docs/design/PRD.md`, one page; `community_roadmap.md` keeps the older milestones as history.
- **Why**: owner, verbatim: "maintain the evolution, decisions, PRD and architecture files constantly." The roadmap that served
  as PRD opened with a November handoff, and the architecture file still said the visual pipeline was not started.
- **Effect**: each implementation brief names which of the four it changes. Planned things are marked as planned.
- **Status**: in force.

### D96. Codex carries the D94 plan forward; Claude only plans and reviews (2026-12-27, owner)
- **Decided**: owner, verbatim: "we have a thorough plan left to be implemented, use codex to work on it, claude usage is about to end".
  Codex writes the code. The ordered steps and gates are in `docs/status/WORKING_STATE.md`, so any session can take the next one.
- **Why**: Claude usage is nearly used up, and the remaining steps were only written down in a Claude session.
- **Effect**: work that is useful whatever the two tests say starts now (unattended Test 2 run, picking page, five information-loss
  fixes, GitHub check). The director, page rules and look still wait for the owner's blind picks (Claude's decision, keeps D94's gate).
- **Status**: Step 1 merged into GitHub `master` after the Python check passed (EVOLUTION 4.224). The other jobs still await review. D96 supersedes D94's earlier assignment of implementation to Sonnet.

### D97. Each novel gets one editable style sheet, made by the program (2026-12-28, Claude's decision)
- **Decided**: look, period, dress and buildings live in one file per novel. The program makes it once from the whole novel; a person may edit it, and
  then it is never overwritten. With no profile and no file the run stops instead of drawing without a period. `--style-file` stays as an override.
- **Why**: no step worked out the period, so a new novel depended on a hand-written style file (EVOLUTION 4.228).
- **Rejected**: waiting for the two tests, as for the rest of the look. The missing period is a fault in today's route, whatever the tests say.
- **Effect**: a new novel can start with no hand input. The story director and the page rules still wait for the owner's blind picks.
- **Status**: built by Codex and reviewed, merged into `sprint-ri`. Not yet run with the real text model or drawn with.
