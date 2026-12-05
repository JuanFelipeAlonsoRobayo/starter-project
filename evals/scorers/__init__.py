"""Scorers y juez de fundamentación para la evaluación de deduplicación (H007)."""

from evals.scorers.dedup_scorers import (
    DEFAULT_JUDGE_MODEL,
    DEDUP_RATIONALE_INSTRUCTIONS,
    JUDGE_NAME,
    build_dedup_rationale_judge,
    duplicate_decision_exact,
    short_circuit_strategy,
)

__all__ = [
    "DEFAULT_JUDGE_MODEL",
    "DEDUP_RATIONALE_INSTRUCTIONS",
    "JUDGE_NAME",
    "build_dedup_rationale_judge",
    "duplicate_decision_exact",
    "short_circuit_strategy",
]
