"""Embedding transports for R. The lexical backend requires neither transport."""

from __future__ import annotations

from array import array
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import sqlite3
import sys
from threading import Lock
import time
from typing import Protocol, Sequence
import unicodedata
from urllib.parse import urlsplit

from .retry import BoundedRetries, TransientFailure, is_retryable_status
from .sqlite_wal import enable_wal


class EmbeddingAdapter(Protocol):
    def embed(self, texts: Sequence[str]) -> tuple[tuple[float, ...], ...]: ...


def _texts(texts: Sequence[str]) -> tuple[str, ...]:
    if isinstance(texts, (str, bytes)) or not isinstance(texts, Sequence):
        raise ValueError("embedding_input_must_be_a_sequence_of_texts")
    batch = tuple(texts)
    if not all(isinstance(text, str) for text in batch):
        raise ValueError("embedding_input_must_be_a_sequence_of_texts")
    return batch


class DeterministicEmbeddingAdapter:
    """Offline character feature hashes. No trained weights or remote service."""

    def __init__(self, *, dimensions: int = 64):
        if type(dimensions) is not int or dimensions < 1:
            raise ValueError("invalid_embedding_dimensions")
        self.dimensions = dimensions

    def embed(self, texts: Sequence[str]) -> tuple[tuple[float, ...], ...]:
        vectors = []
        for text in _texts(texts):
            normalized = unicodedata.normalize("NFKC", text).casefold()
            counts = [0] * self.dimensions
            for width in (1, 2):
                for start in range(len(normalized) - width + 1):
                    feature = normalized[start:start + width].encode("utf-8")
                    digest = hashlib.blake2b(feature, digest_size=8, person=b"tm-next-emb-v1").digest()
                    index = int.from_bytes(digest, "big") % self.dimensions
                    counts[index] += 1
            norm = math.hypot(*counts) or 1
            vectors.append(tuple(count / norm for count in counts))
        return tuple(vectors)


class EmbeddingError(RuntimeError):
    """Service or response failure with a safe, stable diagnostic code."""


def _encode_vector(vector: tuple[float, ...]) -> bytes:
    values = array("d", vector)
    if sys.byteorder != "little":
        values.byteswap()
    return values.tobytes()


def _blob_dimensions(blob: bytes) -> int:
    if not isinstance(blob, (bytes, bytearray, memoryview)) or not blob or len(blob) % 8:
        raise EmbeddingError("embedding_response_vector")
    return len(blob) // 8


def _decode_vector(blob: bytes) -> tuple[float, ...]:
    _blob_dimensions(blob)
    values = array("d")
    values.frombytes(bytes(blob))
    if sys.byteorder != "little":
        values.byteswap()
    if not all(map(math.isfinite, values)):
        raise EmbeddingError("embedding_response_vector")
    return tuple(values)


def _dense_vector(values, dimensions):
    if not isinstance(values, (list, tuple)) or not values:
        raise EmbeddingError("embedding_response_vector")
    if dimensions is not None and len(values) != dimensions:
        raise EmbeddingError("embedding_response_dimensions")
    if not all(type(value) in (int, float) for value in values):
        raise EmbeddingError("embedding_response_value")
    try:
        vector = tuple(float(value) for value in values)
    except OverflowError:
        raise EmbeddingError("embedding_response_value") from None
    if not all(math.isfinite(value) for value in vector):
        raise EmbeddingError("embedding_response_value")
    return vector


def _ordered_vectors(data, count, dimensions):
    rows = data.get("data") if isinstance(data, dict) else None
    if not isinstance(rows, list) or len(rows) != count:
        raise EmbeddingError("embedding_response_count")
    by_index = {}
    for row in rows:
        index = row.get("index") if isinstance(row, dict) else None
        if type(index) is not int or not 0 <= index < count or index in by_index:
            raise EmbeddingError("embedding_response_index")
        vector = _dense_vector(row.get("embedding"), dimensions)
        dimensions = len(vector)
        by_index[index] = vector
    return tuple(by_index[index] for index in range(count))


