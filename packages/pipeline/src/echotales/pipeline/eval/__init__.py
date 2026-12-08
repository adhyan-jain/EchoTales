"""Evaluation harnesses: retriever recall, coreference scoring, and Stage A sentinel checks."""

from echotales.pipeline.eval.retriever_eval import (
    DEFAULT_KS,
    GATE_ALIAS_TYPE,
    GATE_K,
    GATE_THRESHOLD,
    EvalMode,
    RecallResult,
    RetrievalCase,
    build_gold_retrieval_cases,
    build_self_retrieval_cases,
    evaluate_recall,
    load_gold_cases,
    miss_report,
)

__all__ = [
    "DEFAULT_KS",
    "GATE_ALIAS_TYPE",
    "GATE_K",
    "GATE_THRESHOLD",
    "EvalMode",
    "RecallResult",
    "RetrievalCase",
    "build_gold_retrieval_cases",
    "build_self_retrieval_cases",
    "evaluate_recall",
    "load_gold_cases",
    "miss_report",
]
