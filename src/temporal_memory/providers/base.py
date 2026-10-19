from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Protocol
from math import isfinite, sqrt, fsum
from numbers import Real

from temporal_memory.contracts.inference import GenerationSettings, ModelInfo


class ModelCallError(RuntimeError):
    def __init__(self, code: str, *, retryable: bool = False, category: str | None = None,
                 http_status: int | None = None, response_content: str | None = None,
                 finish_reason: str | None = None, prompt_tokens: int | None = None,
                 completion_tokens: int | None = None) -> None:
        self.code = code
        self.retryable = retryable
        self.category, self.http_status = category, http_status
        self.response_content = response_content
        self.finish_reason = finish_reason
        self.prompt_tokens, self.completion_tokens = prompt_tokens, completion_tokens
        super().__init__(code)


@dataclass(frozen=True)
class ChatReply:
    content: str
    prompt_tokens: int | None = None
    completion_tokens: int | None = None


class ChatBackend(Protocol):
    info: ModelInfo
    settings: GenerationSettings

    def generate(self, messages: Sequence[dict[str, str]], schema: dict[str, Any]) -> ChatReply: ...


class EmbeddingBackend(Protocol):
    info: ModelInfo

    def embed(self, texts: Sequence[str]) -> Sequence[Sequence[float]]: ...


def validated_vectors(values, count: int) -> tuple[tuple[float, ...], ...]:
    try:
        if len(values) != count:
            raise ValueError
        result = []
        dimension = None
        for row in values:
            if not row or any(isinstance(x, bool) or not isinstance(x, Real) for x in row):
                raise ValueError
            vector = tuple(float(x) for x in row)
            if any(not isfinite(x) for x in vector):
                raise ValueError
            dimension = dimension if dimension is not None else len(vector)
            norm = sqrt(fsum(x * x for x in vector))
            if len(vector) != dimension or not isfinite(norm) or norm == 0:
                raise ValueError
            result.append(vector)
        return tuple(result)
    except (TypeError, ValueError, OverflowError):
        raise ModelCallError("invalid_embedding_vectors") from None
