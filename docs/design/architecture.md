# EchoTales — Architecture

High-level design. For per-file detail see [`docs/design/details.md`](details.md); for the
original design decisions see [`docs/design/plans.md`](plans.md).

**Status (2026-12-27):** the graph core, voice and visual pipelines all exist. The comic route in use and the planned
story director are in section 8f. What the product must do is in [`PRD.md`](PRD.md).

---

## 1. The one-sentence version

EchoTales reads a volume of a web novel, builds a **bitemporal narrative
knowledge graph** while reading, and answers one query:

```
state_of(target, timeline, position, observer=READER)
  -> {aliases, attributes, relationships, persona, truth_status}
```

Voice selection, prosody, reference images and panel casting are all downstream
consumers of that query. The graph is the contribution; audio and visual are
the demonstration surface.

---

## 2. Why the obvious design fails

The target content is translated Chinese and Korean web fiction. Three
properties break tooling built for Western fiction:

**Names are unstable.** One character carries dozens of surface forms and the
set *shifts* over the story. Two mentions may share no characters yet denote
one person; two mentions may be character-identical yet denote different
people. Similarity-based clustering therefore fails in both directions, which
is why this system does incremental resolution with structured evidence
instead of clustering.

**Chapter number is not a time coordinate.** A single chapter may hold present
action, a dream replaying a third party's past, and past-life memory. Treating
`story_time = chapter_number` misattributes all of it.

**Identity is asserted, faked, and withdrawn.** A title transfers to a new
holder ("was true, then stopped"). An impostor is unmasked ("was never true").
These are different operations and collapsing them corrupts the graph.

---

## 3. Three axes of time

| Axis | Representation | Order | Answers |
|---|---|---|---|
| **Discourse** | `(chapter, offset)` | total, always known | "when did the reader learn this?" |
| **Story** | `(timeline_id, FuzzyInterval)` | *partial* | "when did this happen?" |
| **Knowledge** | `(observer_id, discourse_pos)` | per observer | "who knows this, and since when?" |

Story time is a partial order on purpose. `MAIN_TIMELINE`,
`PREVIOUS_LIFE_<char>`, `DREAM_<id>` and `MEMORY_<id>` coexist, and positions
across two timelines are **not comparable**. Comparing them would invent an
ordering the text never supplies, so cross-timeline facts are excluded rather
than ranked.

The multi-timeline shape above is modeled and unit-tested, but as of the
2026-09-24 validation pass no fact has ever been written to a non-`MAIN`
timeline on real data: across all 27 real-novel DBs, zero `Self`↔`Persona`
bindings are concurrent (bound to more than one self at once) and zero
bindings sit on a timeline other than `MAIN_TIMELINE`. `DREAM_<id>`,
`MEMORY_<id>` and the "concurrent personas" cases in Section 4's table
(clone, possession, sustained disguise) are exercised only by tests written
against synthetic fixtures.

### Fuzzy endpoints

Text almost never states when a binding *stopped*. Each endpoint is a bounded
pair (`from_lb/from_ub`, `to_lb/to_ub`), and containment returns three values:

- `CERTAIN` — holds under every consistent reading
- `PLAUSIBLE` — holds under some reading
- `EXCLUDED` — holds under none

An open interval is `(last_evidence, +inf)`. Confidence therefore **decays**
past the last sighting: a title attested once at chapter 20 is only PLAUSIBLY
held by the same person at chapter 400, because nothing in the text speaks to
the intervening 380 chapters. Re-attestation advances `last_evidence` and grows
the certain zone, so confidence tracks evidence rather than assumption.

Note the decay is justified by *absence of evidence over a long span*, not by
an assumption that titles in some genre usually transfer. Whether a given novel
transfers titles at all is a property of that novel.

---

## 4. Self vs persona

A flat entity table cannot express reincarnation, body-swap, clones, or
sustained disguise. The entity model splits:

- **`Self`** — a continuity of consciousness. Owns memory, relationships,
  roles, knowledge.
- **`Persona`** — a physical embodiment. Owns appearance, age, attire, voice
  timbre. **Generation binds here.**

`SelfPersonaBinding` connects them over a story-time interval. Every hard case
falls out of the cardinality:

| Case | Shape |
|---|---|
| Ordinary character | 1 self, 1 persona, open binding |
| Reincarnation | 1 self, 2 personas, sequential |
| Body swap | 2 selves, 2 personas, crossed at the swap |
| Clone / soul avatar | 1 self, **concurrent** personas |
| Possession | 2 selves contesting 1 persona |
| Sustained disguise | 1 self, concurrent personas, different audience scopes |
| Dream identity | 1 self, persona scoped to a dream timeline |

A direct consequence: the co-occurrence penalty applies **between personas,
never between selves**. Two simultaneous mentions is evidence of two distinct
bodies — which for a clone is not evidence of two distinct characters.

