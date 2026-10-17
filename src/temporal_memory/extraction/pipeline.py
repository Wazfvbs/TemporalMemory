"""Prepare all model output before the atomic database write boundary."""

from __future__ import annotations

from datetime import datetime

from temporal_memory.contracts import Episode, IngestRequest, SemanticAnalysis
from temporal_memory.contracts.inference import FactSnapshot, InferenceAttempt
from temporal_memory.contracts.models import StrictRecord
from temporal_memory.extraction.llm import LLMExtractor, LLMSemanticAnalyzer
from temporal_memory.extraction.structured import StructuredOutputError, digest
from temporal_memory.memory import MemoryManager
from temporal_memory.providers.base import ModelCallError
from temporal_memory.retrieval import CandidateRetriever, MockSemanticRetriever
from temporal_memory.retrieval.dense import DenseSemanticRetriever


class PreparedEpisode(StrictRecord):
    requests: tuple[IngestRequest, ...]
    attempts: tuple[InferenceAttempt, ...]


class PipelineError(RuntimeError):
    def __init__(self, code: str, attempts: tuple[InferenceAttempt, ...]):
        self.code, self.attempts = code, attempts
        super().__init__(code)


class ModelMemoryPipeline:
    def __init__(
        self, manager: MemoryManager, extractor: LLMExtractor, analyzer: LLMSemanticAnalyzer,
        retriever: DenseSemanticRetriever | None = None,
    ):
        self.manager, self.extractor, self.analyzer, self.retriever = manager, extractor, analyzer, retriever

    def prepare(self, episode: Episode, *, processed_at: datetime) -> PreparedEpisode:
        episode = Episode.model_validate_json(episode.model_dump_json())
        if processed_at.tzinfo is None or processed_at.utcoffset() is None:
            raise ValueError("processed_at must include a timezone")
        if processed_at < max(episode.recorded_at, episode.created_at):
            raise ValueError("processed_at cannot precede source times")
        snapshot = self.manager.store.list_latest(episode.user_id)
        requests, attempts = [], []
        try:
            extraction = self.extractor.extract(episode)
            attempts.extend(extraction.attempts)
            for index, extracted in enumerate(extraction.candidates):
                evidence = self.retriever.evidence(extracted.fact, snapshot) if self.retriever else None
                semantic_ids = tuple(item.fact_id for item in evidence.ranking) if evidence else ()
                recalled = CandidateRetriever(MockSemanticRetriever({extracted.fact.fact_id: semantic_ids})).retrieve(
                    extracted.fact, snapshot,
                )
                analysis, trace = self.analyzer.analyze(episode, extracted.fact, recalled.candidates)
                attempts.extend(trace)
                analysis = SemanticAnalysis.model_validate(analysis.model_dump() | {
                    "uncertain": analysis.uncertain or extracted.uncertain,
                })
                requests.append(IngestRequest(
                    request_id=f"{episode.episode_id}:{index:03}", episode=episode,
                    candidate=extracted.fact, analysis=analysis, processed_at=processed_at,
                    inference_trace=extraction.attempts + trace, retrieval_evidence=evidence,
                    extraction_evidence=extracted.evidence,
                    analysis_snapshot=tuple(FactSnapshot(
                        fact_id=fact.fact_id, payload_sha256=digest(fact.model_dump_json()),
                    ) for fact in recalled.candidates),
                ))
        except StructuredOutputError as error:
            raise PipelineError("model_output_rejected", tuple(attempts) + error.attempts) from None
        except ModelCallError as error:
            raise PipelineError(error.code, tuple(attempts)) from None
        return PreparedEpisode(requests=tuple(requests), attempts=tuple(attempts))

    def apply(self, prepared: PreparedEpisode):
        prepared = PreparedEpisode.model_validate_json(prepared.model_dump_json())
        return self.manager.ingest_batch(prepared.requests)

    def process(self, episode: Episode, *, processed_at: datetime):
        return self.apply(self.prepare(episode, processed_at=processed_at))
