"""Offline adapter protocol, transport accounting, and public M/T substitution proof."""

from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date, datetime, timezone
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import sqlite3
import struct
import subprocess
import sys
from threading import Barrier, Event, Thread

import httpx
import pytest

from temporal_memory_next.adapters.embedding import (
    CachedEmbeddingAdapter, DeterministicEmbeddingAdapter, EmbeddingError, HttpEmbeddingAdapter,
)
from temporal_memory_next.application.contracts import BrowseRequest, QueryRequest
from temporal_memory_next.bootstrap import build_backend, build_runtime
from temporal_memory_next.memory.models import SourceMessage
from temporal_memory_next.retrieval.search import MemoryRetriever


@pytest.fixture
def endpoint():
    """Real loopback HTTP, reversed indices and intentionally non-semantic dense vectors."""
    replies, received = deque(), []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            received.append((self.path, self.headers.get("Authorization"), payload))
            if replies:
                code, value = replies.popleft()
                if isinstance(value, Event):
                    value.wait(timeout=2)
                    return
            else:
                rows = [{"index": i, "embedding": [1, len(text), 0.5]} for i, text in enumerate(payload["input"])]
                code, value = 200, {"data": rows[::-1], "usage": {"prompt_tokens": 8, "total_tokens": 8}}
            body = value if isinstance(value, bytes) else json.dumps(value).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}", replies, received
        finally:
            server.shutdown()
            thread.join()


def make_http(tmp_path, url, **options):
    return HttpEmbeddingAdapter(base_url=url, model="BAAI/bge-m3", audit_dir=tmp_path,
                                max_requests=options.pop("max_requests", 5), **options)


def audit(adapter):
    return [json.loads(line) for line in adapter.audit_path.read_text(encoding="utf-8").splitlines()]


class RecordingVectors:
    max_batch_size = 2

    def __init__(self, dimensions=2):
        self.calls = []
        self.dimensions = dimensions

    def embed(self, texts):
        self.calls.append(tuple(texts))
        return tuple((float(len(text)),) * self.dimensions for text in texts)


def test_sidecar_float64_blob_round_trips_every_bit_without_json(tmp_path):
    path = tmp_path / "vectors.db"
    vector = (0.1, 1 / 3, -0.1234567890123456, -0.0, 5e-324, 3.141592653589793) * 32
    packed = struct.Struct(f"<{len(vector)}d")
    provider = RecordingVectors()
    provider.embed = lambda texts: (vector,)
    adapter = CachedEmbeddingAdapter(provider, path, model_key="one")
    assert adapter.embed(["sample"]) == (vector,)
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA journal_mode").fetchone() == ("wal",)
        blob, legacy = db.execute("SELECT vector_blob, vector_json FROM embeddings").fetchone()
        assert legacy is None and blob == packed.pack(*vector)
        assert len(blob) < 0.75 * len(json.dumps(vector))

    unused = RecordingVectors()
    reopened = CachedEmbeddingAdapter(unused, path, model_key="one")
    assert packed.pack(*reopened.embed(["sample"])[0]) == packed.pack(*vector)
    assert unused.calls == []


@pytest.mark.parametrize("bad", [b"", b"bad", "12345678", struct.pack("<d", float("nan")),
                                 struct.pack("<d", float("inf"))])
def test_sidecar_rejects_corrupt_blob_without_json_fallback(tmp_path, bad):
    path = tmp_path / "vectors.db"
    cache = CachedEmbeddingAdapter(RecordingVectors(), path, model_key="one")
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("INSERT INTO embeddings(model_key, text, vector_blob, vector_json) VALUES(?,?,?,?)",
                   ("one", "damaged", bad, "[1.0]"))
    with pytest.raises(EmbeddingError, match="^embedding_response_vector$"):
        cache.embed(["damaged"])


