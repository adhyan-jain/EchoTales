# Adaptation analysis protocol: does the adaptation *understand* the chapter?

Owner request (2026-12-12): analyse adaptations "on the same level as a human eye", because "it is not just following text but understanding it". This protocol is applied blind and identically to every system: ChatGPT (frontier), EchoTales V7 (research harness) and EchoTales P1 (packaged CLI).

## 0. Setup (blind)
- An analyst agent gets the chapter's source text (from the local DB) and each system's pages and panels under random labels (A/B/C). The key is kept in a separate file the analyst never reads.
- **Reading pass first:** the analyst reads the chapter and writes a **comprehension key** *before* seeing any adaptation:
  - beats in order;
  - for each beat: who is present, what each knows or wants, the emotional turn, subtext (what is meant but not said), information the reader must get (reveals, world rules, foreshadowing);
  - the beat's importance (1-3) and tone.

  The key is what an attentive human reader would take away. It is the yardstick, and it is saved before scoring.

## 1. Panel-level reading (every panel, in reading order)
For each panel, record:
- **Beat:** which comprehension-key beat it serves, or "none / invented".
- **Transition type from the previous panel** (McCloud): moment / action / subject / scene / aspect / non-sequitur. Note whether the transition makes sense for this beat.
- **Shot choice:** shot size and angle, and whether it serves the beat's purpose (a reveal needs a reaction close-up, a new location needs an establishing shot, and so on).
- **Staging and blocking:** who is where, eyelines, relative positions (ally vs enemy, rank), and whether this matches the text and the previous panel.
- **Acting:** expression and pose match the character's inner state at this moment, including subtext (a smile that hides intent), not just the surface words.
- **Identity:**
  - Is each character recognisable and consistent with earlier panels and the design sheet?
  - Are different characters distinct within the same shot? The owner flagged same-face on ChatGPT.
  - Are age, gender and outfit correct for this point in the story?
- **Setting and continuity:** location, time of day, weather and props match the text and the previous panels; nothing anachronistic or out of genre.
- **Lettering:**
  - the right speaker;
  - the line faithful, or faithfully condensed;
  - reading order;
  - balloons not covering key art;
  - narration and SFX used where they help.
- **Craft:** anatomy, artifacts, rendering quality and style consistency.
- **Severity of each defect:** 1 cosmetic, 2 distracting, 3 breaks understanding.

## 2. Chapter-level understanding (scored 0-5, each with evidence panel ids)
1. **Beat coverage:** important beats present, weighted by importance; nothing essential dropped.
2. **Causality and clarity:** a reader who has *not* read the novel can follow what happened and why.
3. **Character interiority:** motives, knowledge asymmetries and emotional arcs are visible (e.g. what the protagonist knows that others don't).
4. **Subtext and tone:** irony, menace, humour and dread land as in the source; genre conventions are respected.
5. **Information management:** reveals, foreshadowing and world rules are delivered at the right moment, with no spoilers beyond the chapter.
6. **Pacing:** panel count and size track beat importance; dramatic beats get space; there is no padding.
7. **Visual continuity:** identity, outfits and settings hold across the chapter.
8. **Page and scroll flow:** the reading path is clear; panel rhythm (silence, reaction beats) is used.
9. **Craft and aesthetics:** an overall impression a reader would have.
10. **Adaptation choices:** sensible cuts, condensation and invention, with each departure from the text judged as helping or hurting.

## 3. Comprehension probe (the reader test)
From the comprehension key, write 8-12 questions an attentive reader can answer. Answer each **from the adaptation's pages alone**: what a reader of the manhwa would believe. Score it right, wrong, or "can't tell". This directly measures whether understanding survived adaptation.

## 4. Attribution (local systems only)
For each defect in an EchoTales output, name the first stage at fault, using the saved intermediates: extraction, reader/speaker, persona/appearance, world, director plan, compiler prompt, renderer, vision check, composition/lettering. ChatGPT defects are recorded but not attributed.

## 5. Outputs (per chapter)
- `data/eval/adaptation_analysis/<CODE>/chN/comprehension_key.json`, written first.
- `panels.jsonl`: one row per panel per system.
- `chapter_scores.json`: the 10 dimensions × systems, probe accuracy and defect counts by severity.
- `ANALYSIS.md`: a human-readable side-by-side. What each system *understood* and what it missed, the three biggest gaps between local and frontier, and each gap's responsible stage.
- Unblinding happens only after the scores are saved.

## Rules
- Same protocol, same order, for every system.
- No score without evidence panel ids.
- Do not reward fidelity to surface text over understanding: a faithful condensation beats a literal but confusing one.
- Never paste more than about 15 words of novel text into any output.
