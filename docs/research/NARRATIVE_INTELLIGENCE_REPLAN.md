# EchoTales: A Full Replan for Genre-General Narrative Intelligence

## Research scope, source coverage, and what I actually verified

I verified direct access to all three attached EPUBs and parsed their chapter text rather than relying on filenames, summaries, web copies, or memory. The corpus actually contains **1,264 contiguous chapters and about 2.76 million words**: *Reverend Insanity* chapters 1–500, *Omniscient Reader’s Viewpoint* chapters 1–551, and *Lord of Mysteries, Volume 1: Clown* chapters 1–213. No chapter number is missing inside those ranges. I processed every chapter in staged passes: structural extraction; chapter-level feature scanning; cumulative tracking of identity, time, belief, document/meta-narrative, embodiment, relational, object, uncertainty, dialogue and causal cues; then denser inspection of high-information chapters and cross-chapter dependency chains. I did **not** manually perform a human-style sentence-by-sentence close reading of all 2.76 million words, and I will not pretend that I did. What I can truthfully say is that every chapter was machine-ingested and included in the cumulative analysis, while the detailed semantic inspection concentrated on passages where the full-corpus scans exposed the kinds of phenomena EchoTales must model.

That full-corpus pass immediately destroys one possible direction: we should **not** build an RI-specific “rebirth KG.” The difficult structures recur across all three novels, but with radically different surface forms. RI expresses them through rebirth, inheritance, Gu, historical deception and changing titles; ORV through a novel becoming reality, regression turns, scenarios, constellations, avatars, world-lines, authors/readers/characters crossing ontological boundaries and extreme viewpoint manipulation; LotM through transmigration, assumed identity, Tarot Club pseudonyms, dreams, divination, diaries, secret organisations, occult rules, Sealed Artifacts and partial or deceptive knowledge. The reusable abstraction is therefore not “xianxia logic”; it is **evidence under changing narrative interpretation**.

I also inspected the current public EchoTales repository rather than relying only on the earlier `a4c08aa0` report. The repository currently describes a bitemporal narrative graph centred on `state_of(target, timeline, position, observer=READER)`, with separate discourse/story/knowledge time, `Self` versus `Persona`, append-only resolution events, non-destructive fact closure/retraction, evidence-scored identity resolution and a pipeline/core separation rule. Those are unusually valuable foundations and should be preserved rather than replaced. citeturn332921view0turn695126view1turn960828view0turn960828view1 The current coreference progress record confirms the numbers you reported: the P&P split was historically exposed, BookNLP remains materially ahead on the frozen test, the discourse linker is opt-in, nominal resolution remains weak, and RI gold evaluation/recalibration is intentionally blocked below 150 confirmed mentions per split. citeturn695126view0

The current repository also has more machinery than the earlier architectural discussion implied: `NarrativeSegment`, explicit timelines, narrative layers, `Self`/`Persona`, office occupancy, cannot-link constraints, deferred candidates, an Alias Firewall, append-only mutation history, time-indexed dossiers and provenance-aware extraction already exist. citeturn960828view0turn960828view1turn960828view2turn960828view3 That matters because the best path is **not another ground-up rewrite**.

Your separate panel-problems document shows why this matters downstream: even when text-side scene facts look good, the visual system still fails on staging, background faces, group formation, identity consistency, costume/injury continuity, location consistency, hallucinated visual additions, acting, automatic panel choice and image-side verification. fileciteturn0file0L1-L20 The resulting architecture therefore has to optimise not just coreference F1, but **the reliability of the state that actually reaches casting, storyboard, image, voice and motion generation**.

### What all three novels collectively demand

The corpus-wide feature scan was deliberately coarse, but its distribution is useful because it demonstrates that the hard cases are not isolated curiosities. Identity/alias language appears in roughly 30% of RI chapters, 26% of ORV chapters and 34% of LotM chapters. Timeline/memory vocabulary appears in roughly 74%, 90% and 92% respectively. Mental-state/epistemic language occurs in essentially every novel; relational nominals are pervasive; dialogue occurs in nearly every chapter. ORV is especially extreme: every chapter contains document/story/meta-related signals under the scan because the work itself continuously entangles reader, text, scenario, character and story-world.

Those lexical counts are **not accuracy measurements** and should never become paper claims. They are a corpus-wide triage mechanism showing which semantic phenomena deserve targeted evaluation.

The important result from the staged reading is that a genre-general system needs to distinguish at least the following primitives:

**observation**, **claim**, **event**, **entity**, **embodiment**, **designation**, **belief**, **intention**, **narrative frame**, **timeline/world-line**, **rule**, **hypothesis**, **evidence dependency**, and **state transition**.

That is more fundamental than deciding whether a noun phrase belongs in a coreference cluster.

## What the novels expose that the present pipeline still cannot robustly represent

The strongest conclusion from comparing all three books is that EchoTales currently conflates three problems that must be separated:

1. *What did the text say?*
2. *What interpretation is currently best supported?*
3. *What should downstream generation act as though is true at this exact narrative position?*

The repository already partially separates these through facts, truth status, certainty, timelines and observer state, but extraction and identity resolution still promote too much information too early.

### Identity is a graph of continuities, not an equivalence class