def test_legacy_sidecar_preserves_bytes_until_successful_write_and_reads_mixed_rows(tmp_path):
    path = tmp_path / "old.db"
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE embeddings(model_key TEXT NOT NULL, text TEXT NOT NULL,"
                   " vector_json TEXT NOT NULL, PRIMARY KEY(model_key, text))")
        db.execute("INSERT INTO embeddings VALUES('one', 'old', '[0.1, -0.25]')")
    digest = hashlib.sha256(path.read_bytes()).digest()
    provider = RecordingVectors()
    cache = CachedEmbeddingAdapter(provider, path, model_key="one")
    assert cache.embed(["old"]) == ((0.1, -0.25),)
    assert provider.calls == [] and hashlib.sha256(path.read_bytes()).digest() == digest

    drift = CachedEmbeddingAdapter(RecordingVectors(dimensions=3), path, model_key="one")
    with pytest.raises(EmbeddingError, match="^embedding_response_dimensions$"):
        drift.embed(["bad"])
    with closing(sqlite3.connect(path)) as db:
        assert "vector_blob" not in {row[1] for row in db.execute("PRAGMA table_info(embeddings)")}

    assert cache.embed(["old", "new"]) == ((0.1, -0.25), (3., 3.))
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA journal_mode").fetchone() == ("delete",)
        assert db.execute("SELECT text, vector_blob, vector_json FROM embeddings ORDER BY text").fetchall() == [
            ("new", struct.pack("<2d", 3., 3.), ""), ("old", None, "[0.1, -0.25]")]
    unused = RecordingVectors()
    assert CachedEmbeddingAdapter(unused, path, model_key="one").embed(["new", "old"]) == ((3., 3.), (0.1, -0.25))
    assert unused.calls == []
    with pytest.raises(EmbeddingError, match="^embedding_response_dimensions$"):
        drift.embed(["new", "bad"])


def test_sidecar_deduplicates_batches_persists_and_isolates_models(tmp_path):
    path = tmp_path / "memory.vectors.sqlite3"
    memory = tmp_path / "memory.sqlite3"
    memory.write_bytes(b"existing memory database")
    with pytest.raises(ValueError, match="requires_sidecar"):
        CachedEmbeddingAdapter(RecordingVectors(), memory, model_key="one")
    first = RecordingVectors()
    adapter = CachedEmbeddingAdapter(first, path, model_key="one")
    assert adapter.embed(["A", "BB", "A", "CCC", "BB"]) == (
        (1., 1.), (2., 2.), (1., 1.), (3., 3.), (2., 2.))
    assert first.calls == [("A", "BB"), ("CCC",)]

    second = RecordingVectors()
    reopened = CachedEmbeddingAdapter(second, path, model_key="one")
    assert reopened.embed(["CCC", "A"]) == ((3., 3.), (1., 1.))
    assert not second.calls
    assert reopened.embed(["", "A"]) == ((0., 0.), (1., 1.)) and second.calls == [("",)]
    third = RecordingVectors(dimensions=3)
    assert CachedEmbeddingAdapter(third, path, model_key="two").embed(["A"]) == ((1., 1., 1.),)
    assert third.calls == [("A",)] and path.is_file()
    assert memory.read_bytes() == b"existing memory database"


@pytest.mark.parametrize("invalid", [(), ((float("nan"), 0),), ((True, 0),), ((0,),), ((),)])
def test_sidecar_rejects_bad_later_batch_atomically(tmp_path, invalid):
    path = tmp_path / "cache.db"
    provider = RecordingVectors()
    adapter = CachedEmbeddingAdapter(provider, path, model_key="one")
    adapter.embed(["prior"])
    results = iter([((1, 2), (2, 4)), invalid])
    provider.embed = lambda texts: next(results)
    with pytest.raises(EmbeddingError):
        adapter.embed(["A", "B", "C"])
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT text FROM embeddings").fetchall() == [("prior",)]
    good = RecordingVectors()
    assert CachedEmbeddingAdapter(good, path, model_key="one").embed(["prior", "A"]) == ((5., 5.), (1., 1.))
    assert good.calls == [("A",)]


