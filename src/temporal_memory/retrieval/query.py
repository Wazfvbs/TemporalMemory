"""Small-corpus hybrid candidate ranking. Scores never establish fact validity."""
from collections import defaultdict
import re

from temporal_memory.core.vocabulary import canonical_relation
from temporal_memory.providers.base import ModelCallError
from temporal_memory.retrieval.dense import DenseSemanticRetriever, fact_text


def _terms(text):
    result = set()
    for word in re.findall(r"[a-z0-9_]+|[\u4e00-\u9fff]+", text.casefold()):
        result.add(word)
        if re.fullmatch(r"[\u4e00-\u9fff]+", word):
            result.update(word[i:i + 2] for i in range(len(word) - 1))
    return result


class QueryCandidateRetriever:
    """Fuse attributes, literal overlap and optional existing BGE retrieval.

    The caller supplies only this user's cutoff-visible records. These limits
    bound candidate work, independently of the final answer evidence budget.
    """
    def __init__(self, embedding=None, *, limit=30, dense_limit=128):
        self.embedding, self.limit, self.dense_limit = embedding, limit, dense_limit

    def retrieve(self, question, intent, records):
        subject = intent.subject or "user"
        # An unresolved alias must remain discoverable; graph lookup also needs
        # intermediate subjects. Exact ordinary subjects can narrow early.
        if intent.operation == "recall" and (intent.subject is None or any(r.memory.subject == subject for r in records)):
            records = [r for r in records if r.memory.subject == subject]
        records = sorted(records, key=lambda r: r.assertion_id)
        by_id = {r.assertion_id: r for r in records}
        relations = {canonical_relation(v) for t in intent.relations for v in (t.text, t.meaning)}
        attributes = [r.assertion_id for r in records if
            (not relations or canonical_relation(r.memory.predicate) in relations)
            and (not intent.target or r.memory.object == intent.target)]
        query_terms = _terms(question + " " + " ".join(t.meaning for t in intent.relations))
        documents = {r.assertion_id: (fact_text(r.memory) + "；原文：" + r.evidence.evidence_text[:800])[:1200] for r in records}
        lexical_scores = {key: len(query_terms & _terms(text)) for key, text in documents.items()}
        lexical = sorted((key for key in documents if lexical_scores[key]), key=lambda k: (-lexical_scores[k], k))
        channels = {"attribute": attributes, "keyword": lexical}
        if not attributes and not lexical:
            channels["subject"] = list(documents)
        semantic = {"status": "disabled", "document_count": 0, "error": None}
        dense_truncated = False
        if self.embedding is not None and documents:
            # Lexical/attribute candidates get priority if this small-corpus
            # adapter reaches its embedding cap. Never pretend a full index exists.
            pool = list(dict.fromkeys(attributes + lexical + list(documents)))
            dense_truncated = len(pool) > self.dense_limit
            pool = pool[:self.dense_limit]
            semantic.update(document_count=len(pool))
            try:
                ranking = DenseSemanticRetriever(self.embedding, top_k=self.limit).rank(
                    question, {key: documents[key] for key in pool})
                channels["semantic"] = [r.fact_id for r in ranking]
                semantic.update(status="completed")
            except ModelCallError as error:
                semantic.update(status="failed", error=error.code)
        scores, origins = defaultdict(float), defaultdict(list)
        for channel, ids in channels.items():
            for position, key in enumerate(ids, 1):
                scores[key] += 1 / (60 + position)
                origins[key].append(channel)
        ranked = sorted(scores, key=lambda k: (-scores[k], k))
        selected = ranked[:self.limit]
        return {"protocol": "query-retrieval-v1", "visible_count": len(records),
                "candidate_limit": self.limit, "matched_count": len(ranked),
                "incomplete": len(ranked) > self.limit or dense_truncated,
                "semantic": semantic,
                "items": [{"assertion_id": key, "predicate": by_id[key].memory.predicate,
                           "score": scores[key], "channels": origins[key]} for key in selected]}
