from collections.abc import Mapping, Sequence

from temporal_memory.contracts.inference import GenerationSettings, ModelInfo
from temporal_memory.providers.base import ChatReply, ModelCallError


class MockChatBackend:
    """Explicit response sequence: no keyword heuristics or real model claim."""

    def __init__(self, replies: Sequence[str | ModelCallError]) -> None:
        self.info = ModelInfo(provider="mock", model_id="fixture-chat", is_mock=True)
        self.settings = GenerationSettings()
        self._replies = iter(replies)
        self.calls: list[list[dict[str, str]]] = []

    def generate(self, messages, schema) -> ChatReply:
        self.calls.append([dict(message) for message in messages])
        try:
            reply = next(self._replies)
        except StopIteration:
            raise ModelCallError("mock_fixture_exhausted") from None
        if isinstance(reply, ModelCallError):
            raise reply
        return ChatReply(reply)


class MockEmbeddingBackend:
    def __init__(self, vectors: Mapping[str, Sequence[float]]) -> None:
        self.info = ModelInfo(provider="mock", model_id="fixture-embedding", is_mock=True)
        self._vectors = {key: tuple(value) for key, value in vectors.items()}

    def embed(self, texts: Sequence[str]) -> Sequence[Sequence[float]]:
        try:
            return tuple(self._vectors[text] for text in texts)
        except KeyError:
            raise ModelCallError("mock_embedding_fixture_missing") from None
