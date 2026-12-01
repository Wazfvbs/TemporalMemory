"""Append-only JSONL event persistence for local runs."""

from __future__ import annotations

from pathlib import Path

from temporal_memory_next.application.contracts import RunEvent


class JsonlEventStore:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def append(self, event: RunEvent) -> None:
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(event.model_dump_json() + "\n")

    def read(self, run_id: str) -> tuple[RunEvent, ...]:
        if not self.path.exists():
            return ()
        result = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                event = RunEvent.model_validate_json(line)
                if event.run_id == run_id:
                    result.append(event)
        return tuple(sorted(result, key=lambda item: item.sequence))