There is one further, narrower exception to that penalty, and it is worth
stating because it looks like a bug: an **identity-continuity assertion
suppresses it outright**. Transmigration necessarily narrates the old name
and the newly-acquired one in the same paragraph — that paragraph is where
the acquisition happens — so co-presence's premise ("simultaneously present,
doing different things") is exactly inverted there. See `Section 4.15` in HANDOFF
and `resolve/evidence.py::detect_identity_continuity`.

### Not every entity is a person

Phase 6 resolves every recurring *name* into an entity row, and names denote
places and objects as readily as people. Deleting the non-people was tried
and over-deleted real content — "the Gu Yue clan" and "the Spring Autumn
Cicada" are worth resolving. So `TargetKind` carries `LOCATION`,
`ORGANIZATION` and `ITEM` alongside `SELF`/`PERSONA`/`MOB_GROUP`, and
`kind.is_person` is the single check every consumer uses. A typed entity
still resolves, still accumulates aliases, still answers `state_of` — it
simply never gets a persona, a voice or a face.

Typing is **unanimous, not majority**: one founding mention NER called
"character" keeps the entity a person. A wrong `SELF` costs a visible,
correctable row in the cast list; a wrong `LOCATION` silently removes a real
character from voice *and* panel casting at once.

**`Persona` now has a runner** (`persona/build.py`, Phase 7). It mints one
persona per character entity, binds it open-ended from first sighting, and
writes a trait profile — demographics, register, Big Five — as `Attribute`
rows under `TargetKind.PERSONA`, which is where this section says appearance
and timbre belong. Voice casting and panel casting both read them through
the existing `get_attributes` accessor rather than a side table.

**The reincarnation row of that table is now real** (`persona/split.py`).
Phase 7 detects that a consciousness has changed bodies and mints one persona
per **body epoch**, bound over contiguous half-open story-time intervals, so
`persona_at(store, self_id, position)` answers "which body is this
consciousness in *here*" — and every consumer of persona data (appearance
extraction, reference sheets, panel prompts, `world/context.py`) asks that
question instead of assuming `:body1`.

Detection is lexical first and model-vetoed second: cue patterns read out of
the corpus propose candidates, and one narrow model call per candidate
decides whether the passage *is* the transition or merely refers back to one.
The distinction carries all the weight — Fang Yuan's rebirth is mentioned
again in eight later chapters, and a detector that cannot tell an event from
its echo gives him eight bodies. Measured on RI vol 1: one change, chapter 1,
which is the correct answer.

Boundaries are **sub-chapter**, because RI's transition happens partway
through chapter 1 and a chapter-granular boundary would put the 500-year-old
and the fifteen-year-old in the same epoch. Story positions are floats
precisely so this is expressible.

**Still open on the other rows.** Section 4.15's LOTM case (Zhou Mingrui acquiring
Klein Moretti) is *not* closed by this, and the reason is upstream: resolve
still produces two separate selves for those names, so there is no single
consciousness for two personas to hang off. That remains a `resolve/`
declaration-detector change. Body swap, clones and possession need
concurrent or crossed bindings, which the schema expresses and nothing yet
emits.

A separate, smaller gap the persona runner does *not* close: unattributed
dialogue needs a *distinct voice* far more often than it needs a *known
identity* (two unnamed guards trading lines is read wrong in one voice), but
minting a full `Self` for someone who may never be named again is the
flat-entity-table failure this section exists to avoid on the named side.
`speakers/runner.py::_assign_anonymous_slots` remains the answer there: a
locally-scoped id, never a `Self` row, assigned by turn-taking alternation.
Phase 8 consumes it directly, giving each slot a random bank voice of the
right gender (`voice/runner.py`).

---

## 5. Observers and the spoiler problem

Every fact records who learned it and when. A character observer sees only
facts explicitly recorded as known to them and **does not inherit the reader's
knowledge** — that inheritance is the spoiler bug the model exists to prevent.

The headline acceptance test is one query differing only in observer:

```
state_of(fang_yuan, observer=READER)   -> {Fang Yuan, Wu Yi Hai}
state_of(fang_yuan, observer=WU_CLAN)  -> {Wu Yi Hai}
```

`SYSTEM` is the omniscient oracle: it ignores knowledge time and sees `FALSE`
facts. It exists for evaluation and debugging, and is never used for
generation.

Observation density is bounded by how much of the text the mention layer
ever saw: EVOLUTION 4.80 measured only 3 reveals across 199 RI chapters
yielding 13 observations, because each reveal block held a single mention at
the time. The mention-sweep windowing fix (EVOLUTION 4.76, re-run and
confirmed on real data 2026-09-24 as 4.84) should visibly move that count —
more of each chapter now reaches the model — but the observer axis itself
was not re-measured in that pass; whether reveal/observation density
actually grew is still open.

### Retraction ≠ interval end

| | Meaning | Mechanism | Effect before the reveal |
|---|---|---|---|
| `close_interval` | was true, then stopped | move `to_lb`/`to_ub` | still true |
| `retract` | was **never** true | set `retracted_at` | **still believed** |

