"""Resolve selected version references against the supplied candidate set once."""

from .contracts import CandidateSet, QueryBinding


def select_bound(binding: QueryBinding, candidates: CandidateSet) -> CandidateSet:
    available = {r.current_version_id for r in candidates.candidates}
    selected = set(binding.direct_version_ids)
    referenced = selected | {v for path in binding.paths for v in path.version_ids}
    if not referenced <= available:
        raise ValueError("binding_outside_candidates")
    if any(len(set(path.version_ids)) > 2 for path in binding.paths):
        raise ValueError("binding_path_exceeds_two_facts")
    records = tuple(r for r in candidates.candidates if r.current_version_id in selected)
    reason = candidates.coverage.reason
    coverage = candidates.coverage.model_copy(update={
        "matched_count": None if candidates.coverage.truncated else len(records),
        "returned_count": len(records), "reason": reason if reason.endswith("+graph_expand") else "semantic_version_binding",
        "enumeration_complete": candidates.coverage.enumeration_complete and not binding.gaps,
    })
    return CandidateSet(candidates=records, coverage=coverage,
                        scores=tuple((r.memory_id, 1.0) for r in records))