def test_sidecar_rejects_dimension_drift_even_without_cache_hits(tmp_path):
    path = tmp_path / "cache.db"
    CachedEmbeddingAdapter(RecordingVectors(), path, model_key="one").embed(["first"])
    drift = CachedEmbeddingAdapter(RecordingVectors(dimensions=3), path, model_key="one")
    with pytest.raises(EmbeddingError, match="dimensions"):
        drift.embed(["second"])
    good = RecordingVectors()
    CachedEmbeddingAdapter(good, path, model_key="one").embed(["first", "second"])
    assert good.calls == [("second",)]


def test_sidecar_threaded_hits_use_one_underlying_batch(tmp_path):
    provider = RecordingVectors()
    cache = CachedEmbeddingAdapter(provider, tmp_path / "cache.db", model_key="shared")
    with ThreadPoolExecutor(4) as pool:
        vectors = list(pool.map(cache.embed, [["x", "yy"]] * 8))
    assert vectors == [((1., 1.), (2., 2.))] * 8
    assert provider.calls == [("x", "yy")]


def test_concurrent_first_open_creates_one_wal_sidecar_and_commits_one_value(tmp_path):
    path = tmp_path / "first-open.db"
    workers = 6
    opening, embedding = Barrier(workers), Barrier(workers)

    def open_and_write(value):
        class ConcurrentProvider:
            def embed(self, texts):
                embedding.wait(timeout=10)
                return ((float(value),),)

        opening.wait(timeout=10)
        adapter = CachedEmbeddingAdapter(ConcurrentProvider(), path, model_key="shared")
        return adapter.embed(["same"])

    with ThreadPoolExecutor(workers) as pool:
        results = list(pool.map(open_and_write, range(workers)))
    assert results == [results[0]] * workers
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA journal_mode").fetchone() == ("wal",)
        assert db.execute("SELECT vector_blob FROM embeddings").fetchall() == [(struct.pack("<d", *results[0][0]),)]


def test_concurrent_sidecar_instances_return_the_same_committed_vector(tmp_path):
    together = Barrier(2)
    path = tmp_path / "cache.db"

    class Simultaneous:
        def __init__(self, value):
            self.value = value

        def embed(self, texts):
            together.wait(timeout=5)
            return ((self.value,),)

    adapters = [CachedEmbeddingAdapter(Simultaneous(i), path, model_key="shared") for i in (1, 2)]
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda a: a.embed(["same text"]), adapters))
    assert results[0] == results[1] == adapters[0].embed(["same text"])


@pytest.mark.parametrize(("host", "expected"), [
    ("localhost", False), ("127.0.0.1", False), ("[::1]", False), ("bge.invalid", True),
])
def test_embedding_http_uses_environment_proxies_only_for_non_loopback(tmp_path, monkeypatch, host, expected):
    import httpx

    client = httpx.Client
    observed = []
    def mock_client(**kwargs):
        observed.append(kwargs["trust_env"])
        transport = httpx.MockTransport(lambda req: httpx.Response(200, json={"data": [{"index": 0, "embedding": [1]}]}))
        return client(transport=transport, **kwargs)

    monkeypatch.setattr(httpx, "Client", mock_client)
    assert make_http(tmp_path, "http://" + host).embed(["x"]) == ((1.,),)
    assert observed == [expected]