A claim retracted at chapter 200 is still returned for an observer standing at
chapter 150, because they did believe it then. Nothing is ever deleted; "what
did the reader believe at chapter 100" stays answerable forever.

---

## 6. Pipeline

Deterministic stages run over all chapters in one streaming pass. LLM-dependent
stages run in 30–50 chapter windows with the graph accumulating across them.

```
Phase 0  Ingestion        EPUB -> chapters -> classified blocks
Phase 1  Span classification    dialogue / action / description / inner monologue
Phase 2  Narrative segmentation detect dreams, flashbacks, time skips
Phase 3  Mention detection      NER -> gazetteer -> LLM sweep
Phase 4  Speaker attribution    4-tier escalation + delivery markers
Phase 5  Local anaphora         within one chapter, within one layer
Phase 6  Global resolution      retrieve -> evidence -> score -> gate   <- the heart
Phase 7  Personas + traits      one persona per self, bound; Big Five + demographics
Phase 8  Voice casting + TTS    bank buckets -> per-character voice -> synthesis
```

The event log and `state_of` are not a phase — they are written by every
phase that makes a decision, and replayable at any point. Prominence tiering
is computed in Phase 7, where the mention counts it depends on are final.

### Stage interfaces from detection to identity (D69)

Each stage hands the next a typed object, so a detector can be swapped without touching resolution:

```
mention detection   -> NameCandidate (surface, offsets, votes from each detector)      mentions/candidate.py
entity classification -> ClassifiedCandidate (person / place / group / generic ...)    mentions/ner_classify.py
alias typing        -> alias type per surface (name, title, relational deictic, ...)   mentions/alias_type.py
local coreference   -> within one chapter and layer
global resolution   -> retrieve -> evidence -> score -> gate: LINK / NEW / DEFER
persona             -> visual identity
```

Global resolution never reads raw NER labels or detector votes; it sees alias types and evidence only
(enforced by `test_import_direction`). Which detector ran is recorded in nullable provenance columns on `mention`.

**Volume-first.** The whole volume is processed before anything is generated.
That is what makes prominence tiering, complete title-transfer tracking and
correct reveal handling possible at all.

### Which devices exist is a property of the novel, not the genre

An easy and expensive mistake. Narrative devices do **not** distribute evenly
across a genre:

| Device | Actually scoped to |
|---|---|
| Dream realms | **one specific novel** in this corpus — not a cultivation-genre feature; most cultivation novels have no dream mechanic |
| Transferable titles | broadly cultivation-typical, but a given novel may never transfer one |
| Regression loops, system windows | Korean system fiction, not Chinese cultivation |
| Pathway / constellation epithets | single-source conventions |

So detectors are **opt-in per novel** (`segment.MarkerSet`), and the vocabulary
they key on is **induced from the text** rather than assumed from genre. A
detector hunting for a device the novel does not use produces only false
positives, and each one mints a spurious timeline that later facts get bound
to.

`MarkerSet.universal()` covers what any prose narrative has — flashbacks, time
skips, scene breaks. Everything else is enabled explicitly.

### Segmentation uses asymmetric thresholds

Boundary detection is **not** uniformly conservative. The two classes have
opposite cost profiles:

| Boundary class | Example cue | Threshold | Why |
|---|---|---|---|
| **Explicitly signalled** | fixed dream-entry formulae | **aggressive**, low threshold | A miss merges a dream persona into the main-timeline self, and that bad binding then *poisons the gazetteer* — every later mention exact-matches it and the pre-filter force-links |
| **Implicitly signalled** | unmarked flashback, tense shift | conservative, high confidence | A false positive costs one spurious timeline; a miss costs one temporal misattribution |

The earlier design applied conservative thresholds to both. That was wrong for
the explicit class. Where a novel *does* use an explicitly-signalled device,
the signalling is near-unambiguous, so a miss is far more expensive than a
false positive — but only for novels that opt into that detector at all.

### The compounding gazetteer

Phase 3 layer 2 is an Aho-Corasick automaton over confirmed aliases, rebuilt at
each window boundary. By chapter 50 it catches most name mentions with zero
error; by chapter 100 most decisions resolve by exact match. **The system gets
cheaper and more accurate as it reads**, and the curve of "decisions resolved
by exact match vs. chapter number" is a reportable result.

### Phase 6: pre-filters, then a small scorer

For each local mention group: retrieve top-10 candidates (BM25 over aliases +
context embeddings), apply **hard pre-filters**, score whatever survives, and
gate to `LINK` / `NEW` / `DEFER`.

**Hard pre-filters run before scoring** and are not features:

| Signal | Verdict | Why not a feature |
|---|---|---|
| `co_presence_violation` | **BLOCK** | Two mentions simultaneously present doing different things cannot be one persona. A near-certain negative; letting positives outvote it discards that certainty. |
| `temporal_validity == 0` | **BLOCK** | The binding is invalid here. A filter, not a vote. |
| `declaration_match` | **FORCE_LINK** | "His true name was X" is not evidence *for* a link — it *is* the link. |
| `gazetteer_exact_match` | **FORCE_LINK** | Exact match on a confirmed alias. |

