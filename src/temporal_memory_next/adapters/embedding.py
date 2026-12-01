"""Replaceable embedding contract; retrieval can work without it."""

from __future__ import annotations

from typing import Protocol, Sequence


class EmbeddingAdapter(Protocol):
    def embed(self, texts: Sequence[str]) -> tuple[tuple[float, ...], ...]: ...
