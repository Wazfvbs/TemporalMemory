"""One local writer, persistent jobs, isolated session databases."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from temporal_memory.api.contracts import MessageInput, QueryInput, now
from temporal_memory.api.instrumentation import EventStore, MeteredBackend, OnlineGenerator, wire
from temporal_memory.api.ledger import Ledger
from temporal_memory.api.mock import FixtureChat
from temporal_memory.api.views import execute_query
from temporal_memory.contracts import Episode
from temporal_memory.extraction.pipeline import PipelineError
from temporal_memory.providers.base import ModelCallError
from temporal_memory.providers.config import build_backends
from temporal_memory.providers.state import build_state_pipeline
from temporal_memory.storage.state import StateStore


class Runtime:
    def __init__(self, root, config, *, allow_live=False, call_limit=12, backend_factory=None):
        self.root, self.config = Path(root).resolve(), config
        self.allow_live, self.call_limit = allow_live, call_limit
        self.backend_factory = backend_factory or build_backends
        self.ledger = Ledger(self.root)
        self.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="temporal-writer")

    def close(self):
        # Graceful shutdown completes existing work. Hard interruption is recovered
        # as interrupted on startup, without invoking models again.
        self.worker.shutdown(wait=True)

    def path(self, sid):
        self.ledger.session(sid)  # Never turn unvalidated URL input into a path.
        return self.root / (sid + ".sqlite3")

    def create_session(self, body):
        if body.mode == "live" and not self.allow_live:
            raise PermissionError("live_mode_disabled")
        session = self.ledger.create_session(body.title, body.mode)
        with StateStore(self.path(session["id"])):
            pass
        return session

    def submit(self, sid, kind, body):
        session = self.ledger.session(sid)
        if session["mode"] == "live" and not self.allow_live and kind == "message":
            raise PermissionError("live_mode_disabled")
        if kind == "query":
            predicates = set(body.query.predicates) | ({body.query.predicate} if body.query.predicate else set())
            if not predicates <= set(self.config.predicates):
                raise ValueError("unconfigured_predicate")
            if body.query.kind == "state" and body.query.predicate not in self.config.policy.single_valued_predicates:
                raise ValueError("state_requires_single_valued_predicate_use_graph_or_memories")
        rid, fresh = self.ledger.reserve(sid, kind, body.idempotency_key, wire(body))
        if fresh:
            self.worker.submit(self._execute, rid)
        return {"run_id": rid, "created": fresh, "status": self.ledger.run(rid)["status"],
                "events_url": f"/api/runs/{rid}/events", "result_url": f"/api/runs/{rid}"}

    def _execute(self, rid):
        run = self.ledger.run(rid)
        self.ledger.start(rid)
        emit = lambda stage, status, artifact=None: self.ledger.event(rid, stage, status, artifact)
        meter = {"chat_calls": 0, "embedding_calls": 0, "real_api_calls": 0, "calls": [], "cost": None, "currency": None,
                 "cost_reason": "unit_prices_not_configured"}
        try:
            if run["kind"] == "message":
                result = self._message(run, emit, meter)
            else:
                body = QueryInput.model_validate(run["request"])
                emit("query", "running", {"query": wire(body.query)})
                with StateStore(self.path(run["session_id"])) as store:
                    result = execute_query(store, self.config.policy, run["session_id"], body.query, rid)
                emit("query", "completed", result)
            self.ledger.finish(rid, "succeeded", {**result, "usage": meter, "protocol": "online-v1"})
        except Exception as error:
            attempts = getattr(error, "attempts", ())
            last_call = meter["calls"][-1] if meter["calls"] else {}
            category = ("budget" if any(a.status == "run_call_limit_exceeded" for a in attempts)
                        or getattr(error, "code", None) == "run_call_limit_exceeded" else
                        "transport" if last_call.get("transport_category") else
                        "model" if last_call.get("error_code") or isinstance(error, ModelCallError) else
                        "validation" if isinstance(error, PipelineError) else
                        "query" if run["kind"] == "query" else "program")
            # No exception text or provider URLs: they may contain credentials.
            self.ledger.finish(rid, "failed", {"error": {"category": category,
                "code": getattr(error, "code", type(error).__name__), "attempts": wire(attempts),
                "partial_data_may_exist": run["kind"] == "message"}, "usage": meter, "protocol": "online-v1"})

    def _message(self, run, emit, meter):
        sid, rid = run["session_id"], run["id"]
        body = MessageInput.model_validate(run["request"])
        received = now()
        episode = Episode(episode_id="online_" + rid, user_id=sid, source_type="online_dialogue",
            source_text=body.text, recorded_at=body.recorded_at or received, created_at=received)
        processed_at = now()
        with EventStore(self.path(sid), emit) as store:
            # Keep the source even if backend construction fails before pipeline entry.
            with store.transaction():
                store.add_episode(episode)
            emit("source", "completed", {"episode": wire(episode)})
            mode = self.ledger.session(sid)["mode"]
            if mode == "mock":
                chat, embedding = FixtureChat(body.fixture_id, body.text), None
                emit("embedding", "skipped", {"reason": "mock_attribute_retrieval_only"})
            else:
                if self.config.chat.backend != "http" or self.config.embedding.backend != "http":
                    raise ValueError("online_live_requires_http_services")
                chat, embedding = self.backend_factory(self.config)
            chat = MeteredBackend(chat, emit, meter, "chat", self.call_limit)
            if embedding is not None:
                embedding = MeteredBackend(embedding, emit, meter, "embedding", self.call_limit)
            pipeline = build_state_pipeline(store, self.config, chat, embedding)
            generator = OnlineGenerator(chat, pipeline.manager, episode, processed_at, emit,
                max_attempts=self.config.max_attempts, detailed_feedback=True,
                observer=lambda trace, response, diagnostics: emit("model_attempt", "completed" if trace.status == "valid" else "failed",
                    {"trace": wire(trace), "response": response, "diagnostics": diagnostics}))
            pipeline.extractor.generator = pipeline.analyzer.generator = generator
            apply = pipeline.apply

            def apply_with_trace(prepared):
                emit("policy", "running", {"requests": wire(prepared.requests)})
                outcomes = apply(prepared)
                emit("policy", "completed", {"outcomes": wire(outcomes), "database_committed": True})
                return outcomes

            pipeline.apply = apply_with_trace
            outcomes = pipeline.process(episode, processed_at=processed_at)
            records = [a for a in store.assertions(sid) if a.episode_id == episode.episode_id]
            ids = {a.assertion_id for a in records}
            decisions = [d for d in store.decisions(sid) if ids & {i.assertion_id for i in d.inputs}]
            emit("state", "completed" if decisions else "skipped", {"decisions": wire(decisions),
                 "reason": None if decisions else "no_single_valued_factual_slot"})
            # Graph is a read projection, not another write transaction. Compute on
            # demand via /graph; do not pretend a graph traversal happened here.
            emit("graph", "skipped", {"reason": "read_projection_available_via_graph_endpoint"})
            return {"episode": wire(episode), "assertions": wire(records), "storage_actions": wire(outcomes),
                    "state_decisions": wire(decisions), "execution_mode": mode}
