"""Write use case for the independent backend."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Callable

from temporal_memory_next.memory.models import SourceMessage, ComparisonResult
from temporal_memory_next.memory.clarifications import Clarification, offered_targets
from temporal_memory_next.memory.service import MemoryService
from temporal_memory_next.memory.subject_aliases import SelfAliases
from temporal_memory_next.retrieval.search import MemoryRetriever
from temporal_memory_next.semantic.tasks import SemanticAdapter, declares_keyword
from temporal_memory_next.temporal.models import QueryTimeScope

from .contracts import ProposalProgress, WriteResult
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
        outcomes = {}
        snapshot = None
        extract_options = {}

        def progress(status):
            return WriteResult(source=source, source_saved=source_saved, status=status,
                               changes=tuple(changes), commits=tuple(commits), warnings=warnings,
                               deferred=tuple(deferred), proposals=proposals, comparisons=tuple(comparisons),
                               pending_proposal_ids=tuple(pending), proposal_progress=tuple(
                                   ProposalProgress(proposal_id=item.proposal_id,
                                                    status=outcomes.get(item.proposal_id, "pending"))
                                   for item in proposals))

        try:
            with stages.step("source") as step:
                self.store.save_source(source)
                source_saved = True
                step.artifact_ids = (source.source_id,)
                if declares_keyword(self.semantic.extract, "context_sources"):
                    snapshot = self.store.read_snapshot(source.session_id)
                    previous = (s for s in snapshot.sources
                                if s.source_id != source.source_id and s.known_at <= source.known_at)
                    extract_options["context_sources"] = tuple(sorted(
                        previous, key=lambda s: (s.known_at, s.message_at, s.source_id))[-3:])
            with stages.step("semantic") as step:
                batch = self.semantic.extract(source, **extract_options)
                proposals, warnings = batch.proposals, batch.warnings
                pending = [item.proposal_id for item in proposals]
                step.artifact_ids = tuple(pending)
            batch_warmed = False
            for index, proposal in enumerate(proposals):
                pid = proposal.proposal_id
                with stages.step("retrieval", proposal_id=pid) as step:
                    if snapshot is None:
                        snapshot = self.store.read_snapshot(source.session_id)
                    scope = QueryTimeScope(reference_at=self.clock(), known_as_of=source.known_at)
                    visible = self.memory.select_write_view(snapshot, proposal, scope)
                    if not batch_warmed and visible and len(proposals) - index > 1:
                        warm = getattr(self.retriever, "warm_embeddings", None)
                        if callable(warm):
                            warm(tuple(item.content for item in proposals[index:]))
                            batch_warmed = True
                    find = self.retriever.find_for_write
                    options = {}
                    if declares_keyword(find, "subject_aliases"):
                        aliases = SelfAliases.from_visible(visible, sources=snapshot.sources)
                        if proposal.content.subject == "我" or proposal.content.subject in aliases.accepted:
                            options["subject_aliases"] = aliases.names
                    candidates = find(proposal, visible, **options)
                    step.artifact_ids = tuple(item.memory_id for item in candidates.candidates)
                with stages.step("identity", proposal_id=pid) as step:
                    compare_needed = self.memory.needs_comparison(proposal, candidates.candidates)
                    step.artifact_ids = (pid,)
                truncated = candidates.coverage.truncated
                truncated_revision = truncated and proposal.explicit_intent in ("correct", "change", "withdraw")
                if compare_needed and not truncated_revision:
                    with stages.step("comparison", proposal_id=pid) as step:
                        comparison = self.semantic.compare(proposal, candidates.candidates)
                        step.artifact_ids = (pid,)
                else:
                    if truncated_revision or (truncated and not candidates.candidates):
                        # An empty bounded pool can conceal a group of competing exact matches.
                        comparison = ComparisonResult(relation="uncertain", reason="candidate_scope_truncated")
                    else:
                        comparison = ComparisonResult(reason="local_identity_or_empty_candidates")
                    stages.skip("comparison", proposal_id=pid, artifact_ids=(pid,))
                comparisons.append(comparison)
                with stages.step("decision", proposal_id=pid) as step:
                    if proposal.source_id != source.source_id or proposal.session_id != source.session_id:
                        raise ValueError("proposal_source_mismatch")
                    decision = self.memory.propose_change(proposal, candidates.candidates, comparison,
                                                         recorded_at=self.clock(), complete=not truncated,
                                                         sources=snapshot.sources, snapshot=snapshot)
                    step.artifact_ids = (pid,)
                    version = decision.already_supported_version_id
                    if version is not None:
                        # This branch has no commit to validate the quoted span.
                        quote = proposal.evidence
                        if (quote.end > len(source.text) or source.text[quote.start:quote.end] != quote.text
                                or proposal.raw_text != source.text):
                            raise ValueError("evidence_quote_does_not_match_source")
                        warnings += (f"source_already_supports_version:{pid}:{version}",)
                        outcomes[pid] = "already_supported"
                        pending.remove(pid)
                        step.artifact_ids = (pid, version)
                if version is not None:
                    stages.skip("commit", proposal_id=pid, artifact_ids=(version,))
                    continue
                if decision.deferred:
                    with stages.step("clarification", proposal_id=pid) as step:
                        self.store.save_clarification(Clarification(
                            deferred=decision.deferred, comparison=comparison,
                            candidates=offered_targets(candidates.candidates, snapshot)))
                        deferred.append(decision.deferred)
                        outcomes[pid] = "needs_clarification"
                        pending.remove(pid)
                        step.artifact_ids = (pid,)
                    stages.skip("commit", proposal_id=pid)
                    continue
                with stages.step("commit", proposal_id=pid) as step:
                    change_set = decision.change_set
                    commit = self.memory.apply_change(change_set, self.store)
                    snapshot = None
                    changes.extend(change_set.changes)
                    commits.append(commit)
                    if any(change.reason == "new_memory_bounded_scope" for change in change_set.changes):
                        warnings += (f"bounded_write_scope:{pid}",)
                    outcomes[pid] = "committed"
                    pending.remove(pid)
                    step.artifact_ids = commit.memory_ids
        except StageFailure as exc:
            if exc.error.proposal_id is not None:
                outcomes[exc.error.proposal_id] = "failed"
            exc.result = progress("partial" if commits else "incomplete")
            raise
        return progress("partial" if deferred and commits else "needs_clarification" if deferred else "completed")

