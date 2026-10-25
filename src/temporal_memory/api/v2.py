"""Independent workbench-v2 HTTP adapter.

The adapter owns sessions, runs and stage events, while the query and update
semantics remain in ``temporal_memory.core``.  It intentionally accepts
structured assertions in mock mode; arbitrary text never receives fabricated
model output.
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import APIRouter, Header, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from temporal_memory.adapters.core_sqlite import SQLiteRepository
from temporal_memory.core.application import QueryCommand
from temporal_memory.core.domain import EntityRef, LiteralValue, SourceMessage
from temporal_memory.core.extraction import Comparison, DraftAssertion, Extraction
from temporal_memory.core.query import QueryParser, SnapshotQueryEngine
from temporal_memory.core.temporal import latest_versions, qualify
from temporal_memory.core.update import OpenMemoryBuilder, UpdateProposer


def _now():
    return datetime.now(timezone.utc)


def _id(prefix):
    return f"{prefix}_{uuid4().hex}"


def _json(value):
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    return value


class V2Record(BaseModel):
    # HTTP JSON needs normal Pydantic coercion for ISO datetimes and arrays;
    # the domain records nested inside are still strict and frozen.
    model_config = ConfigDict(extra="forbid")


class SessionCreate(V2Record):
    title: str = Field(default="Workbench session", min_length=1)
    mode: Literal["mock", "live"] = "mock"


class MessageCreate(V2Record):
    idempotency_key: str = Field(default_factory=lambda: _id("message"), min_length=1, max_length=128)
    text: str = Field(min_length=1)
    message_at: AwareDatetime | None = None
    known_at: AwareDatetime | None = None
    # Mock mode must provide an explicit structured response.  Empty means the
    # source is retained but the run fails with model_required.
    assertions: tuple[DraftAssertion, ...] = ()


class QueryDraftCreate(V2Record):
    question: str = Field(min_length=1)
    known_as_of: AwareDatetime | None = None
    mode: Literal["latest_known", "strict_history"] = "latest_known"
    valid_on: date | None = None
    subject: str | None = None
    relation: str | None = None
    object: str | None = None
    target: str | None = None
    satisfied_conditions: tuple[str, ...] = ()
    max_hops: Literal[1, 2] = 2


class QueryExecute(QueryDraftCreate):
    idempotency_key: str = Field(default_factory=lambda: _id("query"), min_length=1, max_length=128)
    confirmed: bool = True


class V2Service:
    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.sessions_root = self.root / "sessions"
        self.sessions_root.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _safe(value):
        if not re.fullmatch(r"[A-Za-z0-9_-]{8,80}", value):
            raise KeyError("session_not_found")
        return value

    def _session_dir(self, sid):
        return self.sessions_root / self._safe(sid)

    def _meta_path(self, sid):
        return self._session_dir(sid) / "session.json"

    def _run_path(self, rid):
        sid, _, _ = rid.partition("_")
        # Run IDs contain the session prefix to make lookup independent of a
        # process-local dictionary; scan only safe session directories.
        for path in self.sessions_root.glob("*/runs/" + rid + ".json"):
            return path
        raise KeyError("run_not_found")

    def _read(self, path):
        return json.loads(path.read_text(encoding="utf-8"))

    def _write(self, path, value):
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(path.suffix + ".tmp")
        temp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
        temp.replace(path)

    def create_session(self, body):
        sid = _id("session")
        path = self._session_dir(sid)
        path.mkdir(parents=True)
        self._write(self._meta_path(sid), {"id": sid, "title": body.title, "mode": body.mode,
                                           "protocol": "workbench-v2", "created_at": _now().isoformat()})
        (path / "runs").mkdir()
        return self._read(self._meta_path(sid))

    def session(self, sid):
        path = self._meta_path(self._safe(sid))
        if not path.exists():
            raise KeyError("session_not_found")
        return self._read(path)

    def sessions(self):
        values = []
        for path in sorted(self.sessions_root.glob("*/session.json")):
            values.append(self._read(path))
        return values

    def _repo(self, sid):
        directory = self._session_dir(sid)
        if not directory.exists():
            raise KeyError("session_not_found")
        return SQLiteRepository(directory / "memory.sqlite3", clock=_now)

    def _new_run(self, sid, kind, request):
        self.session(sid)
        rid = _id("run")
        run = {"id": rid, "session_id": sid, "kind": kind, "status": "running",
               "request": request, "created_at": _now().isoformat(), "events": [], "result": None}
        self._write(self._session_dir(sid) / "runs" / (rid + ".json"), run)
        return run

    def _existing_run(self, sid, kind, request):
        key = request.get("idempotency_key")
        if not key:
            return None
        for path in (self._session_dir(sid) / "runs").glob("run_*.json"):
            run = self._read(path)
            if run.get("kind") == kind and run.get("request", {}).get("idempotency_key") == key:
                return {"run_id": run["id"], "status": run["status"]}
        return None

    def _save_run(self, run):
        self._write(self._session_dir(run["session_id"]) / "runs" / (run["id"] + ".json"), run)

    def _event(self, run, stage, status, artifact=None):
        item = {"run_id": run["id"], "seq": len(run["events"]) + 1, "stage": stage,
                "status": status, "occurred_at": _now().isoformat(), "artifact": artifact or {}}
        run["events"].append(item)
        self._save_run(run)
        return item

    def _finish(self, run, status, result):
        run["status"] = status
        run["result"] = result
        self._save_run(run)
        self._event(run, "run_finished", status, {"status": status})
        return {"run_id": run["id"], "status": status}

    def message(self, sid, body):
        existing = self._existing_run(sid, "message", body.model_dump(mode="json"))
        if existing:
            return existing
        run = self._new_run(sid, "message", body.model_dump(mode="json"))
        try:
            self._event(run, "source_received", "running", {"text_length": len(body.text)})
            at = body.message_at or _now()
            known = body.known_at or _now()
            if known > _now() or at > _now():
                raise ValueError("future_message")
            source = SourceMessage(source_id=_id("source"), session_id=sid, text=body.text,
                                   message_at=at, known_at=known)
            with self._repo(sid) as repo:
                repo.save_source(source)
                self._event(run, "source_saved", "completed", {"source_id": source.source_id})
                if not body.assertions:
                    return self._finish(run, "failed", {"status": "failed", "category": "model_required",
                        "source_id": source.source_id, "message_retained": True, "real_api_calls": 0})
                extraction = Extraction(assertions=body.assertions)
                self._event(run, "extraction_validated", "completed", {"count": len(extraction.assertions),
                                                                            "model_calls": 0})
                snapshot = repo.snapshot(sid, _now())
                assertion_ids = []
                for index, draft in enumerate(extraction.assertions):
                    entities, relation, assertion = OpenMemoryBuilder().build(source, draft)
                    target = self._equivalent_target(snapshot, assertion)
                    comparison = Comparison(key=draft.key, relation="equivalent", intent="assert",
                                            target_memory_id=target) if target else None
                    proposal = UpdateProposer().propose(snapshot, assertion, comparison,
                        entities=entities, relation=relation, idempotency_key=f"{run['id']}_{index}", recorded_at=_now())
                    repo.commit(proposal)
                    snapshot = repo.snapshot(sid, _now())
                    assertion_ids.append(assertion.assertion_id)
                    self._event(run, "memory_committed", "completed", {"assertion_id": assertion.assertion_id,
                                                                            "memory_id": proposal.versions[0].memory_id})
                self._event(run, "graph_projection_refreshed", "completed", {"source_id": source.source_id})
                return self._finish(run, "succeeded", {"status": "succeeded", "source_id": source.source_id,
                    "assertion_ids": assertion_ids, "model_calls": 0, "real_api_calls": 0})
        except Exception as exc:
            self._event(run, "run_failed", "failed", {"category": "execution_error", "code": str(exc)})
            return self._finish(run, "failed", {"status": "failed", "error": {"category": "execution_error",
                "code": str(exc)}, "real_api_calls": 0})

    @staticmethod
    def _equivalent_target(snapshot, assertion):
        by_id = {a.assertion_id: a for a in snapshot.assertions}
        for version in latest_versions(snapshot):
            canonical = by_id.get(version.canonical_assertion_id)
            if canonical is None or canonical.subject_id != assertion.subject_id or canonical.relation_id != assertion.relation_id:
                continue
            if (canonical.object == assertion.object and canonical.modality == assertion.modality and
                    canonical.polarity == assertion.polarity and canonical.condition == assertion.condition):
                return version.memory_id
        return None

    def draft(self, sid, body):
        cutoff = body.known_as_of or _now()
        if cutoff > _now():
            raise ValueError("future_cutoff")
        command = self._command(sid, body, cutoff, "draft_" + uuid4().hex)
        with self._repo(sid) as repo:
            snapshot = repo.snapshot(sid, cutoff)
            draft = QueryParser().parse(command, snapshot)
        return {"protocol": "workbench-v2-query-draft", "parser": "snapshot-exact-v1",
                "status": draft.parse_status, "question": body.question,
                "draft": draft.model_dump(mode="json"), "model_calls": 0}

    def query(self, sid, body):
        existing = self._existing_run(sid, "query", body.model_dump(mode="json"))
        if existing:
            return existing
        run = self._new_run(sid, "query", body.model_dump(mode="json"))
        if not body.confirmed:
            return self._finish(run, "succeeded", {"status": "needs_clarification", "real_api_calls": 0})
        try:
            cutoff = body.known_as_of or _now()
            if cutoff > _now():
                raise ValueError("future_cutoff")
            self._event(run, "query_received", "completed", {"known_as_of": cutoff.isoformat()})
            command = self._command(sid, body, cutoff, run["id"])
            with self._repo(sid) as repo:
                snapshot = repo.snapshot(sid, cutoff)
                self._event(run, "query_planned", "completed", {"mode": command.mode, "max_hops": command.max_hops})
                result = SnapshotQueryEngine().execute(command, snapshot)
                payload = result.model_dump(mode="json")
                payload["status"] = result.status
                payload["real_api_calls"] = 0
                self._event(run, "query_completed", "completed", {"status": result.status,
                                                                      "citation_count": len(result.citation_ids)})
                return self._finish(run, "succeeded", payload)
        except Exception as exc:
            self._event(run, "run_failed", "failed", {"category": "execution_error", "code": str(exc)})
            return self._finish(run, "failed", {"status": "failed", "error": {"category": "execution_error",
                "code": str(exc)}, "real_api_calls": 0})

    @staticmethod
    def _command(sid, body, cutoff, key):
        return QueryCommand(session_id=sid, idempotency_key=key, question=body.question, known_as_of=cutoff,
            mode=body.mode, valid_on=body.valid_on, satisfied_conditions=body.satisfied_conditions,
            max_hops=body.max_hops, subject=body.subject, relation=body.relation, object=body.object,
            target=body.target)

    def run(self, rid):
        return self._read(self._run_path(rid))

    def events(self, rid, after=0):
        return [event for event in self.run(rid)["events"] if event["seq"] > after]

    def graph(self, sid, *, known_as_of=None, mode="latest_known", valid_on=None,
              subject=None, relation=None, target=None, max_hops=2, satisfied_conditions=()):
        cutoff = known_as_of or _now()
        with self._repo(sid) as repo:
            snapshot = repo.snapshot(sid, cutoff)
        nodes = {e.entity_id: {"id": e.entity_id, "label": e.name, "kind": "entity"} for e in snapshot.entities}
        edges = []
        by_id = {a.assertion_id: a for a in snapshot.assertions}
        for version in latest_versions(snapshot):
            canonical = by_id.get(version.canonical_assertion_id)
            if canonical is None or version.standing != "recorded":
                continue
            for assertion in snapshot.assertions:
                if assertion.assertion_id not in version.assertion_ids or assertion.object != canonical.object:
                    continue
                if assertion.polarity != "affirmed":
                    continue
                q = qualify(assertion, mode=mode, reference_at=cutoff, valid_on=valid_on,
                            satisfied_conditions=satisfied_conditions)
                if q.status != "supported":
                    continue
                if relation and next((r.name for r in snapshot.relations if r.relation_id == assertion.relation_id), None) != relation:
                    continue
                if subject and next((e.name for e in snapshot.entities if e.entity_id == assertion.subject_id), None) != subject:
                    continue
                target_name = None
                if isinstance(assertion.object, EntityRef):
                    target_name = next((e.name for e in snapshot.entities if e.entity_id == assertion.object.entity_id), None)
                    nodes.setdefault(assertion.object.entity_id, {"id": assertion.object.entity_id, "label": target_name or assertion.object.entity_id, "kind": "entity"})
                    target_id = assertion.object.entity_id
                else:
                    target_id = "literal:" + assertion.object.value
                    nodes.setdefault(target_id, {"id": target_id, "label": assertion.object.value, "kind": "literal"})
                    target_name = assertion.object.value
                if target and target_name != target:
                    continue
                relation_name = next((r.name for r in snapshot.relations if r.relation_id == assertion.relation_id), assertion.relation_id)
                edges.append({"id": assertion.assertion_id, "source": assertion.subject_id, "target": target_id,
                              "label": relation_name, "assertion_id": assertion.assertion_id,
                              "source_id": assertion.evidence.source_id, "temporal_status": q.status,
                              "direction": "forward"})
        return {"protocol": "workbench-v2-graph", "known_as_of": cutoff.isoformat(), "nodes": list(nodes.values()),
                "edges": edges, "incomplete": False, "scope": "snapshot_projection"}


def create_v2_router(service):
    router = APIRouter(prefix="/api/v2", tags=["workbench-v2"])

    @router.get("/health")
    def health():
        return {"status": "ok", "protocol": "workbench-v2", "model_calls": 0}

    @router.post("/sessions", status_code=201)
    def create_session(body: SessionCreate):
        return service.create_session(body)

    @router.get("/sessions")
    def sessions():
        return {"items": service.sessions()}

    @router.get("/sessions/{sid}")
    def session(sid: str):
        return service.session(sid)

    @router.post("/sessions/{sid}/messages", status_code=202)
    def message(sid: str, body: MessageCreate):
        result = service.message(sid, body)
        return result

    @router.post("/sessions/{sid}/query-drafts")
    def query_draft(sid: str, body: QueryDraftCreate):
        return service.draft(sid, body)

    @router.post("/sessions/{sid}/queries", status_code=202)
    def query(sid: str, body: QueryExecute):
        return service.query(sid, body)

    @router.get("/runs/{rid}")
    def run(rid: str):
        return service.run(rid)

    @router.get("/runs/{rid}/events")
    async def events(rid: str, request: Request, after: int = Query(default=0, ge=0),
                     last_event_id: Annotated[str | None, Header()] = None):
        if last_event_id is not None:
            if not last_event_id.isdecimal():
                raise HTTPException(422, detail="invalid_last_event_id")
            after = max(after, int(last_event_id))
        events = service.events(rid, after)

        async def stream():
            for event in events:
                if await request.is_disconnected():
                    return
                seq = event["seq"]
                yield f"id: {seq}\nevent: stage\ndata: {json.dumps(event, ensure_ascii=False)}\n\n"
            yield "event: end\ndata: {}\n\n"

        return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})

    @router.get("/sessions/{sid}/graph")
    def graph(sid: str, known_as_of: AwareDatetime | None = None,
              mode: Literal["latest_known", "strict_history"] = "latest_known", valid_on: date | None = None,
              subject: str | None = None, relation: str | None = None, target: str | None = None,
              max_hops: Literal[1, 2] = 2,
              satisfied_conditions: Annotated[list[str] | None, Query()] = None):
        return service.graph(sid, known_as_of=known_as_of, mode=mode, valid_on=valid_on,
                             subject=subject, relation=relation, target=target, max_hops=max_hops,
                             satisfied_conditions=tuple(satisfied_conditions or ()))

    return router
