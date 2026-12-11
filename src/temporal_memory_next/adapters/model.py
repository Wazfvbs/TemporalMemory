"""Model transport; no memory policy or semantic repair lives here."""

from __future__ import annotations

from contextlib import nullcontext
from typing import Literal, Protocol
import json
import math
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from urllib.parse import urlsplit

import httpx

from .retry import BoundedRetries, TransientFailure, is_retryable_status


class ModelResponseError(RuntimeError):
    pass


class RequestBudgetExceeded(RuntimeError):
    pass


def _phase_trace(timings):
    starts = {}
    def record(name, info):
        action, state = name.rsplit(".", 1)
        phase = action.rsplit(".", 1)[-1]
        if phase not in timings:
            return
        if state == "started":
            starts[phase] = time.perf_counter()
        elif phase in starts:
            timings[phase] = round((time.perf_counter() - starts.pop(phase)) * 1000, 3)
    return record


def _server_timings(header):
    values = {"queue": None, "compute": None}
    for metric in header.split(","):
        fields = [part.strip() for part in metric.split(";")]
        if fields[0] in values:
            for field in fields[1:]:
                if match := re.fullmatch(r"dur=(\d+(?:\.\d+)?)", field):
                    value = float(match.group(1))
                    if math.isfinite(value):
                        values[fields[0]] = value
    return values


