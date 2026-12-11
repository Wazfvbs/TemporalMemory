"""Read-only clarification context for an already qualified answer."""

from difflib import SequenceMatcher
from unicodedata import name

from temporal_memory_next.memory.identity import matches_context


_WEAK_TOPIC_CHARS = frozenset("的了在是和与及或有为个这那某年月日光号时分秒")
_HAN_NAMES = ("CJK UNIFIED IDEOGRAPH-", "CJK COMPATIBILITY IDEOGRAPH-")


def _topic_similarity(query, value):
    matcher = SequenceMatcher(None, query, value, autojunk=False)
    # A shared date alone can also exceed the fuzzy-match threshold on short labels.
    matched = (query[start:start + size] for start, _, size in matcher.get_matching_blocks())
    if any(char.isalpha() and char not in _WEAK_TOPIC_CHARS for block in matched for char in block):
        return matcher.ratio()
    return 0.0


def _topic_matches(need, content):
    if need.object and need.object in (content.object, content.subject):
        return True
    relation = need.relation or ""
    for i in range(len(relation) - 1):
        gram = relation[i:i + 2]
        if all(c not in _WEAK_TOPIC_CHARS and name(c, "").startswith(_HAN_NAMES) for c in gram):
            if gram in content.relation or gram in content.object:
                return True
    pairs = [(query, value) for query, value in
             ((need.relation, content.relation), (need.object, content.object)) if query]
    if not pairs:
        return False
    score = sum(_topic_similarity(query, value) for query, value in pairs)
    return score / len(pairs) >= 0.35


def _relevant_clarifications(need, visible_pending, evidence, sources, *, subject_aliases=(), retriever=None):
    """Select pending topics without treating a shared subject or self-alias as a topic."""
    if not visible_pending:
        return evidence, ()
    source_map = {s.source_id: s for s in sources}
    fact_ids = {r.memory_id for r in evidence.records}
    evidence_ids = fact_ids | {r.memory_id for r in evidence.witnesses} | {q.memory_id for q in evidence.qualifications}
    related, for_embedding = [], []
    overlaps_fact = False
    for item in visible_pending:
        proposal = item.deferred.proposal
        explicit_targets = {mid for mid in (proposal.target_memory_id, item.comparison.target_memory_id) if mid}
        target_ids = explicit_targets
        if not target_ids and item.deferred.reason != "change_candidate_scope_truncated":
            target_ids = {c.memory_id for c in item.candidates}
        if target_ids & evidence_ids:
            related.append(item)
            overlaps_fact |= bool(target_ids & fact_ids)
        elif not evidence.records or need.wants_list:
            content = proposal.content
            if not matches_context(need.context, content.context):
                continue
            if need.object_type and content.object_type not in (None, need.object_type):
                continue
            if _topic_matches(need, content):
                related.append(item)
            elif getattr(retriever, "embedding", None) is not None:
                for_embedding.append(item)

    if for_embedding:
        contents = tuple(item.deferred.proposal.content for item in for_embedding)
        scores = retriever.embedding_similarities(need, contents)
        related.extend(item for item, score in zip(for_embedding, scores, strict=True) if score >= 0.55)
    if not related:
        return evidence, ()

    def order(item):
        p = item.deferred.proposal
        s = source_map[p.source_id]
        return s.known_at, s.message_at, p.proposal_id

    summaries = []
    for item in sorted(related, key=order)[:5]:
        proposal = item.deferred.proposal
        summaries.append({
            "proposal_id": proposal.proposal_id, "reason": item.deferred.reason, "source_id": proposal.source_id,
            "message_at": source_map[proposal.source_id].message_at.isoformat(),
            "content": proposal.content.model_dump(mode="json"), "quote": proposal.evidence.model_dump(mode="json"),
        })
    gaps = tuple(dict.fromkeys((*evidence.gaps, "pending_clarification_exists")))
    status = "partial" if overlaps_fact and evidence.status == "supported" else evidence.status
    return evidence.model_copy(update={"gaps": gaps, "status": status}), tuple(summaries)
