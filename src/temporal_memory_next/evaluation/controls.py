"""Offline comparison controls, composed behind the same public application use cases."""

from temporal_memory_next.adapters.sqlite import stable_id
from temporal_memory_next.memory.models import MemoryChange, MemoryChangeSet, MemoryDecision
from temporal_memory_next.memory.service import MemoryService
from temporal_memory_next.retrieval.contracts import CandidateSet, Coverage
from temporal_memory_next.retrieval.search import embedding_text
from temporal_memory_next.temporal.models import TimeQualification


class AppendOnlyMemory(MemoryService):
    """One independently addressable record per input proposal. No semantic comparison."""

    def select_write_view(self, snapshot, proposal, scope):
        return ()

    def needs_comparison(self, proposal, candidates):
        return False

    def propose_change(self, proposal, candidates, comparison, *, recorded_at, snapshot, **kwargs):
        identity = stable_id("memory", proposal.session_id, proposal.proposal_id)
        for previous in snapshot.versions:
            if previous.memory_id == identity:
                return MemoryDecision(already_supported_version_id=previous.version_id)
        change = MemoryChange(kind="add", session_id=proposal.session_id, proposal=proposal,
                              reason="baseline_append_each_proposal", recorded_at=recorded_at)
        return MemoryDecision(change_set=MemoryChangeSet(changes=(change,), source_id=proposal.source_id,
                                                        session_id=proposal.session_id))


class EmbeddingOnlyRecall:
    """Exact cosine over known assertions, with the same candidate cap and text representation."""

    def __init__(self, embedding, limit):
        self.embedding, self.limit = embedding, limit
        self.vectors = {}

    def find_for_write(self, proposal, records):
        return CandidateSet(coverage=Coverage(visible_count=0, returned_count=0, matched_count=0,
                                              enumeration_complete=True, reason="append_without_comparison"))

    def recall(self, need, records):
        query = embedding_text(need)
        texts = [embedding_text(r.content) for r in records]
        missing = [text for text in dict.fromkeys([query, *texts]) if text not in self.vectors]
        for begin in range(0, len(missing), 32):
            batch = missing[begin:begin + 32]
            self.vectors.update(zip(batch, self.embedding.embed(batch), strict=True))
        # DeterministicEmbeddingAdapter returns L2-normalized vectors.
        vector = self.vectors[query]
        ranked = sorted(((sum(a*b for a, b in zip(vector, self.vectors[text], strict=True)), row)
                         for row, text in zip(records, texts, strict=True)),
                        key=lambda pair: (-pair[0], pair[1].current_version_id))
        chosen = ranked[:self.limit]
        truncated = len(chosen) < len(records)
        return CandidateSet(candidates=tuple(row for _, row in chosen),
            scores=tuple((row.memory_id, score) for score, row in chosen),
            coverage=Coverage(visible_count=len(records), returned_count=len(chosen),
                matched_count=None if truncated else len(records), truncated=truncated,
                enumeration_complete=not truncated, reason="cosine_over_all_visible_assertions"))


def omit_path_time(_annotation, _scope):
    """Experimental negative control for path edges. Direct eligibility still uses T."""
    return TimeQualification(status="supported", reason="ablation_path_time_disabled")