class HttpModelTransport(BoundedRetries):
    """Explicitly configured JSON chat transport with per-attempt local audit.

    Each attempt reserves an instance-wide slot. Optional payload audits redact
    configured credentials. No authorization headers are persisted.
    """

    def __init__(self, *, base_url: str, model: str, api_key: str, audit_dir: Path,
                 max_requests: int, max_tokens: int, timeout: float = 60,
                 temperature: float = 0, enable_thinking: bool | None = None,
                 client=None, max_retries: int = 0, retry_backoff_seconds: float = 1.0, sleep=time.sleep,
                 audit_payloads: Literal["files", "jsonl", "none"] = "files"):
        if audit_payloads not in ("files", "jsonl", "none"):
            raise ValueError("invalid_audit_payloads_mode")
        if (type(max_requests) is not int or max_requests < 1 or type(max_tokens) is not int or max_tokens < 1
                or type(timeout) not in (int, float) or not math.isfinite(timeout) or timeout <= 0):
            raise ValueError("invalid_request_limits")
        super().__init__(max_requests, max_retries, retry_backoff_seconds, sleep)
        url = urlsplit(base_url)
        if (not url.hostname or url.scheme not in ("http", "https") or url.username is not None
                or url.password is not None or url.query or url.fragment):
            raise ValueError("invalid_model_base_url")
        if any(not 33 <= ord(char) <= 126 for char in api_key):
            raise ValueError("invalid_model_api_key")
        self.url = base_url.rstrip("/") + "/chat/completions"
        self._trust_env = url.hostname not in ("127.0.0.1", "::1", "localhost")
        self.model, self.api_key = model, api_key
        self.audit_payloads = audit_payloads
        self.audit_dir = Path(audit_dir)
        self.audit_dir.mkdir(parents=True, exist_ok=False)
        self.max_tokens, self.timeout = max_tokens, timeout
        self.temperature, self.enable_thinking = temperature, enable_thinking
        self.client = client
        self._lock = Lock()
        self._warned_model_mismatch = False

    def _redact(self, raw):
        if self.api_key:
            raw = raw.replace(self.api_key.encode(), b"[REDACTED]")
            escaped = json.dumps(self.api_key)[1:-1].encode()
            if escaped != self.api_key.encode():
                raw = raw.replace(escaped, b"[REDACTED]")
        return raw

    def _audit_value(self, value, *, redact_keys=False):
        if not self.api_key:
            return value
        if isinstance(value, str):
            return value.replace(self.api_key, "[REDACTED]")
        if isinstance(value, (list, tuple)):
            return [self._audit_value(item, redact_keys=redact_keys) for item in value]
        if isinstance(value, dict):
            return {(self._audit_value(key) if redact_keys else key): self._audit_value(item, redact_keys=redact_keys)
                    for key, item in value.items()}
        return value

    def _append_payload_locked(self, sequence, task, kind, body, **metadata):
        record = {"sequence": sequence, "task": self._audit_value(task), "kind": kind, "body": body, **metadata}
        with (self.audit_dir / "payloads.jsonl").open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")

    def complete(self, *, task: str, payload: dict) -> dict:
        if not re.fullmatch(r"[a-zA-Z0-9_-]+", task):
            raise ValueError("invalid_model_task")
        body = {"model": self.model, "messages": payload["messages"], "stream": False,
                "temperature": self.temperature, "max_tokens": self.max_tokens,
                "response_format": {"type": "json_object"}}
        if self.enable_thinking is not None:
            body["enable_thinking"] = self.enable_thinking
        if self.audit_payloads == "files":
            request_bytes = json.dumps(self._audit_value(body), ensure_ascii=False, indent=2).encode()
        elif self.audit_payloads == "jsonl":
            redacted_body = self._audit_value(body, redact_keys=True)

        def reserve():
            with self._lock:
                if self.calls >= self.max_requests:
                    return None
                sequence = self.calls + 1
                if self.audit_payloads == "files":
                    (self.audit_dir / f"{sequence:03d}-{task}.request.json").write_bytes(request_bytes)
                elif self.audit_payloads == "jsonl":
                    self._append_payload_locked(sequence, task, "request", redacted_body)
                self.calls = sequence
                return sequence

        def send(sequence, attempt):
            return self._complete_once(task, body, sequence, attempt)

        return self._request_with_retries(reserve, send, RequestBudgetExceeded("request_budget_exhausted"))

    def _complete_once(self, task, body, sequence, attempt):
        timings = dict.fromkeys(("connect_tcp", "start_tls", "send_request_headers", "send_request_body",
                                 "receive_response_headers", "receive_response_body", "decode"))
        row = {"sequence": sequence, "task": task, "model": self.model, "cost": None,
               "started_at": datetime.now(timezone.utc).isoformat(), "retry_count": attempt,
               "usage": None, "status": "error", "phase_ms": timings,
               "server_ms": {"queue": None, "compute": None}, "http_status": None,
               "body_state": "not_received", "error_category": None, "model_mismatch": False}
        started = time.perf_counter()
        headers = {"Authorization": "Bearer " + self.api_key} if self.api_key else {}
        raw = bytearray()
        decode_started = None
        try:
            manager = (httpx.Client(timeout=self.timeout, trust_env=self._trust_env) if self.client is None
                       else nullcontext(self.client))
            with manager as client:
                with client.stream("POST", self.url, json=body, headers=headers, timeout=self.timeout,
                                   follow_redirects=False, extensions={"trace": _phase_trace(timings)}) as response:
                    row["http_status"] = response.status_code
                    row["server_ms"] = _server_timings(response.headers.get("Server-Timing", ""))
                    row["body_state"] = "awaiting_body"
                    for chunk in response.iter_bytes():
                        raw.extend(chunk)
                        row["body_state"] = "partial"
                    row["body_state"] = "complete" if raw else "empty"
                    if not response.is_success:
                        row["error_category"] = {429: "rate_limited", 503: "unavailable"}.get(
                            response.status_code, "http_status")
                        raise ModelResponseError(f"model_http_{response.status_code}")
            if not raw:
                row["error_category"] = "empty_body"
                raise ModelResponseError("model_empty_response_body")
            decode_started = time.perf_counter()
            data = json.loads(raw)
            usage = data.get("usage")
            if isinstance(usage, dict):
                row["usage"] = {name: usage[name] for name in ("prompt_tokens", "completion_tokens", "total_tokens")
                                if type(usage.get(name)) is int and usage[name] >= 0} or None
            row["served_model"] = data.get("model")
            row["model_mismatch"] = bool(row["served_model"]) and row["served_model"] != self.model
            choice = data["choices"][0]
            row["finish_reason"] = choice.get("finish_reason")
            if choice.get("finish_reason") != "stop":
                row["error_category"] = "truncated" if choice.get("finish_reason") == "length" else "incomplete"
                raise ModelResponseError("model_incomplete_completion")
            content = choice["message"]["content"]
            parsed = json.loads(content, strict=False)
            # strict=False also accepts raw control bytes unrelated to tabs or line breaks.
            if illegal := re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", content):
                raise json.JSONDecodeError("Invalid control character", content, illegal.start())
            if not isinstance(parsed, dict):
                raise ModelResponseError("model_output_not_object")
            row["status"] = "ok"
            return parsed
        except httpx.TransportError as exc:
            row["error_type"] = type(exc).__name__
            if isinstance(exc, httpx.TimeoutException):
                row["error_category"] = {httpx.ConnectTimeout: "connect_timeout", httpx.ReadTimeout: "read_timeout",
                    httpx.WriteTimeout: "write_timeout", httpx.PoolTimeout: "pool_timeout"}.get(type(exc), "timeout")
                error = TimeoutError("model_request_timeout: " + row["error_category"])
            else:
                row["error_category"] = "connect_error" if isinstance(exc, httpx.ConnectError) else "transport_error"
                error = type(exc)(row["error_category"])
            status = row["http_status"]
            if status is not None and status >= 300 and not is_retryable_status(status):
                raise error from None
            raise TransientFailure(error) from None
        except Exception as exc:
            row["error_type"] = type(exc).__name__
            row["error_category"] = row["error_category"] or "response_format"
            if isinstance(exc, ModelResponseError) and is_retryable_status(row["http_status"]):
                raise TransientFailure(exc) from None
            raise
        finally:
            if decode_started is not None:
                timings["decode"] = round((time.perf_counter() - decode_started) * 1000, 3)
            row["response_bytes"] = len(raw)
            if row["http_status"] is not None and self.audit_payloads != "none":
                redacted = self._redact(bytes(raw))
                if self.audit_payloads == "files":
                    (self.audit_dir / f"{sequence:03d}-{task}.response.txt").write_bytes(redacted)
                else:
                    with self._lock:
                        self._append_payload_locked(sequence, task, "response", redacted.decode("utf-8", errors="replace"),
                                                    http_status=row["http_status"])
            row["latency_seconds"] = round(time.perf_counter() - started, 4)
            row = self._audit_value(row)
            from .observation import record_model_call
            record_model_call(row)
            with self._lock, (self.audit_dir / "calls.jsonl").open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(row, ensure_ascii=False) + "\n")
                if row["model_mismatch"] and not self._warned_model_mismatch:
                    self._warned_model_mismatch = True
                    print(f"Warning: model mismatch, requested {row['model']!r}, gateway served {row['served_model']!r}.",
                          file=sys.stderr, flush=True)


class RemoteModelTransport(Protocol):
    def complete(self, *, task: str, payload: dict) -> dict: ...


class RemoteModelAdapter:
    """Thin task transport; semantic parsing remains owned by S."""

    def __init__(self, transport: RemoteModelTransport):
        self.transport = transport

    @property
    def max_tokens(self) -> int:
        return getattr(self.transport, "max_tokens", 4096)

    def complete(self, *, task: str, payload: dict) -> dict:
        return self.transport.complete(task=task, payload=payload)
