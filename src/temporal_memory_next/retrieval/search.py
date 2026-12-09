"""Candidate recall and explicit structured scope reads; neither decides truth."""

from collections import defaultdict, OrderedDict
from dataclasses import dataclass
from difflib import SequenceMatcher
from math import hypot, isfinite
from threading import Lock

from temporal_memory_next.memory.identity import matches_context
from temporal_memory_next.memory.models import MemoryView
from temporal_memory_next.memory.project_aliases import PROJECT_ALIAS
from .contracts import CandidateSet, Coverage, QueryNeed

try:
    from math import sumprod as _dot_product
except ImportError:  # Python 3.11
    def _dot_product(left, right):
        return sum(a * b for a, b in zip(left, right))


@dataclass
class _Candidate:
    view: MemoryView
    priority: int
    score: float

    def order(self):
        return -self.priority, -self.score, self.view.memory_id, self.view.current_version_id


def _lexical(need, content, *, subject_aliases=()):
    subject = content.subject
    if ((need.subject == "我" and subject in subject_aliases)
            or (subject == "我" and need.subject in subject_aliases)):
        subject = need.subject
    pairs = [(a, b) for a, b in ((need.subject, subject), (need.relation, content.relation),
                                   (need.object, content.object)) if a is not None]
    score = sum(1.0 if a == b else SequenceMatcher(None, a, b).ratio() for a, b in pairs)
    if need.context:
        score += matches_context(need.context, content.context)
    return score / max(1, len(pairs) + bool(need.context))


def embedding_text(content):
    fields = [content.subject, content.relation, content.object, content.object_type,
              *(f"{name}={value}" for name, value in sorted(content.context))]
    return " | ".join(field for field in fields if field)


def _target_priority(proposal, row, alias_names):
    if proposal.target_version_id and proposal.target_version_id == row.current_version_id:
        return 4
    if (proposal.target_memory_id == row.memory_id
            or proposal.target_version_id and proposal.target_version_id in row.version_ids):
        return 3
    if row.content.relation == PROJECT_ALIAS and {row.content.subject, row.content.object} & alias_names:
        return 2
    return int(proposal.content == row.content)


def _bounded_write(proposal, ranked, limit):
    """Keep cross-name candidates with declaration context and expose literal collisions to M."""
    names = defaultdict(set)
    literal = set()
    incoming = proposal.content
    for item in ranked:
        row, content = item.view, item.view.content
        if content.relation == PROJECT_ALIAS:
            names[frozenset((content.subject, content.object))].add(row.current_version_id)
        elif ((incoming.subject, incoming.relation, incoming.object) == (content.subject, content.relation, content.object)
              and matches_context(incoming.context, content.context) and matches_context(content.context, incoming.context)):
            literal.add(row.current_version_id)
    # Splitting competing literal matches could make a duplicate appear unique.
    # This is a retrieval group, including claims with distinct times/conditions;
    # M still decides whether any of them really represent the same identity.
    if proposal.explicit_intent not in (None, "add") or len(literal) < 2:
        literal.clear()
    if len(literal) > limit:
        return []
    selected = set(literal)
    project = dict(incoming.context).get("project")
    for item in ranked:
        row, content = item.view, item.view.content
        group = {row.current_version_id}
        if content.relation != PROJECT_ALIAS:
            for left, right in ((incoming.subject, content.subject), (project, dict(content.context).get("project"))):
                if left and right and left != right:
                    group.update(names.get(frozenset((left, right)), ()))
        if len(selected | group) <= limit:
            selected.update(group)
        if len(selected) == limit:
            break
    return [item for item in ranked if item.view.current_version_id in selected]