RI gives the obvious examples: Fang Yuan before and after rebirth; personas across body epochs; unknown people later identified; titles changing holder; historical characters persisting through wills or transformed states. ORV pushes this much further. The same narrative “person” can participate in different regression turns/world-lines, incarnations, avatars and reconstructed versions while information crosses between those contexts asymmetrically. LotM gives a simpler but extremely important counterexample: Zhou Mingrui becoming Klein Moretti is neither ordinary alias resolution nor merely “one character has two names.” The repository itself admits this upstream gap: its persona mechanism can express a consciousness changing embodiment, but the resolver still creates separate selves for Zhou Mingrui and Klein rather than recognising the continuity event. citeturn695126view1

The generic solution is not `same_entity(A,B)`. It is typed continuity:

```text
CONTINUITY_OF_SELF
OCCUPIES_PERSONA
ASSUMES_DESIGNATION
IMPERSONATES
SPLITS_INTO
COPIES_MEMORY_FROM
INHERITS_STATE_FROM
REGRESSES_FROM
RECONSTRUCTED_FROM
CONTROLLED_BY
POSSESSED_BY
REPRESENTS
```

Only `CONTINUITY_OF_SELF` is close to identity, and even that may be timeline-scoped.

This is also why I would **not** use unrestricted clustering as the canonical representation. Modern coreference models can still be proposal generators, but the graph should encode finer relations.

### An alias is not one thing

Across the corpus, “another name” can mean at least:

- orthographic variant,
- translation variant,
- nickname,
- kinship description,
- current office,
- inherited title,
- secret identity,
- false identity,
- performance persona,
- account/handle,
- body name,
- ritual name,
- group membership label,
- anonymous slot,
- temporary descriptive reference.

LotM’s Tarot Club makes this stark: a pseudonymous role such as *The Fool* carries different epistemic consequences from an ordinary alternate name. ORV repeatedly makes labels ontologically meaningful—reader, protagonist, constellation, incarnation, sponsor, scenario participant—and the relationship between designation and actual self changes over time. RI repeatedly transfers titles and clan-associated references.

So the existing `AliasBinding` idea should become a more general **DesignationBinding** with:

```python
DesignationBinding(
    surface,
    target_id,
    designation_type,
    valid_story_interval,
    valid_discourse_interval,
    audience_scope,
    asserted_by,
    evidence_ids,
    status,
)
```

`alias` then becomes one designation subtype instead of the primitive.

### Events must exist before identity is settled

This is the biggest architectural change I recommend.

Imagine a passage saying an unnamed masked figure gives an object to an elder. The current temptation is:

```text
resolve person
→ attach GIVE event to resolved person
```

The safer direction is:

```text
mention M1
→ participates_as(agent) in Event E17
→ resolution hypothesis M1 = Entity X
```

If that hypothesis later changes, **the event survives unchanged**.

This is supported by existing research. Joint entity-event coreference work has shown that event mentions benefit from entity predicate-argument information and vice versa. citeturn517538search5 EventRAG later demonstrated the utility of explicit event structures for temporal/logical retrieval. citeturn481017search3 The newer E²RAG work is even closer to EchoTales’ problem: it explicitly argues that ordinary entity-centred KG-RAG collapses evolving entity context and uses separate entity/event structures to preserve temporal-causal information. citeturn430302search7 EventSocraticKG independently arrives at a similar construction-time trade-off for long books: premature entity merging erases temporal context, while never merging fragments the character; its event/entity bipartite structure is therefore highly relevant prior art. citeturn430302search8

This means the earlier NEHG proposal was pointed in the right direction, but it was too eager to create a separate “hypothesis graph” architecture. EchoTales already has an append-only store and versioned facts. We can get most of the benefit more cheaply by adding **mention-bound observations and events plus a hypothesis overlay**, rather than replacing the whole data model.

### “Truth” must be a layered object

RI’s Flower Wine Monk history is the cleanest example: official history, discovered evidence, secret records and character hypotheses can disagree. LotM repeatedly does the same through diaries, secret organisations, incomplete occult knowledge, divination and characters intentionally withholding information. ORV is the hardest: what appears to be fictional source text can be predictive, incomplete, altered, replayed, reauthored or made part of the world’s causality.

A triple such as:

```text
(A, betrayed, B)
```

is inadequate.

EchoTales needs:

```python
Claim(
    proposition=P,
    source=S,
    asserted_at=discourse_pos,
    applies_to=story_context,
    observer_scope=...,
    modality=ASSERTED | BELIEVED | SUSPECTED | REMEMBERED |
             PREDICTED | COUNTERFACTUAL | FICTION_IN_FRAME,
    evidence_ids=[...],
    truth_status=SUPPORTED | REFUTED | UNRESOLVED,
)
```

Crucially, **refuting a claim must not delete the fact that someone believed it**. Your existing append-only/retraction design already moves in this direction. citeturn960828view1 The research literature strongly supports uncertainty being represented throughout KG construction rather than added as a last-stage confidence field. citeturn481017search0

### Narrative frame is as important as timeline

The current `NarrativeSegment` already records `timeline_id`, segment type, narrative layer and canonicity. citeturn960828view0 What the corpus shows is that segmentation should be promoted from a mostly temporal aid to a first-class interpretive structure.

Frames need to distinguish:

```text
PRIMARY_SCENE
DIALOGUE
INNER_THOUGHT
MEMORY
DREAM
VISION
DIVINATION
DOCUMENT
LETTER
DIARY
RECORDED_IMAGE
LEGEND
STORY_WITHIN_STORY
PREDICTION
HYPOTHETICAL
COUNTERFACTUAL
SYSTEM_MESSAGE
META_NARRATION
ALTERNATE_WORLD
```