Blockers are checked before force-links: a co-present pair that also matches a
declaration is far more likely to be a detector error than a real identity.

**This ordering was not a preference — it fixed a live blocker.** As a weighted
feature at 2.5, `gazetteer_exact_match` drove probability to 0.957 unaided.
Because every link grows an entity's alias set, each wrong link made the next
one easier: 2,753 mention groups collapsed to **7 entities** over 40 chapters.
Self-reinforcing error.

**Five scored features**, all dense enough that a fitted weight is defensible:
`surface_similarity`, `context_embedding_similarity`,
`speech_partner_compatibility`, `temporal_validity`,
`first_attested_soft_prior`.

`surface_similarity` is weighted *low* and floored at 0.80. Jaro-Winkler
between genuinely unrelated short romanised names runs 0.6–0.7 in this corpus
(measured: Klein/Leonard 0.676, Audrey/Alger 0.630), so below the floor it is
chance collision, not evidence.

**Be honest about what this is:** a hand-tuned rule system with a learned
tiebreaker on five dense features. Not a learned model. The rare, high-weight
signals are rules precisely because they would never have enough gold instances
to fit.

Deferred cases re-resolve later against accumulated evidence; the residual goes
to LLM adjudication.

### Contradiction detection — the gazetteer compounds errors too

The compounding property cuts both ways. A wrong `LINK` at chapter 30 adds a
bad surface form to an alias set, Aho-Corasick then exact-matches it forever,
and the pre-filter force-links on it every time. Nothing in the forward pass
can undo that.

So a **contradiction detector runs after every processing window**:

- Re-score every committed `LINK` against evidence accumulated since it was made
- Check specifically for: co-presence violations discovered later, new surface
  forms conflicting with the current binding, attribute contradictions
  (stated gender, contradictory ranks)
- If the re-score falls below the link threshold → emit a `split` event and
  move the case to the DEFER queue for adjudication

`split` and `retract` already exist in the event vocabulary. Until the detector
exists, **nothing emits them** — the log records only growth, never correction,
which makes the "retroactive correction rate" metric unreportable.

The gazetteer additionally requires three guards: word-boundary matching (so
"Wang" cannot match inside a longer word), a two-character minimum, and an
**ambiguity blocklist** for common words that double as names.

---

### Conformal prediction — Mondrian, and an admitted violation

The three-way gate is calibrated by conformal prediction so that "at most α of
automatic links are wrong" is a claim the procedure supports rather than a
hand-picked threshold.

**But standard conformal assumes exchangeability, and this system explicitly
violates it.** The gazetteer is designed to make decisions *easier* as the
volume progresses — that is the compounding contribution. A decision at chapter
180 is drawn from a different distribution than one at chapter 5. We cannot
claim both the compounding effect and exchangeability.

Two consequences, both load-bearing:

1. **Mondrian (class-conditional) conformal**, taxonomy = `alias_type`.
   Calibrate separately for `RIGID_NAME`, `TRANSFERABLE_TITLE`, `EPITHET`,
   `RELATIONAL_DEICTIC`. These classes have genuinely different error
   profiles — a transferable title is hard in ways a rigid name is not — and
   pooling them produces a coverage guarantee that holds on average while
   failing badly on the class the paper is about.
2. **Calibrate within-novel, never across novels.** Vocabulary and naming
   conventions differ enough between sources that cross-novel calibration
   imports the wrong error distribution.

The residual exchangeability violation is **stated as a limitation**, not
papered over.

### Lexicon confidence tiers

Induced vocabulary is admitted at three tiers rather than being filtered by a
support threshold:

| Tier | Support | Use |
|---|---|---|
| HIGH | ≥3 corroborating samples | full weight |
| MEDIUM | 2 samples | full weight |
| LOW | 1 sample | admitted, down-weighted |

Excluding single-sample entries was wrong: **a title that transfers exactly
once, late in the volume, is precisely the hard case the work is about.**
Filtering it out removes the phenomenon under study from the vocabulary that
would let the system detect it.

## 7. LLM escalation ladder

Seven stages want an LLM. Rather than one model everywhere, a router runs a
cheap local model for bulk work and escalates only low-confidence cases:

```
ECHOTALES_LLM_MODE = stub | local | api | hybrid
```

`stub` returns deterministic canned responses, so the entire pipeline is
testable in CI with **no GPU and no network**. Every call — tier, model,
escalation reason, tokens, latency — is logged to `llm_call`. That table is
evaluation data, not telemetry: "% routed to expensive inference vs. accuracy
gained" is a claimed contribution.

### The LLM budget is the binding design constraint

Measured on this hardware (RTX 4060 8 GB, `qwen2.5:7b` via ollama): **1.9 s per
call at steady state**. Batching gives no throughput win — five spans in one
call costs the same per span as five separate calls, because the bottleneck is
token generation, not request overhead.

Against a 600-chapter, 65,296-span corpus (RI 199 + LOTM 213 + ORV 188):

