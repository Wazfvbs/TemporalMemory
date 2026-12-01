"""Model transport; no memory policy or semantic repair lives here."""

from __future__ import annotations

from typing import Protocol
import json
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx


class ModelResponseError(RuntimeError):
    pass


class RequestBudgetExceeded(RuntimeError):
    pass


class HttpModelTransport:
    """Explicitly configured, single-attempt JSON chat transport with local audit.

    Audit stores request bodies and response bodies, never authentication headers.
    A transport instance belongs to one sequential application runner.
    """

    def __init__(self, *, base_url: str, model: str, api_key: str, audit_dir: Path,
                 max_requests: int, max_tokens: int, timeout: float = 60,
                 temperature: float = 0, enable_thinking: bool | None = None,
                 client=None):
        if max_requests < 1 or max_tokens < 1 or timeout <= 0:
            raise ValueError("invalid_request_limits")
        self.url = base_url.rstrip("/") + "/chat/completions"
        self.model, self.api_key = model, api_key
        self.audit_dir = Path(audit_dir)
        self.audit_dir.mkdir(parents=True, exist_ok=False)
        self.max_requests, self.max_tokens, self.timeout = max_requests, max_tokens, timeout
        self.temperature, self.enable_thinking = temperature, enable_thinking
        self.client = client
        self.calls = 0

    def complete(self, *, task: str, payload: dict) -> dict:
        if self.calls >= self.max_requests:
            raise RequestBudgetExceeded("request_budget_exhausted")
        self.calls += 1
        stem = self.audit_dir / f"{self.calls:03d}-{task}"
        body = {"model": self.model, "messages": payload["messages"], "stream": False,
                "temperature": self.temperature, "max_tokens": self.max_tokens,
                "response_format": {"type": "json_object"}}
        if self.enable_thinking is not None:
            body["enable_thinking"] = self.enable_thinking
        stem.with_suffix(".request.json").write_text(json.dumps(body, ensure_ascii=False, indent=2), encoding="utf-8")
        row = {"sequence": self.calls, "task": task, "model": self.model, "cost": None,
               "started_at": datetime.now(timezone.utc).isoformat(), "retry_count": 0,
               "usage": None, "status": "error"}
        started = time.perf_counter()
        headers = {"Authorization": "Bearer " + self.api_key} if self.api_key else {}
        try:
            if self.client is None:
                with httpx.Client(timeout=self.timeout, follow_redirects=False) as client:
                    response = client.post(self.url, json=body, headers=headers)
            else:
                response = self.client.post(self.url, json=body, headers=headers, timeout=self.timeout)
            stem.with_suffix(".response.txt").write_bytes(response.content)
            row["http_status"] = response.status_code
            if not response.is_success:
                raise ModelResponseError(f"model_http_{response.status_code}")
            data = response.json()
            row["usage"] = data.get("usage")
            row["served_model"] = data.get("model")
            choice = data["choices"][0]
            row["finish_reason"] = choice.get("finish_reason")
            if choice.get("finish_reason") != "stop":
                raise ModelResponseError("model_incomplete_completion")
            parsed = json.loads(choice["message"]["content"])
            if not isinstance(parsed, dict):
                raise ModelResponseError("model_output_not_object")
            row["status"] = "ok"
            return parsed
        except httpx.TimeoutException as exc:
            row["error_type"] = type(exc).__name__
            raise TimeoutError("model_request_timeout") from exc
        except Exception as exc:
            row["error_type"] = type(exc).__name__
            raise
        finally:
            row["latency_seconds"] = round(time.perf_counter() - started, 4)
            from .observation import record_model_call
            record_model_call(row)
            with (self.audit_dir / "calls.jsonl").open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(row, ensure_ascii=False) + "\n")


class RemoteModelTransport(Protocol):
    def complete(self, *, task: str, payload: dict) -> dict: ...


class RemoteModelAdapter:
    """Thin task transport; semantic parsing remains owned by S."""

    def __init__(self, transport: RemoteModelTransport):
        self.transport = transport

    def complete(self, *, task: str, payload: dict) -> dict:
        return self.transport.complete(task=task, payload=payload)
