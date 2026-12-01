"""Candidate recall and explicit structured scope reads; neither decides truth."""

from difflib import SequenceMatcher

from temporal_memory_next.memory.identity import matches_context
from temporal_memory_next.memory.models import MemoryView
from .contracts import CandidateSet, Coverage, QueryNeed


class MemoryRetriever:
    def __init__(self, *, candidate_limit: int = 50):
        if candidate_limit < 1:
            raise ValueError("candidate_limit_must_be_positive")
        self.candidate_limit = candidate_limit

    def find_for_write(self, proposal, records: tuple[MemoryView, ...]) -> CandidateSet:
        # M needs the full visible pool to compare identities across scopes.
        need = QueryNeed(subject=proposal.content.subject, relation=proposal.content.relation,
                         object=proposal.content.object, wants_list=True)
        return self.recall(need, records)

    def recall(self, need: QueryNeed, records: tuple[MemoryView, ...]) -> CandidateSet:
        def score(record):
            content = record.content
            pairs = ((need.subject, content.subject), (need.relation, content.relation), (need.object, content.object))
            return sum(SequenceMatcher(None, a, b).ratio() for a, b in pairs if a is not None)
        # Scope is already required by evidence qualification. Apply the same
        # predicate before ranking so other projects cannot displace usable facts.
        scored = [
            (row, score(row)) for row in records
            if not need.context or matches_context(need.context, row.content.context)
        ]
        scored.sort(key=lambda item: (-item[1], item[0].memory_id, item[0].current_version_id))
        selected = scored if need.wants_list else scored[:self.candidate_limit]
        truncated = len(selected) < len(scored)
        return CandidateSet(
            candidates=tuple(row for row, _ in selected),
            scores=tuple((row.memory_id, value) for row, value in selected),
            coverage=Coverage(
                visible_count=len(records), returned_count=len(selected), truncated=truncated,
                enumeration_complete=not truncated,
                reason="context_scoped_recall" if need.context else "open_candidate_recall",
            ),
        )

    @staticmethod
    def _matches(need: QueryNeed, records: tuple[MemoryView, ...]):
        matches, unresolved = [], 0
        for item in records:
            content = item.content
            if any(expected is not None and expected != actual for expected, actual in (
                (need.relation, content.relation), (need.subject, content.subject),
                (need.object, content.object),
            )):
                continue
            if not matches_context(need.context, content.context):
                continue
            if need.object_type and content.object_type != need.object_type:
                unresolved += int(content.object_type is None)
                continue
            matches.append(item)
        return tuple(matches), unresolved

    def find_for_query(self, need: QueryNeed, records: tuple[MemoryView, ...]) -> CandidateSet:
        matches, unresolved = self._matches(need, records)
        return self._result(matches, len(records), limit=self.candidate_limit,
                            unresolved=unresolved, reason="bounded_query_scope")

    def read_full_scope(self, need: QueryNeed, records: tuple[MemoryView, ...]) -> CandidateSet:
        matches, unresolved = self._matches(need, records)
        return self._result(matches, len(records), limit=None, unresolved=unresolved, reason="full_scope")

    @staticmethod
    def _result(records, visible_count, *, limit, reason, unresolved=0):
        ordered = tuple(sorted(records, key=lambda item: (
            item.content.relation, item.content.object, item.memory_id, item.current_version_id,
        )))
        selected = ordered if limit is None else ordered[:limit]
        truncated = len(selected) < len(ordered)
        return CandidateSet(
            candidates=selected, scores=tuple((item.memory_id, 1.0) for item in selected),
            coverage=Coverage(visible_count=visible_count, matched_count=len(ordered),
                              returned_count=len(selected), truncated=truncated,
                              unresolved_type_count=unresolved,
                              enumeration_complete=not truncated and unresolved == 0, reason=reason),
        )