| Granularity | Calls | Local wall-clock |
|---|---:|---:|
| **per span** | 65,296 | **34.5 h — not viable** |
| per chapter | 600 | 19 min |
| per 40-chapter window | 15 | 29 s |
| deferred 5% of spans | 3,265 | 1.7 h |
| deferred 2% of spans | 1,306 | 0.7 h |

**Design rule, enforced for every remaining phase: no stage may call the LLM
once per span or once per mention at bulk.** An LLM stage must be one of

1. **per chapter** — one call covering the whole chapter (segmentation, the
   mention sweep, POV detection),
2. **per window** — one call per 30–50 chapters (wiki summary regeneration),
3. **per deferred case** — only what a deterministic pass could not settle.

This is not a workaround for slow hardware. It is the same conclusion the
escalation ladder was designed around, now with a number attached: the
deterministic passes are not an optimisation, they are what makes the system
run at all. An API tier changes the cost but not the shape — 65k calls is
expensive at any price.

**Amendment (2026-09-23): the mention sweep is per chapter *window*, and the
table above understates it by 3×.** Rule 1 used to be satisfied literally —
one call per chapter — because the detector sent only the chapter's first
6,000 characters and stopped. That made roughly half of every novel invisible
to the mention layer (RI 51.9% of text reaching the model; 199 of 199 chapters
over the cut), so `mentions/ner.py` now sends overlapping 6,000-character
windows covering the whole chapter. At a median 11,667-character chapter that
is 3 calls, not 1: the 600-chapter corpus costs ~1,800 calls and ~57 min local
rather than ~600 calls and 19 min. The rule's intent is intact — the
granularity is still O(chapter) and the forbidden per-span shape is 36×
further away — but the number in the table is the old one. See EVOLUTION 4.76.

**Re-run against real data, measured 2026-09-24 (EVOLUTION 4.84).** The fix
above landed 2026-09-23 but its effect on recall/resolution had not been run
end-to-end (the prior session's `ollama` daemon simply was not running, which
had been misdiagnosed as "unreachable from a sandboxed shell"). A full-volume
RI run took 47 min and 660 calls with 0 escalations — closer to the
estimate's shape than its exact numbers. The fix's dominant effect is on
*entities found*, not mention count: 82 → 261 entities (+218%), against a
predicted "mentions roughly double" that the same run refutes (+14.6%
mentions). CEAF-e recall rose 25.2% → 48.9% and identifiability 48.8% → 63.0%,
both confirmed against the predictions on file. Concretely, Bai Ning Bing's
chapter-1 mentions went from `[]` to `[6697, 6814, 8757]` — exactly the gold
offsets — moving her first appearance from chapter 108 to chapter 1.

**Correction (2026-09-25, EVOLUTION 4.88):** the 63.0% identifiability/speaker-
attribution figure above included 879 pronoun-recovery guesses mislabelled
`CONTEXTUAL_LLM`, a spot check found right 2 times in 15. With pronoun
recovery off (default since 4.88), the honest rate is **46.1%** (2,392/5,192),
essentially flat against the pre-fix 45.5%. CEAF-e recall (48.9%, now 67.4% on
the canonical run, `docs/results/CANONICAL_RUN.md`) is unaffected and stays confirmed.
Speaker attribution is not improved. See `docs/results/EXPERIMENT_RESULTS.md`
Section 8 and `docs/status/STATUS.md`.