class CachedEmbeddingAdapter:
    """Persist validated dense vectors in a sidecar. model_key is a public service/model identifier."""

    def __init__(self, adapter: EmbeddingAdapter, cache_path: Path, *, model_key: str):
        self.adapter = adapter
        self.cache_path = Path(cache_path).resolve()
        memory_path = Path(cache_path).with_name("memory.sqlite3")
        if (self.cache_path.name.casefold() == "memory.sqlite3"
                or (self.cache_path.exists() and memory_path.exists() and self.cache_path.samefile(memory_path))):
            raise ValueError("embedding_cache_requires_sidecar")
        if not isinstance(model_key, str) or not model_key.strip():
            raise ValueError("invalid_embedding_model_key")
        self.model_key = model_key
        self.max_batch_size = getattr(adapter, "max_batch_size", 32)
        if type(self.max_batch_size) is not int or self.max_batch_size < 1:
            raise ValueError("invalid_embedding_batch_size")
        self._lock = Lock()
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        is_new = not self.cache_path.exists() or self.cache_path.stat().st_size == 0
        with closing(sqlite3.connect(self.cache_path)) as db:
            db.execute("PRAGMA busy_timeout = 5000")
            if is_new:
                enable_wal(db)
                db.execute("PRAGMA synchronous = NORMAL")
            db.execute("CREATE TABLE IF NOT EXISTS embeddings (model_key TEXT NOT NULL, text TEXT NOT NULL,"
                       " vector_blob BLOB, vector_json TEXT, PRIMARY KEY (model_key, text))")

    @staticmethod
    def _columns(db):
        return {row[1]: row[3] for row in db.execute("PRAGMA table_info(embeddings)")}

    def _lookup(self, db, texts):
        hits = {}
        has_blob = "vector_blob" in self._columns(db)
        # Room for the namespace parameter even on SQLite builds with a 999-variable limit.
        for start in range(0, len(texts), 500):
            chunk = texts[start:start + 500]
            params = ",".join("?" for _ in chunk)
            clause = f" FROM embeddings WHERE model_key=? AND text IN ({params})"
            if has_blob:
                rows = db.execute("SELECT text, vector_blob, vector_json" + clause, (self.model_key, *chunk))
                for text, blob, raw in rows:
                    hits[text] = _decode_vector(blob) if blob is not None else tuple(json.loads(raw))
            else:
                rows = db.execute("SELECT text, vector_json" + clause, (self.model_key, *chunk))
                hits.update((text, tuple(json.loads(raw))) for text, raw in rows)
        return hits

    def embed(self, texts: Sequence[str]) -> tuple[tuple[float, ...], ...]:
        batch = _texts(texts)
        if not batch:
            return ()
        unique = tuple(dict.fromkeys(batch))
        with self._lock, closing(sqlite3.connect(self.cache_path)) as db, db:
            db.execute("PRAGMA busy_timeout = 5000")
            # Pin both the column layout and its rows across a concurrent legacy upgrade.
            db.execute("BEGIN")
            vectors = self._lookup(db, unique)
            db.commit()
            missing = [text for text in unique if text not in vectors]
            if missing:
                fresh = {}
                dimensions = None
                for start in range(0, len(missing), self.max_batch_size):
                    chunk = missing[start:start + self.max_batch_size]
                    result = self.adapter.embed(chunk)
                    if not isinstance(result, (list, tuple)) or len(result) != len(chunk):
                        raise EmbeddingError("embedding_response_count")
                    for text, values in zip(chunk, result):
                        fresh[text] = _dense_vector(values, dimensions)
                        dimensions = len(fresh[text])

                # Serialize competing writers only for validation and commit, never across HTTP calls.
                # synchronous is connection-local; keep WAL writes in NORMAL on these short connections too.
                if db.execute("PRAGMA journal_mode").fetchone()[0] == "wal":
                    db.execute("PRAGMA synchronous = NORMAL")
                db.execute("BEGIN IMMEDIATE")
                columns = self._columns(db)
                if "vector_blob" not in columns:
                    db.execute("ALTER TABLE embeddings ADD COLUMN vector_blob BLOB")
                row = db.execute("SELECT vector_blob, vector_json FROM embeddings WHERE model_key=? LIMIT 1",
                                 (self.model_key,)).fetchone()
                if row is not None:
                    blob, raw = row
                    existing_dim = _blob_dimensions(blob) if blob is not None else len(json.loads(raw))
                    if existing_dim != dimensions:
                        raise EmbeddingError("embedding_response_dimensions")
                legacy_json = "" if columns["vector_json"] else None
                inserted = db.executemany(
                    "INSERT INTO embeddings(model_key, text, vector_blob, vector_json) VALUES(?,?,?,?) "
                    "ON CONFLICT(model_key, text) DO NOTHING",
                    ((self.model_key, text, _encode_vector(vector), legacy_json) for text, vector in fresh.items()),
                )
                # Concurrent instances returning different values for a text must agree with the stored winner.
                vectors.update(fresh if inserted.rowcount == len(fresh) else self._lookup(db, missing))
            return tuple(vectors[text] for text in batch)


