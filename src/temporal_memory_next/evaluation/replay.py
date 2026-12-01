"""Replay helper for recorded outputs; it does not modify online data."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ReplayResult:
    implementation_version: str
    outputs: tuple[object, ...]
    mode: str = "archived_output_inspection"


def replay(outputs, *, implementation_version: str):
    """Inspect an archive labelled by its original producer; does not re-execute."""
    return ReplayResult(implementation_version=implementation_version, outputs=tuple(outputs))