**A bounded, evidence-grounded LLM investigator for uncertain resolver pairs
(`max_calls`-capped, verdict quotes its evidence spans) was considered,
patterned after a design in a sibling project, and not built**: there are no
labelled SCORE-region pairs on which to show it would help (every labelled
gold candidate is decided by a pre-filter before the scorer sees it — see
`docs/status/STATUS.md`'s Scorer row) — building it "to make a document true"
would be adding architecture without a measurement that justifies it. Full
review of what was and wasn't adopted from that sibling project's patterns is
archived at `docs/archive/STORYTRACE_TRANSFER.md`.

---

## 8. Caching and invalidation

Every derived artifact records the graph facts it consulted, hashed.
Invalidation is a set intersection, so a chapter-190 reveal invalidates the few
artifacts that depended on the affected entity rather than 190 chapters of
work.

| Tier | Contents | Invalidated by |
|---|---|---|
| `TEXT` | mentions, spans, embeddings | never (text-derived) |
| `GRAPH` | resolutions, `state_of` results | events intersecting the read set |
| `RENDER` | audio segments, panels | upstream state changes |

**Verified as a controlled experiment (EVOLUTION 4.85, `test_readset_
invalidation.py`).** A change to a cast character's attributes or bodies
changes `compute_render_cache_key`'s output; a change to an offstage
character does not. One real limitation this pinned rather than hid:
`plan_builder.state_digest` hashes persona ids and attributes but **not**
aliases, so a name-only reveal on an already-bound persona does not
invalidate a panel rendered before the reveal — current, intentional
behaviour, not yet a defect fix.

**A defect in "and attributes" was found and fixed (EVOLUTION 4.91, A7
cache-key ablation).** `state_of` on a Self returns only Self-targeted
attributes, while every appearance attribute in the corpus is
Persona-targeted, so a drawn character's hair-colour or attire change
reached neither the digest nor the prompt: the shipped key served 23/23
panels stale on each. `plan_builder.py` now hashes the drawn persona's
standing attributes into `state_digest` as well. Measured after the fix:
0 stale reuses (was 46 across conditions) but 274 unnecessary
regenerations over 218 panels, because the digest also reacts to an
undrawn concurrent body and a non-visual Self attribute — over-invalidation
in the other direction, not yet tightened. Aliases are still not in the key.

**Observer-conditioned generation now demonstrated on a real image engine**
(EVOLUTION 4.85, `docs/results/ABLATIONS.md`), not only in the
`state_of` query layer above: chapter 169, blocks 1-10, NoobAI XL on local
hardware, everything held constant but `--observer`. Reader: 5/5 panels
reference-conditioned, prompt names the character and depicts two people.
Non-witness: 0/5 conditioned, prompt says "a figure," one person, solo.
Cache keys and pixels differ on all 10/10 blocks.

---

## 8b. Two features with scoped definitions

### `audience_scope_compatibility` — explicit tags only, or null

Earlier this feature was defined as "computed by replaying events", which is
unbounded: the text rarely states who witnessed what, so replaying yields
almost nothing and the feature silently became a constant.

Scoped definition:

- If the mention's scene carries an **explicit region/faction tag** and the
  candidate entity has no appearances under that tag → **weak negative** signal.
- If either side lacks an explicit tag → the feature returns **null** and is
  excluded from that scoring instance.

Absence of evidence is not evidence of absence. A feature that silently defaults
to a middling constant on most instances adds noise to every decision while
appearing to contribute.

### Voice assignment — colour within archetype buckets, not globally

In a long cultivation novel the co-occurrence graph over principal characters is
close to complete: the main cast shares scenes constantly. The chromatic number
therefore exceeds any archetype-appropriate voice palette, and **global
collision-free assignment is not achievable.**

Revised approach:

- Graph colouring runs **within each archetype bucket**, not across the whole
  cast — a young female disciple and an elderly male patriarch never needed
  distinct colours anyway, because their timbres already differ.
- Residual collisions between **non-co-occurring minor characters in the same
  bucket** are accepted and **explicitly logged**.
- The system does **not** claim global collision-free voice assignment.

**Built** (`voice/casting.py`), with two decisions this section did not
previously settle:

- **Principals are coloured first.** When a bucket runs short of voices the
  reuse has to land somewhere; landing it on incidental characters puts it
  where a listener is least likely to be tracking identity by voice.
- **Age is relaxed before gender** when a bucket is short. A character
  sounding a decade off is forgiven far more readily than one sounding like
  the wrong person entirely. Gender is only dropped when the text never
  stated it, or the bank has no voice of that gender at any age.

The bank is **CSTR VCTK 0.92** (110 speakers, CC BY 4.0), chosen because
every speaker ships hand-recorded age/gender/accent metadata — buckets come
from stated facts rather than a classifier's guess about a voice. Two
limitations are structural to it and are reported rather than hidden:
the corpus skews young (genuine `elder` voices are scarce), and it carries
**no register metadata**, so register does not partition the bank at all —
it is carried into synthesis as a delivery parameter instead. Inventing a
register distinction the audio does not contain would be worse than not
having one.

### The reference clip carries the emotion, not the dial

Chatterbox clones the prosody of its prompt clip, so `exaggeration` scales
intensity around whatever that clip already sounds like — against VCTK read
speech there is no anger to scale, at any setting. `voice/bank.py::load_cremad`
loads 91 actors performing six emotions with published age and sex, and
`voice/delivery.py::EMOTION_FOR_POLARITY` picks the performance to prompt
with (HEIGHTENED → angry, COLD → disgust, HUSHED → fear). Selected with
`--bank-kind cremad`; VCTK stays the default and is unaffected, since a bank
without performances falls back to each speaker's single clip.

### Emotion, pacing and non-negotiable #10 at synthesis time

The TTS engine is **Chatterbox** (MIT), not XTTS-v2 as originally scoped:
XTTS ships under a non-commercial licence from a company that has since shut
down, and — more importantly here — exposes no emotion control. Chatterbox
has an explicit `exaggeration` dial plus `cfg_weight` for guidance. The two
move **together, in opposite directions**, because raising exaggeration also
speeds speech up and lowering `cfg_weight` is the documented compensation.

`voice/delivery.py` is where **non-negotiable #10 is enforced**, not merely
where it is described. A `FLAT` marker overrides both the scene's sentiment
*and* the speaker's Big Five baseline — those being precisely the two
signals that would otherwise argue for a dramatic read of a character the
prose has just called expressionless.

Pauses are inserted as **punctuation**, not as a parameter, because that is
the only lever this class of model reliably honours. Conservatively: prose
already contains the author's own pauses, and adding to them makes a reading
sound mannered.

## 8c. Panel-to-video assembly — reuse over generation

The visual pipeline (`render/`, HANDOFF Section 4.23) exists to turn `PanelCast`
(Section 4's persona/panel casting) into a finished, watchable chapter — but its
central constraint is the opposite of a normal generation pipeline: **the
goal is to generate as little as possible**, not as much as possible.

**A still panel per block, animated, is the default; a generated motion clip
is the accent.** The reel that this design is modelled on (a manhwa
adaptation cutting between its own panels and 2-3 short AI clips, reused
constantly, timed to narration) makes the reuse the entire reason the
technique is affordable — a fresh clip per cut is a fresh generation per
cut, with no budget to support it at novel scale. `render/motion.py`
therefore keys clips by a **small, fixed, generic tag vocabulary**
(`clash`/`wind`/`flame`/`impact` plus per-archetype idle loops), generates
each tag **at most once**, and every subsequent match reuses the cached
clip. This is the same escalation-ladder instinct as Section 7's LLM budget rule —
expensive generation gated behind a cheap, deterministic check — applied to
image/video cost instead of model-call cost.

**Deliberately reversing docs/design/plans.md Phase 10's original "no generative video"
call, in a scoped way.** That call existed to avoid identity drift: a
generated video of a character's face can drift from their established
likeness in a way a still cannot. The scoped exception here is that no clip
in the library is keyed to a character or a scene — every tag is a generic
action/mood beat, so there is no identity for a clip to drift *from*. The
broader "no identity drift" goal is unchanged; only its literal
implementation (client-side Ken Burns, zero generated video) is revised.

**Image duration is locked to speech, never estimated.** `render/timeline.py`
reads the actual WAV duration of every voice line already rendered for a
block (`voice/runner.py`'s manifest) and sums it into that block's on-screen
time. This mirrors Section 7's general principle that a downstream stage should
read a fact an upstream stage already established rather than re-derive or
guess it — here, "how long does this shot hold" is exactly as knowable as
"how long is this line," because the line has already been synthesised by
the time this stage runs.

**Same backend-naming discipline as every other stage in this pipeline**
(Section 9's `llm`/`voice` packages): `render/panels.py`, `render/motion.py` and
`render/compose.py` each name a capability (image generation, image-to-video,
video composition) behind a `Protocol`, never a vendor, with a
dependency-free stub standing in for local testing and CI.

## 8d. What a panel is allowed to claim

Three modules were added after measuring where irrelevant panels came from,
and each answers a different failure that prompt wording cannot:

- **`render/scene_refs.py`** — hand-collected images (`data/novels/RI/scene-references/`)
  matched to a panel by content, fed as IP-Adapter conditioning. A picture
  states a composition ("one figure against an army") that 77 CLIP tokens
  cannot, and a curated portrait outranks a generated reference sheet, which
  is itself diffusion output and inherits the drift it exists to prevent.
- **`render/factions.py`** — role words are qualified with the faction that
  owns them ("Gu Yue clan elders", not "elders"). One novel runs that word
  past four clans in a volume; unqualified, the same role cannot be drawn

## 8e. Short-Form 9:16 Video Reels Engine (`render/reels.py`) — REMOVED 2026-10-24

*`render/reels.py` was never wired into any render path and was deleted in the honesty pass (EVOLUTION 4.125). The text below is the retired design, kept as history; chapter videos are composed at 1080x1920 by `render/compose.py`.*

For short-form mobile delivery (TikTok, Instagram Reels, YouTube Shorts), visual pacing and framing follow specialized constraints:
- **9:16 Vertical Aspect Ratio Specs**: Frames and prompts are framed for vertical mobile viewports rather than traditional 16:9 landscape.
- **Dynamic Pacing Rules**: Beat duration is calculated dynamically (`derive_reel_pacing`) — high-action combat cuts fast (1.2s–2.0s), while inner monologues and reveals hold longer (2.5s–3.5s).
- **Genre Visual Presets**: Visual styles are assigned per novel theme (`DARK_FANTASY_ANIME`, `MANHWA_ACTION`, `MYSTIC_NOIR`, `EPIC_CULTIVATION`).
- **Kinetic Captioning & Motion Cues**: Centered bold captions and camera movement heuristics (`SLOW_ZOOM_IN`, `QUICK_PAN_RIGHT`, `DUTCH_ANGLE_SHAKE`) operate fully autonomously without requiring human supervision or live GPU generation during planning.
  consistently. Scoped per scene, which is also what makes a character
  moving between clans need no rule at all.
- **`world/lexicon.py`** — what this novel's *words* denote, derived from
  prose plus graph presence. `world/context.py` filters facts by position;
  this filters vocabulary by novel, so "demon" is known to name a man here
  before the image model reaches for a species.

**`render/relevance.py` is the measurement the visual path lacked.** It
scores a panel's prompt against the blocks it plays under, exempting crowd
cuts and hand-authored staging. Lexical and shallow on purpose: it cannot
judge composition, and it does catch a prompt describing a moment that is
not in these blocks — which was every relevance defect found by eye.

**Panels are chunked at four blocks each** (`render/panels.py`
`_MAX_BLOCKS_PER_PANEL`). The audio reads every block and the picture only
changes when a new panel starts, so this number *is* how long a viewer looks
at one image while the narration moves on.

## 8f. The comic route, today and planned (2026-12-27)

**Today**, on branch `sprint-ri` (not merged to master):

```
chapter text -> story contract (scenes, speakers, who is present; qwen3:8b)
             -> beats -> view per beat (code) -> one description per picture (qwen3:8b)
             -> Z-Image Turbo Q4 -> lettering (code) -> pages, strip, PDF
```

`storyboard/comic.py` cuts the text in order (`beats`) and code assigns the view (`_views`). **No step decides how to tell
the story**: what to skip, hold back, repeat or enlarge (EVOLUTION 4.216). One GPU job runs at a time: the language model is
unloaded before the picture model loads.

**Look and period** (D97): the read step makes one `style_sheet.json` in the novel's folder from the whole-novel world
profile: look, period, dress, buildings, objects. A person may edit it; it is never overwritten. `comic.compose` drops the period last. No sheet
and no profile: the run stops.

**Under test** (D94), as throwaway tools in `scripts/story_test/` and `scripts/draw_test/` on `sprint-ri`, not part of the product:
- a story director between the contract and the descriptions, asking the 8B model small choose-one questions: moments,
  the question left open, what to hold back, telling order, then pattern, size and pause per picture;
- one plan format for both layouts: pictures, letters and shapes shared; pauses for the strip, rows and cells for the page;
- three ways to draw a finished shot: words only; character pictures (klein 4B); Z-Image with a layout guide, then klein with
  character pictures and the fixed background (the Z-Image worker cannot take a guide and a background together).

**Planned if the tests pass**, not built: the director as a stage of its own with whole-volume knowledge, a separate check for
spoilers and invented events, separate rules for page and strip, and per series a picture sheet for each person, a fixed
background for each place and an editable style sheet.

---

## 9. Package boundaries

```
packages/core/       models, store, state_of()   <- imports nothing from pipeline
packages/pipeline/   ingest, resolve, eval, and webview_server.py (the orchestration/
                     correction HTTP API -- job queue, upload, render preview/generate,
                     output library; no separate `apps/api` package exists)
tools/               annotation CLI, replay debugger
```

`core` importing `pipeline` is a CI failure, not a style preference:
"generation pipelines do not need to understand the novel" is a claim the paper
makes, and the dependency graph is what keeps it honest.

The GitHub Python job runs the core and pipeline suites and checks package import direction.
The runner installs the locked CPU dependencies for parsing and matting, plus a pinned English
parser wheel. Tests with mocked production loaders exercise model admission using temporary
inventories.

Storage is plain SQLite. The workload is temporal range filters over
well-indexed tables — graph traversal is not the bottleneck.

---

## 10. Data handling

Source novels are **not committed**. `data/gold/` stores character offsets and
short evidence snippets rather than chapter text, following the CoNLL/OntoNotes
convention, so annotations can be shared with collaborators without
redistributing the novels.

Annotations carry `provenance` (`MACHINE` / `HUMAN_VERIFIED`) and `confidence`.
The generated dataset is **silver**; reported metrics must cite the
`HUMAN_VERIFIED` subset, because scoring the resolver against its own output
measures self-consistency rather than accuracy.

---

## 11. Non-negotiables

1. ~~No clustering — incremental resolution with evidence accumulation~~ **RETIRED by D84 (2026-12-11):** global and cluster-level coreference is allowed.
2. Chapter ≠ time — three-axis temporal model
3. Self ≠ persona
4. ~~Generic descriptors never enter the graph~~ **RETIRED by D84:** unnamed and descriptor-only characters may become entities.
5. Retraction ≠ interval end
6. Volume-first processing
7. **High-precision automation with a bounded, measurable review queue.** *(D84 retires the high-precision constraint; the review queue stays a reported metric, not a constraint.)* The
   escalation rate — the share of decisions routed to human review — is a
   *reported metric*, not a failure mode. (This replaces the earlier "full
   automation, no human in the loop" framing, which contradicted the correction
   interface, the DEFER queue, active learning from correction behaviour, and
   the translator-handoff confirmation step — all of which are in the
   architecture. The bounded-queue claim is both truer and stronger.)
8. The gazetteer compounds
9. ~~Precision over recall in local resolution~~ **RETIRED by D84:** optimise absolute F1 and downstream quality, and report coverage.
10. Delivery markers override scene sentiment

D84 (2026-12-11) kept 2, 3, 5, 6, 8, 10 plus no tuning on test, no novel-specific rules, read-only gold, local-only runtime and no novel text to external providers without approval. The opponent is now frontier LLMs, measured but never used at runtime; the budget is the 8 GB local runtime.