RI forces memory/history/legend distinctions. LotM forces dream/divination/diary/document distinctions. ORV forces nested fiction and meta-narrative distinctions to a degree that neither of the other books does.

A statement in a diary is **a document claim**, not necessarily world truth. A divination is **an information event** with reliability and interpretation conditions. A dream can be ordinary dream, memory intrusion or externally induced information. A line quoted from a fictional novel can describe a different world-line.

This is one of the most dangerous places for an LLM-only extractor because fluent models tend to normalise these different modalities into declarative facts.

### Knowledge must be access-controlled

The `observer` argument in `state_of()` should become one of EchoTales’ strongest differentiators.

LotM and RI depend on secrets. ORV depends on who has read what portion of which text and who understands which world-line. Generation needs this too: if a panel visually reveals a hidden face, true name or object property before the reader knows it, the system has created a spoiler even if every extracted fact is “correct.”

So every knowledge-bearing observation should support:

```text
known_by
believed_by
suspected_by
intended_by
communicated_to
withheld_from
learned_at
forgotten_at
```

The recent CharToM-QA work is relevant because it shows that character mental-state reasoning depends strongly on broad narrative context rather than isolated passages. citeturn593421search0 NarraBench likewise identifies perspective and revelation as areas poorly represented by existing narrative benchmarks. citeturn593421search6

EchoTales should make these measurable rather than treating them as decorative metadata.

### World rules need provenance and scope, not a “magic system parser”

All three books contain rule systems, but of radically different kinds.

RI: Gu ranks, aperture constraints, refinement rules, inheritances.

LotM: pathways, sequences, potion digestion, ritual/divination constraints, Sealed Artifact side effects.

ORV: scenario rules, probability/plausibility constraints, coins, skills, attributes, constellation sponsorship and rule changes.

The generic representation is:

```python
Rule(
    antecedent_pattern,
    consequent_pattern,
    scope,
    validity_interval,
    source_claim,
    exceptions=[],
    confidence,
)
```

Rules must be **evidence-backed and defeasible**. A character’s explanation of a mechanism can be wrong. A scenario rule can change. A power description can have omitted conditions.

Do not build a symbolic engine that assumes every narrated rule is universal.

### Type versus instance is unavoidable

The current `TargetKind.ITEM` is too coarse for long-form fantasy and SF.

RI distinguishes a Gu *kind* from a particular Gu instance.

LotM distinguishes pathway, sequence, potion formula, potion, characteristic, Sealed Artifact and individual occult item.

ORV distinguishes skill type from acquired skill instance/state, constellation from incarnation, scenario type from scenario occurrence, story/fable from its manifestations.

The same issue exists outside fantasy: car model versus specific car, military rank versus officer, organisation versus branch, role versus holder, song versus recording, weapon type versus weapon.

Add:

```text
EntityType
EntityInstance
INSTANCE_OF
DERIVED_FROM
OWNED_BY
POSSESSED_BY
CONTROLLED_BY
LOCATED_AT
USED_IN
CREATED_BY
DESTROYED_AT
```

and never infer same-instance merely from same surface form.

## What mature research now tells us—and where EchoTales can actually surpass it

The current research landscape has moved significantly since the older BookNLP/LitBank framing.

BookNLP remains a strong literary pipeline and explicitly takes a conservative approach to full coreference because unrestricted common-noun/name linking produces harmful conflation. citeturn517538search6turn517538search7 Its software is MIT-licensed. citeturn953370search7

Maverick showed in ACL 2024 that a carefully designed discriminative system around 500M parameters could outperform far larger autoregressive coreference systems while being dramatically cheaper; its repository also supports predefined mentions and speaker metadata. citeturn517538search0turn517538search1 However, the released Maverick code/data licence is non-commercial CC BY-NC-SA 4.0, so EchoTales must be careful about treating it as a production dependency. citeturn517538search1turn953370search2

BOOKCOREF in 2025 attacks the exact weakness of short-document evaluation by evaluating book-scale coreference. citeturn430302search6 GOLEMcoref in 2026 adds 827K tokens of multilingual fiction across seven languages and full stories, which is directly relevant to future translated-novel robustness. citeturn430302search0 The 2025 full-length French-novel work likewise emphasises that long reference chains expose behaviour that short snippets do not. citeturn430302search3

Most importantly, 2026 work has moved beyond “one coref F1.” Explicit-semantic evaluation exposes cluster errors hidden by aggregate scores, while ImCoref-CeS uses an LLM checker/splitter to repair candidate mentions and split erroneous clusters after a lightweight coreference pass. citeturn430302search1turn430302search2 That second result is especially important for EchoTales: it supports the idea that **repairing an existing strong proposal system may be more productive than trying to out-coreference every mature resolver from scratch**.

For KG reasoning, collective entity resolution already has strong precedent: Pujara et al. use a hinge-loss Markov random field to make related entity-resolution decisions jointly while supporting the creation of a new entity. citeturn481017search1 The key lesson is not “use PSL because it is fancy”; it is that relational evidence can be used globally while preserving a new-entity option.

FactTrack is another unusually close precedent. It decomposes narrative events into atomic facts, assigns time-aware validity intervals, checks contradictions and updates world state, and reported that a structured 7B approach could rival or outperform a less structured larger-model baseline on its story-outline contradiction task. citeturn593421search4 EchoTales already has a richer temporal model than FactTrack, so this is an area where it can plausibly contribute something beyond existing work.

The best research target is therefore **not**:

