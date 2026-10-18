"""Versioned, deliberately bounded parsing of public questions (never gold)."""

from __future__ import annotations

import re
from typing import Literal

from temporal_memory.contracts.models import StrictRecord
from temporal_memory.evaluation.inputs import ModelQuery


ADAPTER_VERSION = "dev-structured-query-v1"


class QuerySpec(StrictRecord):
    operation: Literal["scalar", "set", "count", "integer", "graph", "unsupported"]
    predicate: str | None = None
    subject: str = "user"
    intermediate: str | None = None
    reason: str | None = None


def parse_query(query: ModelQuery) -> QuerySpec:
    """Rule-based question parsing, not a general Chinese question interpreter.

    A missing date stays missing. Names/values may only come from the question
    or visible text; query IDs, categories and expected answers are unavailable.
    """
    question = query.question
    if re.search(r"\{[^}]+\}", question):
        return QuerySpec(operation="unsupported", reason="unresolved_question_placeholder")
    if query.query_type in {"CANDIDATES", "CONFLICT_STATUS", "EXACT_EVENT_TIME", "TIME_INTERVAL", "EVENT_COUNT", "MODALITY_CHECK"}:
        return QuerySpec(operation="unsupported", reason="query_mechanism_not_implemented")
    if "是否" in question or "意味着" in question:
        return QuerySpec(operation="unsupported", reason="boolean_entailment_protocol_pending")
    if query.query_type == "GRAPH_MULTI_HOP":
        names = re.findall(r"[“\"]([^”\"]+)[”\"]", question)
        if len(names) != 1 or "参与" not in question:
            return QuerySpec(operation="unsupported", reason="explicit_project_name_required")
        predicate = "uses_language" if "语言" in question else "office_city" if ("办公室" in question) else None
        if predicate:
            return QuerySpec(operation="graph", predicate=predicate, intermediate=names[0])
    if "喜欢" in question or "喜好" in question:
        return QuerySpec(operation="count" if query.query_type == "MEMORY_COUNT" else "set", predicate="likes_language")
    if "获证年份" in question or "证书" in question and "年份" in question:
        return QuerySpec(operation="integer", predicate="certificate_award_year")
    for phrase, predicate in (("办公", "primary_office_city"), ("工作城市", "primary_workplace"), ("居住", "primary_residence"), ("住哪里", "primary_residence"), ("住在", "primary_residence")):
        if phrase in question:
            return QuerySpec(operation="scalar", predicate=predicate)
    if "负责" in question and "任务" in question:
        return QuerySpec(operation="scalar", predicate="project_task")
    return QuerySpec(operation="unsupported", reason="question_outside_bounded_parser")


def query_fingerprint(query: ModelQuery) -> str:
    from hashlib import sha256
    return sha256(query.model_dump_json().encode()).hexdigest()
