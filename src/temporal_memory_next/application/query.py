"""Orchestrate interpretation, visible-view retrieval, evidence and answering."""

from temporal_memory_next.graph.paths import expand_recall_neighbors
from temporal_memory_next.memory.clarifications import visible_pending_clarifications
from temporal_memory_next.memory.identity import matches_context
from temporal_memory_next.memory.service import MemoryService
from temporal_memory_next.memory.subject_aliases import SelfAliases
from temporal_memory_next.retrieval.search import MemoryRetriever
from temporal_memory_next.retrieval.binding import select_bound
from temporal_memory_next.retrieval.contracts import QueryBinding, Coverage
from temporal_memory_next.retrieval.project_query import ProjectQuery
from temporal_memory_next.semantic.tasks import SemanticAdapter, declares_keyword
from temporal_memory_next.temporal.models import QueryTimeScope
from temporal_memory_next.temporal.qualify import knowledge_visible

from .answer import compose_answer
from .budget import budget_pages
from .contracts import AnswerResult, EvidenceBudget, EvidencePackage, QueryRequest
from .events import StageRecorder
from .evidence import build_evidence, clarify_project_identity
from .pending import _relevant_clarifications


class QueryApplication:
    def __init__(self, *, store, semantic: SemanticAdapter, retriever: MemoryRetriever | None = None,
                 memory: MemoryService | None = None, evidence_builder=build_evidence, use_graph: bool = True,
                 use_project_index: bool = True):
        self.store = store
        self.semantic = semantic
        self.retriever = retriever or MemoryRetriever()
        # Older custom retrievers expose their embedding but only implement recall/find_for_write.
        self._pending_retriever = self.retriever
        embedding = getattr(self.retriever, "embedding", None)
        if embedding is not None and not callable(getattr(self.retriever, "embedding_similarities", None)):
            self._pending_retriever = MemoryRetriever(embedding=embedding)
        self.memory = memory or MemoryService()
        self.evidence_builder = evidence_builder
        self.use_graph = use_graph
        self.use_project_index = use_project_index

    def _evidence(self, *, binding, candidates, need, **kwargs):
        if not self.use_graph and (binding.paths or (need.wants_association and not binding.direct_version_ids)):
            binding = binding.model_copy(update={"paths": (), "gaps": (*binding.gaps, "graph_disabled")})
            candidates = candidates.model_copy(update={"coverage": candidates.coverage.model_copy(
                update={"enumeration_complete": False})})
        return self.evidence_builder(binding=binding, candidates=candidates, need=need, **kwargs)

    def evidence_page(self, session_id: str, cursor: str) -> EvidencePackage:
        return EvidencePackage.model_validate_json(self.store.read_evidence_page(session_id, cursor))

    def _recall(self, need, records, alias_names, *, question, scope, sources):
        recall = self.retriever.recall
        options = {}
        if (need.subject == "我" or alias_names) and declares_keyword(recall, "subject_aliases"):
            options["subject_aliases"] = alias_names
        if declares_keyword(recall, "question"):
            options["question"] = question
        if declares_keyword(recall, "reference_at"):
            options["reference_at"] = scope.reference_at
        if declares_keyword(recall, "sources"):
            referenced = {sid for row in records for sid in row.supporting_source_ids}
            options["sources"] = tuple(s for s in sources if s.source_id in referenced
                                       and knowledge_visible(s.known_at, scope.known_as_of))
        return recall(need, records, **options)

    def _bind(self, question, need, candidates, sources, originals, alias_names):
        bind = self.semantic.bind
        options = {}
        if declares_keyword(bind, "sources"):
            source_ids = {sid for row in candidates for sid in row.supporting_source_ids}
            if originals:
                for row in candidates:
                    source_ids.update(originals[row.current_version_id].supporting_source_ids)
            options["sources"] = tuple(s for s in sources if s.source_id in source_ids)
        if alias_names and declares_keyword(bind, "subject_aliases"):
            options["subject_aliases"] = alias_names
        return bind(question, need, candidates, **options)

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
            self_aliases = SelfAliases.from_visible(visible, sources=snapshot.sources)
            alias_names = self_aliases.names if need.subject == "我" or need.subject in self_aliases.accepted else ()
            project = ProjectQuery.for_need(need, visible, snapshot.sources) if self.use_project_index else None
            lookup_need = project.need if project else need
            working_view = project.candidates(visible) if project else visible
            candidates = self._recall(lookup_need, working_view, alias_names, question=request.question,
                                      scope=scope, sources=snapshot.sources)
            if self.use_graph and candidates.coverage.truncated and candidates.candidates:
                candidates = self._expand_recall(lookup_need, working_view, candidates, alias_names)
            step.artifact_ids = tuple(item.current_version_id for item in candidates.candidates)
        originals = {row.current_version_id: row for row in visible} if project else {}
        binding = QueryBinding()
        if candidates.candidates:
            with stages.step("binding") as step:
                binding = self._bind(request.question, lookup_need, candidates.candidates, snapshot.sources,
                                     originals, alias_names)
                direct = select_bound(binding, candidates)
                step.artifact_ids = binding.direct_version_ids
        else:
            stages.skip("binding")
            direct = candidates
        evidence_options = {}
        evidence_view = candidates.candidates
        if project:
            evidence_view = tuple(originals[row.current_version_id] for row in candidates.candidates)
            direct = direct.model_copy(update={
                "candidates": tuple(originals[row.current_version_id] for row in direct.candidates),
            })
            evidence_options = {"project_name": project.name, "project_links": project.links}
        with stages.step("qualification") as step:
            evidence = self._evidence(need=need, visible=evidence_view, candidates=direct,
                                      binding=binding, scope=scope, sources=snapshot.sources, **evidence_options)
            step.artifact_ids = tuple(item.current_version_id for item in evidence.records)
        if project and project.links.disputed and not evidence.records:
            with stages.step("alias_conflict_binding") as step:
                witnesses = self._disputed_witnesses(request.question, project, visible, originals, scope,
                                                     snapshot.sources, alias_names)
                evidence = clarify_project_identity(evidence, witnesses, snapshot.sources)
                step.artifact_ids = tuple(row.current_version_id for row in witnesses)
        with stages.step("evidence_budget") as step:
            pending = ()
            read_clarifications = getattr(self.store, "clarifications", None)
            if callable(read_clarifications):
                if declares_keyword(read_clarifications, "statuses"):
                    statuses = ("pending",) if scope.known_as_of is None else ("pending", "confirmed")
                    items = read_clarifications(request.session_id, statuses=statuses)
                else:
                    items = read_clarifications(request.session_id)
                items = visible_pending_clarifications(items, snapshot.sources, scope.known_as_of)
                evidence, pending = _relevant_clarifications(
                    need, items, evidence, snapshot.sources, subject_aliases=alias_names, retriever=self._pending_retriever,
                )
            answer_inputs = {"subject_aliases": alias_names, "pending_clarifications": pending}
            pages = budget_pages(request.question, evidence, request.evidence_budget or EvidenceBudget(),
                                 semantic=self.semantic, **answer_inputs)
            if len(pages) > 1:
                self.store.save_evidence_pages(request.session_id, {
                    f"{page.page.snapshot_id}-{page.page.number}": page.model_dump_json() for page in pages[1:]
                })
            step.artifact_ids = tuple(row.current_version_id for row in pages[0].records)
        result = compose_answer(request.question, pages[0], self.semantic, on_stage=on_stage, **answer_inputs)
        return result.model_copy(update={"query_need": need, "query_binding": binding})

    @staticmethod
    def _expand_recall(need, working_view, candidates, alias_names=()):
        pool = tuple(row for row in working_view if matches_context(need.context, row.content.context))
        seeds = candidates.candidates[:10]
        existing = {row.current_version_id for row in candidates.candidates}
        # Retrieved rows outside the seeds may also be neighbors. They use no additional bind budget.
        excluded = (need.subject, *alias_names) if need.subject else alias_names
        neighbors = expand_recall_neighbors(seeds, pool, excluded_entities=excluded,
                                            max_extra=20 + len(existing) - len(seeds))
        extra = tuple(row for row in neighbors if row.current_version_id not in existing)[:20]
        if not extra:
            return candidates
        merged = candidates.candidates + extra
        truncated = len(merged) < len(pool)
        coverage = candidates.coverage.model_copy(update={
            "returned_count": len(merged), "truncated": truncated, "enumeration_complete": not truncated,
            "matched_count": None if truncated else len(merged), "reason": candidates.coverage.reason + "+graph_expand",
        })
        return candidates.model_copy(update={"candidates": merged, "coverage": coverage,
                                             "scores": candidates.scores + tuple((r.memory_id, 0.0) for r in extra)})

    def _disputed_witnesses(self, question, project, visible, originals, scope, sources, alias_names):
        # Test whether the disputed identity matters to this question. No fact
        # selected under this hypothesis is offered to the answer model.
        alternatives = self._recall(project.need, project.candidates(visible, disputed=True), alias_names,
                                    question=question, scope=scope, sources=sources)
        if not alternatives.candidates:
            return ()
        binding = self._bind(question, project.need, alternatives.candidates, sources, originals, alias_names)
        hypothetical = self._evidence(
            need=project.need, visible=alternatives.candidates, candidates=select_bound(binding, alternatives),
            binding=binding, scope=scope, sources=sources,
        )
        versions = {row.current_version_id for row in hypothetical.records}
        return project.conflict_witnesses(versions, originals)
