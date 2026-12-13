# Next goals after the owner's refined end goal (2026-12-13)

**Owner goal:** local EchoTales should reach ChatGPT's *character design and image direction* (mood and situation shown, composition, shot choice, page flow, a consistent memorable look), even where ChatGPT invents plot. Text fidelity is a separate axis kept as a regression guardrail (Q4). Planned by `gpt-6.3-astra` (medium, owner-authorised exception) and Claude Opus independently, then merged here. Supersedes the ordering in `EXECUTION_QUEUE_2026-12.md` section 7 where they conflict (recorded as D87).

## What both planners agreed
- The 3.87 vs 2.47 blind gap mixes fidelity and design; measure them on **separate scorecards**.
- Klein is not a two-shot win by itself: reference-free Z-Image scored 7/8 two-shots. What klein may add is **identity under references**. Treat Q2 as the renderer question, not a shortcut.
- Park Q0 and Q8 (the reader is not the bottleneck), drop Q5, keep Q1 and Q4 as guardrails, Q7 only after the renderer question.
- ChatGPT outputs stay **evaluation-only** until terms of use are cleared (see risks).

## M0 Measure design and direction (CPU, first)
- Unit: matched page or page-sequence pairs; lettering blurred so text fidelity cannot reveal the side; two scorecards 1-5: character design (appealing, distinct, consistent) and image direction (shot, composition, mood fit a neutral 1-2 line situation card), plus page flow.
- Bias controls: each pair shown in both orders, a vote counts only if it survives the swap; sealed key (`scripts/eval/blind_pairs.py`, to extend with the swap rule and a per-axis CSV).
- Gate to ship a change: at least 0.3/5 on the targeted axis, paired preference p < 0.1, no material regression elsewhere, Q4 invented-fact rate not up. Dev: RI ch1-3 and LotM ch1-2. Frozen test: LotM ch3+ and ORV ch1-3, scored only at gates.
- Local-vs-local is the gate (ChatGPT's style gives its side away); local-vs-ChatGPT is a reported gap tracker only.
- Judges: two independent. A judge must first pass a 20-pair known-answer calibration (shuffled panels, swapped faces, lighting against mood; at least 17/20). The two local VLMs already tried failed (agreement near chance). Claude judging a variant Claude built is flagged as circular.

## Builds, in order (cheap first step, gate, kill)
1. **B1 Design bible** (per-character and per-epoch design sheets plus location sheets from graph appearance facts, `epoch_traits.py`, and an induced genre lead; replaces hand-written `WORLD_CHARACTER_SPECS`; absorbs Q3 and Q6). First step: LotM ch1 cast, 4 candidates each. Pass: on RI at least 45% wins against the hand specs (two judges) and the same character is recognised across poses on LotM and ORV. Kill: under 35% on two attempts. Inferred design choices stay separate from attested traits.
2. **B2 Renderer decision** (klein multi-reference vs Z-Image under matched references, plans and seeds; extend the planned 14 pairs to at least 30 including LotM). Pass: preferred in at least 60% of pairs by both judges, at most 7.5 GiB, at most 45 s per image. Kill: under 50% or more than 1 of 30 out of memory. Shot-specific routing is allowed if only some shots win.
3. **B3 Page-first director** (3-6 panels per page, a large panel on the key beat, establishing shot on scene change, reaction close-up after a reveal; rules for any genre; Q1b numbers used only as aggregate priors, no ChatGPT exemplars in prompts; Q1 folds in). Cheap first step, no GPU: re-lay out existing V7 RI ch2 panels. Pass: page flow preferred in at least 65% of 30 pages. Kill: under 55%.
4. **B4 Acting and mood layer** (wire `action_pose.py`, `body_state.py`, emotion and lighting curve into the compiled prompt; shot planning that avoids unachievable shots from `fallback_ladder.py`). Pass: direction axis win at least 60%. Kill: two failed gates.
5. **B5 Learned visual presets per genre** (`world_style.py`), only after B1-B3, gated on a held-out novel, rejected if it needs title-specific exceptions.

## Queue changes
Q2 becomes B2; Q3 and Q6 fold into B1; Q1b promoted but aggregate-only; Q1 and Q4 are guardrails; Q7 after B2, then merge to one path and delete the RI hand specs in the same change; Q0 and Q8 parked; Q5 dropped; FRONTIER_PROMPT_V2 deprioritised (drivers only collect LotM/ORV test pages). Q4 RI ch4-6 waits for the baseline redo.

## Rule: references must match the character (owner, 2026-12-13)
Identity references (faces, anchors, LoRAs) are per character and per genre. Never reuse one novel's faces for a differently styled character (a cultivation warrior's face on a skinny modern man). So: B1 generates each character's own reference from its own description; B2's klein-vs-Z-Image test must use references generated for the test cast itself; the Q2b 4/8 is confounded by mismatched RI anchors and must be rerun that way before it counts.

## Risks and the owner's decisions
- **ChatGPT terms (not legal advice, to be checked):** reuse of outputs for training, LoRA or shipped exemplars may breach OpenAI terms; the Chrome CDP driver may itself breach the no-automation term and risk the account. Lowest risk: aggregate statistics and evaluation. Nobody has checked this.
- Copyright: ChatGPT pages are derivatives of the novels; do not publish them.
- Judges: weak blinding and circularity (above). VRAM headroom is 43 MiB: run every GPU job in the no-swap scope.
- **Owner only:** (1) one 20-pair taste calibration, about 15 minutes, since the goal is the owner's taste; (2) a decision on the CDP driver and on any use of ChatGPT outputs beyond evaluation; (3) approve sending text-masked page images to a second judge provider; (4) sign-off before any default changes.
