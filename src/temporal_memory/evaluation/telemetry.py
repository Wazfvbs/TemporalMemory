"""Meter actual HTTP attempts and cache exact requests within one experiment.

Composition is local to evaluation. No provider or memory semantics are changed.
Raw responses, headers and credentials are never written to the call journal.
"""

from __future__ import annotations

from contextlib import contextmanager
from hashlib import sha256
import json
from pathlib import Path
from time import perf_counter
from uuid import uuid4

from temporal_memory.contracts.inference import ModelInfo
from temporal_memory.evaluation.runner import CallObservation
from temporal_memory.providers.base import ModelCallError


class CallLedger:
    def __init__(self, *, max_calls=200, max_failures=8, max_seconds=1800, journal: Path | None = None):
        self.calls: list[CallObservation] = []
        self.cache_hits: list[dict] = []
        self.max_calls, self.max_failures, self.max_seconds = max_calls, max_failures, max_seconds
        self.started, self.journal, self.task = perf_counter(), journal, "unspecified"
        self.prefix = uuid4().hex

    def check(self):
        if len(self.calls) >= self.max_calls or sum(c.status != "ok" for c in self.calls) >= self.max_failures or perf_counter() - self.started >= self.max_seconds:
            raise ModelCallError("pilot_budget_exhausted")

    @contextmanager
    def scope(self, task):
        previous, self.task = self.task, task
        try:
            yield
        finally:
            self.task = previous

    def append(self, call):
        self.calls.append(call)
        if self.journal:
            self.journal.parent.mkdir(parents=True, exist_ok=True)
            with self.journal.open("a", encoding="utf-8") as stream:
                stream.write(call.model_dump_json() + "\n")


class MeteredTransport:
    def __init__(self, transport, ledger: CallLedger, model_id: str):
        self.transport, self.ledger, self.model_id = transport, ledger, model_id

    def post(self, path, payload):
        self.ledger.check()
        started, response, error_code = perf_counter(), None, None
        try:
            response = self.transport.post(path, payload)
            return response
        except ModelCallError as error:
            error_code = error.code
            raise
        except Exception:
            error_code = "transport_adapter_exception"
            raise ModelCallError(error_code) from None
        finally:
            usage = response.get("usage", {}) if isinstance(response, dict) else {}
            usage = usage if isinstance(usage, dict) else {}
            count = lambda key: usage.get(key) if type(usage.get(key)) is int and usage[key] >= 0 else None
            self.ledger.append(CallObservation(
                call_id=f"{self.ledger.prefix}-{len(self.ledger.calls):05}", model_id=self.model_id,
                kind="chat" if path == "/chat/completions" else "embedding", task=self.ledger.task,
                status=("system_error" if error_code == "transport_adapter_exception" else "api_error") if error_code else "ok", error_code=error_code,
                latency_ms=(perf_counter() - started) * 1000,
                input_count=len(payload["input"]) if path == "/embeddings" else 1,
                prompt_tokens=count("prompt_tokens"), completion_tokens=count("completion_tokens"), total_tokens=count("total_tokens"),
            ))


def _key(*parts):
    return sha256(json.dumps(parts, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


class CachedChat:
    def __init__(self, backend, ledger):
        self.backend, self.ledger, self.cache = backend, ledger, {}
        self.info, self.settings = backend.info, backend.settings
        backend._client = MeteredTransport(backend._client, ledger, backend.info.model_id)

    def generate(self, messages, schema):
        key = _key(self.info.model_dump(), self.settings.model_dump(), messages, schema)
        if key in self.cache:
            self.ledger.cache_hits.append({"kind": "chat", "task": self.ledger.task, "key": key})
            return self.cache[key]
        index = len(self.ledger.calls)
        try:
            reply = self.backend.generate(messages, schema)
        except ModelCallError as error:
            if len(self.ledger.calls) > index and self.ledger.calls[-1].status == "ok":
                self._mark(index, error.code)
            raise
        self.cache[key] = reply
        return reply

    def _mark(self, index, code):
        # Envelope validation occurs after transport. Append a correction record
        # rather than rewriting the immutable wire-attempt journal.
        self.ledger.calls[index] = self.ledger.calls[index].model_copy(update={"status": "parse_error", "error_code": code})
        if self.ledger.journal:
            with self.ledger.journal.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps({"correction": self.ledger.calls[index].model_dump(mode="json")}) + "\n")


class CachedEmbedding:
    def __init__(self, backend, ledger):
        self.backend, self.ledger, self.info, self.cache = backend, ledger, backend.info, {}
        backend._client = MeteredTransport(backend._client, ledger, backend.info.model_id)

    def embed(self, texts):
        if not texts:
            return ()
        # Cache vectors per exact input string; one service/model instance per run.
        missing = list(dict.fromkeys(text for text in texts if text not in self.cache))
        if missing:
            index = len(self.ledger.calls)
            try:
                vectors = self.backend.embed(missing)
            except ModelCallError as error:
                if len(self.ledger.calls) > index and self.ledger.calls[-1].status == "ok":
                    CachedChat._mark(self, index, error.code)
                raise
            self.cache.update(zip(missing, vectors))
        hits = len(texts) - len(missing)
        if hits:
            self.ledger.cache_hits.append({"kind": "embedding", "task": self.ledger.task, "input_hits": hits})
        return tuple(self.cache[text] for text in texts)


class FixtureEmbedding:
    """CPU-only character hashing, explicitly not BGE or a quality baseline."""
    info = ModelInfo(provider="mock", model_id="fixture-char-hash-v1", is_mock=True)

    def embed(self, texts):
        vectors = []
        for text in texts:
            vector = [0.0] * 128
            for char in text:
                vector[int(sha256(char.encode()).hexdigest()[:8], 16) % 128] += 1.0
            if not any(vector):
                vector[0] = 1.0
            vectors.append(tuple(vector))
        return tuple(vectors)
