"""Small retrieval development check, separate from Phase 5 evaluation."""

from __future__ import annotations

import json
from hashlib import sha256
from pathlib import Path

from pydantic import Field, model_validator

from temporal_memory.contracts.models import StrictRecord
from temporal_memory.retrieval.dense import DenseSemanticRetriever


class RecallQuery(StrictRecord):
    text: str
    relevant_ids: tuple[str, ...] = Field(min_length=1)


class RetrievalCases(StrictRecord):
    version: str
    documents: dict[str, str] = Field(min_length=1)
    queries: tuple[RecallQuery, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def known_gold_ids(self):
        for query in self.queries:
            if len(set(query.relevant_ids)) != len(query.relevant_ids):
                raise ValueError("gold IDs must be unique")
            if not set(query.relevant_ids) <= self.documents.keys():
                raise ValueError("gold references an unknown document")
        return self


def retrieval_smoke(retriever: DenseSemanticRetriever, path: str | Path) -> dict:
    raw = Path(path).read_bytes()
    cases = RetrievalCases.model_validate_json(raw)
    rows = []
    for query in cases.queries:
        ranking = retriever.rank(query.text, cases.documents)
        retrieved = {item.fact_id for item in ranking}
        hits = len(retrieved & set(query.relevant_ids))
        rows.append({
            "query": query.text, "gold_ids": list(query.relevant_ids), "hits": hits,
            "gold_count": len(query.relevant_ids), "recall_at_k": hits / len(query.relevant_ids),
            "ranking": [item.model_dump(mode="json") for item in ranking],
        })
    return {
        "purpose": "development_smoke_only", "dataset_version": cases.version,
        "dataset_sha256": sha256(raw).hexdigest(), "top_k": retriever.top_k,
        "query_instruction": retriever.query_instruction, "model": retriever.backend.info.model_dump(mode="json"),
        "definition": "mean over queries of retrieved relevant IDs / gold relevant IDs; no pass threshold",
        "mean_recall_at_k": sum(row["recall_at_k"] for row in rows) / len(rows), "queries": rows,
    }
