"""Protocol-independent starter scorer; no gold enters online code."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ScoreResult:
    """Descriptive counts only; no claim about correctness or sufficiency."""
    case_id: str
    status: str
    version_citation_count: int
    memory_citation_count: int
    source_citation_count: int
    metric_protocol: str = "next-result-summary-v1"


def score(case_id, result) -> ScoreResult:
    return ScoreResult(case_id=case_id, status=getattr(result, "status", "unknown"),
                       version_citation_count=len(set(getattr(result, "version_citations", ()))),
                       memory_citation_count=len(set(getattr(result, "memory_citations", ()))),
                       source_citation_count=len(set(getattr(result, "source_citations", ()))))
