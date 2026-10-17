import json
import sys
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from types import SimpleNamespace

import pytest

from temporal_memory.providers.base import ModelCallError
from temporal_memory.providers.http import HTTPChatBackend, HTTPEmbeddingBackend, HTTPSettings
from temporal_memory.providers.local import LocalBGEBackend, LocalQwenBackend
from temporal_memory.contracts.inference import GenerationSettings


@contextmanager
def server(replies):
    received = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            received.append((self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"]))), self.headers.get("Authorization")))
            status, payload = replies.pop(0)
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            if status == 302:
                self.send_header("Location", "http://127.0.0.1:1/should-not-follow")
            self.end_headers()
            self.wfile.write(json.dumps(payload).encode("utf-8"))

        def log_message(self, *args):
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{httpd.server_port}/v1", received
    finally:
        httpd.shutdown()
        thread.join()
        httpd.server_close()


def completion(**changes):
    return {"model": "test-qwen", "choices": [{"finish_reason": "stop", "message": {"content": '{"ok":true}'}}],
            "usage": {"prompt_tokens": 5, "completion_tokens": 2}} | changes


def test_http_chat_protocol_schema_and_identity(monkeypatch):
    monkeypatch.setenv("TEST_TEMPORAL_KEY", "fixture-secret")
    with server([(200, completion())]) as (url, received):
        backend = HTTPChatBackend(HTTPSettings(base_url=url, model_id="test-qwen", api_key_env="TEST_TEMPORAL_KEY"),
                                  GenerationSettings(enable_thinking=False))
        reply = backend.generate([{"role": "user", "content": "测试"}], {"type": "object"})
        assert reply.prompt_tokens == 5
        path, payload, auth = received[0]
        assert path == "/v1/chat/completions"
        assert payload["response_format"]["json_schema"]["schema"] == {"type": "object"}
        assert payload["stream"] is False
        assert payload["enable_thinking"] is False
        assert auth == "Bearer fixture-secret"


@pytest.mark.parametrize("response,code", [
    (completion(model="wrong-model"), "served_model_mismatch"),
    (completion(choices=[{"finish_reason": "length", "message": {"content": "{"}}]), "incomplete_completion"),
    (completion(choices=[]), "invalid_completion_envelope"),
    (completion(usage={"prompt_tokens": True}), "invalid_completion_envelope"),
])
def test_http_chat_rejects_wrong_or_incomplete_responses(response, code):
    with server([(200, response)]) as (url, _):
        backend = HTTPChatBackend(HTTPSettings(base_url=url, model_id="test-qwen"))
        with pytest.raises(ModelCallError, match=code):
            backend.generate([], {})


@pytest.mark.parametrize("status", [401, 302])
def test_http_errors_do_not_echo_secrets_or_follow_redirects(status):
    with server([(status, {"error": "private-secret-and-prompt"})]) as (url, received):
        backend = HTTPChatBackend(HTTPSettings(base_url=url, model_id="test-qwen"))
        with pytest.raises(ModelCallError) as error:
            backend.generate([], {})
        assert str(error.value) == f"http_{status}"
        assert len(received) == 1


def test_http_embeddings_reorder_response_indices():
    payload = {"model": "bge", "data": [{"index": 1, "embedding": [0.0, 1.0]}, {"index": 0, "embedding": [1.0, 0.0]}]}
    with server([(200, payload)]) as (url, received):
        vectors = HTTPEmbeddingBackend(HTTPSettings(base_url=url, model_id="bge")).embed(["一", "二"])
        assert vectors == ((1.0, 0.0), (0.0, 1.0))
        assert received[0][0] == "/v1/embeddings"


def test_http_embeddings_reject_duplicate_indices():
    payload = {"model": "bge", "data": [{"index": 0, "embedding": [1]}, {"index": 0, "embedding": [1]}]}
    with server([(200, payload)]) as (url, _):
        with pytest.raises(ModelCallError, match="embedding_envelope"):
            HTTPEmbeddingBackend(HTTPSettings(base_url=url, model_id="bge")).embed(["一", "二"])


def test_local_backends_do_not_accept_hub_ids_as_download_requests(tmp_path):
    with pytest.raises(ValueError, match="existing local model"):
        LocalQwenBackend(tmp_path / "does-not-exist")
    with pytest.raises(ValueError, match="existing local model"):
        LocalBGEBackend(tmp_path / "does-not-exist")


def test_local_bge_loads_offline_and_requests_normalized_embeddings(tmp_path, monkeypatch):
    calls = {}

    class Encoder:
        def __init__(self, path, **kwargs):
            calls["load"] = kwargs

        def encode(self, texts, **kwargs):
            calls["encode"] = kwargs
            return SimpleNamespace(tolist=lambda: [[1.0, 0.0] for _ in texts])

    monkeypatch.setitem(sys.modules, "sentence_transformers", SimpleNamespace(SentenceTransformer=Encoder))
    vectors = LocalBGEBackend(tmp_path).embed(["测试"])
    assert vectors == ((1.0, 0.0),)
    assert calls["load"]["local_files_only"] is True
    assert calls["load"]["trust_remote_code"] is False
    assert calls["encode"]["normalize_embeddings"] is True
