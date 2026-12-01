import json
from datetime import date, datetime, timezone

import httpx
import pytest
from pydantic import ValidationError

from temporal_memory_next.adapters.model import HttpModelTransport, ModelResponseError, RequestBudgetExceeded
from temporal_memory_next.memory.models import SourceMessage
from temporal_memory_next.retrieval.contracts import Coverage
from temporal_memory_next.semantic.contracts import AnswerContext
from temporal_memory_next.semantic.remote import RemoteSemanticAdapter
from temporal_memory_next.temporal.models import TimeAnnotation


class ResponseTransport:
    def __init__(self, output):
        self.output, self.requests = output, []

    def complete(self, **request):
        self.requests.append(request)
        return self.output


def source():
    return SourceMessage(source_id="s1", session_id="s", text="我喜欢吃苹果。",
                         message_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
                         known_at=datetime(2026, 1, 1, tzinfo=timezone.utc))


def extraction(quote="喜欢吃苹果"):
    return {"assertions": [{"content": {"subject": "我", "relation": "喜欢吃", "object": "苹果",
            "object_type": "fruit", "modality": "preference"}, "quote": quote}]}


def test_bind_source_ids_and_exact_unicode_quote():
    adapter = RemoteSemanticAdapter(ResponseTransport(extraction()))
    proposal = adapter.extract(source()).proposals[0]
    assert proposal.source_id == "s1"
    assert proposal.evidence.start == 1
    assert source().text[proposal.evidence.start:proposal.evidence.end] == "喜欢吃苹果"
    assert proposal.content.object_type == "fruit"
    assert proposal.content.time.valid_from is None


def test_invalid_quote_is_rejected_without_repair():
    with pytest.raises(ValueError, match="extraction_quote_not_in_source"):
        RemoteSemanticAdapter(ResponseTransport(extraction("喜欢香蕉"))).extract(source())


def test_unknown_schema_field_is_not_silently_removed():
    response = extraction()
    response["assertions"][0]["content"]["invented"] = True
    with pytest.raises(ValidationError):
        RemoteSemanticAdapter(ResponseTransport(response)).extract(source())


def test_json_date_parses_without_relaxing_domain_schema():
    response = extraction()
    src = source().model_copy(update={"text": "2026-01-01至2026-02-01，我住在杭州。"})
    response["assertions"][0]["quote"] = src.text
    response["assertions"][0]["content"].update(relation="居住", object="杭州", modality="fact", time=[
        {"role": "valid_from", "value": "2026-01-01", "precision": "day", "basis": "2026-01-01"},
        {"role": "valid_to", "value": "2026-02-01", "precision": "day", "basis": "2026-02-01"},
    ])
    proposal = RemoteSemanticAdapter(ResponseTransport(response)).extract(src).proposals[0]
    assert proposal.content.time.valid_from == date(2026, 1, 1)
    assert proposal.content.time.valid_to == date(2026, 2, 1)
    assert [claim.basis for claim in proposal.content.time.claims] == ["2026-01-01", "2026-02-01"]


def test_answer_receives_read_only_context_and_explicit_version_references():
    transport = ResponseTransport({"text": "尚不知道该日住在哪里。", "version_citations": []})
    context = AnswerContext(status="unknown", gaps=("valid_end_unknown",),
                            coverage=Coverage(visible_count=0, returned_count=0))
    draft = RemoteSemanticAdapter(transport).answer("住在哪里", context)
    inputs = json.loads(transport.requests[0]["payload"]["messages"][1]["content"])
    assert inputs == {"question": "住在哪里", "context": context.model_dump(mode="json")}
    assert "citations" not in type(draft).model_fields and "status" not in type(draft).model_fields


def test_interpret_passes_reference_clock_without_database_or_gold():
    transport = ResponseTransport({"subject": "我", "relation": "喜欢", "wants_list": True})
    result = RemoteSemanticAdapter(transport).interpret("我喜欢什么", reference_at=source().message_at)
    assert result.wants_list
    inputs = json.loads(transport.requests[0]["payload"]["messages"][1]["content"])
    assert set(inputs) == {"question", "reference_at"}


def timed_extraction(text, claims):
    src = source().model_copy(update={"text": text})
    response = extraction(quote=text)
    response["assertions"][0]["content"].update(
        subject="我", relation="居住", object="杭州", object_type="city", modality="fact", time=claims)
    return RemoteSemanticAdapter(ResponseTransport(response)).extract(src).proposals[0].content.time


