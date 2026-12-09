"""HTTP mapping and SSE transport over the durable application runner."""

import asyncio
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import uuid4

from fastapi import FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from temporal_memory_next.application.contracts import BrowseRequest, EvidencePackage, OperationError
from temporal_memory_next import __version__
from temporal_memory_next.application.runs import QueryCommand, RequestConflict, ResolveCommand, TERMINAL, WriteCommand
from temporal_memory_next.memory.clarifications import Resolution

from .schemas import CalendarDate, Identifier, MessageCreate, QueryCreate, SessionCreate, Timestamp
from .response import (BrowseResponse, ClarificationListResponse, ErrorResponse, GraphResponse, HealthResponse, RequestIssue,
                       RunResponse, SessionListResponse, SessionResponse, SourceResponse, VersionsResponse,
                       run_response)


log = logging.getLogger(__name__)
ERROR_RESPONSES = {code: {"model": ErrorResponse} for code in (404, 409, 422, 500)}


def create_app(db_path: str | Path = "runs/temporal-memory-next/memory.sqlite3", *, semantic=None,
               observer=None, observe: bool = False, retriever=None, embedding=None,
               candidate_limit: int = 50, write_limit: int = 50, write_compare_limit: int | None = None,
               list_candidate_limit: int = 200, shortlist_width: int | None = None,
               vector_cache_size: int = 8192, use_graph: bool = True) -> FastAPI:
    from temporal_memory_next.bootstrap import build_runtime
    from temporal_memory_next.adapters.observation import ObservationRecorder
    from .diagnostics import mount_diagnostics

    if observer is None and (observe or os.getenv("TM_OBSERVE") == "1"):
        path = Path(db_path)
        observer = ObservationRecorder(path.with_name(path.stem + ".observations"),
            endpoint=os.getenv("TM_OTLP_ENDPOINT"), phoenix_url=os.getenv("TM_PHOENIX_URL"))
    backend = build_runtime(db_path, semantic=semantic, observer=observer, retriever=retriever,
                            embedding=embedding, candidate_limit=candidate_limit, write_limit=write_limit,
                            write_compare_limit=write_compare_limit, list_candidate_limit=list_candidate_limit,
                            shortlist_width=shortlist_width, vector_cache_size=vector_cache_size, use_graph=use_graph)
    runner = backend["runs"]

    @asynccontextmanager
    async def lifespan(app):
        try:
            yield
        finally:
            runner.close()

    app = FastAPI(title="TemporalMemory Rebuild API", version=__version__, lifespan=lifespan,
                  responses=ERROR_RESPONSES)
    mount_diagnostics(app, runner, observer)
    app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request, exc):
        result = ErrorResponse(
            error=OperationError(code="request_invalid", stage="request", message="Request fields are invalid."),
            issues=tuple(RequestIssue(location=tuple(item["loc"]), code=item["type"], message=item["msg"])
                         for item in exc.errors()),
        )
        return JSONResponse(result.model_dump(mode="json"), status_code=422)

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request, exc):
        detail = str(exc.detail)
        code = detail if detail.isidentifier() and detail.islower() else f"http_{exc.status_code}"
        result = ErrorResponse(error=OperationError(code=code, stage="request", message=detail))
        return JSONResponse(result.model_dump(mode="json"), status_code=exc.status_code, headers=exc.headers)

    @app.exception_handler(Exception)
    async def internal_error(request, exc):
        log.exception("HTTP request failed outside a run", exc_info=exc)
        result = ErrorResponse(error=OperationError(code="request_execution_failed", stage="request",
                                                   message="The service could not complete this request."))
        return JSONResponse(result.model_dump(mode="json"), status_code=500)

    @app.get("/api/rebuild/health", response_model=HealthResponse)
    def health():
        return HealthResponse(database=str(db_path), observation_enabled=observer is not None,
                              semantic_mode="mock" if semantic is None else type(semantic).__name__)

    @app.post("/api/rebuild/sessions", response_model=SessionResponse)
    def create_session(payload: SessionCreate):
        session_id = payload.session_id or f"session-{uuid4().hex[:12]}"
        runner.create_session(session_id)
        return SessionResponse(session_id=session_id)

    @app.get("/api/rebuild/sessions", response_model=SessionListResponse)
    def sessions():
        return SessionListResponse(sessions=tuple(SessionResponse(session_id=sid) for sid in runner.sessions()))

    def require_session(session_id):
        if not runner.has_session(session_id):
            raise HTTPException(status_code=404, detail="session_not_found")

    @app.get("/api/rebuild/sessions/{session_id}", response_model=SessionResponse)
    def session(session_id: Identifier):
        require_session(session_id)
        return SessionResponse(session_id=session_id)

    def read_run(run, events, *, status_code=200):
        view = run_response(run, events)
        saved = run.result
        if run.run_protocol == "next-runs-v2" and isinstance(saved, dict):
            evidence = saved.get("evidence") or {}
            if (saved.get("write_protocol") == "next-write-v3"
                    or evidence.get("evidence_protocol") in ("next-evidence-v5", "next-evidence-v6")):
                # Validate the envelope and archived fields, then send the recorded
                # JSON. Reserializing the current DTO injects defaults into older runs.
                payload = view.model_dump(mode="json", exclude={"result"})
                payload["result"] = saved
                return JSONResponse(payload, status_code=status_code)
        return view

    def submit(session_id, command, key, wait, response):
        try:
            run, events = runner.submit(session_id, command, key=key, wait=wait)
        except RequestConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        if (isinstance(command, ResolveCommand) and isinstance(run.error, OperationError)
                and run.error.code == "clarification_conflict"):
            raise HTTPException(status_code=409, detail=run.error.message,
                                headers={"Location": f"/api/rebuild/runs/{run.run_id}"})
        response.status_code = 202 if run.state not in TERMINAL else 200
        return read_run(run, events, status_code=response.status_code)

    @app.post("/api/rebuild/sessions/{session_id}/messages", response_model=RunResponse,
              responses={202: {"model": RunResponse}})
    def write_message(session_id: Identifier, payload: MessageCreate, response: Response, wait: bool = True,
                      idempotency_key: str | None = Header(default=None, min_length=1)):
        return submit(session_id, WriteCommand(**payload.model_dump()), idempotency_key, wait, response)

    @app.post("/api/rebuild/sessions/{session_id}/queries", response_model=RunResponse,
              responses={202: {"model": RunResponse}})
    def query_session(session_id: Identifier, payload: QueryCreate, response: Response, wait: bool = True,
                      idempotency_key: str | None = Header(default=None, min_length=1)):
        return submit(session_id, QueryCommand(**payload.model_dump()), idempotency_key, wait, response)

    @app.get("/api/rebuild/sessions/{session_id}/evidence-pages/{cursor}", response_model=EvidencePackage)
    def evidence_page(session_id: Identifier, cursor: Identifier):
        require_session(session_id)
        try:
            return backend["query"].evidence_page(session_id, cursor)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="evidence_page_not_found") from exc

    @app.get("/api/rebuild/sessions/{session_id}/clarifications", response_model=ClarificationListResponse)
    def list_clarifications(session_id: Identifier):
        require_session(session_id)
        return ClarificationListResponse(session_id=session_id,
                                         clarifications=backend["clarifications"].list(session_id))

    @app.post("/api/rebuild/sessions/{session_id}/clarifications/{proposal_id}/resolve",
              response_model=RunResponse, responses={202: {"model": RunResponse}})
    def resolve_clarification(session_id: Identifier, proposal_id: Identifier, payload: Resolution,
                              response: Response, idempotency_key: str = Header(min_length=1, pattern=r"\S"),
                              wait: bool = True):
        require_session(session_id)
        try:
            backend["clarifications"].get(session_id, proposal_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="clarification_not_found") from exc
        return submit(session_id, ResolveCommand(proposal_id, payload), idempotency_key, wait, response)

    @app.get("/api/rebuild/sessions/{session_id}/memories", response_model=BrowseResponse)
    def memories(session_id: Identifier, known_as_of: Timestamp | None = None, valid_on: CalendarDate | None = None):
        require_session(session_id)
        result = backend["browse"].browse(BrowseRequest(
            session_id=session_id, known_as_of=known_as_of, valid_on=valid_on,
        ))
        return BrowseResponse(session_id=session_id, read_protocol=result.read_protocol, records=result.records,
                              qualifications=result.qualifications, known_as_of=known_as_of, valid_on=valid_on)

    @app.get("/api/rebuild/sessions/{session_id}/graph", response_model=GraphResponse)
    def graph(session_id: Identifier, known_as_of: Timestamp | None = None, valid_on: CalendarDate | None = None):
        require_session(session_id)
        result = backend["browse"].graph(BrowseRequest(
            session_id=session_id, known_as_of=known_as_of, valid_on=valid_on,
        ))
        return GraphResponse(session_id=session_id, **result.model_dump())

    @app.get("/api/rebuild/sessions/{session_id}/sources/{source_id}", response_model=SourceResponse)
    def source(session_id: Identifier, source_id: Identifier, known_as_of: Timestamp | None = None):
        require_session(session_id)
        try:
            result = backend["browse"].source(session_id, source_id, known_as_of=known_as_of)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="source_not_found") from exc
        return SourceResponse(session_id=session_id, source=result, known_as_of=known_as_of)

    @app.get("/api/rebuild/sessions/{session_id}/memories/{memory_id}/versions", response_model=VersionsResponse)
    def versions(session_id: Identifier, memory_id: Identifier, known_as_of: Timestamp | None = None):
        require_session(session_id)
        try:
            result = backend["browse"].versions(session_id, memory_id, known_as_of=known_as_of)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="memory_not_found") from exc
        return VersionsResponse(session_id=session_id, memory_id=memory_id, versions=result, known_as_of=known_as_of)

    def snapshot(run_id, after=0):
        try:
            return runner.snapshot(run_id, after)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="run_not_found") from exc

    @app.get("/api/rebuild/runs/{run_id}", response_model=RunResponse)
    def get_run(run_id: str):
        return read_run(*snapshot(run_id))

    @app.post("/api/rebuild/runs/{run_id}/cancel", response_model=RunResponse)
    def cancel_run(run_id: str):
        try:
            return read_run(*runner.cancel(run_id))
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="run_not_found") from exc
        except RequestConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.get("/api/rebuild/runs/{run_id}/events", response_class=StreamingResponse,
             responses={200: {"content": {"text/event-stream": {"schema": {"type": "string"}}},
                              "description": "Default message events; id equals sequence. Resume strictly after cursor; terminal streams close."}})
    def events(run_id: str, request: Request, after: int = Query(default=0, ge=0),
               last_event_id: int | None = Header(default=None, ge=0)):
        cursor = last_event_id if last_event_id is not None else after
        snapshot(run_id, cursor)

        async def stream():
            sequence = cursor
            while not await request.is_disconnected():
                run, batch = runner.snapshot(run_id, sequence)
                for event in batch:
                    yield f"id: {event.sequence}\ndata: {event.model_dump_json()}\n\n"
                    sequence = event.sequence
                if run.run_protocol == "next-runs-v1" or run.state in TERMINAL:
                    break
                yield ": waiting\n\n"
                await asyncio.sleep(0.1)

        return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})

    root = Path(__file__).resolve().parents[3]
    kedro_dist = root / "tools" / "kedro-view" / "dist"
    if kedro_dist.exists():
        app.mount("/diagnostics/kedro", StaticFiles(directory=kedro_dist, html=True), name="kedro-comparison")
    frontend_dist = root / "frontend" / "dist"
    if frontend_dist.exists():
        app.mount("/", StaticFiles(directory=frontend_dist, html=True), name="next-frontend")
    return app