def test_transport_is_bounded_single_attempt_and_secret_free(tmp_path, endpoint):
    url, replies, received = endpoint
    adapter = make_http(tmp_path, url + "/v1/", api_key="private-key", max_batch_size=2, max_requests=2)
    assert adapter.embed([]) == ()
    with pytest.raises(ValueError, match="embedding_batch_limit_exceeded"):
        adapter.embed(["1", "2", "3"])
    assert adapter.embed(["private-text", "B"]) == ((1., 12., .5), (1., 1., .5))
    replies.append((503, b"echoed provider credential private-key and private-text"))
    with pytest.raises(EmbeddingError, match="embedding_http_503"):
        adapter.embed(["private-text"])
    with pytest.raises(EmbeddingError, match="embedding_request_budget_exhausted"):
        adapter.embed(["another"])
    assert len(received) == adapter.calls == 2
    assert received[0] == ("/v1/embeddings", "Bearer private-key",
                           {"model": "BAAI/bge-m3", "input": ["private-text", "B"]})
    rows = audit(adapter)
    assert [(row["http_status"], row["status"], row["retry_count"]) for row in rows] == [
        (200, "ok", 0), (503, "error", 0)]
    assert rows[0]["usage"] == {"prompt_tokens": 8, "total_tokens": 8}
    assert rows[1]["usage"] is None and all(row["cost"] is None for row in rows)
    assert all(row["latency_seconds"] >= 0 for row in rows)
    raw = adapter.audit_path.read_text(encoding="utf-8")
    assert all(secret not in raw for secret in ("private-text", "private-key", "Authorization", url))


def test_timeout_and_redirect_both_stop_after_one_request(tmp_path, endpoint):
    url, replies, received = endpoint
    release = Event()
    replies.extend([(200, release), (307, b"follow-me")])
    adapter = make_http(tmp_path, url, timeout=0.15, max_requests=2)
    try:
        with pytest.raises(EmbeddingError, match="embedding_request_timeout"):
            adapter.embed(["stalled"])
    finally:
        release.set()
    with pytest.raises(EmbeddingError, match="embedding_http_307"):
        adapter.embed(["redirect"])
    assert [row["error"] for row in audit(adapter)] == ["embedding_request_timeout", "embedding_http_307"]
    assert len(received) == adapter.calls == 2


@pytest.mark.parametrize("fault", [408, 503, 520, 552, httpx.ReadTimeout, httpx.RemoteProtocolError])
def test_embedding_retries_transient_failures_and_audits_each_attempt(tmp_path, monkeypatch, fault):
    seen, delays = [], []
    def reply(transport, request):
        seen.append(request.content)
        if len(seen) == 1:
            if isinstance(fault, int):
                return httpx.Response(fault)
            raise fault("fixture", request=request)
        return httpx.Response(200, json={"data": [{"index": 0, "embedding": [0.5, 1]}]})

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", reply)
    adapter = make_http(tmp_path, "http://localhost", max_retries=2, retry_backoff_seconds=0.25, sleep=delays.append)
    assert adapter.embed(["x"]) == ((0.5, 1.),)
    assert adapter.calls == len(seen) == 2 and seen[0] == seen[1]
    assert delays == [0.25]
    assert [(r["sequence"], r["retry_count"], r["status"]) for r in audit(adapter)] == [
        (1, 0, "error"), (2, 1, "ok")]


@pytest.mark.parametrize(("response", "error"), [
    (httpx.Response(400), "http_400"), (httpx.Response(307), "http_307"), (httpx.Response(500), "http_500"),
    (httpx.Response(501), "http_501"),
    (httpx.Response(200, text="not JSON"), "response_json"),
    (httpx.Response(200, json={"data": []}), "response_count"),
    (httpx.Response(200, json={"data": [{"index": 0, "embedding": [1, "x"]}]}), "response_value"),
    (httpx.Response(200, json={"data": [{"index": 0, "embedding": [1, 2, 3]}]}), "response_dimensions"),
])
def test_embedding_permanent_failures_never_retry(tmp_path, monkeypatch, response, error):
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", lambda self, request: response)
    adapter = make_http(tmp_path, "http://localhost", max_retries=2, sleep=pytest.fail, dimensions=2)
    with pytest.raises(EmbeddingError, match="embedding_" + error):
        adapter.embed(["x"])
    assert adapter.calls == 1 and [r["retry_count"] for r in audit(adapter)] == [0]


def test_embedding_retry_budget_preserves_last_real_error(tmp_path, monkeypatch):
    replies = iter([429, 504])
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", lambda self, request: httpx.Response(next(replies)))
    delays = []
    adapter = make_http(tmp_path, "http://localhost", max_requests=2, max_retries=3, sleep=delays.append)
    with pytest.raises(EmbeddingError, match="embedding_http_504"):
        adapter.embed(["x"])
    with pytest.raises(EmbeddingError, match="embedding_request_budget_exhausted"):
        adapter.embed(["y"])
    assert delays == [1.] and adapter.calls == 2
    assert [r["retry_count"] for r in audit(adapter)] == [0, 1]