> “EGIS beats BookNLP at generic coreference.”

That remains a useful benchmark gate, but current evidence does not support it.

The stronger target is:

> **“A narrative-state system that combines strong proposal models with provenance-aware, temporal, epistemic and event-conditioned inference produces more reliable book-scale state and downstream adaptation than coreference-first pipelines.”**

That claim is both more ambitious and more aligned with what EchoTales actually needs.

### What “better than mature projects” should mean

You should aim to win on **a vector of capabilities**, not one cherry-picked dataset:

| Capability | Required target |
|---|---:|
| Conventional literary coref | Within 3 LEA/CoNLL points of strongest feasible local baseline, or better |
| False-merge risk at matched internal coverage | ≥25% reduction |
| Book-scale candidate recall | ≥97% for named entities, ≥93% overall mentions |
| Identity revelation repair | ≥90% affected dependent facts correctly repaired |
| Temporal-state QA | Beat unstructured RAG and flat-KG baselines by statistically significant margin |
| Observer-specific knowledge QA | ≥85% on human gold challenge set |
| Spoiler leakage | <1% high-severity leaks on human-reviewed adaptation cases |
| Event participant accuracy | ≥90% on selected gold events |
| State continuity into panels | ≥90% costume/injury/time/location correctness on human-scored sentinels |
| Wrong canonical fact promotion | <2% on high-confidence promoted facts |
| Human-review queue | Bounded and explicitly reported |
| Runtime | Fits 8 GB VRAM / 16 GB RAM with no CPU offload for GPU models |

Those are **goals**, not promises. If an experiment fails them, reject it.

## The new architecture I recommend

I would stop calling the next version NHG or NEHG. Those labels encourage another grand rewrite.

The architectural principle should instead be:

> **Evidence first; interpretation second; canonical state last.**

Keep SQLite, keep append-only history, keep `state_of`, keep `Self`/`Persona`, keep core/pipeline separation.

Add three tightly scoped mechanisms.

### Observation ledger

Every extractor writes observations that are independent of identity commitment.

```python
Observation(
    id,
    source_span_id,
    frame_id,
    predicate,
    arguments=[
        Arg(role="agent", mention_id="m17"),
        Arg(role="object", mention_id="m18"),
    ],
    modality,
    extractor,
    confidence,
    evidence_hash,
)
```

This ledger is immutable except for extractor-version supersession.

An event participant initially refers to a **mention**, not a canonical entity.

### Resolution hypotheses

Identity/event/frame interpretations live in a revisable table.

```python
Hypothesis(
    id,
    kind="MENTION_ENTITY",
    subject_id="m17",
    candidate_id="self_42",
    score=0.73,
    status="ACTIVE",
    support=[evidence_ids...],
    contradict=[evidence_ids...],
    dependency_ids=[...],
)
```

Maintain top-*k* only; `k=3` is probably sufficient for most cases.

No unlimited Bayesian universe.

### Canonical projection

Only hypotheses satisfying promotion gates become canonical bindings/facts visible to `state_of`.

A projection records exactly which hypotheses and evidence justified it.

If a hypothesis changes, dependency traversal identifies affected canonical rows.

That gives you truth maintenance without requiring a separate graph database or a giant probabilistic model.

### The core inference objective

For one connected uncertainty component \(C\):

\[
\hat{z}
=
\arg\max_z
\left[
\sum_i L_i(z_i)
+
\lambda_e\sum_j E_j(z)
+
\lambda_r\sum_k R_k(z)
+
\lambda_t\sum_l T_l(z)
+
\lambda_d\sum_q D_q(z)
-
\lambda_c\sum_p C_p(z)
\right]
\]

where:

- \(L\): learned local mention/candidate score;
- \(E\): event-role compatibility;
- \(R\): relationship/designation compatibility;
- \(T\): temporal/frame compatibility;
- \(D\): independent-source support;
- \(C\): contradiction / cannot-link penalties.

Do **not** hand-tune fifteen weights.

Use a tiny development gold set and fit a calibrated logistic or pairwise ranking model first. If relational factors add measurable value, move to a factor graph/PSL-like formulation. If they do not, stop there.

### The learned scorer should replace most heuristic bonuses

Input packet:

```text
MENTION
surface, sentence, paragraph, speaker

CANDIDATE
canonical labels
recent designations
last 3 events
current persona
relationships
known location

FRAME
timeline
narrative layer
observer
dialogue participants

INDEPENDENT PROPOSALS
BookNLP
Maverick/xCore if licence-compatible for research
EGIS prior

CONSTRAINTS
cannot-link
co-present bodies
office occupancy
timeline incompatibility

OUTPUT
same / different / unresolved
calibrated confidence
evidence references
```

Prototype three scorers:

1. logistic/GBDT over structured features;
2. 100–300M cross-encoder;
3. local ≤8B LLM adjudicator only on ambiguous high-impact cases.

The cross-encoder should beat the hand-tuned score before the LLM path is allowed into production.

### Candidate retrieval must be evaluated separately

Retrieve candidates from:

```text
surface/name channel
designation channel
recent discourse channel
event-neighbour channel
relationship channel
timeline/persona channel
semantic description channel
external coref proposal channel
```

Measure candidate recall at K={1,3,5,10}.

If the correct identity is absent from the candidate set, no scorer can recover it.

This distinction was missing from too many of our earlier iterations.

### Repair by dependency, not by rerunning the novel

On a revelation:

