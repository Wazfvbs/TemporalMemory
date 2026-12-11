"""Single attempts against local HTTP faults with observable client phases."""

from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from threading import Event, Thread

import httpx
import pytest

from temporal_memory_next.adapters.model import HttpModelTransport, ModelResponseError, RequestBudgetExceeded
from temporal_memory_next.application.events import StageFailure
from temporal_memory_next.bootstrap import build_backend
from temporal_memory_next.memory.models import SourceMessage
from temporal_memory_next.semantic.remote import RemoteSemanticAdapter


pytestmark = pytest.mark.next
SECRET = "private-fixture-key"
MESSAGE = {"messages": [{"role": "user", "content": "hello"}]}


def envelope(finish="stop", content='{"ok":true}'):
    return json.dumps({"choices": [{"finish_reason": finish, "message": {"content": content}}],
                       "usage": {"prompt_tokens": 12, "completion_tokens": 2, "total_tokens": 14}}).encode()


@pytest.fixture
def local_service():
    replies, calls = deque(), []
    release = Event()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            calls.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            code, body, mode = replies.popleft()
            if mode == "stall_headers":
                release.wait(timeout=3)
                return
            self.send_response(code)
            if mode == "upstream_timing":
                self.send_header("Server-Timing", "compute;dur=2.5,queue;dur=3")
            self.send_header("Content-Length", str(len(body) + (2 if mode == "stall_body" else 0)))
            self.end_headers()
            if body:
                self.wfile.write(body)
                self.wfile.flush()
            if mode == "stall_body":
                release.wait(timeout=3)

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/v1", replies, calls
        finally:
            release.set()
            server.shutdown()
            thread.join()


def transport(folder, url, **options):
    return HttpModelTransport(base_url=url, model="local-fixture", api_key=SECRET, audit_dir=folder,
                              max_requests=options.pop("max_requests", 1), max_tokens=100, **options)


def audit(folder):
    return [json.loads(line) for line in (folder / "calls.jsonl").read_text(encoding="utf-8").splitlines()]


def test_answer_preserves_literal_line_breaks_and_tabs_in_model_json(tmp_path):
    content = '{"version_citations":["f1"],"text":"第一行\r\n第二行\t附注"}'
    body = envelope(content=content)
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(200, content=body))) as client:
        folder = tmp_path / "calls"
        model = transport(folder, "https://fixture.invalid/v1", client=client)
        result = model.complete(task="answer", payload=MESSAGE)
    assert result == {"version_citations": ["f1"], "text": "第一行\r\n第二行\t附注"}
    row, = audit(folder)
    assert row["status"] == "ok" and row["error_category"] is None


@pytest.mark.parametrize(("content", "error"), [
    ('{"text":"未结束"', json.JSONDecodeError),
    ('{"text":"说"好"。"}', json.JSONDecodeError),
    ('{"text":"控制\x00字符"}', json.JSONDecodeError),
    ('["f1"]', ModelResponseError),
])
def test_invalid_model_json_keeps_response_format_failure_without_retry(tmp_path, content, error):
    body = envelope(content=content)
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(200, content=body))) as client:
        folder = tmp_path / "calls"
        model = transport(folder, "https://fixture.invalid/v1", client=client, max_requests=3, max_retries=2)
        with pytest.raises(error):
            model.complete(task="answer", payload=MESSAGE)
    row, = audit(folder)
    assert (row["status"], row["error_category"], row["retry_count"]) == ("error", "response_format", 0)