@pytest.mark.parametrize("invalid", [
    {"max_retries": True}, {"max_retries": 0.0}, {"max_retries": -1},
    {"retry_backoff_seconds": float("inf")}, {"retry_backoff_seconds": -0.1},
])
def test_embedding_rejects_bad_retry_config(tmp_path, invalid):
    with pytest.raises(ValueError):
        make_http(tmp_path, "http://localhost", **invalid)
    assert not (tmp_path / "embedding-calls.jsonl").exists()


def test_configured_dimension_and_preflight_limits(tmp_path, endpoint):
    url, _, received = endpoint
    with pytest.raises(ValueError, match="base_url"):
        make_http(tmp_path, url + "/?access_token=private")
    with pytest.raises(ValueError, match="api_key"):
        make_http(tmp_path, url, api_key="private\nvalue")
    adapter = make_http(tmp_path, url, dimensions=2)
    with pytest.raises(ValueError, match="sequence"):
        adapter.embed("single text")
    with pytest.raises(EmbeddingError, match="dimensions"):
        adapter.embed(["a"])
    assert len(received) == adapter.calls == 1


@pytest.mark.parametrize(("rows", "error"), [
    ([], "count"), ([{"index": False, "embedding": [1]}], "index"),
    ([{"index": 1, "embedding": [1]}], "index"), ([{"index": 0, "embedding": []}], "vector"),
    ([{"index": 0, "embedding": [float("nan")]}], "value"),
    ([{"index": 0, "embedding": [float("inf")]}], "value"),
    ([{"index": 0, "embedding": [True]}], "value"), ([{"index": 0, "embedding": ["1"]}], "value"),
])
def test_invalid_response_is_audited(tmp_path, endpoint, rows, error):
    url, replies, received = endpoint
    adapter = make_http(tmp_path, url)
    replies.append((200, {"data": rows}))
    with pytest.raises(EmbeddingError, match="embedding_response_" + error):
        adapter.embed(["x"])
    assert len(received) == 1 and audit(adapter)[0]["error"] == "embedding_response_" + error


def test_malformed_json_duplicate_index_and_dimension_drift(tmp_path, endpoint):
    url, replies, received = endpoint
    adapter = make_http(tmp_path, url)
    for size, item, expected in [
        (1, b"not JSON", "json"),
        (2, {"data": [{"index": 0, "embedding": [1]}] * 2}, "index"),
        (2, {"data": [{"index": 1, "embedding": [1]}, {"index": 0, "embedding": [1, 2]}]}, "dimensions"),
    ]:
        replies.append((200, item))
        with pytest.raises(EmbeddingError, match="embedding_response_" + expected):
            adapter.embed(["x"] * size)
    assert adapter.dimensions is None
    assert adapter.embed(["ok"]) == ((1., 2., .5),)
    replies.append((200, {"data": [{"index": 0, "embedding": [1, 2]}]}))
    with pytest.raises(EmbeddingError, match="dimensions"):
        adapter.embed(["x"])
    assert adapter.dimensions == 3 and len(audit(adapter)) == len(received) == 5


def test_concurrent_calls_share_one_explicit_budget(tmp_path, endpoint):
    url, replies, received = endpoint
    adapter = make_http(tmp_path, url, max_requests=1)
    with ThreadPoolExecutor(2) as pool:
        attempts = [pool.submit(adapter.embed, ["x"]) for _ in range(2)]
    assert len(received) == adapter.calls == len(audit(adapter)) == 1
    assert sorted(str(f.exception()) for f in attempts) == ["None", "embedding_request_budget_exhausted"]


