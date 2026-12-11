# Prior art: value-of-information compute allocation for LLM pipelines

Written 2026-12-12 for R3/R4 of `data/eval/rnd2/RND2_PROGRESS.md`, before any code. arXiv ids checked against export.arxiv.org on this date; older references are cited from memory.

**Hypothesis.** Spend reasoning (more samples, a larger model, retrieval, a verifier) only on uncertain facts that downstream outputs depend on. The unit of allocation is the **fact in the knowledge graph**, valued by its uncertainty times how much of the book's downstream output (panels, voice casting, QA answers) would change if it flipped. Against uniform allocation and against confidence-only routing, this gives higher accuracy at equal GPU-seconds.

## What exists

**Cascades and routers.** FrugalGPT ([2305.05176](https://arxiv.org/abs/2305.05176)) calls models cheapest-first and stops when a learned scorer accepts the answer, reporting large cost cuts at matched accuracy. Hybrid LLM ([2404.14618](https://arxiv.org/abs/2404.14618)) routes each query to a small or large model by predicted difficulty with a tunable quality target. RouteLLM ([2406.18665](https://arxiv.org/abs/2406.18665)) learns routers from preference data and reports cost reductions above 2x on benchmarks. All route **per query**, treat queries as independent, and have no notion of what a wrong answer costs downstream.

**Adaptive sampling and test-time compute.** Self-consistency ([2203.11171](https://arxiv.org/abs/2203.11171)) samples many chains and takes the majority; Adaptive-Consistency ([2305.11860](https://arxiv.org/abs/2305.11860)) stops sampling once the vote is statistically settled, saving samples at equal accuracy. Snell et al. ([2408.03314](https://arxiv.org/abs/2408.03314)) show that allocating test-time compute by prompt difficulty can beat scaling parameters. The allocation variable is difficulty of the prompt, per prompt.

**Adaptive retrieval.** Adaptive-RAG ([2403.14403](https://arxiv.org/abs/2403.14403)) classifies a question as needing no, single-step or multi-step retrieval; FLARE ([2305.06983](https://arxiv.org/abs/2305.06983)) retrieves when generation confidence drops; Self-RAG ([2310.11511](https://arxiv.org/abs/2310.11511)) learns to emit retrieve/critique tokens. These decide *whether to look something up* from the model's own uncertainty, again per generation.

**Decision theory and metareasoning.** The expected value of perfect information (Raiffa and Schlaifer 1961; Howard 1966, information value theory) is the classical way to decide what to learn next. Russell and Wefald (AIJ 1991, "Principles of metareasoning") define the value of a computation as the expected improvement in the decision it informs; Horvitz's bounded optimality and anytime algorithms (Zilberstein, AI Magazine 1996) frame compute allocation as a decision under a budget. These supply the objective; modern LLM routing papers use only its uncertainty half.

## What is new in our hypothesis

1. **Dependency-weighted value.** The value of resolving a fact uses the graph's dependency structure: how many downstream panels, casting decisions or answers read that fact, and how differently they would render if it flipped. A fact that every later chapter relies on (who a character is) outranks an equally uncertain throwaway. Per-query routers cannot see this.
2. **Book-level shared budget and persistent state.** Compute is allocated across all facts of a volume under one GPU-second budget, and a resolved fact is paid for once and amortised over every later use. Routing papers pay per query and re-read each time.
3. **Measured on the Pareto front** (R4): quality vs GPU-seconds, peak VRAM and, for frontier arms, dollars, against (a) uniform allocation, (b) confidence-only routing in the RouteLLM style, (c) fixed-compute self-consistency, at equal cost.

## Risks stated up front

- A calibrated confidence threshold may already capture most of the benefit; if dependency weighting adds nothing over (b), the claim reduces to known routing and is reported as such. The scorer's confidence has a measured ceiling (0.550 max probability), so calibration itself needs checking.
- Dependency counts come from our own graph and renderer, so the downstream-impact weight is partly a modelling choice; it must be fixed before the experiment.
- Small local models give noisy confidence; verifier voting may cost more than it saves at 8B.

## References

Chen, Zaharia, Zou, FrugalGPT, [2305.05176](https://arxiv.org/abs/2305.05176). Ding et al., Hybrid LLM, [2404.14618](https://arxiv.org/abs/2404.14618). Ong et al., RouteLLM, [2406.18665](https://arxiv.org/abs/2406.18665). Wang et al., self-consistency, [2203.11171](https://arxiv.org/abs/2203.11171). Aggarwal et al., Adaptive-Consistency, [2305.11860](https://arxiv.org/abs/2305.11860). Snell et al., [2408.03314](https://arxiv.org/abs/2408.03314). Jeong et al., Adaptive-RAG, [2403.14403](https://arxiv.org/abs/2403.14403). Jiang et al., FLARE, [2305.06983](https://arxiv.org/abs/2305.06983). Asai et al., Self-RAG, [2310.11511](https://arxiv.org/abs/2310.11511). Raiffa and Schlaifer 1961, Applied Statistical Decision Theory. Howard 1966, IEEE Trans. Syst. Sci. Cybern. 2. Russell and Wefald 1991, Artif. Intell. 49. Zilberstein 1996, AI Magazine 17.
