# CharToM-QA (data only)

- Source: https://huggingface.co/datasets/ZeroXeno/CharToM-QA (also https://github.com/Encyclomen/CharToM-QA)
- Licence: Apache-2.0 (dataset card). Underlying novels are public-domain classics.
- Fetched: 2026-12-10, `data.parquet` (4.4 MB, 1,035 questions, test split only). Script: scripts/eval/fetch_chartom_qa.sh
- Columns: book_name, tom_dimension, question, answer, context_0/1000/2000 (story passages at increasing distance), bonus_points, misleading_choices.
- Labels: AI-assisted human annotation. Answers are human paraphrases of public reader notes, validated by literature experts; misleading_choices are distractors for a multiple-choice form.
- Citation: Zhou et al., "The Essence of Contextual Understanding in Theory of Mind: A Study on Question Answering with Story Characters", ACL 2025 (arXiv 2501.01705).
