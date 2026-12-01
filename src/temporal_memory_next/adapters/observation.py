"""Optional observation of public calls; never owns business decisions."""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, is_dataclass
from datetime import date, datetime, timezone
from functools import wraps
import hashlib
import json
import logging
from pathlib import Path
from time import perf_counter
from uuid import uuid4

log = logging.getLogger(__name__)
_active = ContextVar("next_observation", default=None)


def record_model_call(metrics):
    """Attach actual transport measurements to the current semantic invocation."""
    span = _active.get()
    if span is not None:
        span["model_call"] = dict(metrics)


def json_value(value):
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    if is_dataclass(value):
        return json_value(asdict(value))
    if isinstance(value, dict):
        return {str(k): json_value(v) for k, v in value.items()
                if str(k).lower() not in {"api_key", "authorization", "password", "token"}}
    if isinstance(value, (list, tuple)):
        return [json_value(v) for v in value]
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return {"type": type(value).__name__}


class ObservationRecorder:
    """Local artifacts plus optional OTLP export. Export failure never changes a commit."""

    def __init__(self, directory, *, endpoint=None, phoenix_url=None):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.phoenix_url = phoenix_url
        self.provider = self.tracer = None
        if endpoint:
            from opentelemetry.sdk.trace import TracerProvider
            from opentelemetry.sdk.trace.export import BatchSpanProcessor
            from opentelemetry.sdk.resources import Resource
            from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
            self.provider = TracerProvider(resource=Resource.create({
                "service.name": "temporal-memory-next", "openinference.project.name": "TemporalMemory-next",
            }))
            self.provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint, timeout=2)))
            self.tracer = self.provider.get_tracer("temporal-memory-next")

    def _append(self, row):
        try:
            with (self.directory / f"{row['run_id']}.jsonl").open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(row, ensure_ascii=False) + "\n")
        except Exception:
            log.exception("Observation persistence failed")

    def artifact(self, value):
        try:
            text = json.dumps(json_value(value), ensure_ascii=False, sort_keys=True)
            key = hashlib.sha256(text.encode()).hexdigest()
            folder = self.directory / "artifacts"
            folder.mkdir(exist_ok=True)
            path = folder / f"{key}.json"
            if not path.exists():
                path.write_text(text, encoding="utf-8")
            return key
        except Exception:
            log.exception("Observation artifact capture failed")
            return None

    @contextmanager
    def run(self, run_id, kind, inputs):
        token = _active.set({"run_id": run_id, "trace_id": uuid4().hex, "span_id": None})
        try:
            with self.span(f"A.{kind}", inputs) as row:
                yield row
        finally:
            _active.reset(token)

    @contextmanager
    def span(self, name, inputs):
        parent = _active.get()
        if parent is None:
            yield None
            return
        otel = manager = None
        if self.tracer:
            try:
                manager = self.tracer.start_as_current_span(name, attributes={
                    "temporal_memory.run_id": parent["run_id"], "openinference.span.kind": "CHAIN",
                }, record_exception=False, set_status_on_exception=False)
                otel = manager.__enter__()
            except Exception:
                log.exception("Observation exporter could not start span")
                manager = None
        context = otel.get_span_context() if otel else None
        row = {"run_id": parent["run_id"], "trace_id": f"{context.trace_id:032x}" if context else parent["trace_id"],
               "span_id": f"{context.span_id:016x}" if context else uuid4().hex[:16],
               "parent_span_id": parent["span_id"], "name": name,
               "started_at": datetime.now(timezone.utc).isoformat(), "status": "running",
               "input_ref": self.artifact(inputs), "output_ref": None, "error": None}
        self._append(row)
        token = _active.set(row)
        start = perf_counter()
        try:
            yield row
        except BaseException as exc:
            row.update(status="failed", error=f"{type(exc).__name__}: {exc}")
            raise
        else:
            if row["status"] == "running":
                row["status"] = "completed"
        finally:
            row.update(ended_at=datetime.now(timezone.utc).isoformat(), duration_ms=round((perf_counter()-start)*1000, 3))
            self._append(row)
            _active.reset(token)
            if otel:
                try:
                    from opentelemetry.trace import Status, StatusCode
                    otel.set_attribute("temporal_memory.status", row["status"])
                    for field in ("input_ref", "output_ref"):
                        if row[field]:
                            otel.set_attribute("temporal_memory." + field, row[field])
                            payload = (self.directory / "artifacts" / f"{row[field]}.json").read_text(encoding="utf-8")
                            kind = field.removesuffix("_ref")
                            otel.set_attribute(kind + ".value", payload[:32000])
                            otel.set_attribute(kind + ".mime_type", "application/json" if len(payload)<=32000 else "text/plain")
                            otel.set_attribute("temporal_memory." + kind + "_truncated", len(payload)>32000)
                    if row.get("model_call"):
                        metrics = row["model_call"]
                        otel.set_attribute("openinference.span.kind", "LLM")
                        otel.set_attribute("llm.model_name", metrics["model"])
                        for source, target in (("prompt_tokens", "prompt"), ("completion_tokens", "completion"), ("total_tokens", "total")):
                            count = (metrics.get("usage") or {}).get(source)
                            if count is not None:
                                otel.set_attribute("llm.token_count." + target, count)
                        otel.set_attribute("temporal_memory.cost_known", metrics.get("cost") is not None)
                    if row["status"] == "failed":
                        otel.set_status(Status(StatusCode.ERROR, row["error"]))
                    manager.__exit__(None, None, None)
                except Exception:
                    log.exception("Observation export failed")

    def call(self, name, function, *args, **kwargs):
        with self.span(name, {"args": args, "kwargs": kwargs}) as row:
            if row is not None:
                row["implementation"] = type(getattr(function, "__self__", None)).__name__
            result = function(*args, **kwargs)
            if row is not None:
                row["output_ref"] = self.artifact(result)
            return result

    def wrap(self, target, prefix, methods):
        return ObservedCalls(self, target, prefix, methods)

    def read(self, run_id):
        path = self.directory / f"{run_id}.jsonl"
        rows = {}
        if path.exists():
            for line in path.read_text(encoding="utf-8").splitlines():
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue  # reader can meet an append in progress
                rows[row["span_id"]] = row
        return {"protocol": "next-observation-v1", "run_id": run_id, "spans": list(rows.values()),
                "phoenix_url": self.phoenix_url, "export_enabled": self.tracer is not None}

    def close(self):
        if self.provider:
            self.provider.shutdown()


class ObservedCalls:
    """Composition wrapper for explicitly selected callable boundaries."""
    def __init__(self, recorder, target, prefix, methods):
        self._recorder, self._target, self._prefix, self._methods = recorder, target, prefix, frozenset(methods)

    def __getattr__(self, name):
        value = getattr(self._target, name)
        if name not in self._methods:
            return value
        @wraps(value)
        def observed(*args, **kwargs):
            return self._recorder.call(f"{self._prefix}.{name}", value, *args, **kwargs)
        return observed
