"""Small compatible HTTP adapters for served Qwen and embedding models."""

from __future__ import annotations

import json
import os
from http.client import HTTPException
from collections.abc import Sequence
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from pydantic import Field, SecretStr, field_validator

from temporal_memory.contracts.inference import GenerationSettings, ModelInfo
from temporal_memory.contracts.models import StrictRecord
from temporal_memory.providers.base import ChatReply, ModelCallError, validated_vectors


def strict_json(text: str):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate JSON key")
            result[key] = value
        return result

    def invalid_constant(value):
        raise ValueError("non-finite JSON number")

    return json.loads(text, object_pairs_hook=unique, parse_constant=invalid_constant)


class HTTPSettings(StrictRecord):
    base_url: str
    model_id: str
    revision: str | None = None
    api_key_env: str | None = None
    api_key: SecretStr | None = Field(default=None, exclude=True, repr=False)
    timeout_seconds: float = Field(default=30.0, gt=0, le=600)
    max_response_bytes: int = Field(default=4_000_000, ge=1024, le=32_000_000)

    @field_validator("base_url")
    @classmethod
    def valid_endpoint(cls, value: str) -> str:
        parts = urlsplit(value)
        if (parts.scheme not in {"http", "https"} or not parts.hostname
                or parts.username or parts.password or parts.query or parts.fragment):
            raise ValueError("base_url must be an http(s) endpoint without credentials or query")
        return value.rstrip("/")


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class _JSONClient:
    def __init__(self, config: HTTPSettings) -> None:
        self.config = config
        self._opener = build_opener(_NoRedirect())

    def post(self, path: str, payload: dict) -> dict:
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self.config.api_key is not None or self.config.api_key_env:
            key = (self.config.api_key.get_secret_value() if self.config.api_key is not None
                   else os.environ.get(self.config.api_key_env))
            if not key:
                raise ModelCallError("missing_api_key")
            if "\r" in key or "\n" in key:
                raise ModelCallError("invalid_api_key")
            headers["Authorization"] = "Bearer " + key
        request = Request(
            self.config.base_url + path,
            data=json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8"),
            headers=headers, method="POST",
        )
        try:
            with self._opener.open(request, timeout=self.config.timeout_seconds) as response:
                content = response.read(self.config.max_response_bytes + 1)
        except HTTPError as error:
            code = error.code
            error.close()
            raise ModelCallError(f"http_{code}", retryable=code in {408, 429, 500, 502, 503, 504},
                                 category="HTTPError", http_status=code) from None
        except (URLError, TimeoutError, OSError, HTTPException) as error:
            if isinstance(error, TimeoutError) or isinstance(getattr(error, "reason", None), TimeoutError):
                raise ModelCallError("transport_timeout", retryable=True, category="TimeoutError") from None
            raise ModelCallError("transport_error", retryable=True, category=type(error).__name__) from None
        if len(content) > self.config.max_response_bytes:
            raise ModelCallError("response_too_large")
        try:
            result = strict_json(content.decode("utf-8"))
        except (UnicodeError, ValueError):
            raise ModelCallError("invalid_response_json") from None
        if not isinstance(result, dict):
            raise ModelCallError("invalid_response_envelope")
        return result


class HTTPChatBackend:
    def __init__(self, config: HTTPSettings, settings: GenerationSettings | None = None) -> None:
        self.config = config
        self.settings = settings or GenerationSettings()
        self.info = ModelInfo(provider="http-chat", model_id=config.model_id, revision=config.revision)
        self._client = _JSONClient(config)

    def generate(self, messages, schema) -> ChatReply:
        payload = {
            "model": self.config.model_id, "messages": list(messages), "stream": False,
            "temperature": self.settings.temperature, "max_tokens": self.settings.max_tokens,
        }
        if self.settings.seed is not None:
            payload["seed"] = self.settings.seed
        if self.settings.enable_thinking is not None:
            payload["enable_thinking"] = self.settings.enable_thinking
        if self.settings.response_mode == "json_schema":
            payload["response_format"] = {"type": "json_schema", "json_schema": {
                "name": "temporal_memory", "schema": schema, "strict": True,
            }}
        elif self.settings.response_mode == "json_object":
            payload["response_format"] = {"type": "json_object"}
        response = self._client.post("/chat/completions", payload)
        if response.get("model") != self.config.model_id:
            raise ModelCallError("served_model_mismatch")
        try:
            choices = response["choices"]
            if not isinstance(choices, list) or len(choices) != 1:
                raise ValueError
            choice = choices[0]
            if choice.get("finish_reason") != "stop":
                partial = choice.get("message", {}).get("content")
                usage = response.get("usage") or {}
                counts = [usage.get("prompt_tokens"), usage.get("completion_tokens")] if isinstance(usage, dict) else [None, None]
                counts = [x if type(x) is int and x >= 0 else None for x in counts]
                raise ModelCallError("incomplete_completion", retryable=True,
                                     response_content=partial if isinstance(partial, str) else None,
                                     finish_reason=choice.get("finish_reason"), prompt_tokens=counts[0], completion_tokens=counts[1])
            message = choice["message"]
            content = message["content"]
            if message.get("refusal") or not isinstance(content, str) or not content.strip():
                raise ValueError
            usage = response.get("usage") or {}
            counts = [usage.get("prompt_tokens"), usage.get("completion_tokens")]
            if any(x is not None and (type(x) is not int or x < 0) for x in counts):
                raise ValueError
        except (KeyError, TypeError, ValueError, AttributeError):
            raise ModelCallError("invalid_completion_envelope") from None
        return ChatReply(content, *counts)


class HTTPEmbeddingBackend:
    def __init__(self, config: HTTPSettings) -> None:
        self.config = config
        self.info = ModelInfo(provider="http-embedding", model_id=config.model_id, revision=config.revision)
        self._client = _JSONClient(config)

    def embed(self, texts: Sequence[str]) -> Sequence[Sequence[float]]:
        if not texts:
            return ()
        response = self._client.post("/embeddings", {
            "model": self.config.model_id, "input": list(texts), "encoding_format": "float",
        })
        if response.get("model") != self.config.model_id:
            raise ModelCallError("served_model_mismatch")
        try:
            data = response["data"]
            if not isinstance(data, list) or len(data) != len(texts):
                raise ValueError
            vectors = {item["index"]: item["embedding"] for item in data}
            if any(type(item["index"]) is not int for item in data) or set(vectors) != set(range(len(texts))):
                raise ValueError
            return validated_vectors(tuple(vectors[index] for index in range(len(texts))), len(texts))
        except (KeyError, TypeError, ValueError):
            raise ModelCallError("invalid_embedding_envelope") from None