@pytest.mark.parametrize(("code", "body", "category"), [
    pytest.param(503, b'{"error":"unavailable"}', "unavailable", id="F01_503"),
    pytest.param(200, envelope("length", '{"assertions":'), "truncated", id="F02_length"),
    pytest.param(429, b"rate", "rate_limited", id="http429"),
    pytest.param(200, b"", "empty_body", id="empty200"),
])
def test_fault_through_public_remember(tmp_path, local_service, code, body, category):
    url, replies, calls = local_service
    # A recovered second response must not be consumed without a new invocation.
    replies.extend([(code, body, ""), (200, envelope(), "")])
    folder = tmp_path / "calls"
    model = transport(folder, url, max_requests=2)
    backend = build_backend(tmp_path / "m.db", semantic=RemoteSemanticAdapter(model))
    when = datetime.now(timezone.utc)
    with pytest.raises(StageFailure) as caught:
        backend["write"].remember(SourceMessage(text="我喜欢茶", session_id="s", source_id="x",
                                               known_at=when, message_at=when))
    assert caught.value.result.status == "incomplete" and caught.value.error.stage == "semantic"
    assert not caught.value.result.commits and not caught.value.result.deferred
    row, = audit(folder)
    assert row["http_status"] == code and row["error_category"] == category
    assert row["status"] == "error" and row["cost"] is None and row["retry_count"] == 0
    assert row["body_state"] == ("complete" if body else "empty")
    assert row["response_bytes"] == len(body)
    assert (folder / "001-extract.response.txt").read_bytes() == body
    assert row["phase_ms"]["connect_tcp"] is not None and row["phase_ms"]["receive_response_headers"] is not None
    assert row["server_ms"] == {"queue": None, "compute": None}
    assert len(replies) == len(calls) == model.calls == 1


@pytest.mark.parametrize(("mode", "body", "state"), [
    ("stall_headers", b"", "not_received"), ("stall_body", b"first bytes", "partial"),
])
def test_read_timeout_preserves_only_received_bytes(tmp_path, local_service, mode, body, state):
    url, replies, calls = local_service
    replies.append((200, body, mode))
    folder = tmp_path / "calls"
    model = transport(folder, url, timeout=0.2)
    with pytest.raises(TimeoutError, match="read_timeout"):
        model.complete(task="answer", payload=MESSAGE)
    row, = audit(folder)
    assert row["error_category"] == "read_timeout" and row["body_state"] == state
    assert row["response_bytes"] == len(body) and len(calls) == model.calls == 1
    response = folder / "001-answer.response.txt"
    if body:
        assert response.read_bytes() == body
    else:
        assert not response.exists()


def test_injected_connect_timeout_is_distinct_from_read_timeout(tmp_path):
    def fail(request):
        raise httpx.ConnectTimeout("injected fixture", request=request)
    folder = tmp_path / "calls"
    with httpx.Client(transport=httpx.MockTransport(fail)) as client:
        model = transport(folder, "https://fixture.invalid/v1", client=client)
        with pytest.raises(TimeoutError, match="connect_timeout"):
            model.complete(task="answer", payload=MESSAGE)
    row, = audit(folder)
    assert row["error_category"] == "connect_timeout" and row["http_status"] is None
    assert row["body_state"] == "not_received" and row["response_bytes"] == 0


def test_concurrent_calls_enforce_shared_budget_and_redact_echo(tmp_path, local_service):
    url, replies, calls = local_service
    replies.append((200, envelope(content=json.dumps({"echo": SECRET})), "upstream_timing"))
    folder = tmp_path / "calls"
    model = transport(folder, url)
    payload = {"messages": [{"role": "user", "content": SECRET}]}
    with ThreadPoolExecutor(4) as workers:
        attempts = [workers.submit(model.complete, task="extract", payload=payload) for _ in range(4)]
    results = [f.result() for f in attempts if f.exception() is None]
    assert results == [{"echo": SECRET}] and len(calls) == model.calls == 1
    assert sum(isinstance(f.exception(), RequestBudgetExceeded) for f in attempts) == 3
    assert all(SECRET.encode() not in f.read_bytes() for f in folder.iterdir())
    row, = audit(folder)
    assert row["usage"]["total_tokens"] == 14 and row["cost"] is None
    assert row["server_ms"] == {"queue": 3.0, "compute": 2.5}
