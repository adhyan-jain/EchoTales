# MAVEN-Arg (validation split)

- Source: THU-KEG/MAVEN-Argument (Wang et al., ACL 2024), Wikipedia event argument annotation, human annotated, CC BY-SA 4.0 (per the paper's ethics section).
- File used: `validation.jsonl`, the official `valid` split as converted by HF `mneb/maven-arg` (sentence-tokenised text, `json_structures` per event type with char-offset triggers and role-typed argument spans). The official test split has withheld labels. The official Tsinghua Cloud link served an HTML page to curl, so the converted copy is used; provenance is the HF dataset card in `hf_README.md`.
- `validation.jsonl` (9 MB) is gitignored; re-download: `https://huggingface.co/datasets/mneb/maven-arg/resolve/main/data/maven_arg_validation.jsonl`.
- Domain: non-fiction (Wikipedia). It says nothing about fiction.
- Used by `scripts/eval/maven_arg_eval.py` (R030).