class HttpEmbeddingAdapter(BoundedRetries):
    """BGE-M3/OpenAI-compatible dense embeddings with a per-instance request cap.

    Pass a service root or its /v1 base, a fresh audit file location (audit_dir),
    and the approved maximum HTTP requests. A failed HTTP attempt uses one slot.
    Calls are serialized. Loopback endpoints bypass environment proxies.
    """

    def __init__(self, *, base_url: str, model: str, audit_dir: Path, max_requests: int,
                 api_key: str = "", timeout: float = 30, max_batch_size: int = 64,
                 dimensions: int | None = None, max_retries: int = 0,
                 retry_backoff_seconds: float = 1.0, sleep=time.sleep):
        if not isinstance(model, str) or not model.strip() or type(max_requests) is not int or max_requests < 1:
            raise ValueError("invalid_embedding_configuration")
        super().__init__(max_requests, max_retries, retry_backoff_seconds, sleep)
        if not isinstance(api_key, str) or any(not 33 <= ord(char) <= 126 for char in api_key):
            raise ValueError("invalid_embedding_api_key")
        if type(max_batch_size) is not int or max_batch_size < 1:
            raise ValueError("invalid_embedding_batch_size")
        if type(timeout) not in (int, float) or not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("invalid_embedding_timeout")
        if dimensions is not None and (type(dimensions) is not int or dimensions < 1):
            raise ValueError("invalid_embedding_dimensions")
        try:
            base = urlsplit(base_url)
            base.port  # Validate numeric syntax and port range before reserving budget.
        except ValueError:
            raise ValueError("invalid_embedding_base_url") from None
        if (base.scheme not in ("http", "https") or not base.hostname or base.username is not None
                or base.password is not None or base.query or base.fragment):
            raise ValueError("invalid_embedding_base_url")
        path = base.path.rstrip("/")
        self._trust_env = base.hostname not in ("127.0.0.1", "::1", "localhost")
        self.url = base._replace(path=path + ("/embeddings" if path.endswith("/v1") else "/v1/embeddings")).geturl()
        self.model, self._api_key = model, api_key
        self.max_batch_size, self.timeout = max_batch_size, timeout
        self.dimensions = dimensions
        self._lock = Lock()
        self.audit_path = Path(audit_dir) / "embedding-calls.jsonl"
        self.audit_path.parent.mkdir(parents=True, exist_ok=True)
        self.audit_path.touch(exist_ok=False)

    def embed(self, texts: Sequence[str]) -> tuple[tuple[float, ...], ...]:
        batch = _texts(texts)
        if not batch:
            return ()
        if len(batch) > self.max_batch_size:
            raise ValueError("embedding_batch_limit_exceeded")

        def reserve():
            if self.calls >= self.max_requests:
                return None
            self.calls += 1
            return self.calls

        def send(sequence, attempt):
            return self._embed_once(batch, sequence, attempt)

        with self._lock:
            return self._request_with_retries(reserve, send, EmbeddingError("embedding_request_budget_exhausted"))

    def _embed_once(self, batch, sequence, attempt):
        import httpx  # Optional services dependency. Offline embeddings need only stdlib.

        started = time.perf_counter()
        row = {"sequence": sequence, "task": "embedding", "model": self.model,
               "started_at": datetime.now(timezone.utc).isoformat(), "inputs": len(batch),
               "input_chars": sum(map(len, batch)), "retry_count": attempt, "status": "error",
               "http_status": None, "usage": None, "cost": None}
        headers = {"Authorization": "Bearer " + self._api_key} if self._api_key else {}
        try:
            with httpx.Client(timeout=self.timeout, follow_redirects=False, trust_env=self._trust_env) as client:
                with client.stream("POST", self.url, json={"model": self.model, "input": batch}, headers=headers) as response:
                    row["http_status"] = response.status_code
                    if not response.is_success:
                        raise EmbeddingError(f"embedding_http_{response.status_code}")
                    response.read()
            try:
                data = response.json()
            except (ValueError, UnicodeError):
                raise EmbeddingError("embedding_response_json") from None
            vectors = _ordered_vectors(data, len(batch), self.dimensions)
            self.dimensions = len(vectors[0])
            row["dimensions"] = self.dimensions
            if isinstance(data.get("usage"), dict):
                row["usage"] = {name: data["usage"][name] for name in ("prompt_tokens", "total_tokens")
                                if type(data["usage"].get(name)) is int and data["usage"][name] >= 0} or None
            row["status"] = "ok"
            return vectors
        except httpx.TransportError as exc:
            row["error"] = ("embedding_request_timeout" if isinstance(exc, httpx.TimeoutException)
                            else "embedding_transport_failed")
            raise TransientFailure(EmbeddingError(row["error"])) from None
        except httpx.HTTPError:
            row["error"] = "embedding_transport_failed"
            raise EmbeddingError(row["error"]) from None
        except EmbeddingError as exc:
            row["error"] = str(exc)
            if is_retryable_status(row["http_status"]):
                raise TransientFailure(exc) from None
            raise
        finally:
            row["latency_seconds"] = round(time.perf_counter() - started, 6)
            with self.audit_path.open("a", encoding="utf-8") as audit:
                audit.write(json.dumps(row, ensure_ascii=False) + "\n")
