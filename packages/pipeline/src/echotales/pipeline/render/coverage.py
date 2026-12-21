"""Checks that the text sent to a renderer retains all protected clauses."""
from __future__ import annotations


def protected_coverage(prompt: str, protected: dict[str, str]) -> dict[str, bool]:
    if not isinstance(protected, dict) or any(not isinstance(k, str) or not isinstance(v, str) or not v.strip() for k, v in protected.items()):
        raise ValueError('protected must map strings to nonempty strings')
    coverage = {key: value in prompt for key, value in protected.items()}
    if not all(coverage.values()):
        raise ValueError(f"protected prompt clauses missing: {[k for k, ok in coverage.items() if not ok]}")
    return coverage


def chat_template_tokens(tokenizer: object, prompt: str, *, thinking: bool) -> int:
    """Use the same chat template and special tokens as the actual encoder."""
    text = tokenizer.apply_chat_template([{'role': 'user', 'content': prompt}], tokenize=False,
                                         add_generation_prompt=True, enable_thinking=thinking)
    ids = tokenizer(text, add_special_tokens=True, truncation=False)['input_ids']
    if ids and isinstance(ids[0], list):
        ids = ids[0]
    return len(ids)


def check_token_limit(tokenizer: object, prompt: str, *, thinking: bool, limit: int = 512) -> int:
    """Reject truncation using the backend's actual chat template and tokenizer."""
    count = chat_template_tokens(tokenizer, prompt, thinking=thinking)
    if count > limit:
        raise ValueError(f'prompt has {count} template tokens; backend limit is {limit}')
    return count
