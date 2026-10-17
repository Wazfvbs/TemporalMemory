"""Allowlisted, gold-free query inputs with checkpoint and knowledge-time bounds."""

from __future__ import annotations

from datetime import date
import json
from hashlib import sha256
from typing import Literal

from pydantic import AwareDatetime, model_validator

from temporal_memory.contracts.models import StrictRecord
from temporal_memory.evaluation.data import aware


class VisibleEvent(StrictRecord):
    event_id: str
    recorded_at: AwareDatetime
    text: str


class ModelQuery(StrictRecord):
    query_type: str
    question: str
    valid_at: date | None
    known_as_of: AwareDatetime
    available_evidence: tuple[VisibleEvent, ...]

    @model_validator(mode="after")
    def no_future_evidence(self):
        if len({item.event_id for item in self.available_evidence}) != len(self.available_evidence):
            raise ValueError("duplicate input evidence")
        if any(item.recorded_at > self.known_as_of for item in self.available_evidence):
            raise ValueError("input evidence exceeds known_as_of")
        return self


class QueryCase(StrictRecord):
    query_id: str
    scenario_id: str
    category: Literal["S1", "S2", "S3", "S4", "S5", "S6", "S7"]
    split: Literal["dev", "validation", "test"]
    checkpoint_id: str
    checkpoint_time: AwareDatetime
    query: ModelQuery

    @model_validator(mode="after")
    def within_checkpoint(self):
        if self.query.known_as_of > self.checkpoint_time:
            raise ValueError("known_as_of exceeds checkpoint time")
        return self

    def archive_record(self):
        return {"query_id": self.query_id, "scenario_id": self.scenario_id, "category": self.category,
                "split": self.split, "checkpoint_id": self.checkpoint_id, **self.query.model_dump(mode="json")}

    def model_input(self):
        # Opaque source handles retain citations without exposing category-bearing IDs.
        mapping = {"ev_" + sha256(event.event_id.encode()).hexdigest()[:24]: event.event_id
                   for event in self.query.available_evidence}
        reverse = {original: opaque for opaque, original in mapping.items()}
        model = self.query.model_copy(update={"available_evidence": tuple(
            event.model_copy(update={"event_id": reverse[event.event_id]}) for event in self.query.available_evidence
        )})
        return ModelQuery.model_validate_json(model.model_dump_json()), mapping


def _exact_keys(value: dict, keys: set[str]):
    if not isinstance(value, dict) or set(value) != keys:
        raise ValueError("unexpected fields in blind input")


def requests_from_scenario(row: dict) -> tuple[QueryCase, ...]:
    _exact_keys(row, {"scenario_id", "category", "split", "timezone", "events", "checkpoints"})
    event_ids, events, seen_queries, result = [], [], set(), []
    for raw in row["events"]:
        _exact_keys(raw, {"event_id", "recorded_at", "speaker", "text"})
        if raw["speaker"] != "fictional_user":
            raise ValueError("unknown blind speaker")
        event = VisibleEvent.model_validate_json(json.dumps({key: raw[key] for key in ("event_id", "recorded_at", "text")}))
        if event.event_id in event_ids or (events and event.recorded_at < events[-1].recorded_at):
            raise ValueError("events must have unique IDs in arrival order")
        event_ids.append(event.event_id)
        events.append(event)
    seen_cp = set()
    for cp in row["checkpoints"]:
        _exact_keys(cp, {"checkpoint_id", "after_event_id", "knowledge_cutoff", "queries"})
        if cp["checkpoint_id"] in seen_cp:
            raise ValueError("duplicate checkpoint")
        seen_cp.add(cp["checkpoint_id"])
        index = event_ids.index(cp["after_event_id"])
        cutoff = aware(cp["knowledge_cutoff"])
        if cutoff != events[index].recorded_at:
            raise ValueError("checkpoint time must match its arrival event")
        for query in cp["queries"]:
            _exact_keys(query, {"query_id", "query_type", "question", "valid_at", "known_as_of"})
            if query["query_id"] in seen_queries:
                raise ValueError("duplicate query")
            seen_queries.add(query["query_id"])
            known = aware(query["known_as_of"])
            visible = tuple(event for event in events[:index + 1] if event.recorded_at <= known)
            result.append(QueryCase(
                query_id=query["query_id"], scenario_id=row["scenario_id"], category=row["category"], split=row["split"],
                checkpoint_id=cp["checkpoint_id"], checkpoint_time=cutoff,
                query=ModelQuery(query_type=query["query_type"], question=query["question"],
                                 valid_at=date.fromisoformat(query["valid_at"]) if query["valid_at"] else None,
                                 known_as_of=known, available_evidence=visible),
            ))
    return tuple(result)