@pytest.mark.parametrize("precision,value,field", [
    ("day", "2026-04-01", "observed_on"),
    ("instant", "2026-04-01T08:30:00+08:00", "observed_at"),
])
def test_observation_preserves_precision_without_inventing_validity(precision, value, field):
    time = timed_extraction(f"{value}，我住在杭州。", [
        {"role": "observed", "value": value, "precision": precision, "basis": value},
    ])
    assert getattr(time, field).isoformat() == value
    assert time.valid_from is time.valid_to is None
    if precision == "day":
        assert time.observed_at is None
    else:
        assert time.observed_on is None and time.observed_at.utcoffset() is not None


def test_relative_observation_is_resolved_only_using_the_reference_clock():
    time = timed_extraction("昨天我住在杭州。", [
        {"role": "observed", "value": "2025-12-31", "precision": "day", "basis": "昨天"},
    ])
    assert time.observed_on == date(2025, 12, 31)
    assert time.valid_from is None and time.claims[0].basis == "昨天"


@pytest.mark.parametrize("claim,error", [
    ({"role": "valid_from", "value": "2026-01-01", "precision": "day", "basis": "2026-04-01"}, "time_value_basis_mismatch"),
    ({"role": "valid_from", "value": "2026-01-01", "precision": "day", "basis": "2026-01-01"}, "time_basis_not_in_source"),
    ({"role": "valid_from", "value": "2026-04-01T00:00:00Z", "precision": "instant", "basis": "2026-04-01"}, "valid_boundary_requires_day_precision"),
    ({"role": "observed", "value": "2026-04-01T00:00:00", "precision": "instant", "basis": "2026-04-01"}, "time_instant_requires_timezone"),
])
def test_time_proposals_reject_missing_basis_false_precision_and_clock_as_validity(claim, error):
    with pytest.raises(ValueError, match=error):
        timed_extraction("2026-04-01，我住在杭州。", [claim])


@pytest.mark.parametrize("wording,precision", [("2026年4月", "month"), ("大约上旬", "unknown")])
def test_unsupported_time_expression_is_retained_without_a_validity_interval(wording, precision):
    time = timed_extraction(f"{wording}我住在杭州。", [
        {"role": "valid_from", "value": wording, "precision": precision, "basis": wording},
    ])
    assert time.valid_from is time.valid_to is time.observed_at is time.observed_on is None
    assert time.expression == wording and time.uncertainty == "unknown_boundary"
    assert time.claims[0].value == wording


def test_old_time_annotation_json_remains_readable_without_rewriting_precision():
    old = TimeAnnotation.model_validate_json(
        '{"observed_at":"2026-04-01T10:00:00","valid_from":null,"valid_to":null,'
        '"expression":"historical payload","uncertainty":"unknown_boundary"}')
    assert old.observed_at == datetime(2026, 4, 1, 10)
    assert old.observed_on is None and old.claims == ()


def test_target_month_cannot_be_expanded_to_invented_day_boundaries():
    text = "我计划2026年12月搬到北京。"
    response = extraction(quote=text)
    response["assertions"][0]["content"].update(modality="plan", target_time={
        "expression": "2026年12月", "earliest": "2026-12-01", "latest": "2026-12-31",
    })
    with pytest.raises(ValueError, match="target_time_boundary_without_basis"):
        RemoteSemanticAdapter(ResponseTransport(response)).extract(source().model_copy(update={"text": text}))


def test_duplicate_time_role_and_reversed_interval_are_rejected():
    first = {"role": "valid_from", "value": "2026-04-01", "precision": "day", "basis": "2026-04-01"}
    with pytest.raises(ValueError, match="duplicate_time_role"):
        timed_extraction("2026-04-01在杭州。", [first, first])
    second = {"role": "valid_to", "value": "2026-03-01", "precision": "day", "basis": "2026-03-01"}
    with pytest.raises(ValueError, match="valid_time_reversed"):
        timed_extraction("2026-04-01至2026-03-01在杭州。", [first, second])


def test_query_time_is_typed_before_leaving_semantic_boundary():
    adapter = RemoteSemanticAdapter(ResponseTransport({"mode": "strict_history", "valid_on": "2026-04-01",
                                                       "known_as_of": "2026-05-01T12:00:00+08:00"}))
    need = adapter.interpret("查询历史", reference_at=source().message_at)
    assert need.valid_on == date(2026, 4, 1)
    assert need.known_as_of == datetime.fromisoformat("2026-05-01T12:00:00+08:00")
    assert need.clarification_gaps == ()


