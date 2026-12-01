"""Write use case for the independent backend."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Callable

from temporal_memory_next.memory.models import SourceMessage, ComparisonResult
from temporal_memory_next.memory.service import MemoryService
from temporal_memory_next.retrieval.search import MemoryRetriever
from temporal_memory_next.semantic.tasks import SemanticAdapter
from temporal_memory_next.temporal.models import QueryTimeScope

from .contracts import WriteResult
from .events import StageFailure, StageRecorder


class WriteApplication:
    def __init__(self, *, store, semantic: SemanticAdapter, retriever: MemoryRetriever | None = None,
                 memory: MemoryService | None = None, clock: Callable[[], datetime] | None = None):
        self.store = store
        self.semantic = semantic
        self.retriever = retriever or MemoryRetriever()
        self.memory = memory or MemoryService()
        self.clock = clock or (lambda: datetime.now(timezone.utc))

    def remember(self, source: SourceMessage, *, on_stage=None) -> WriteResult:
        stages = StageRecorder(on_stage)
        changes, commits, deferred, comparisons = [], [], [], []
        source_saved, proposals, warnings = False, (), ()
        pending = []

        def progress(status):
            return WriteResult(source=source, source_saved=source_saved, status=status,
                               changes=tuple(changes), commits=tuple(commits), warnings=warnings,
                               deferred=tuple(deferred), proposals=proposals, comparisons=tuple(comparisons),
                               pending_proposal_ids=tuple(pending))

        try:
            with stages.step("source") as step:
                self.store.save_source(source)
                source_saved = True
                step.artifact_ids = (source.source_id,)
            with stages.step("semantic") as step:
                batch = self.semantic.extract(source)
                proposals, warnings = batch.proposals, batch.warnings
                pending = [item.proposal_id for item in proposals]
                step.artifact_ids = tuple(pending)
            for proposal in proposals:
                pid = proposal.proposal_id
                with stages.step("retrieval", proposal_id=pid) as step:
                    snapshot = self.store.read_snapshot(source.session_id)
                    visible = self.memory.select_view(snapshot, QueryTimeScope(reference_at=self.clock()))
                    candidates = self.retriever.find_for_write(proposal, visible)
                    step.artifact_ids = tuple(item.memory_id for item in candidates.candidates)
                with stages.step("identity", proposal_id=pid) as step:
                    compare_needed = self.memory.needs_comparison(proposal, candidates.candidates)
                    step.artifact_ids = (pid,)
                if compare_needed:
                    with stages.step("comparison", proposal_id=pid) as step:
                        comparison = self.semantic.compare(proposal, candidates.candidates)
                        step.artifact_ids = (pid,)
                else:
                    comparison = ComparisonResult(reason="local_identity_or_empty_candidates")
                    stages.skip("comparison", proposal_id=pid, artifact_ids=(pid,))
                comparisons.append(comparison)
                with stages.step("decision", proposal_id=pid) as step:
                    if proposal.source_id != source.source_id or proposal.session_id != source.session_id:
                        raise ValueError("proposal_source_mismatch")
                    decision = self.memory.propose_change(proposal, candidates.candidates, comparison,
                                                         recorded_at=self.clock(), complete=not candidates.coverage.truncated,
                                                         sources=snapshot.sources)
                    step.artifact_ids = (pid,)
                    version = decision.already_supported_version_id
                    if version is not None:
                        # This branch has no commit to validate the quoted span.
                        quote = proposal.evidence
                        if (quote.end > len(source.text) or source.text[quote.start:quote.end] != quote.text
                                or proposal.raw_text != source.text):
                            raise ValueError("evidence_quote_does_not_match_source")
                        warnings += (f"source_already_supports_version:{pid}:{version}",)
                        pending.remove(pid)
                        step.artifact_ids = (pid, version)
                if version is not None:
                    stages.skip("commit", proposal_id=pid, artifact_ids=(version,))
                    continue
                if decision.deferred:
                    with stages.step("clarification", proposal_id=pid) as step:
                        deferred.append(decision.deferred)
                        pending.remove(pid)
                        step.artifact_ids = (pid,)
                    stages.skip("commit", proposal_id=pid)
                    continue
                with stages.step("commit", proposal_id=pid) as step:
                    change_set = decision.change_set
                    commit = self.memory.apply_change(change_set, self.store)
                    changes.extend(change_set.changes)
                    commits.append(commit)
                    pending.remove(pid)
                    step.artifact_ids = commit.memory_ids
        except StageFailure as exc:
            exc.result = progress("partial" if commits else "incomplete")
            raise
        return progress("partial" if deferred and commits else "needs_clarification" if deferred else "completed")

