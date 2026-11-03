"""One local writer, persistent jobs, isolated session databases."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from datetime import datetime

from temporal_memory.api.contracts import MessageInput, QueryInput, QuestionInput, QuerySpec, now
from temporal_memory.api.instrumentation import EventStore, MeteredBackend, OnlineGenerator, wire
from temporal_memory.api.ledger import Ledger
from temporal_memory.api.mock import FixtureChat
from temporal_memory.contracts import Episode
from temporal_memory.extraction.pipeline import PipelineError
from temporal_memory.providers.base import ModelCallError
from temporal_memory.providers.config import build_backends
from temporal_memory.providers.state import build_state_pipeline
from temporal_memory.query.service import QueryService
from temporal_memory.query.catalog import visible_records, read_policy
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
        if kind == "query" and isinstance(body, QueryInput):
            predicates = set(body.query.predicates) | ({body.query.predicate} if body.query.predicate else set())
            with StateStore(self.path(sid), read_only=True) as store:
                policy = read_policy(self.config.policy, visible_records(store, sid, body.query.known_as_of))
            if not predicates <= policy.single_valued_predicates | policy.multi_valued_predicates:
                raise ValueError("unconfigured_predicate")
            if body.query.kind == "state" and body.query.predicate not in self.config.policy.single_valued_predicates:
                raise ValueError("state_requires_single_valued_predicate_use_graph_or_memories")
        rid, fresh = self.ledger.reserve(sid, kind, body.idempotency_key, wire(body))
        if fresh:
            self.worker.submit(self._execute, rid)
        return {"run_id": rid, "created": fresh, "status": self.ledger.run(rid)["status"],
                "events_url": f"/api/runs/{rid}/events", "result_url": f"/api/runs/{rid}"}

    def query_draft(self, sid, body):
        """Interpret a question; live parsing is metered and retained in the draft."""
        session = self.ledger.session(sid)
        meter = {"chat_calls": 0, "embedding_calls": 0, "real_api_calls": 0, "calls": [],
                 "cost": None, "currency": None, "cost_reason": "unit_prices_not_configured"}
        chat = None
        traces = []
        if session["mode"] == "live" and self.allow_live:
            backend, _ = self.backend_factory(self.config)
            chat = MeteredBackend(backend, lambda *_args: None, meter, "chat", self.call_limit)
        with StateStore(self.path(sid), read_only=True) as store:
            # QueryService performs its bounded store reads before invoking a
            # model.  Do not hold a SQLite read snapshot across the network
            # call; model interpretation must remain outside database I/O.
            result = QueryService(self.config.policy, chat=chat, max_attempts=1, relation_descriptions=self.config.predicates,
                observer=lambda trace, response, diagnostics: traces.append({
                    "trace": wire(trace), "response": response, "diagnostics": diagnostics})).draft(
                store, sid, body, model_allowed=chat is not None)
        result["usage"] = meter
        result["model_traces"] = traces
        return result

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
                natural = "query" not in run["request"]
                body = (QuestionInput if natural else QueryInput).model_validate(run["request"])
                emit("query", "running", {"question": body.question} if natural else {"query": wire(body.query)})
                chat, embedding = None, None
                session = self.ledger.session(run["session_id"])
                answer_mode = "auto" if natural else body.answer_mode
                if answer_mode == "auto":
                    answer_mode = "model" if body.question and session["mode"] == "live" else "deterministic"
                if answer_mode == "model":
                    if session["mode"] != "live" or not self.allow_live:
                        raise ValueError("model_answer_requires_live_session")
                    backend = self.backend_factory(self.config)
                    chat = MeteredBackend(backend[0], emit, meter, "chat", self.call_limit)
                    if natural and backend[1] is not None:
                        embedding = MeteredBackend(backend[1], emit, meter, "embedding", self.call_limit)
                with StateStore(self.path(run["session_id"])) as store:
                    service = QueryService(self.config.policy, chat=chat, embedding=embedding, max_attempts=1,
                        relation_descriptions=self.config.predicates,
                        observer=lambda trace, response, diagnostics: emit("model_attempt",
                            "completed" if trace.status == "valid" else "failed",
                            {"trace": wire(trace), "response": response, "diagnostics": diagnostics}))
                    if natural:
                        emit("interpretation", "running", {"question": body.question})
                        draft = service.draft(store, run["session_id"], body, model_allowed=chat is not None,
                                              reference_at=datetime.fromisoformat(run["created_at"]).astimezone(), emit=emit)
                        emit("interpretation", "failed" if draft["status"] == "failed" else "completed", draft)
                        if not draft.get("query"):
                            status = {"needs_input": "needs_clarification", "unsupported": "unsupported",
                                      "failed": "failed"}.get(draft["status"], "needs_clarification")
                            text = (draft.get("clarification") or draft.get("unsupported_reason") or draft.get("failure_message") or
                                    ("查询解析执行失败，请查看运行记录后重试。" if status == "failed"
                                     else "请补充要查询的对象、关系或明确日期。"))
                            result = {"kind": "query", "status": status, "question": body.question,
                                "answer": text, "draft": draft, "answer_model_used": False,
                                "answer_detail": {"protocol": "answer-v1", "status": status,
                                    "mode": "clarification" if status == "needs_clarification" else "deterministic",
                                    "text": text, "citations": [], "gaps": draft.get("gaps", []), "model_used": False}}
                            if status == "failed":
                                result["error"] = draft.get("error") or {"category": "model", "code": "query_interpretation_failed"}
                            emit("answer", "skipped", {"reason": status})
                            self.ledger.finish(rid, "failed" if status == "failed" else "succeeded",
                                               {**result, "usage": meter, "protocol": "online-v1"})
                            return
                        spec = QuerySpec.model_validate(draft["query"])
                    else:
                        spec = body.query
                    result = service.execute(
                        store, run["session_id"], spec, rid, question=body.question,
                        answer_mode=answer_mode, emit=emit, retrieval=draft.get("retrieval") if natural else None)
                    result["query"] = wire(spec)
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
