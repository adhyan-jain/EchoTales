# DetectiveQA (human_anno, English subset)

- Source: https://huggingface.co/datasets/Phospheneser/DetectiveQA (Apache-2.0). Human-annotated multiple-choice questions on classic detective novels with clue and answer paragraph positions; `hf_README.md` is the dataset card.
- Local: `anno/*.json` (24 files, 154 questions, 0.4 MB) and the five novels used by `scripts/eval/detectiveqa_compare.py` in `novels/` (gitignored, copyrighted/Apache-licensed as published by the dataset). `novels_list.txt` lists all 62 English novels and sizes (total 24.7 MB, not downloaded).
- Used for the R027 secondary prefix-truncated QA proxy only.
