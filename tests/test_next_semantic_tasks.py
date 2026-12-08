"""Five-task contract acceptance with hand-authored replies, never live quality scores.

Reference responses are deliberately injected by a transport double. The cases
check adaptation, evidence binding, time conversion and input separation; they
do not demonstrate that a prompt or a model generated the references correctly.
"""

from collections import Counter
from copy import deepcopy
from datetime import datetime
import hashlib
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from temporal_memory_next.memory.models import MemoryProposal, MemoryView, SourceMessage
from temporal_memory_next.retrieval.binding import select_bound
from temporal_memory_next.retrieval.contracts import CandidateSet, Coverage, QueryNeed
from temporal_memory_next.semantic.contracts import AnswerContext
from temporal_memory_next.semantic.remote import RemoteSemanticAdapter
from temporal_memory_next.evaluation.recorded_v3 import RecordedV3SemanticAdapter


CORPUS_DIR = Path(__file__).resolve().parents[1] / "data/acceptance/semantic-v1"
CORPUS = json.loads((CORPUS_DIR / "cases.json").read_text(encoding="utf-8"))
CASES = CORPUS["records"]


class ReferenceResponseTransport:
    """Replay a supplied JSON response; no case lookup, model, gold or I/O."""

    def __init__(self, response):
        self.response = deepcopy(response)
        self.requests = []

    def complete(self, **request):
        self.requests.append(deepcopy(request))
        return deepcopy(self.response)


def typed(schema, value):
    return schema.model_validate_json(json.dumps(value, ensure_ascii=False))


def invoke(adapter, task, inputs):
    if task == "extract":
        return adapter.extract(typed(SourceMessage, inputs["source"]))
    if task == "compare":
        return adapter.compare(typed(MemoryProposal, inputs["proposal"]),
                               tuple(typed(MemoryView, v) for v in inputs["candidates"]))
    if task == "interpret":
        return adapter.interpret(inputs["question"], reference_at=datetime.fromisoformat(inputs["reference_at"]))
    if task == "bind":
        return adapter.bind(inputs["question"], typed(QueryNeed, inputs["need"]),
                            tuple(typed(MemoryView, v) for v in inputs["candidates"]))
    if task == "answer":
        return adapter.answer(inputs["question"], typed(AnswerContext, inputs["context"]))
    raise AssertionError(f"Unknown fixture task: {task}")


def assert_projection(actual, expected, path="result"):
    """Assert reviewed critical fields; do not guess free-text correctness."""
    if isinstance(expected, dict):
        assert isinstance(actual, dict), path
        for key, value in expected.items():
            assert key in actual, f"{path}.{key} missing"
            assert_projection(actual[key], value, f"{path}.{key}")
    elif isinstance(expected, list):
        assert isinstance(actual, list) and len(actual) == len(expected), path
        for index, (got, want) in enumerate(zip(actual, expected)):
            assert_projection(got, want, f"{path}[{index}]")
    else:
        assert actual == expected, f"{path}: {actual!r} != {expected!r}"


def keys_in(value):
    if isinstance(value, dict):
        for key, child in value.items():
            yield key
            yield from keys_in(child)
    elif isinstance(value, list):
        for child in value:
            yield from keys_in(child)


@pytest.mark.parametrize("case", CASES, ids=lambda case: case["case_id"])
def test_five_task_reference_roundtrip_and_model_input_boundary(case):
    # Metadata and scoring fields are deliberately not passed into invoke().
    original = deepcopy(case["reference_response"])
    archive = RecordedV3SemanticAdapter({case["task"]: original},
                                       bundle=CORPUS_DIR.parents[2] / "docs/contracts/v1.1.0")
    result = invoke(archive, case["task"], case["inputs"])
    assert_projection(result.model_dump(mode="json"), case["expected_projection"])
    assert archive.responses[case["task"]] == case["reference_response"]
    assert len(archive.requests) == 1
    request = archive.requests[0]
    assert request["task"] == case["task"]
    payload = json.loads(request["payload"]["messages"][1]["content"])
    assert not ({"case_id", "expected_projection", "reference_response", "review", "gold"} & set(keys_in(payload)))
    if case["task"] == "extract":
        source = typed(SourceMessage, case["inputs"]["source"])
        assert set(payload) == {"text", "message_at"}
        assert payload["text"] == source.text
        assert payload["message_at"] == source.message_at.isoformat()
        for proposal in result.proposals:
            assert proposal.source_id == source.source_id
            assert proposal.session_id == source.session_id
            assert proposal.raw_text == source.text
            quote = proposal.evidence
            assert source.text[quote.start:quote.end] == quote.text
    elif case["task"] == "compare":
        assert set(payload) == {"proposal", "candidates"}
        assert {c["memory_id"] for c in payload["candidates"]} == {
            c["memory_id"] for c in case["inputs"]["candidates"]}
        assert "intent" not in type(result).model_fields
    elif case["task"] == "interpret":
        assert set(payload) == {"question", "reference_at"}
    elif case["task"] == "bind":
        assert set(payload) == {"question", "need", "candidates"}
        assert {c["version_id"] for c in payload["candidates"]} == {
            c["current_version_id"] for c in case["inputs"]["candidates"]}
    else:
        assert set(payload) == {"question", "context"}
        assert payload["context"] == typed(AnswerContext, case["inputs"]["context"]).model_dump(mode="json")
        assert "status" not in type(result).model_fields
        assert case["review"]["free_text_semantics"] == "manual_review_required"


