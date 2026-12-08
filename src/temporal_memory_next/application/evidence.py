"""Assemble a query evidence package from an already visible memory view."""

from temporal_memory_next.graph.paths import find_qualified_paths
from temporal_memory_next.graph.projection import entity_node_id, project
from temporal_memory_next.memory.identity import matches_context
from temporal_memory_next.memory.conditions import Conditional, Unconditional, condition_key
from temporal_memory_next.memory.project_scope import project_scoped_content, record_project
from temporal_memory_next.retrieval.contracts import CandidateSet, QueryBinding
from temporal_memory_next.temporal.qualify import qualify, qualify_path

from .contracts import EvidencePackage, EvidenceQualification, EvidenceUsage, PathQualification


def _condition_gap(actual, need):
    requested = need.condition
    if requested is None:
        if actual is None or isinstance(actual, Unconditional) or need.as_stated or need.modality == "plan":
            return None
        return "unknown", "condition_not_established"
    if actual is None:
        return "unknown", "condition_unknown"
    if isinstance(requested, Unconditional):
        return None if isinstance(actual, Unconditional) else ("not_applicable", "condition_mismatch")
    if isinstance(actual, Unconditional):
        # The asserted fact has no condition to discharge.
        return None
    if (not isinstance(requested, Conditional) or requested.proposition is None
            or not isinstance(actual, Conditional) or actual.proposition is None):
        return "unknown", "condition_unresolved"
    if condition_key(requested) != condition_key(actual):
        return "not_applicable", "condition_mismatch"
    return None


def _qualification(record, content, need, scope, *, terminal=True, time_rule=qualify):
    """Apply explicit query constraints once; T retains ownership of time."""
    status, reason = "supported", "query_attributes_match"
    if need.modality and content.modality != need.modality:
        status, reason = "not_applicable", "modality_mismatch"
    elif need.polarity and content.polarity != need.polarity:
        status, reason = "not_applicable", "polarity_mismatch"
    elif not need.as_stated and not need.modality and content.modality in ("plan", "hypothesis"):
        status, reason = "unknown", "modality_not_requested"
    elif not need.as_stated and not need.polarity and content.polarity != "affirmed":
        status, reason = "unknown", "polarity_not_requested"
    elif condition_gap := _condition_gap(content.condition, need):
        status, reason = condition_gap
    elif terminal and need.object_type and content.object_type != need.object_type:
        status, reason = ("unknown", "object_type_unresolved") if content.object_type is None else ("not_applicable", "object_type_mismatch")
    elif not matches_context(need.context, content.context):
        status, reason = "not_applicable", "context_mismatch"
    if status == "supported":
        time = time_rule(content.time, scope)
        status, reason = time.status, time.reason
        if status == "supported" and not record.supporting_source_ids:
            status, reason = "unknown", "direct_source_unresolved"
    return EvidenceQualification(memory_id=record.memory_id, version_id=record.current_version_id,
                                 source_ids=record.supporting_source_ids, status=status, reason=reason)