@pytest.mark.parametrize("response,gap", [
    ({"mode": "strict_history"}, "strict_history_requires_valid_on"),
    ({"mode": "strict_history", "valid_on": "2026年4月"}, "valid_on_requires_exact_day"),
    ({"known_as_of": "2026-04-01"}, "known_as_of_requires_aware_instant"),
    ({"known_as_of": "not-a-date"}, "known_as_of_requires_aware_instant"),
])
def test_unresolved_query_time_requests_clarification_instead_of_guessing(response, gap):
    need = RemoteSemanticAdapter(ResponseTransport(response)).interpret("查询历史", reference_at=source().message_at)
    assert need.clarification_gaps == (gap,)
    assert need.valid_on is None and need.known_as_of is None
    assert need.mode == response.get("mode", "latest_known")


def test_query_day_is_not_silently_discarded_by_latest_known_mode():
    adapter = RemoteSemanticAdapter(ResponseTransport({"mode": "latest_known", "valid_on": "2026-04-01"}))
    need = adapter.interpret("查询历史", reference_at=source().message_at)
    assert need.valid_on == date(2026, 4, 1)
    assert need.mode == "latest_known"
    assert need.clarification_gaps == ("valid_on_requires_strict_history",)


def test_comparison_cannot_supply_a_second_update_intent():
    from temporal_memory_next.memory.models import ComparisonResult

    with pytest.raises(ValidationError, match="intent"):
        ComparisonResult.model_validate_json('{"relation":"contradictory","intent":"correct"}')
    transport = ResponseTransport({"relation": "new"})
    proposal = RemoteSemanticAdapter(ResponseTransport(extraction())).extract(source()).proposals[0]
    RemoteSemanticAdapter(transport).compare(proposal, ())
    schema_text = transport.requests[0]["payload"]["messages"][0]["content"]
    assert "next-semantic-v3" in schema_text
    assert "intent" not in json.loads(schema_text.rsplit("\n", 1)[1])["properties"]


def transport(tmp_path, handler, **kwargs):
    return HttpModelTransport(base_url="https://example.invalid/v1", model="fixture", api_key="secret-fixture",
                              audit_dir=tmp_path / "calls", max_requests=kwargs.pop("max_requests", 1),
                              max_tokens=4096, client=httpx.Client(transport=httpx.MockTransport(handler)), **kwargs)


def completion(finish="stop", content='{"ok":true}'):
    return {"choices": [{"finish_reason": finish, "message": {"content": content}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 2}}


PAYLOAD = {"messages": [{"role": "user", "content": "test"}]}


def test_transport_audits_usage_without_secret_and_enforces_budget(tmp_path):
    adapter = transport(tmp_path, lambda r: httpx.Response(200, json=completion()))
    assert adapter.complete(task="extract", payload=PAYLOAD) == {"ok": True}
    with pytest.raises(RequestBudgetExceeded):
        adapter.complete(task="extract", payload=PAYLOAD)
    rows = [json.loads(line) for line in (tmp_path / "calls/calls.jsonl").read_text().splitlines()]
    assert len(rows) == 1 and rows[0]["usage"]["prompt_tokens"] == 10
    assert all("secret-fixture" not in p.read_text() for p in (tmp_path / "calls").iterdir())


@pytest.mark.parametrize("response,error", [
    (httpx.Response(503, json={"error": "busy"}), ModelResponseError),
    (httpx.Response(200, json=completion("length")), ModelResponseError),
    (httpx.Response(200, json=completion(content="not-json")), json.JSONDecodeError),
    (httpx.Response(200, json=completion(content="[]")), ModelResponseError),
])
def test_failed_request_has_no_automatic_retry(tmp_path, response, error):
    seen = []
    def handler(request):
        seen.append(request)
        return response
    adapter = transport(tmp_path, handler)
    with pytest.raises(error):
        adapter.complete(task="extract", payload=PAYLOAD)
    assert len(seen) == 1
    assert json.loads((tmp_path / "calls/calls.jsonl").read_text())["status"] == "error"


def test_timeout_is_distinct_and_audited(tmp_path):
    def handler(request):
        raise httpx.ReadTimeout("fixture", request=request)
    adapter = transport(tmp_path, handler)
    with pytest.raises(TimeoutError, match="model_request_timeout"):
        adapter.complete(task="answer", payload=PAYLOAD)
    assert json.loads((tmp_path / "calls/calls.jsonl").read_text())["error_type"] == "ReadTimeout"