def test_task_corpus_is_frozen_separately_from_existing_benchmark():
    manifest = json.loads((CORPUS_DIR / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["semantic_protocol"] == "next-semantic-v3"
    assert manifest["live_semantic_status"] == "NOT_RUN"
    assert manifest["case_count"] == len(CASES) == 30
    assert dict(Counter(case["task"] for case in CASES)) == {
        "extract": 12, "compare": 5, "interpret": 5, "bind": 4, "answer": 4}
    assert len({case["case_id"] for case in CASES}) == len(CASES)
    for name, digest in manifest["sha256"].items():
        assert hashlib.sha256((CORPUS_DIR / name).read_bytes()).hexdigest() == digest


@pytest.mark.parametrize("case_id,field,value", [
    ("SX01", "unknown_assertion_flag", True),
    ("SC01", "intent", "correct"),
    ("SI01", "wants_list", "true"),
    ("SB01", "direct_version_ids", "lang-k-v1"),
    ("SA01", "status", "supported"),
])
def test_invalid_model_contract_is_not_silently_repaired(case_id, field, value):
    case = next(item for item in CASES if item["case_id"] == case_id)
    response = deepcopy(case["reference_response"])
    response[field] = value
    transport = ReferenceResponseTransport(response)
    with pytest.raises(ValidationError):
        invoke(RemoteSemanticAdapter(transport), case["task"], case["inputs"])
    assert len(transport.requests) == 1


def test_reference_quote_failure_keeps_raw_reply_and_does_not_retry():
    case = next(item for item in CASES if item["case_id"] == "SX07")
    response = deepcopy(case["reference_response"])
    response["assertions"][0]["quote"] = "原文里不存在的更正"
    transport = ReferenceResponseTransport(response)
    with pytest.raises(ValueError, match="extraction_quote_not_in_source"):
        invoke(RemoteSemanticAdapter(transport), "extract", case["inputs"])
    assert transport.response == response and len(transport.requests) == 1


def test_binding_reference_acceptance_remains_owned_by_retrieval():
    case = next(item for item in CASES if item["case_id"] == "SB01")
    response = {"direct_version_ids": ["absent-version"], "paths": [], "gaps": []}
    binding = invoke(RemoteSemanticAdapter(ReferenceResponseTransport(response)), "bind", case["inputs"])
    # S proposes a typed result; the existing R boundary owns candidate IDs.
    candidates = CandidateSet(candidates=tuple(typed(MemoryView, v) for v in case["inputs"]["candidates"]),
                              coverage=Coverage(visible_count=3, returned_count=3))
    with pytest.raises(ValueError, match="binding_outside_candidates"):
        select_bound(binding, candidates)


def test_well_formed_answer_can_still_need_manual_semantic_review():
    case = next(item for item in CASES if item["case_id"] == "SA03")
    wrong = {"text": "你在2026-06-01确定住在无锡。", "version_citations": ["observed-wuxi-v1"]}
    result = invoke(RemoteSemanticAdapter(ReferenceResponseTransport(wrong)), "answer", case["inputs"])
    assert result.text == wrong["text"]
    assert result.version_citations == ("observed-wuxi-v1",)
    assert case["review"]["free_text_semantics"] == "manual_review_required"
    # Passing the Schema and citing a real witness does not establish entailment.