def build_evidence(*, need, visible, candidates: CandidateSet, binding: QueryBinding, scope, sources,
                   project_name=None, project_links=None, path_time_rule=qualify_path, edge_time_rule=qualify) -> EvidencePackage:
    qualifications, supported, uncertain = {}, set(), set()
    paths, path_qualifications, gaps = [], [], list(binding.gaps)
    accepted = project_links.accepted if project_links is not None else {}

    def qualify_record(record, *, terminal=True, time_rule=qualify):
        content = record.content
        if project_name:
            content = project_scoped_content(content, project_name, accepted)
        return _qualification(record, content, need, scope, terminal=terminal, time_rule=time_rule)

    for record in candidates.candidates:
        q = qualify_record(record)
        qualifications[q.version_id] = q
        if q.status == "supported":
            supported.add(q.version_id)
        elif q.status == "unknown":
            uncertain.add(q.version_id)

    for request in binding.paths:
        records = tuple(r for r in visible if r.current_version_id in request.version_ids)
        results = find_qualified_paths(project(records, include_context=False), records, scope,
                                       start=entity_node_id(request.start), target=entity_node_id(request.target),
                                       max_hops=2, time_rule=path_time_rule)
        if not results:
            gaps.append("path_not_connected")
        for path, time in results:
            steps = tuple(r for r in records if r.current_version_id in path.version_ids)
            checks = tuple(qualify_record(r, terminal=r.content.object == request.target,
                                          time_rule=edge_time_rule) for r in steps)
            qualifications.update((q.version_id, q) for q in checks)
            status, reason = time.status, time.reason
            for priority in ("not_applicable", "unknown"):
                bad = next((q for q in checks if q.status == priority), None)
                if bad and status != "not_applicable":
                    status, reason = bad.status, bad.reason
                    break
            paths.append(path)
            path_qualifications.append(PathQualification(
                edge_ids=path.edge_ids, memory_ids=path.memory_ids, version_ids=path.version_ids,
                status=status, reason=reason, source_ids=time.source_ids,
            ))
            if status == "supported":
                supported.update(path.version_ids)
            elif status == "unknown":
                uncertain.update(path.version_ids)

    qualified = tuple(r for r in visible if r.current_version_id in supported)
    witness_ids = uncertain - supported
    attribute_reasons = {"condition_unknown", "condition_unresolved", "condition_not_established", "modality_not_requested",
                         "polarity_not_requested", "object_type_unresolved", "direct_source_unresolved"}
    attribute_gaps = {q.reason for q in qualifications.values() if q.status == "unknown" and q.reason in attribute_reasons}
    if not qualified:
        mismatches = [q for q in qualifications.values() if q.status == "not_applicable"
                      and q.reason in {"modality_mismatch", "polarity_mismatch"}]
        if not gaps and not attribute_gaps:
            if witness_ids:
                gaps.append("path_time_not_proven" if binding.paths else "time_not_proven")
            elif not mismatches:
                gaps.append("no_supported_path" if binding.paths else "no_matching_memory")
        witness_ids.update(q.version_id for q in mismatches)
        gaps.extend(q.reason for q in mismatches)
    witnesses = tuple(r for r in visible if r.current_version_id in witness_ids)
    gaps.extend(sorted(attribute_gaps))
    unresolved = sum(q.reason == "object_type_unresolved" for q in qualifications.values())
    coverage = candidates.coverage.model_copy(update={
        "returned_count": len(qualifications),
        "matched_count": None if candidates.coverage.truncated else len(qualifications),
        "unresolved_type_count": unresolved,
        "enumeration_complete": candidates.coverage.enumeration_complete and not unresolved and not attribute_gaps,
    })
    gaps = tuple(dict.fromkeys(gaps))
    status = "supported" if qualified else "unknown"
    if gaps and qualified:
        status = "partial"
    if len({item.memory_id for item in qualified}) < len(qualified):
        status, gaps = "conflicting", (*gaps, "overlapping_state_versions")
    if coverage.truncated and (need.wants_list or not qualified):
        status = "partial" if status == "supported" else status
        gaps = (*gaps, "candidate_scope_truncated")
    if coverage.unresolved_type_count:
        status = "partial" if status == "supported" else status
        gaps = tuple(dict.fromkeys((*gaps, "object_type_unresolved")))

    # A project name can select a fact without appearing in its original wording.
    # Keep the identity dependency beside that fact and preserve both originals.
    dependencies = {}
    identity_dependencies = {}
    for fact in (*qualified, *witnesses):
        name = record_project(fact.content, accepted) if accepted else None
        if name in accepted:
            identity_dependencies[fact.current_version_id] = tuple(link.current_version_id for link in accepted[name])
        for link in accepted.get(name, ()):
            dependencies[link.current_version_id] = (link, "supported", "project_alias_support")
    witness_records = {record.current_version_id: record for record in witnesses}
    for version, (link, qualification, reason) in dependencies.items():
        if version not in supported:
            witness_records[version] = link
            qualifications[version] = EvidenceQualification(memory_id=link.memory_id, version_id=version,
                source_ids=link.supporting_source_ids, status=qualification, reason=reason)
    witnesses = tuple(witness_records.values())
    provenance, usage = _source_usage(qualified, witnesses, sources)
    return EvidencePackage(
        known_as_of=scope.known_as_of, records=qualified, witnesses=witnesses,
        qualifications=tuple(qualifications.values()),
        paths=tuple(paths), path_qualifications=tuple(path_qualifications), coverage=coverage, status=status, gaps=gaps,
        provenance_sources=provenance, usage=usage, identity_dependencies=identity_dependencies,
    )


def _source_usage(facts, witnesses, sources):
    source_ids = {sid for row in (*facts, *witnesses) for sid in row.source_ids}
    provenance = tuple(sorted((source for source in sources if source.source_id in source_ids),
                              key=lambda source: source.source_id))
    return provenance, EvidenceUsage(
        fact_count=len(facts), memory_count=len({row.memory_id for row in facts}),
        provenance_source_count=len(provenance), source_char_count=sum(len(s.text) for s in provenance),
    )


def clarify_project_identity(evidence, declarations, sources):
    if evidence.records or not declarations:
        return evidence
    witnesses = {row.current_version_id: row for row in (*evidence.witnesses, *declarations)}
    qualifications = {q.version_id: q for q in evidence.qualifications}
    for row in declarations:
        qualifications[row.current_version_id] = EvidenceQualification(
            memory_id=row.memory_id, version_id=row.current_version_id, source_ids=row.supporting_source_ids,
            status="conflicting", reason="project_alias_conflict",
        )
    provenance, usage = _source_usage(evidence.records, witnesses.values(), sources)
    return evidence.model_copy(update={
        "status": "needs_clarification", "witnesses": tuple(witnesses.values()),
        "qualifications": tuple(qualifications.values()), "provenance_sources": provenance, "usage": usage,
        "coverage": evidence.coverage.model_copy(update={"enumeration_complete": False}),
        "gaps": (*evidence.gaps, "project_alias_conflict"),
    })