```python
def apply_revelation(ev):
    affected = dependency_index.descendants(ev.hypothesis_ids)
    component = build_uncertainty_component(affected)
    alternatives = generate_repairs(component)
    scored = score_repairs(alternatives)
    winner = choose_or_defer(scored)

    if winner.confidence >= promotion_gate:
        append_resolution_events(winner)
        invalidate_projected_state(affected)
        reproject_only(affected)
    else:
        enqueue_review(component)
```

This should handle:

- identity revelation,
- false identity,
- changed title holder,
- contradicted historical claim,
- changed event interpretation,
- frame reassignment.

It should *not* silently rewrite earlier observer beliefs.

### Frame assignment should precede fact projection

The ordering becomes:

```text
EPUB
 ↓
blocks/spans
 ↓
frame segmentation
 ↓
mentions + quotes + raw event/claim observations
 ↓
proposal models
 ↓
candidate retrieval
 ↓
local scorer
 ↓
collective component inference
 ↓
promotion / defer
 ↓
canonical state projection
 ↓
state_of(...)
 ↓
storyboard / voice / image
```

That is the replan.

Not:

```text
resolve every entity → extract everything else
```

## Experiment programme, migration, and acceptance gates

The project has suffered from too many architectural ideas being built before a decisive experiment. This time every change gets an explicit falsification test.

### First gate: prove where the remaining loss is

Before adding new graph machinery, run oracle substitutions on development data:

```text
gold mentions
gold speaker
gold addressee
gold candidate set
gold mention→entity
gold events
gold frames
```

Measure the downstream effect separately.

If gold candidate retrieval raises LEA by 12 points but gold speaker raises it by 1, candidate retrieval wins priority.

If perfect coreference barely improves scene-state accuracy, coref is not the adaptation bottleneck.

This should be completed **before** further scorer engineering.

### Second gate: strong-proposal integration

Benchmark:

```text
EGIS
BookNLP
Maverick
xCore / BOOKCOREF-compatible system where feasible
BookNLP → EchoTales checker
Maverick → EchoTales checker
proposal union → EchoTales scorer
```

BOOKCOREF and xCore are particularly relevant because book-scale context is now an explicit research problem rather than a niche EchoTales concern. citeturn430302search6turn953370search23

Acceptance:

- candidate recall increases;
- false merges do not increase at the selected operating point;
- improvement survives at least two out-of-domain fiction sets;
- no novel-specific lexical rules.

### Third gate: mention-bound event extraction

Build event observations for only:

```text
movement
transfer
communication
combat/contact
possession/ownership
transformation
death/life-state
role/office change
information acquisition
```

Do not attempt universal event semantics yet.

Measure participant accuracy with unresolved mentions allowed.

Accept if:

- event extraction works without prior canonical identity;
- later identity corrections require no event re-extraction;
- event features measurably improve candidate ranking.

### Fourth gate: collective inference

Start with connected components of at most ~20 uncertain mentions/entities/events.

Compare:

```text
independent scorer
greedy graph adjustment
beam search
PSL/HL-MRF-style solver
```

Pujara et al.’s collective ER formulation provides a useful precedent for joint resolution and new-entity handling. citeturn481017search1

Reject collective inference if the gain is <1 absolute F1 point **and** it does not materially reduce catastrophic merges or improve repair.

### Fifth gate: revelation repair

Create synthetic corruptions in gold-backed mini-worlds:

- merge two characters;
- assign wrong title holder;
- attach event to wrong person;
- treat false claim as truth;
- place memory event in main timeline;
- leak secret to wrong observer.

Then reveal corrective evidence.

Metrics:

```text
repair_precision
repair_recall
downstream_rows_touched
incorrect_rows_remaining
unnecessary_rows_changed
time_to_repair
```

This can be tested **now**, without waiting for RI gold.

### Sixth gate: narrative-state challenge set

Use passages from these three books only as **development challenge cases**.

Representative anchors from the full corpus analysis:

| Novel | High-value phenomena |
|---|---|
| RI 1–20, 170–211, 388–425 | rebirth, historical account conflict, inheritance, identity continuity, previous-life predictions |
| RI 250–500 | object/instance proliferation, impersonation, complex alliances, changing plans and past-life knowledge |
| LotM 1–20 | Zhou Mingrui/Klein continuity, suicide/death evidence, dreams, hidden occult knowledge |
| LotM 30–65 | Roselle diary, Tarot pseudonyms, incomplete historical knowledge |
| LotM 90–160 | divination reliability, acting method, role versus self, secret identities |
| LotM 180–213 | hidden agents, Sealed Artifacts, Beyonder characteristics, death/transformation consequences |
| ORV 1–80 | reader/source-novel knowledge versus current reality, scenario state, regression knowledge |
| ORV 80–210 | changing incarnations, avatars, constellations, story-level power and identity |
| ORV 300–470 | increasingly explicit world-line/turn structure and identity continuity |
| ORV 440–551 | 1864/1863 structures, author/reader/story ontology, retrospective reinterpretation |

These are design material, not a future “unseen test.”

### Independent holdouts

Do **not** claim genre generalisation from RI+ORV+LotM.

Reserve at least:

- Regency/social realism;
- detective fiction;
- contemporary first-person novel;
- SF with clones/body copies;
- literary novel with unreliable narration;
- one translated Japanese/Korean/Chinese work not used in design;
- GOLEMcoref or equivalent full-story material where licensing permits.

GOLEMcoref is attractive because it explicitly spans seven languages and whole fictional stories. citeturn430302search0

