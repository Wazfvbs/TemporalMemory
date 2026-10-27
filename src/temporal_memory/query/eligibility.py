"""Query-level temporal qualification.

The state and graph engines keep their strict temporal semantics.  This module
decides whether an answer-facing query may use a semantically grounded
observation when the user did not request a specific fact date.  It never
changes stored records or the engine's nested path/resolution evidence.
"""

from __future__ import annotations

from typing import Any


_TEMPORAL_ONLY_GAPS = {
    "no_positive_state_evidence",
    "no_evidence_covers_requested_day",
    "unknown_bounds_do_not_imply_continuity",
}


def _is_explicit_time(spec) -> bool:
    """Strict history/date requests must retain the engine's time gate."""

    return spec.mode == "strict_history" or spec.valid_on is not None


def _qualify_state(result: dict[str, Any], spec) -> dict[str, Any] | None:
    if result.get("kind") != "state" or result.get("status") != "unknown":
        return None
    resolution = ((result.get("decision") or {}).get("resolution") or {})
    gaps = set(resolution.get("gaps", []))
    if not gaps or not gaps <= _TEMPORAL_ONLY_GAPS:
        return None
    evidence = result.get("evidence") or []
    values = set()
    for item in evidence:
        assertion = item.get("assertion") or {}
        memory = assertion.get("memory") or {}
        condition_ok = (
            (spec.condition is None and assertion.get("condition_scope") == "unconditional")
            or (spec.condition is not None and assertion.get("condition_scope") == "conditional"
                and memory.get("condition") == spec.condition
                and spec.condition in (spec.satisfied_conditions or []))
        )
        if (assertion.get("content_status") != "explicit"
                or assertion.get("polarity") != "affirmed"
                or not condition_ok
                or memory.get("modality") not in {"current_fact", "historical_fact"}
                or set(assertion.get("uncertainty_dimensions", [])) & {"content", "condition", "modality"}):
            return None
        values.add(memory.get("object"))
    if len(values) != 1 or None in values:
        return None
    value = next(iter(values))
    return {
        **result,
        "status": "supported",
        "answer": value,
        "engine_status": "unknown",
        "temporal_qualification": "relaxed_unknown",
        "temporal_notice": "temporal_bounds_unverified",
        "gaps": list(dict.fromkeys([*result.get("gaps", []), "temporal_bounds_unverified"])),
    }


def _qualify_graph(result: dict[str, Any], spec) -> dict[str, Any] | None:
    if result.get("kind") != "graph" or result.get("status") != "uncertain_evidence":
        return None
    answer = result.get("result") or {}
    paths = answer.get("paths") or []
    edges = {edge.get("id"): edge for edge in ((result.get("graph") or {}).get("edges") or [])}
    if not paths or answer.get("incomplete"):
        return None
    # Promote only paths whose uncertainty is temporal.  Conditions, state
    # conflicts and non-factual modalities remain blocking evidence gaps.
    for path in paths:
        if "negative_evidence_requires_review" in path.get("reasons", []):
            return None
        if path.get("condition_status") != "supported" or path.get("temporal_status") != "unknown":
            return None
        for step in path.get("steps", []):
            edge = edges.get(step.get("edge_id"))
            if edge is None or edge.get("state_status") not in {"supported", "not_applicable"}:
                return None
            if edge.get("condition_status") != "supported" or edge.get("temporal_status") != "unknown":
                return None
    return {
        **result,
        "status": "evidence_found",
        "answer": "找到有证据的关联路径。",
        "engine_status": "uncertain_evidence",
        "temporal_qualification": "relaxed_unknown",
        "temporal_notice": "temporal_bounds_unverified",
        "gaps": list(dict.fromkeys([*result.get("gaps", []), "temporal_bounds_unverified"])),
    }


def qualify_result(result: dict[str, Any], spec) -> dict[str, Any]:
    """Apply answer-facing temporal policy without weakening the engines."""

    if _is_explicit_time(spec):
        return {**result, "temporal_qualification": "explicit_required"}
    qualified = _qualify_state(result, spec) or _qualify_graph(result, spec)
    return qualified or {**result, "temporal_qualification": "implicit_latest"}

