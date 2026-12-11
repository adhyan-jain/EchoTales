# Prior art: capability-aware narrative compilation

Written 2026-12-12 for R3 of `data/eval/rnd2/RND2_PROGRESS.md`, before any code. arXiv ids checked against export.arxiv.org on this date; older references are cited from memory.

**Hypothesis.** The director's shot plan is an intermediate representation. For each scene it can choose among narratively equivalent decompositions (for example a two-shot, or two over-the-shoulder shots plus an establishing inset). It should choose the one most likely to render correctly, using a capability profile learned from measured renderer pass/fail data (the D3 table: Z-Image passes single close-up, medium and over-the-shoulder shots at 7-8/8, two-shots and establishing shots 0/8), instead of planning what the story wants and hoping the renderer copes.

## What exists

**Compilers.** Instruction selection chooses, among equivalent machine-instruction covers of an expression tree, the one minimising a target cost model (Aho, Ganapathi, Tjiang, TOPLAS 1989, tree matching plus dynamic programming; LLVM SelectionDAG is the modern form). Learned cost models replace hand tables: TVM/AutoTVM and Ansor learn to predict program runtime on a target ([TVM, 1802.04799](https://arxiv.org/abs/1802.04799)); Ithemal learns basic-block throughput (Mendis et al., ICML 2019). Equality saturation (egg, Willsey et al., POPL 2021) enumerates equivalent rewrites then extracts by cost. This is the analogy, not a prior use: the target machine there is a CPU with a measurable cost, here it is a diffusion model with a measurable pass probability, and "equivalence" is narrative, not semantic.

**Storyboard and story-visualisation systems.** Story2Board ([2508.09983](https://arxiv.org/abs/2508.09983)) is training-free: an LLM writes panel prompts, then latent panel anchoring and reciprocal attention value mixing keep identity consistent while preserving scene diversity; it introduces a scene-diversity metric that exposes the consistency/dynamics trade-off. ViStoryBench ([2505.24862](https://arxiv.org/abs/2505.24862)) benchmarks character consistency, style, prompt adherence, aesthetics and copy-paste artefacts across 80 stories. Both change the generator or measure outcomes; neither feeds the measured failure rate of shot types back to the planner.

**Manga generation.** DiffSensei (Wu et al., CVPR 2025; [2412.07589](https://arxiv.org/abs/2412.07589)) trains a layout-controlled multi-character generator with an MLLM identity adapter; MangaDiffusion ([2412.19303](https://arxiv.org/abs/2412.19303)) learns panel count and layout implicitly from Manga109Story; MangaFlow ([2605.28173](https://arxiv.org/abs/2605.28173)) is an agentic pipeline with explicit, editable layout and a layout-controllability benchmark. The recurring remedy is to **train or adapt the renderer** so that hard compositions work. Our setting forbids that for the frozen local renderer within the 8 GB budget, so the remedy moves upstream.

**Planning and LLM-guided composition.** Classical cinematography planning (He, Cohen, Salesin, SIGGRAPH 1996, virtual cinematographer; Christianson et al., AAAI 1996, declarative camera control; Jhala and Young, IEEE TCIAIG 2010, cinematic discourse generation) selects shots by idiom and constraint. Narrative planning (Riedl and Young, JAIR 2010) balances plot and character. LLM planners produce layouts or scene plans that a generator then follows: LayoutGPT ([2305.15393](https://arxiv.org/abs/2305.15393)), LLM-grounded Diffusion ([2305.13655](https://arxiv.org/abs/2305.13655)), VideoDirectorGPT ([2309.15091](https://arxiv.org/abs/2309.15091)). They assume the generator can realise any plan the LLM writes, with at most a post-hoc check.

## What is new in our hypothesis

1. **A renderer capability/cost model acts as a constraint on the planner.** The director searches a set of narrative-equivalent decompositions and picks by expected pass probability, the way an instruction selector picks by cost, rather than planning freely and then retrying failed images.
2. **The profile is learned from our own measured pass/fail ledger** (the D3 eight-trial tables extended by the baseline chapters), per shot type and per condition (number of characters, framing, setting), and updated as the ledger grows. Prior systems have fixed generators and no such profile.
3. **Equivalence is constrained and checked**: a rewrite must preserve the beat (who, what, where, whose view) by a rubric, otherwise the "win" is just dropping hard shots. Ablation: no profile vs static table vs learned profile, reporting pass rate, narrative-equivalence score and cost.

## Risks stated up front

- Eight trials per shot type is a small sample; the learned profile may not beat the static table. The static table is already measured (D3), so the incremental claim of "learned" is the one at risk.
- Narrative equivalence is judged by a rubric and a small local VLM; it can be gamed. Human spot-checks on the baseline scenes are required.
- Renderer-training approaches (DiffSensei-style) may simply win on hard shots; the claim is only about the frozen-renderer regime under 8 GB.

## References

Aho, Ganapathi, Tjiang 1989, ACM TOPLAS 11. Chen et al., TVM, [1802.04799](https://arxiv.org/abs/1802.04799). Mendis et al., Ithemal, ICML 2019. Willsey et al., egg, POPL 2021. Dinkevich et al., Story2Board, [2508.09983](https://arxiv.org/abs/2508.09983). ViStoryBench, [2505.24862](https://arxiv.org/abs/2505.24862). Wu et al., DiffSensei, [2412.07589](https://arxiv.org/abs/2412.07589). MangaDiffusion, [2412.19303](https://arxiv.org/abs/2412.19303). MangaFlow, [2605.28173](https://arxiv.org/abs/2605.28173). He, Cohen, Salesin 1996, SIGGRAPH. Christianson et al. 1996, AAAI. Jhala and Young 2010, IEEE TCIAIG 2. Riedl and Young 2010, JAIR 39. LayoutGPT [2305.15393](https://arxiv.org/abs/2305.15393); LLM-grounded Diffusion [2305.13655](https://arxiv.org/abs/2305.13655); VideoDirectorGPT [2309.15091](https://arxiv.org/abs/2309.15091).
