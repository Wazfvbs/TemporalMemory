"""Independent query-level checks on annotated predictions, with explicit missingness."""

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class AnnotatedClaim:
    subject: str
    relation: str
    value: str
    modality: str
    polarity: str


@dataclass(frozen=True)
class ExpectedQuery:
    claims: frozenset[AnnotatedClaim]
    sufficient_groups: tuple[frozenset[str], ...]
    visible_sources: frozenset[str]
    unknown: bool = False


@dataclass(frozen=True)
class AnnotatedPrediction:
    status: Literal["answered", "partial", "unknown", "needs_clarification", "error"]
    claims: frozenset[AnnotatedClaim] = frozenset()
    citations: frozenset[str] = frozenset()


def check_query(expected: ExpectedQuery, predicted: AnnotatedPrediction | None) -> dict:
    """The caller supplies independently annotated answer claims and the source cutoff."""
    if predicted is None or predicted.status == "error":
        return {"outcome": "NOT_RUN" if predicted is None else "ERROR", "covered": False,
                "correct_unknown": False, "wrong_refusal": False, "claims_exact": None,
                "sufficient": None, "inadmissible": []}
    covered = predicted.status in ("answered", "partial")
    correct_unknown = expected.unknown and predicted.status == "unknown" and not predicted.claims
    exact = predicted.claims == expected.claims and (correct_unknown if expected.unknown else covered)
    invalid = sorted(predicted.citations - expected.visible_sources)
    sufficient = (any(group <= predicted.citations for group in expected.sufficient_groups)
                  if expected.sufficient_groups else not predicted.citations)
    qualified = exact and sufficient and not invalid and predicted.status != "partial"
    return {"outcome": "PASS" if qualified else "FAIL", "covered": covered,
            "correct_unknown": correct_unknown, "wrong_refusal": predicted.status == "unknown" and not expected.unknown,
            "claims_exact": exact, "sufficient": sufficient, "inadmissible": invalid}


def summarize_checks(rows) -> dict:
    rows = tuple(rows)
    return {"assigned": len(rows), "answered": sum(row["covered"] for row in rows),
            "wrong_refusals": sum(row["wrong_refusal"] for row in rows),
            "correct_unknowns": sum(row["correct_unknown"] for row in rows),
            **{state: sum(row["outcome"] == state for row in rows) for state in ("PASS", "FAIL", "ERROR", "NOT_RUN")}}
