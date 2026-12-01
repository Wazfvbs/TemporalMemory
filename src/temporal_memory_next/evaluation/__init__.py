"""Evaluation hooks for the independent backend."""

from .runner import RunResult, run_case
from .scorer import ScoreResult, score

__all__ = ["RunResult", "ScoreResult", "run_case", "score"]
