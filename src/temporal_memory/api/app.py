"""Local single-user API; online execution is separate from read-only archives."""
import asyncio
import re
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path
from typing import Annotated, Literal

from fastapi import FastAPI, Header, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware
from pydantic import AwareDatetime

from temporal_memory.api.contracts import (
    DraftInput, MessageInput, QueryInput, QuestionInput, QuerySpec, SessionInput, SessionView, SessionList, RunAccepted, RunView, now,
)
from temporal_memory.api.ledger import TERMINAL, dump
from temporal_memory.api.mock import FIXTURES
from temporal_memory.api.runtime import Runtime
from temporal_memory.api.views import graph_request, graph_view, memory_view
from temporal_memory.api.v2 import V2Service, create_v2_router
from temporal_memory.graph.state import StateGraphService
from temporal_memory.providers.config import load_settings
from temporal_memory.storage.state import StateStore


def create_app(*, data_dir="runs/online", config=None, allow_live=False, call_limit=12, backend_factory=None,
               presentation_root=None):
    if config is None:
        config = load_settings(Path(__file__).resolve().parents[3] / "configs/assertion.runtime.v3.json")
    if not 1 <= call_limit <= 30:
        raise ValueError("call_limit must be between 1 and 30")
    # v2 is deliberately isolated from the legacy online store.  The parent
    # directory is shared only as a filesystem root; no old database is read
    # or migrated.
    v2_service = V2Service(Path(data_dir).parent / "workbench-v2")

    @asynccontextmanager
    async def lifespan(app):
        app.state.runtime = Runtime(data_dir, config, allow_live=allow_live,
                                    call_limit=call_limit, backend_factory=backend_factory)
        try:
            yield
        finally:
            await asyncio.to_thread(app.state.runtime.close)

    app = FastAPI(title="TemporalMemory Online", version="online-v1", lifespan=lifespan)
    app.include_router(create_v2_router(v2_service))
    origin_pattern = r"^http://(?:localhost|127\.0\.0\.1)(?::[0-9]+)?$"
    app.add_middleware(CORSMiddleware, allow_origin_regex=origin_pattern, allow_methods=["GET", "POST"],
                       allow_headers=["Content-Type", "Last-Event-ID"])
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "testserver"])

    @app.middleware("http")
    async def local_origin(request, call_next):
        # Loopback has no account login; do not let an unrelated website submit
        # a paid action to this local service. CLI clients omit Origin.
        if request.headers.get("origin") and not re.fullmatch(origin_pattern, request.headers["origin"]):
            return JSONResponse({"error": {"code": "origin_not_allowed"}}, status_code=403)
        return await call_next(request)

    def runtime():
        return app.state.runtime

    @app.exception_handler(KeyError)
    async def missing(request, error):
        return JSONResponse({"error": {"code": "not_found"}}, status_code=404)

    @app.exception_handler(PermissionError)
    async def disabled(request, error):
        return JSONResponse({"error": {"code": "live_mode_disabled"}}, status_code=403)

    @app.exception_handler(ValueError)
    async def invalid(request, error):
        code = str(error)
        safe = {"idempotency_key_conflict", "unconfigured_predicate",
                "state_requires_single_valued_predicate_use_graph_or_memories"}
        return JSONResponse({"error": {"code": code if code in safe else "invalid_request"}},
                            status_code=409 if code == "idempotency_key_conflict" else 422)

    @app.exception_handler(RequestValidationError)
    async def bad_request(request, error):
        return JSONResponse({"error": {"code": "invalid_request", "fields":
            [{"location": list(e["loc"]), "type": e["type"]} for e in error.errors()]}}, status_code=422)

    @app.get("/api/health")
    def health():
        return {"status": "ok", "protocol": "online-v1", "server_time": now().isoformat()}

    @app.get("/api/capabilities")
    def capabilities():
        return {"protocol": "online-v1", "live_enabled": allow_live, "call_limit_per_run": call_limit,
                "memory_space_version": "memory-space-v1", "generation_max_tokens": config.generation.max_tokens,
                "query_parser": "question-intent-v3.1", "answer_protocol": "answer-v1", "natural_query": True,
                "state_predicates": sorted(config.policy.single_valued_predicates),
                "predicates": config.predicates, "graph_max_hops": 2,
                "evidence_budget": {"facts": 3, "assertions": 3, "source_chars": 8000},
                "fixtures": [{"id": k, "text": v[0]} for k, v in FIXTURES.items()],
                "cost": None, "archive_api": "included_read_only" if presentation_root else "separate_on_8766"}

    @app.post("/api/sessions", status_code=201, response_model=SessionView)
    def create_session(body: SessionInput):
        return runtime().create_session(body)

    @app.get("/api/sessions", response_model=SessionList)
    def sessions():
        return {"items": runtime().ledger.sessions()}

    @app.get("/api/sessions/{sid}", response_model=SessionView)
    def session(sid: str):
        return runtime().ledger.session(sid)

    @app.get("/api/sessions/{sid}/runs")
    def runs(sid: str):
        runtime().ledger.session(sid)
        return {"items": runtime().ledger.list_runs(sid)}

    @app.post("/api/sessions/{sid}/messages", status_code=202, response_model=RunAccepted)
    def message(sid: str, body: MessageInput):
        return runtime().submit(sid, "message", body)

    @app.get("/api/sessions/{sid}/messages")
    def messages(sid: str, known_as_of: AwareDatetime | None = None):
        cutoff = known_as_of or now()
        if cutoff > now():
            raise ValueError("future_cutoff")
        with StateStore(runtime().path(sid), read_only=True) as store:
            return {"items": [e.model_dump(mode="json") for e in store.list_episodes(sid)
                              if e.created_at <= cutoff and e.recorded_at <= cutoff]}

    @app.get("/api/sessions/{sid}/memories")
    def memories(sid: str, known_as_of: AwareDatetime | None = None,
                 mode: Literal["latest_known", "strict_history"] = "latest_known", valid_on: date | None = None,
                 interpretation: Literal["reanalysis", "recorded"] = "reanalysis",
                 satisfied_conditions: Annotated[list[str] | None, Query()] = None):
        cutoff = known_as_of or now()
        if cutoff > now():
            raise ValueError("future_cutoff")
        spec = QuerySpec(kind="graph", known_as_of=cutoff, mode=mode, valid_on=valid_on,
                         interpretation=interpretation, satisfied_conditions=satisfied_conditions or [])
        with StateStore(runtime().path(sid), read_only=True) as store:
            with store.read_snapshot():
                return memory_view(store, config.policy, sid, cutoff, spec=spec)

    @app.get("/api/sessions/{sid}/memories/{assertion_id}")
    def memory(sid: str, assertion_id: str, known_as_of: AwareDatetime | None = None):
        result = memories(sid, known_as_of, "latest_known", None, "reanalysis", [])
        item = next((i for i in result["items"] if i["id"] == assertion_id), None)
        if item is None:
            raise KeyError("memory_not_visible")
        return item

    @app.post("/api/sessions/{sid}/query-drafts")
    def draft(sid: str, body: DraftInput):
        return runtime().query_draft(sid, body)

    @app.post("/api/sessions/{sid}/queries", status_code=202, response_model=RunAccepted)
    def query(sid: str, body: QueryInput):
        return runtime().submit(sid, "query", body)

    @app.post("/api/sessions/{sid}/questions", status_code=202, response_model=RunAccepted)
    def question(sid: str, body: QuestionInput):
        return runtime().submit(sid, "query", body)

    @app.get("/api/sessions/{sid}/graph")
    def graph(sid: str, subject: str = "user", target: str | None = None,
              mode: Literal["latest_known", "strict_history"] = "latest_known",
              known_as_of: AwareDatetime | None = None, reference_at: AwareDatetime | None = None,
              valid_on: date | None = None, interpretation: Literal["reanalysis", "recorded"] = "reanalysis",
              predicates: Annotated[list[str] | None, Query()] = None,
              satisfied_conditions: Annotated[list[str] | None, Query()] = None,
              max_hops: int = Query(default=2, ge=1, le=2), include_uncertain: bool = True,
              view: Literal["paths", "browse"] = "paths"):
        spec = QuerySpec(kind="graph", subject=subject, target=target, mode=mode, known_as_of=known_as_of or now(),
                         reference_at=reference_at, valid_on=valid_on, interpretation=interpretation,
                         predicates=predicates or [], satisfied_conditions=satisfied_conditions or [],
                         max_hops=max_hops, include_uncertain=include_uncertain)
        if not set(spec.predicates) <= set(config.predicates):
            raise ValueError("unconfigured_predicate")
        with StateStore(runtime().path(sid), read_only=True) as store:
            if view == "browse":
                from temporal_memory.api.memory_space import memory_graph
                with store.read_snapshot():
                    memories = memory_view(store, config.policy, sid, spec.known_as_of, spec=spec)
                    return memory_graph(memories["memories"], sid, spec)
            snapshot, answer = StateGraphService(store, config.policy).query(graph_request(sid, spec))
            edge_ids = {s.edge_id for p in answer.paths for s in p.steps}
            view = graph_view(snapshot, edge_ids=edge_ids)
            view["path_result"] = answer.model_dump(mode="json")
            return view

    @app.get("/api/runs/{rid}", response_model=RunView)
    def run(rid: str):
        return {**runtime().ledger.run(rid), "events": runtime().ledger.events(rid)}

    @app.get("/api/runs/{rid}/events")
    async def events(rid: str, request: Request, after: int = Query(default=0, ge=0),
                     last_event_id: Annotated[str | None, Header()] = None):
        ledger = runtime().ledger
        ledger.run(rid)
        if last_event_id is not None:
            if not last_event_id.isdecimal():
                raise HTTPException(422, detail="invalid_last_event_id")
            after = max(after, int(last_event_id))

        async def stream():
            cursor, idle = after, 0
            while not await request.is_disconnected():
                # Read status BEFORE events so a terminal commit between reads
                # cannot hide the final event. A running read loops once more.
                status = (await asyncio.to_thread(ledger.run, rid))["status"]
                batch = await asyncio.to_thread(ledger.events, rid, cursor)
                for event in batch:
                    cursor = event["seq"]
                    yield f"id: {cursor}\nevent: stage\ndata: {dump(event)}\n\n"
                if status in TERMINAL:
                    yield "event: end\ndata: {}\n\n"
                    break
                idle += 1
                if idle % 40 == 0:
                    yield ": heartbeat\n\n"
                await asyncio.sleep(0.25)

        return StreamingResponse(stream(), media_type="text/event-stream", headers={
            "Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    if presentation_root is not None:
        from temporal_memory.api.presentation import include_presentation
        include_presentation(app, Path(presentation_root))
    return app
