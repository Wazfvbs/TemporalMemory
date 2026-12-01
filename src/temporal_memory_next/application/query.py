"""Orchestrate interpretation, visible-view retrieval, evidence and answering."""

from temporal_memory_next.memory.service import MemoryService
from temporal_memory_next.retrieval.search import MemoryRetriever
from temporal_memory_next.retrieval.binding import select_bound
from temporal_memory_next.retrieval.contracts import QueryBinding, Coverage
from temporal_memory_next.retrieval.project_query import ProjectQuery
from temporal_memory_next.semantic.tasks import SemanticAdapter
from temporal_memory_next.temporal.models import QueryTimeScope

from .answer import compose_answer
from .contracts import AnswerResult, EvidencePackage, QueryRequest
from .events import StageRecorder
from .evidence import build_evidence, clarify_project_identity


class QueryApplication:
    def __init__(self, *, store, semantic: SemanticAdapter, retriever: MemoryRetriever | None = None,
                 memory: MemoryService | None = None, evidence_builder=build_evidence):
        self.store = store
        self.semantic = semantic
        self.retriever = retriever or MemoryRetriever()
        self.memory = memory or MemoryService()
        self.evidence_builder = evidence_builder

    def ask(self, request: QueryRequest, *, on_stage=None) -> AnswerResult:
        stages = StageRecorder(on_stage)
        with stages.step("interpret"):
            need = self.semantic.interpret(request.question, reference_at=request.reference_at)
        if need.clarification_gaps:
            with stages.step("clarification"):
                evidence = EvidencePackage(status="needs_clarification", gaps=need.clarification_gaps,
                    coverage=Coverage(visible_count=0, returned_count=0, reason="clarification_required"))
                prompts = {
                    "strict_history_requires_valid_on": "请补充要查询的具体历史日期。",
                    "valid_on_requires_exact_day": "请明确要查询哪一天。",
                    "known_as_of_requires_aware_instant": "请补充获知截止的具体时刻和时区。",
                    "valid_on_requires_strict_history": "请明确是查询指定日期的历史状态，还是最新已知状态。",
                }
                result = AnswerResult(question=request.question, query_need=need,
                    status="needs_clarification", answer_mode="clarification",
                    text=" ".join(prompts.get(gap, "请补充查询条件。") for gap in need.clarification_gaps),
                    evidence=evidence)
            for stage in ("retrieval", "binding", "qualification", "answer"):
                stages.skip(stage)
            return result
        cutoffs = [at for at in (request.known_as_of, need.known_as_of) if at is not None]
        scope = QueryTimeScope(
            mode=need.mode, reference_at=request.reference_at,
            valid_on=need.valid_on,
            known_as_of=min(cutoffs) if cutoffs else None,
        )
        with stages.step("retrieval") as step:
            snapshot = self.store.read_snapshot(request.session_id)
            visible = self.memory.select_view(snapshot, scope)
            project = ProjectQuery.for_need(need, visible, snapshot.sources)
            lookup_need = project.need if project else need
            working_view = project.candidates(visible) if project else visible
            candidates = self.retriever.recall(lookup_need, working_view)
            step.artifact_ids = tuple(item.current_version_id for item in candidates.candidates)
        binding = QueryBinding()
        if candidates.candidates:
            with stages.step("binding") as step:
                binding = self.semantic.bind(request.question, lookup_need, candidates.candidates)
                direct = select_bound(binding, candidates)
                step.artifact_ids = binding.direct_version_ids
        else:
            stages.skip("binding")
            direct = candidates
        evidence_options = {}
        evidence_view = candidates.candidates
        if project:
            originals = {row.current_version_id: row for row in visible}
            evidence_view = tuple(originals[row.current_version_id] for row in candidates.candidates)
            direct = direct.model_copy(update={
                "candidates": tuple(originals[row.current_version_id] for row in direct.candidates),
            })
            evidence_options = {"project_name": project.name, "project_links": project.links}
        with stages.step("qualification") as step:
            evidence = self.evidence_builder(need=need, visible=evidence_view, candidates=direct,
                                      binding=binding, scope=scope, sources=snapshot.sources, **evidence_options)
            step.artifact_ids = tuple(item.current_version_id for item in evidence.records)
        if project and project.links.disputed and not evidence.records:
            with stages.step("alias_conflict_binding") as step:
                witnesses = self._disputed_witnesses(request.question, project, visible, originals, scope, snapshot.sources)
                evidence = clarify_project_identity(evidence, witnesses, snapshot.sources)
                step.artifact_ids = tuple(row.current_version_id for row in witnesses)
        return compose_answer(request.question, evidence, self.semantic, on_stage=on_stage).model_copy(update={
            "query_need": need, "query_binding": binding,
        })

    def _disputed_witnesses(self, question, project, visible, originals, scope, sources):
        # Test whether the disputed identity matters to this question. No fact
        # selected under this hypothesis is offered to the answer model.
        alternatives = self.retriever.recall(project.need, project.candidates(visible, disputed=True))
        if not alternatives.candidates:
            return ()
        binding = self.semantic.bind(question, project.need, alternatives.candidates)
        hypothetical = self.evidence_builder(
            need=project.need, visible=alternatives.candidates, candidates=select_bound(binding, alternatives),
            binding=binding, scope=scope, sources=sources,
        )
        versions = {row.current_version_id for row in hypothetical.records}
        return project.conflict_witnesses(versions, originals)