class MemoryRetriever:
    def __init__(self, *, candidate_limit: int = 50, write_limit: int = 50, embedding=None,
                 shortlist_width: int | None = None, write_compare_limit: int | None = None,
                 list_candidate_limit: int = 200, vector_cache_size: int = 8192):
        if type(candidate_limit) is not int or candidate_limit < 1:
            raise ValueError("candidate_limit_must_be_positive")
        if type(write_limit) is not int or write_limit < 1:
            raise ValueError("write_limit_must_be_positive")
        if shortlist_width is not None and (type(shortlist_width) is not int or shortlist_width < 1):
            raise ValueError("shortlist_width_must_be_positive")
        if write_compare_limit is not None and (type(write_compare_limit) is not int or write_compare_limit < 1):
            raise ValueError("write_compare_limit_must_be_positive")
        if type(list_candidate_limit) is not int or list_candidate_limit < 1:
            raise ValueError("list_candidate_limit_must_be_positive")
        if type(vector_cache_size) is not int or vector_cache_size < 1:
            raise ValueError("vector_cache_size_must_be_positive")
        self.candidate_limit = candidate_limit
        self.write_limit = write_limit
        self.shortlist_width = shortlist_width
        self.write_compare_limit = write_compare_limit
        self.list_candidate_limit = list_candidate_limit
        self.vector_cache_size = vector_cache_size
        self.embedding = embedding
        self._vectors = OrderedDict()
        self._vector_lock = Lock()

    def find_for_write(self, proposal, records: tuple[MemoryView, ...], *, subject_aliases=()) -> CandidateSet:
        """Rank visible write references; only M decides whether they identify a target."""
        content = proposal.content
        limit = self.write_limit
        if (self.write_compare_limit is not None and proposal.explicit_intent in (None, "add")
                and content.relation != PROJECT_ALIAS):
            limit = min(limit, self.write_compare_limit)
        project = dict(content.context).get("project")
        names = {content.subject}
        if project:
            names.add(project)
        if content.relation == PROJECT_ALIAS:
            names.add(content.object)
        related = set(names)
        for row in records:
            if row.content.relation == PROJECT_ALIAS:
                pair = {row.content.subject, row.content.object}
                if pair & names:
                    related.update(pair)
        candidates = []
        reason = "write_open_recall"
        for row in records:
            priority = _target_priority(proposal, row, names)
            if len(records) > self.write_limit:
                if content.relation == PROJECT_ALIAS:
                    reason = "write_declaration_scope"
                    if row.content.relation != PROJECT_ALIAS and priority < 3:
                        continue
                elif project:
                    # Unscoped rows and declared names (including conflicting
                    # declarations) stay available to M. R does not resolve them.
                    reason = "write_project_scope"
                    other = dict(row.content.context).get("project")
                    if other and other not in related and priority < 2:
                        continue
            candidates.append(_Candidate(row, priority, _lexical(content, row.content, subject_aliases=subject_aliases)))
        if content.object not in ("我", content.subject):
            shared = [item for item in candidates if content.object in
                      (item.view.content.subject, item.view.content.object)]
            if len(shared) <= max(10, int(len(candidates) * 0.30)):
                for item in shared:
                    item.score += 0.25 * (1.0 - item.score)
        return self._rank(content, candidates, len(records), limit=limit, reason=reason, proposal=proposal)

    def recall(self, need: QueryNeed, records: tuple[MemoryView, ...], *, subject_aliases=()) -> CandidateSet:
        """Rank visible candidates within the query's context and binding budget."""
        candidates = [_Candidate(row, 0, _lexical(need, row.content, subject_aliases=subject_aliases)) for row in records
                      if not need.context or matches_context(need.context, row.content.context)]
        reason = "context_scoped_recall" if need.context else "open_candidate_recall"
        limit = self.list_candidate_limit if need.wants_list else self.candidate_limit
        return self._rank(need, candidates, len(records), limit=limit, reason=reason)

    def _rank(self, need, candidates, visible_count, *, limit, reason, proposal=None):
        candidates.sort(key=_Candidate.order)
        if self.embedding is not None and candidates:
            self._rerank(need, candidates)
            candidates.sort(key=_Candidate.order)
            reason += "_hybrid_full" if self.shortlist_width is None else "_hybrid_shortlist"
        if len(candidates) <= limit:
            selected = candidates
        elif proposal is not None:
            selected = _bounded_write(proposal, candidates, limit)
        else:
            selected = candidates[:limit]
        truncated = len(selected) < len(candidates)
        return CandidateSet(
            candidates=tuple(item.view for item in selected),
            scores=tuple((item.view.memory_id, 2.0 * item.priority + item.score) for item in selected),
            coverage=Coverage(visible_count=visible_count, matched_count=None if truncated else len(candidates),
                              returned_count=len(selected), truncated=truncated,
                              enumeration_complete=not truncated, reason=reason),
        )

    def _rerank(self, need, candidates):
        # The shortlist is independent of cache contents and of other sessions.
        width = self.shortlist_width or len(candidates)
        shortlist = candidates[:width]
        similarities = self.embedding_similarities(need, (item.view.content for item in shortlist))
        for item, cosine in zip(shortlist, similarities):
            item.score = 0.20 * item.score + 0.40 * (1.0 + cosine)
        for item in candidates[width:]:
            item.score *= 0.20

    def _embed_missing_locked(self, requested):
        missing = [text for text in requested if text not in self._vectors]
        updates = {}
        dimensions = len(next(iter(self._vectors.values()))) if self._vectors else None
        batch_size = min(32, getattr(self.embedding, "max_batch_size", 32))
        for start in range(0, len(missing), batch_size):
            batch = missing[start:start + batch_size]
            vectors = self.embedding.embed(batch)
            if len(vectors) != len(batch):
                raise ValueError("embedding_response_count")
            dimensions = dimensions or len(vectors[0])
            for text, vector in zip(batch, vectors):
                if not vector or not all(isfinite(value) for value in vector):
                    raise ValueError("embedding_invalid_vector")
                if len(vector) != dimensions:
                    raise ValueError("embedding_dimension_mismatch")
                norm = hypot(*vector) or 1.0
                if not isfinite(norm):
                    raise ValueError("embedding_invalid_vector")
                updates[text] = tuple(value / norm for value in vector)
        self._vectors.update(updates)
        for text in requested:
            self._vectors.move_to_end(text)

    def warm_embeddings(self, contents) -> None:
        if self.embedding is None:
            return
        texts = dict.fromkeys(embedding_text(content) for content in contents)
        with self._vector_lock:
            self._embed_missing_locked(texts)
            while len(self._vectors) > self.vector_cache_size:
                self._vectors.popitem(last=False)

    def embedding_similarities(self, need, contents) -> tuple[float, ...]:
        """Cosine scores in input order, sharing the validated vector cache used for recall."""
        texts = tuple(embedding_text(content) for content in contents)
        if not texts:
            return ()
        query = embedding_text(need)
        requested = dict.fromkeys((query, *texts))
        with self._vector_lock:
            self._embed_missing_locked(requested)
            query_vector = self._vectors[query]
            scores = tuple(_dot_product(query_vector, self._vectors[text]) for text in texts)
            # One request may score more distinct texts than fit in the LRU.
            while len(self._vectors) > self.vector_cache_size:
                self._vectors.popitem(last=False)
            return scores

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
        """Bounded exact-field lookup for structured clients and diagnostic comparisons."""
        matches, unresolved = self._matches(need, records)
        return self._result(matches, len(records), limit=self.candidate_limit,
                            unresolved=unresolved, reason="bounded_query_scope")

    def read_full_scope(self, need: QueryNeed, records: tuple[MemoryView, ...]) -> CandidateSet:
        """Enumerate explicit field matches in an already visible view, without model binding."""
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