def test_deterministic_embeds_across_processes_and_hash_seeds():
    code = ("import json; from temporal_memory_next.adapters.embedding import DeterministicEmbeddingAdapter; "
            "print(json.dumps(DeterministicEmbeddingAdapter(dimensions=17).embed(['项目 A','Ａ',''])))")
    outputs = [subprocess.check_output([sys.executable, "-X", "utf8", "-c", code],
                        env={**os.environ, "PYTHONHASHSEED": seed}) for seed in ("42", "7")]
    assert outputs[0] == outputs[1]
    adapter = DeterministicEmbeddingAdapter(dimensions=17)
    assert tuple(map(tuple, json.loads(outputs[0]))) == adapter.embed(["项目 A", "a", ""])
    assert adapter.embed([""])[0] == (0.,) * 17


@pytest.mark.parametrize("factory", [build_backend, build_runtime])
def test_composition_has_one_owner_for_the_retrieval_strategy(tmp_path, factory):
    db = tmp_path / "memory.sqlite3"
    custom = MemoryRetriever()
    with pytest.raises(ValueError, match="custom_retriever_owns_embedding_and_limits"):
        factory(db, retriever=custom, embedding=DeterministicEmbeddingAdapter())
    for name in ("candidate_limit", "write_limit", "write_compare_limit", "list_candidate_limit", "shortlist_width",
                 "vector_cache_size"):
        with pytest.raises(ValueError, match="custom_retriever_owns_embedding_and_limits"):
            factory(db, retriever=custom, **{name: 1})
    assert not db.exists()
    wrapped = factory(db, retriever=custom)
    assert wrapped["query"].retriever is wrapped["write"].retriever is custom


def public_domain_bytes(backend):
    """Pin write wall clock and compare the complete committed versions, views and time decisions."""
    def instant(day):
        return datetime(2026, 5, day, 12, tzinfo=timezone.utc)

    session = "adapter-proof"
    writes = []
    for i, text in enumerate(("我喜欢 Python。", "我喜欢 Python。", "我使用 Rust。", "我使用 Rust。"), 1):
        known = instant(i)
        backend["write"].clock = lambda: known
        result = backend["write"].remember(SourceMessage(source_id=f"s{i}", session_id=session,
                message_at=known, known_at=known, text=text))
        assert result.status == "completed"
        writes.extend(result.changes)
    assert [entry.kind for entry in writes] == ["add", "merge", "add", "merge"]
    payload = [entry.model_dump(mode="json") for entry in writes]
    for cutoff, valid_on in ((1, None), (4, None), (4, date(2026, 5, 1))):
        view = backend["browse"].browse(BrowseRequest(session_id=session, known_as_of=instant(cutoff), valid_on=valid_on))
        assert len(view.records) == (1 if cutoff == 1 else 2)
        payload.append(view.model_dump(mode="json"))
        for record in view.records:
            versions = backend["browse"].versions(session, record.memory_id, known_as_of=instant(cutoff))
            payload.extend(entry.model_dump(mode="json") for entry in versions)
    for question, expected in (("我喜欢什么？", "supported"), ("2026-05-01 我喜欢什么？", "unknown")):
        answer = backend["query"].ask(QueryRequest(session_id=session, question=question, reference_at=instant(4),
                                                   known_as_of=instant(4)))
        assert answer.status == expected
        payload.append([answer.status, answer.source_citations, answer.version_citations,
                        [q.model_dump(mode="json") for q in answer.evidence.qualifications]])
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def test_loopback_http_offline_vectors_and_lexical_preserve_m_and_t_bytes(tmp_path, endpoint):
    url, _, received = endpoint
    http = make_http(tmp_path / "audit", url, max_requests=20)
    deterministic = DeterministicEmbeddingAdapter()
    configs = [("lexical", None), ("loopback", http), ("offline", deterministic)]
    outcomes = [public_domain_bytes(build_backend(tmp_path / f"{name}.db", embedding=adapter))
                for name, adapter in configs]
    assert outcomes[0] == outcomes[1] == outcomes[2]
    assert received and http.calls == len(received) == len(audit(http))
