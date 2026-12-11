# Prior art: predictive narrative understanding (H-pred)

Written 2026-12-12 for R2/R3 of `data/eval/rnd2/RND2_PROGRESS.md`, before any H-pred code exists. arXiv ids were checked against export.arxiv.org on this date; pre-2015 references are cited from memory and were not re-fetched.

**Hypothesis H-pred.** Keep the top-k competing world-state hypotheses in the existing hypothesis ledger. Each hypothesis predicts what later text should be consistent with: who is present, what each character knows, which designations are in use. The prediction error against what is actually extracted from the next chapters localises earlier extraction errors better than the extractor's own confidence does, and re-scoring only the flagged items (prefix-causal) corrects them.

## What exists

**Script learning and narrative cloze.** Chambers and Jurafsky (ACL 2008, narrative event chains) predict a held-out event of a protagonist-centred chain; Pichotta and Mooney (AAAI 2016) do it with LSTMs; Mostafazadeh et al. (NAACL 2016, Story Cloze Test) turn it into commonsense ending selection. These predict *events* from learned statistics to evaluate or generate language. None uses the prediction as a probe of an upstream extraction pipeline, and the target is the next event, not a consistency constraint over identity and knowledge.

**World-state tracking and contradiction detection.** FactTrack (Lyu, Yang, Kong, Klein; NAACL 2025; [arXiv 2407.16347](https://arxiv.org/abs/2407.16347)) decomposes each event into atomic facts with validity intervals, checks them against the current world state and flags contradictions; a 7B model with the tracker matches a GPT-4 baseline on story outlines. It keeps **one** state and the input is a clean outline, so there is no extraction error to localise. Long-story consistency work is evaluation-only: NoCha ([2406.16264](https://arxiv.org/abs/2406.16264)), FlawedFictions plot holes ([2504.11900](https://arxiv.org/abs/2504.11900)), PRELUDE prequel consistency ([2508.09848](https://arxiv.org/abs/2508.09848)), ConStory-Bench / "Lost in Stories" consistency bugs in generated stories ([2603.05890](https://arxiv.org/abs/2603.05890)), and incoherence detection with 7-8B models ([2512.07777](https://arxiv.org/abs/2512.07777), small models do poorly). All detect that something is inconsistent; none says which earlier *extraction decision* caused it.

**Hypothesis-weighted belief tracking.** Thought-tracing (Kim, Sclar, Zhi-Xuan, Ying, Levine, Liu, Tenenbaum, Choi; COLM 2025; [arXiv 2502.11881](https://arxiv.org/abs/2502.11881)) keeps natural-language hypotheses about an agent's mental state, weights them by likelihood of new observations (sequential Monte Carlo style), and improves ToM QA for every model tested. Closest relative: competing hypotheses, observation-driven reweighting. But the hypotheses are about one agent's mind, and the output is an answer to a ToM question; the text is taken as given.

**Predictive coding and event segmentation.** Rao and Ballard (1999), Friston (2010) and Clark (2013) formalise perception as minimising prediction error under a generative model. Event Segmentation Theory (Zacks et al., Psychological Bulletin 2007) says readers' event models predict the next input and a transient error spike marks a boundary; computational follow-ups show Bayesian surprise from a language model tracks human boundaries. Here error signals a *change in the world*, not a faulty model.

**Filtering and fault detection.** Kalman (1960) and particle filters (Gordon, Salmond, Smith 1993) maintain a belief and update it by innovation (prediction error); innovation monitoring is the classical test that the *model* has failed (Mehra and Peschon 1971; Willsky 1976 survey). Multiple hypothesis tracking (Reid 1979) keeps competing data-association hypotheses and prunes by likelihood, which is the same structure as competing identity links. Dialogue state tracking carries a belief over states (Williams and Young 2007; Thomson and Young 2010, Bayesian update of dialogue state). These give the machinery; they have not been applied to retroactive credit assignment over text-extraction decisions in book-length fiction.

## What is new in our hypothesis

1. **The hypotheses range over extraction and identity decisions** (this mention links to A or B; this designation denotes the same person; this fact was known to C), not over one agent's mind or one clean outline, so a wrong decision is a falsifiable alternative world.
2. **The prediction error is used for credit assignment**: it points back to the earlier decision whose hypothesis predicted badly, and only those items are re-scored with prefix-causal evidence. FactTrack and the consistency benchmarks stop at "there is a contradiction".
3. **It is tested as a detector against the extractor's own confidence** (AUC of error vs scorer probability) and as a correction (net links fixed minus broken), with an ablation over k and prediction types. The scorer's maximum probability was 0.550 against a 0.80 threshold (`docs/results/EXPERIMENT_RESULTS.md`), so confidence is a weak baseline; whether prediction error beats it is the open question.

## Risks stated up front

- With an 8B predictor, predictions may be too noisy; the result may reduce to FactTrack-style contradiction detection with no gain over confidence. The gate in `RND2_PROGRESS.md` rejects H-pred in that case.
- Reveal chapters (RI, LotM) are exactly where a wrong prediction is the right story; precision there needs the owner's gold, which is paused until it is human-verified. P&P dev and BOOKCOREF books are the clean first test.
- Predictions must come only from the prefix; any future text in the predictor is leakage and invalidates the run.

## References

Chambers and Jurafsky 2008, ACL (P08-1090). Pichotta and Mooney 2016, AAAI. Mostafazadeh et al. 2016, NAACL (N16-1098). Lyu et al. 2025, [2407.16347](https://arxiv.org/abs/2407.16347). Kim et al. 2025, [2502.11881](https://arxiv.org/abs/2502.11881). Zacks et al. 2007, Psych. Bull. 133. Rao and Ballard 1999, Nat. Neurosci. 2. Friston 2010, Nat. Rev. Neurosci. 11. Clark 2013, Behav. Brain Sci. 36. Kalman 1960, J. Basic Eng. Gordon et al. 1993, IEE Proc. F. Reid 1979, IEEE TAC. Mehra and Peschon 1971, Automatica. Willsky 1976, Automatica. Williams and Young 2007, Comput. Speech Lang. Thomson and Young 2010, Comput. Speech Lang.