LitBank remains useful but is only ~2,000-word samples from each work, so it cannot be the sole proof of book-scale performance. citeturn517538search3

### Statistical discipline

Never again use one resampling procedure blindly for cross-chapter clusters.

For cluster metrics:

- paired document/book resampling where units are actually independent;
- report per-book results;
- use permutation tests for paired system comparisons where appropriate;
- bootstrap only over defensible units;
- expose coverage;
- report merge precision and split errors separately;
- publish risk-coverage curves;
- distinguish tuning, exposed test and untouched holdout.

Your earlier discovery that chapter bootstrap changed the sign of a comparison is exactly why this discipline matters. The repository now records half-sampling as the primary paired interval after identifying that bias. citeturn695126view0

### RI annotations

Keep annotating them—but change their role.

They are **not the last hope** and they are not a target to optimise against.

The current coref annotations remain useful.

Add only a small challenge layer for:

```text
frame/timeline
identity revelation
claim source
observer knowledge
selected event participants
designation type
```

Do not label every event in 500 chapters.

I would cap supplementary annotation to **250–400 difficult decisions**, stratified across categories, plus ordinary negative/easy cases.

The adapter must remain read-only, as it currently is. citeturn695126view0

### Hardware budget

On your RTX 4060 8 GB / 16 GB RAM target:

- BookNLP: CPU/GPU baseline as available.
- Small cross-encoder: ≤300M parameters, fp16/bf16, well under 2 GB weights.
- Main LLM: Q4 ≤8B, one model loaded at a time.
- Graph/solver: CPU.
- Embeddings: small encoder, cached.
- Event extraction: batched local LLM only where deterministic parser/model extractor insufficient.
- Candidate retrieval: SQLite FTS/vector index + graph indices, not an always-loaded LLM.
- Maximum active hypothesis component: bounded.
- No full-novel prompt.
- No CPU offload for GPU stages.

The repository already documents real RAM pressure when Ollama, Chrome and VS Code coexist, so resource scheduling is not hypothetical. citeturn695126view2

## Downstream supremacy has to be demonstrated, not inferred from KG scores

A narrative KG that gets a better paper metric but produces worse comics is a failure for EchoTales.

Your current visual diagnostic document says the generated image can ignore written staging; background people get full faces; crowd formations collapse; unanchored characters drift; costume/injury, lighting and location continuity are unresolved; the automatic director chooses weak beats; and no reliable local judge yet validates spatial relations in the finished picture. fileciteturn0file0L1-L20

So every narrative-state experiment should include a downstream intervention test.

For example:

```text
baseline storyboard context
vs
flat entity dossier
vs
state_of current
vs
new evidence-aware state_of
```

Score:

```text
correct cast
correct body/persona
correct attire
correct injury
correct location
correct time/lighting
correct knowledge/spoiler state
correct relationships
correct required props
forbidden additions
```

Then image-side:

```text
person count
identity
pose
spatial relation
costume state
prop state
location continuity
spoiler leakage
```

A useful research claim would be:

> “Reducing canonical-state errors by X% reduces high-severity adaptation continuity errors by Y%.”

That connects the KG research directly to the product.

It is far stronger than merely saying the graph is sophisticated.

The repository itself now explicitly states that downstream voice selection, prosody, reference images and panel casting are consumers of `state_of`, so this causal evaluation is architecturally natural. citeturn332921view0

## Comprehensive implementation prompt for the agent

