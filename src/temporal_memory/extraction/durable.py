"""Explicit assertion-v2 ingestion: source, diagnostics and claims survive failure.

Model work happens outside write transactions. Accepted facts still use the
existing atomic batch writer; assertion records are evidence, not accepted facts.
"""

from __future__ import annotations

from datetime import datetime
from threading import RLock
from uuid import uuid4

from temporal_memory.contracts import Episode
from temporal_memory.contracts.assertions import AssertionRecord, ModelAttemptRecord, ProcessingEvent
from temporal_memory.extraction.llm import ExtractedCandidate, ExtractedEpisode
from temporal_memory.extraction.pipeline import ModelMemoryPipeline
from temporal_memory.extraction.structured import digest
from temporal_memory.storage.assertions import AssertionStore


class DurableMemoryPipeline(ModelMemoryPipeline):
    protocol_version = "assertion-memory-v2"

    def __init__(self, manager, extractor, analyzer, retriever=None):
        if not isinstance(manager.store, AssertionStore) or manager.store._read_only:
            raise ValueError("assertion-v2 requires a writable AssertionStore")
        super().__init__(manager, extractor, analyzer, retriever)
        self._lock = RLock()

    def process(self, episode: Episode, *, processed_at: datetime):
        episode = Episode.model_validate_json(episode.model_dump_json())
        if (processed_at.tzinfo is None or processed_at.utcoffset() is None
                or processed_at < max(episode.recorded_at, episode.created_at)):
            raise ValueError("processed_at must be aware and cannot precede source times")
        with self._lock:
            return self._process(episode, processed_at)

    def assertion_record(self, source, candidate, processed_at):
        raw = candidate.raw
        time_only = set(raw.uncertainty_dimensions) == {"time"}
        stable_id = "assertion_" + digest(source.episode_id + "\n" + raw.model_dump_json())
        return AssertionRecord(assertion_id=stable_id, episode_id=source.episode_id,
            user_id=source.user_id, known_at=processed_at, memory=candidate.fact,
            evidence=candidate.evidence,
            content_status="ambiguous" if ((raw.uncertain and not time_only)
                or set(raw.uncertainty_dimensions) & {"content", "modality"}) else "explicit",
            model_uncertain=raw.uncertain,
            polarity=raw.polarity, condition_scope=raw.condition_scope,
            uncertainty_dimensions=raw.uncertainty_dimensions,
            current_observation=raw.current_observation, observation_evidence=raw.observation_evidence,
            transition=raw.transition)

    def _process(self, episode, processed_at):
        store = self.manager.store
        run_id = uuid4().hex

        def event(phase, code=None):
            with store.transaction():
                store.add_processing_event(ProcessingEvent(event_id=uuid4().hex, run_id=run_id,
                    episode_id=episode.episode_id, user_id=episode.user_id,
                    occurred_at=processed_at, phase=phase, error_code=code))

        # Independent commit before calling either model. Reused source IDs are
        # checked by the original immutable Episode contract.
        with store.transaction():
            store.add_episode(episode)
        previous = [outcome for outcome in store.list_outcomes(episode.user_id)
                    if store.get_request(outcome.event.update_id).episode.episode_id == episode.episode_id]
        if previous:
            return tuple(previous)
        event("received")

        def observe(trace, response, diagnostics):
            with store.transaction():
                store.add_attempt(ModelAttemptRecord(attempt_id=uuid4().hex, run_id=run_id,
                    episode_id=episode.episode_id, user_id=episode.user_id,
                    written_at=processed_at, trace=trace, response_text=response, diagnostics=diagnostics))

        parent = self

        class RecordingExtractor:
            def extract(self, source):
                extraction = parent.extractor.extract(source)
                candidates = []
                for candidate in extraction.candidates:
                    raw = candidate.raw
                    time_only = set(raw.uncertainty_dimensions) == {"time"}
                    record = parent.assertion_record(source, candidate, processed_at)
                    with store.transaction():
                        old = next((a for a in store.assertions(source.user_id) if a.assertion_id == record.assertion_id), None)
                        store.add_assertion(old or record)
                    # Keep raw model data unchanged; this flag only gates writes.
                    blocked = ((candidate.uncertain and not time_only) or raw.polarity != "affirmed" or raw.modality == "hypothesis"
                               or bool(set(raw.uncertainty_dimensions) & {"content", "condition", "modality"}))
                    candidates.append(ExtractedCandidate(candidate.fact, candidate.evidence, blocked))
                event("extracted")
                return ExtractedEpisode(tuple(candidates), extraction.attempts)

        generators = {id(item.generator): item.generator for item in (self.extractor, self.analyzer)}
        old_observers = {key: generator.observer for key, generator in generators.items()}
        for key, generator in generators.items():
            prior = old_observers[key]

            def callback(trace, response, diagnostics, prior=prior):
                observe(trace, response, diagnostics)
                if prior is not None:
                    prior(trace, response, diagnostics)

            generator.observer = callback
        try:
            prepared = ModelMemoryPipeline(self.manager, RecordingExtractor(), self.analyzer, self.retriever).prepare(
                episode, processed_at=processed_at)
            event("prepared")
            outcomes = self.apply(prepared)
            event("applied")
            return outcomes
        except Exception as error:
            # Do not store exception text, URLs or credential-bearing arguments.
            event("failed", getattr(error, "code", type(error).__name__))
            raise
        finally:
            for key, generator in generators.items():
                generator.observer = old_observers[key]