> **EchoTales — Evidence-Constrained Narrative Intelligence Replan**
>
> We are no longer pursuing coreference improvement as an isolated objective.
>
> Preserve the existing core architecture unless an experiment proves that a structural migration is required.
>
> Non-negotiable invariants:
>
> - `packages/core` must never import `pipeline`.
> - `state_of(target, timeline, position, observer=READER)` remains the authoritative downstream interface.
> - local-only default runtime and evaluation.
> - maximum 8B LLM.
> - RTX 4060 laptop, 8 GB VRAM, 16 GB RAM.
> - no destructive identity merging.
> - no unsupported canonical facts.
> - no future-information leakage.
> - no novel-specific production rules.
> - all human gold remains read-only.
> - preserve all existing annotations and database migrations.
>
> ### Research corpus
>
> The design corpus consists of:
>
> - Reverend Insanity chapters 1–500.
> - Omniscient Reader’s Viewpoint chapters 1–551.
> - Lord of Mysteries Volume 1 chapters 1–213.
>
> These novels are development material, not independent holdouts.
>
> Build a machine-readable chapter-indexed challenge catalogue across all three. Do not hardcode chapter facts into pipeline logic.
>
> Required challenge categories:
>
> - identity and designation changes;
> - aliases, titles, offices and pseudonyms;
> - unknown entities;
> - transmigration/reincarnation/body continuity;
> - avatars, copies and multiple manifestations;
> - timeline/world-line branching;
> - memories, dreams, visions and predictions;
> - documents, diaries, records and nested stories;
> - unreliable/deceptive claims;
> - observer-specific knowledge and secrets;
> - event recurrence and long-distance references;
> - object type versus instance;
> - ownership/control transfer;
> - fictional world rules;
> - relational nominals;
> - dialogue speaker/addressee;
> - long-range dependency and delayed revelation.
>
> Distinguish every identified narrative risk from a measured EchoTales failure.
>
> ### Phase A — Baseline and oracle decomposition
>
> Freeze the current production configuration.
>
> Reproduce:
>
> - P&P dev/test EGIS;
> - BookNLP;
> - Maverick where legally/research-wise appropriate;
> - LitBank;
> - existing LotM/ORV/RI behavioural checks.
>
> Run oracle substitutions:
>
> - gold mentions;
> - gold speaker;
> - gold addressee;
> - gold candidate retrieval;
> - gold mention identity;
> - gold frame/timeline where available;
> - gold events where available.
>
> Measure effect on:
>
> - LEA;
> - CoNLL;
> - merge precision;
> - split error;
> - coverage;
> - candidate recall;
> - scene-state accuracy;
> - downstream storyboard correctness.
>
> Do not build the next major component until the bottleneck decomposition is reported.
>
> ### Phase B — External proposal integration
>
> Treat BookNLP, Maverick/xCore/BOOKCOREF-compatible systems and EGIS as proposal sources.
>
> Never import an external cluster directly as canonical truth.
>
> Store:
>
> ```text
> proposal_source
> mention_span
> proposed_cluster/entity
> source confidence if available
> model/version
> ```
>
> Measure:
>
> - agreement;
> - disagreement;
> - error overlap;
> - oracle union recall;
> - candidate recall;
> - precision conditional on agreement;
> - precision conditional on disagreement.
>
> Build no ensemble until complementary error has been demonstrated.
>
> ### Phase C — Observation ledger
>
> Extend the existing append-only architecture so claims and events can refer to mention IDs before canonical entity resolution.
>
> Add versioned models equivalent to:
>
> ```python
> Observation
> EventObservation
> ClaimObservation
> ArgumentRef
> ```
>
> Every observation requires:
>
> - source span;
> - discourse position;
> - frame ID;
> - extractor/version;
> - confidence;
> - evidence hash.
>
> Original observations must never be rewritten merely because identity resolution changes.
>
> ### Phase D — Narrative frames
>
> Extend current NarrativeSegment support.
>
> Required generic frame classes:
>
> ```text
> PRIMARY
> DIALOGUE
> THOUGHT
> MEMORY
> DREAM
> VISION
> DOCUMENT
> LETTER
> DIARY
> RECORDED_SCENE
> LEGEND
> EMBEDDED_STORY
> PREDICTION
> HYPOTHETICAL
> COUNTERFACTUAL
> SYSTEM_MESSAGE
> ALTERNATE_WORLD
> META_NARRATIVE
> ```
>
> Frames must support hierarchy.
>
> Keep discourse time, story time and observer knowledge time separate.
>
> A memory/prediction/document statement must not automatically project into current-world truth.
>
> ### Phase E — Designations and identity continuity
>
> Generalise alias handling into typed designation bindings without breaking existing AliasBinding consumers.
>
> Support:
>
> ```text
> NAME
> NICKNAME
> TRANSLATION_VARIANT
> TITLE
> OFFICE
> KINSHIP_DESCRIPTION
> PSEUDONYM
> SECRET_IDENTITY
> IMPERSONATION
> BODY_NAME
> TEMPORARY_DESCRIPTION
> ```
>
> Implement typed continuity edges:
>
> ```text
> CONTINUITY_OF_SELF
> OCCUPIES_PERSONA
> IMPERSONATES
> POSSESSES_BODY
> COPIES_FROM
> REGRESSES_FROM
> RECONSTRUCTED_FROM
> ```
>
> Do not reduce these to unconditional equality.
>
> ### Phase F — Candidate retrieval
>
> Implement independent candidate channels:
>
> - lexical/surface;
> - designation;
> - recent discourse;
> - event neighbourhood;
> - relation neighbourhood;
> - timeline/persona compatibility;
> - semantic description;
> - external proposal.
>
> Report Recall@1/3/5/10 independently from ranking accuracy.
>
> Do not blame the scorer for candidates it never received.
>
> ### Phase G — Learned local scorer
>
> Establish three baselines:
>
> 1. existing EGIS scoring;
> 2. calibrated logistic/GBDT structured scorer;
> 3. compact cross-encoder.
>
> Input must include local textual context plus structured event/frame/candidate evidence.
>
> Output:
>
> ```text
> SAME
> DIFFERENT
> UNRESOLVED
> calibrated probability
> ```
>
> No direct canonical mutation.
>
> Only test a local ≤8B adjudicator after cheaper scorers are measured.
>
> ### Phase H — Bounded collective inference
>
> Build connected uncertainty components.
>
> Compare:
>
> - independent decisions;
> - greedy consistency repair;
> - bounded beam search;
> - PSL/HL-MRF-style inference if justified.
>
> Factors may include:
>
> - local score;
> - event-role compatibility;
> - relationship compatibility;
> - timeline/frame compatibility;
> - co-presence;
> - office occupancy;
> - cannot-link;
> - independent evidence support;
> - model-proposal agreement.
>
> Preserve NEW_ENTITY and UNRESOLVED options.
>
> Prevent evidence from being counted twice through dependency lineage.
>
> Reject this phase if it adds complexity without measurable error reduction.
>
> ### Phase I — Hypothesis overlay and projection
>
> Add a bounded hypothesis table rather than a separate graph database.
>
> Each hypothesis records:
>
> - subject;
> - candidate;
> - support;
> - contradiction;
> - dependencies;
> - confidence;
> - status;
> - creation/revision positions.
>
> Maintain at most a small top-k candidate set.
>
> Canonical state is produced by projection gates.
>
> Every canonical binding/fact must point to the evidence/hypotheses that justified it.
>
> ### Phase J — Revelation-driven truth maintenance
>
> Build a dependency index.
>
> On new contradictory/revelatory evidence:
>
> 1. find affected hypotheses;
> 2. build the local uncertainty component;
> 3. generate alternative repairs;
> 4. score them;
> 5. promote or defer;
> 6. invalidate affected projections;
> 7. recompute only downstream dependents;
> 8. preserve historical observer knowledge.
>
> Test with injected corruption before relying on real novel cases.
>
> ### Phase K — Epistemic state
>
> Add explicit support for:
>
> ```text
> knows
> believes
> suspects
> intends
> claims
> communicates
> withholds
> learns
> forgets
> ```
>
> Do not copy reader knowledge into characters.
>
> Do not copy one character’s belief into world truth.
>
> Add spoiler-leak tests against `observer=READER`.
>
> ### Phase L — Entity type and instance
>
> Introduce generic class/instance representation.
>
> Distinguish:
>
> - entity type;
> - instance;
> - office;
> - role;
> - organisation;
> - object;
> - ability/rule/formula where appropriate.
>
> Support ownership, possession, control, transfer and destruction events.
>
> No Gu-, Beyonder-, scenario- or constellation-specific production classes.
>
> ### Phase M — World rules
>
> Prototype evidence-backed conditional rules:
>
> ```text
> IF conditions
> THEN possible consequence
> scope
> source
> validity
> exceptions
> certainty
> ```
>
> Do not treat character exposition as automatically authoritative.
>
> Use rules as inference support, never as unsupported fact generators.
>
> ### Phase N — Narrative-state evaluation
>
> Construct a small human challenge set spanning the three development novels.
>
> Annotate only:
>
> - frame;
> - selected event participants;
> - designation/identity revelation;
> - claim source;
> - observer knowledge;
> - temporal state.
>
> Do not require exhaustive event annotation.
>
> Keep the existing RI coreference gold unchanged.
>
> ### Phase O — Independent generalisation
>
> Evaluate untouched genres and works.
>
> Include:
>
> - realistic/social novel;
> - detective/mystery;
> - unreliable first person;
> - science fiction involving copies/body identity;
> - non-English or translated fiction;
> - full-story fiction data such as GOLEMcoref where permitted.
>
> None may receive novel-specific rules.
>
> ### Phase P — Downstream causal evaluation
>
> Compare adaptation output using:
>
> - baseline context;
> - flat dossier;
> - current `state_of`;
> - improved evidence-aware `state_of`.
>
> Human-score:
>
> - cast;
> - persona/body;
> - costume;
> - injury;
> - location;
> - time;
> - relationship;
> - props;
> - hidden/revealed information;
> - spoiler leakage.
>
> Measure whether graph improvements reduce actual visual/audio adaptation errors.
>
> ### Acceptance policy
>
> No component is promoted because it is theoretically attractive.
>
> Before implementation, define:
>
> - hypothesis;
> - baseline;
> - metric;
> - minimum useful effect;
> - resource ceiling;
> - stop condition.
>
> Reject failed ideas and retain the result.
>
> Never tune on exposed P&P test chapters.
>
> Report per-book results and uncertainty.
>
> Do not cherry-pick RI/ORV/LotM cases for headline claims.
>
> ### Engineering work
>
> Fix the ruff ratchet.
>
> Preserve adapter compatibility.
>
> Keep fastcoref/Maverick environments isolated.
>
> Pin all experimental dependencies.
>
> Record model licence and commercial constraints.
>
> One GPU model loaded at a time.
>
> Add migration tests for every schema revision.
>
> Add synthetic tests containing no RI/ORV/LotM names.
>
> ### Deliverables
>
> Maintain a persistent R&D record containing:
>
> - chapter-level challenge catalogue;
> - literature/prior-art matrix;
> - baseline runs;
> - oracle decomposition;
> - candidate-recall report;
> - scorer comparison;
> - collective-inference ablations;
> - corruption/repair benchmark;
> - epistemic challenge results;
> - resource measurements;
> - independent holdout results;
> - downstream adaptation impact;
> - rejected approaches;
> - final architecture decision.
>
> Continue independently through experiments that do not require owner-created gold.
>
> Do not ask for routine milestone approval.
>
> Do not claim novelty or superiority until the corresponding benchmark evidence exists.

The important change from our previous plans is not the number of graph layers or a new acronym. It is the **unit of commitment**.

Right now, EchoTales still asks too early: *“Who is this?”*

The redesigned pipeline first asks:

> **“What exactly did the text give us, in which narrative frame, from whose perspective, involving which unresolved mentions, and what interpretations remain consistent with all available evidence?”**

Only then does it commit to canonical identity and state.

That architecture is supported by what all three novels demand, by the failure profile of the current resolver, by recent book-scale coreference research, and by recent temporal/event KG work. citeturn430302search6turn430302search7turn430302search8turn593421search4 It also uses the strongest parts of EchoTales that already exist—bitemporality, `Self`/`Persona`, append-only revision, evidence scoring and `state_of()`—instead of throwing away years of work. citeturn695126view1turn960828view0turn960828view1

No code from the repository was executed in this research pass: the environment could not clone GitHub because outbound DNS is unavailable from the container. I inspected the live public repository through web retrieval and directly executed local analysis only on the attached EPUBs. I therefore have **not independently reproduced the reported benchmark scores or test suite** in this response. The corpus access, chapter counts, chapter coverage and feature scans were executed locally; the repository claims and literature claims above are grounded in the cited current sources.