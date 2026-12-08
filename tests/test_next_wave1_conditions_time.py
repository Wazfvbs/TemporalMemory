"""Wave 1 semantic/temporal contracts with injected replies and reopened SQLite."""

from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path

from jsonschema import ValidationError as ArchivedSchemaError
import pytest
from pydantic import ValidationError

from temporal_memory_next.adapters.sqlite import SQLiteStore
from temporal_memory_next.application.contracts import QueryRequest
from temporal_memory_next.application.query import QueryApplication
from temporal_memory_next.application.write import WriteApplication
from temporal_memory_next.evaluation.recorded_v3 import RecordedV3SemanticAdapter
from temporal_memory_next.graph.paths import find_paths
from temporal_memory_next.graph.projection import project
from temporal_memory_next.memory.identity import equivalent
from temporal_memory_next.memory.models import SourceMessage
from temporal_memory_next.memory.service import MemoryService
from temporal_memory_next.semantic.mock import MockSemanticAdapter
from temporal_memory_next.semantic.remote import RemoteSemanticAdapter
from temporal_memory_next.temporal.models import QueryTimeScope
from temporal_memory_next.temporal.normalize import normalize_query_time, normalize_target_time
from temporal_memory_next.temporal.parse import parse_time


ROOT = Path(__file__).resolve().parents[1]
AT = datetime(2026, 1, 1, tzinfo=timezone.utc)


class Reply:
    def __init__(self, **responses):
        self.responses = responses

    def complete(self, *, task, payload):
        return self.responses[task]


def source(text, sid="s1"):
    return SourceMessage(source_id=sid, session_id="test", text=text, message_at=AT, known_at=AT)


def content(**fields):
    return {"subject": "我", "relation": "学习", "object": "Rust", **fields}


def availability(basis, time_scope="周末", **updates):
    return {"state": "conditional", "basis": basis,
            "proposition": {"subject": "我", "predicate": "有空", "polarity": "affirmed",
                            "time_scope": time_scope, **updates}}


def remember(path, message, *contents):
    response = {"assertions": [{"quote": message.text, "content": item} for item in contents]}
    adapter = RemoteSemanticAdapter(Reply(extract=response, compare={"relation": "compatible"}))
    return WriteApplication(store=SQLiteStore(path), semantic=adapter).remember(message)


def ask(path, question, *, session="test", **query):
    class QueryFixture(MockSemanticAdapter):
        def interpret(self, question, *, reference_at):
            return RemoteSemanticAdapter(Reply(interpret=query)).interpret(question, reference_at=reference_at)

    return QueryApplication(store=SQLiteStore(path), semantic=QueryFixture()).ask(
        QueryRequest(session_id=session, question=question, reference_at=AT))


def claim(role, value="2026-01-01", basis="今天", **fields):
    return {"role": role, "value": value, "basis": basis, "precision": "day", **fields}


TUESDAY = datetime.fromisoformat("2025-01-07T00:05:00+08:00")


@pytest.mark.parametrize(("expression", "expected"), [
    ("大前天", "2025-01-04"), ("前天", "2025-01-05"), ("前日", "2025-01-05"),
    ("昨天", "2025-01-06"), ("昨日", "2025-01-06"), ("今天", "2025-01-07"), ("今日", "2025-01-07"),
    ("明天", "2025-01-08"), ("明日", "2025-01-08"), ("后天", "2025-01-09"),
    ("后日", "2025-01-09"), ("大后天", "2025-01-10"), ("元旦", "2025-01-01"),
    ("2024-2-29", "2024-02-29"), ("2024/2/29", "2024-02-29"), ("2024年2月29日", "2024-02-29"),
    ("2024年2月29号", "2024-02-29"), ("1月4日", "2025-01-04"), ("1月12号", "2025-01-12"),
    ("上周六", "2025-01-04"), ("本周二", "2025-01-07"), ("下周四", "2025-01-16"),
    ("上周周一", "2024-12-30"), ("本周星期日", "2025-01-12"), ("这周礼拜天", "2025-01-12"),
    ("周二", "2025-01-07"), ("星期二", "2025-01-07"), ("礼拜二", "2025-01-07"),
])
def test_exact_days_are_anchored_to_the_local_reference_date(expression, expected):
    day = date.fromisoformat(expected)
    parsed = parse_time(expression, reference_at=TUESDAY)
    assert parsed.valid_from == parsed.valid_to == day and parsed.uncertainty == "none"
    normalized = normalize_query_time(mode="strict_history", valid_on=expression, known_as_of=None,
                                      reference_at=TUESDAY)
    assert normalized.valid_on == day and not normalized.clarification_gaps


def test_bare_saturday_on_a_saturday_resolves_to_that_day():
    at = TUESDAY - timedelta(days=3)
    assert parse_time("周六", reference_at=at).valid_from == date(2025, 1, 4)


@pytest.mark.parametrize("expression", ["周三", "星期六", "礼拜天", "2026年4月", "2月30日", "2025/2/29",
                                        "本周", "周二上午", "大约上旬", "明天到后天"])
def test_ambiguous_or_invalid_days_cannot_be_used_as_exact_dates(expression):
    parsed = parse_time(expression, reference_at=TUESDAY)
    assert parsed.valid_from is parsed.valid_to is None and parsed.uncertainty == "unknown_boundary"
    normalized = normalize_query_time(mode="strict_history", valid_on=expression, known_as_of=None,
                                      reference_at=TUESDAY)
    assert normalized.valid_on is None and normalized.clarification_gaps == ("valid_on_requires_exact_day",)


@pytest.mark.parametrize(("start", "end", "first", "last"), [
    ("上周六", "本周二", "2025-01-04", "2025-01-07"),
    ("元旦", "1月12号", "2025-01-01", "2025-01-12"),
    ("大前天", "明天", "2025-01-04", "2025-01-08"),
    ("2025/1/4", "2025年1月12号", "2025-01-04", "2025-01-12"),
])
def test_new_date_forms_ground_both_validity_roles_and_plan_bounds(start, end, first, last):
    interval = f"{start}到{end}"
    quote = f"我从{interval}住杭州。"
    fields = content(relation="居住", object="杭州", time=[claim("valid_from", first, start),
                                                        claim("valid_to", last, end)])
    reply = RemoteSemanticAdapter(Reply(extract={"assertions": [{"quote": quote, "content": fields}]}))
    message = source(quote).model_copy(update={"message_at": TUESDAY, "known_at": TUESDAY})
    observed = reply.extract(message).proposals[0].content.time
    target = normalize_target_time(expression=interval, earliest=first, latest=last,
                                   source_text=f"我计划{interval}住杭州。", reference_at=TUESDAY)
    assert observed.valid_from == target.earliest == date.fromisoformat(first)
    assert observed.valid_to == target.latest == date.fromisoformat(last)


def test_ambiguous_weekday_can_be_quoted_as_a_target_without_guessing_its_date():
    kwargs = dict(expression="周三", source_text="我计划周三出发。", reference_at=TUESDAY)
    assert normalize_target_time(earliest=None, latest=None, **kwargs).earliest is None
    with pytest.raises(ValueError, match="target_time_boundary_without_basis"):
        normalize_target_time(earliest="2025-01-08", latest=None, **kwargs)


@pytest.mark.parametrize(("expression", "guessed_day"), [
    ("元旦前后", "2025-01-01"), ("大约1月4日", "2025-01-04"), ("大概在明天", "2025-01-08"),
    ("上周六左右", "2025-01-04"),
])
def test_approximate_target_preserves_its_wording_without_authorizing_an_exact_day(expression, guessed_day):
    kwargs = dict(expression=expression, source_text=f"我计划{expression}出发。", reference_at=TUESDAY)
    target = normalize_target_time(earliest=None, latest=None, **kwargs)
    assert target.expression == expression and target.earliest is target.latest is None
    with pytest.raises(ValueError, match="target_time_boundary_without_basis"):
        normalize_target_time(earliest=guessed_day, latest=guessed_day, **kwargs)


def test_quoting_only_the_inner_date_does_not_remove_the_source_qualifier():
    with pytest.raises(ValueError, match="target_time_boundary_without_basis"):
        normalize_target_time(expression="元旦", earliest="2025-01-01", latest="2025-01-01",
                              source_text="我在2025/1/1出发，预计元旦前后到家。", reference_at=TUESDAY)


@pytest.mark.parametrize(("expression", "first", "last"), [
    ("大约1月4日至1月12日", None, "2025-01-12"),
    ("1月4日至1月12日前后", "2025-01-04", None),
])
def test_exact_end_of_a_partially_approximate_target_is_still_grounded(expression, first, last):
    kwargs = dict(expression=expression, source_text=f"我计划{expression}住杭州。", reference_at=TUESDAY)
    target = normalize_target_time(earliest=first, latest=last, **kwargs)
    assert target.earliest == (date.fromisoformat(first) if first else None)
    assert target.latest == (date.fromisoformat(last) if last else None)
    with pytest.raises(ValueError, match="target_time_boundary_without_basis"):
        normalize_target_time(earliest="2025-01-04", latest="2025-01-12", **kwargs)


@pytest.mark.parametrize(("role_basis", "warning"), [
    ("上午", "observed_role_basis_detached"), ("周二下午", "observed_role_basis_detached"),
    ("周二上午", "observed_value_unparsed"),
])
def test_observation_errors_keep_the_assertion_and_other_grounded_times(tmp_path, role_basis, warning):
    text = "周二上午我参加晨跑。今天我读了新书。"
    message = source(text).model_copy(update={"message_at": TUESDAY, "known_at": TUESDAY})
    path = tmp_path / "observed.db"
    result = remember(path, message,
                      content(relation="参加", object="晨跑", time=[claim("observed", "周二上午", "周二",
                                                                      role_basis=role_basis)]),
                      content(relation="阅读", object="新书", time=[claim("observed", "2025-01-07", "今天")]))
    assert result.status == "completed" and result.warnings == (f"s1:p0:{warning}",)
    stored = {v.content.object: v.content.time for v in SQLiteStore(path).read_snapshot("test").versions}
    assert stored["晨跑"].observed_on is None and stored["晨跑"].uncertainty == "unknown_boundary"
    assert stored["新书"].observed_on == TUESDAY.date() and not stored["新书"].warnings


@pytest.mark.parametrize(("observations", "error"), [
    ([claim("observed", "周二", "今天")], "time_basis_not_in_source"),
    ([claim("observed", "2025-01-11", "周二")], "time_value_basis_mismatch"),
    ([claim("observed", "周二上午", "周二"), claim("observed", "周二", "周二")], "duplicate_time_role"),
    ([claim("valid_from", "周二上午", "周二")], "unsupported_day_expression"),
])
def test_observation_tolerance_preserves_strict_rejections(observations, error):
    message = source("从周二起我学习 Rust。").model_copy(update={"message_at": TUESDAY})
    reply = {"assertions": [{"quote": message.text, "content": content(time=observations)}]}
    with pytest.raises(ValueError, match=error):
        RemoteSemanticAdapter(Reply(extract=reply)).extract(message)


@pytest.mark.parametrize(("value", "basis"), [
    ("11:20", "11:20"),
    ("2026-01-01T06:00:00+08:00", "今天清晨6点"),
])
def test_non_iso_observed_instant_keeps_both_assertions_in_store(tmp_path, value, basis):
    message = source(f"{basis}我跑步。今天我读了新书。")
    path = tmp_path / "note.db"
    result = remember(path, message,
                      content(relation="参加", object="跑步", time=[claim("observed", value, basis, precision="instant")]),
                      content(relation="阅读", object="新书", time=[claim("observed")]))
    assert result.status == "completed"
    assert result.warnings == ("s1:p0:observed_value_unparsed",)
    stored = {v.content.object: v.content.time for v in SQLiteStore(path).read_snapshot("test").versions}
    assert stored["跑步"].observed_at is None and stored["跑步"].uncertainty == "unknown_boundary"
    assert stored["新书"].observed_on == AT.date()


@pytest.mark.parametrize(("role", "value", "basis", "error"), [
    ("observed", "2026-04-01T00:00:00", "2026-04-01T00:00:00+08:00", "time_instant_requires_timezone"),
    ("observed", "2026-04-01T00:00:00+08:00", "2026-04-01T00:00:00", "time_instant_requires_timezone"),
    ("valid_from", "11:20", "11:20", "valid_boundary_requires_day_precision"),
    ("observed", "2026-04-01T11:21:00+08:00", "2026-04-01T11:20:00+08:00", "time_value_basis_mismatch"),
])
def test_instant_timezone_role_and_grounded_value_remain_strict(role, value, basis, error):
    message = source(f"{basis}我学习 Rust。")
    assertion = {"quote": message.text, "content": content(time=[claim(role, value, basis, precision="instant")])}
    with pytest.raises(ValueError, match=error):
        RemoteSemanticAdapter(Reply(extract={"assertions": [assertion]})).extract(message)


@pytest.mark.parametrize(("state", "basis"), [("conditional", "有空时"), ("unconditional", "无条件")])
def test_condition_basis_alone_expands_a_short_quote(state, basis):
    sentence = f"我{basis}学习 Rust。"
    message = source(f"个人打算。{sentence}另记。")
    assertion = {"quote": "学习 Rust", "content": content(condition={"state": state, "basis": basis})}
    batch = RemoteSemanticAdapter(Reply(extract={"assertions": [assertion]})).extract(message)
    proposal, = batch.proposals
    evidence = proposal.evidence
    assert evidence.text == sentence == message.text[evidence.start:evidence.end]
    assert proposal.content.condition.basis == basis and proposal.content.condition.state == state
    assert batch.warnings == ("s1:p0:quote_expanded_to_basis",)


def test_expanded_quote_collects_both_observation_and_target_across_lines():
    note = "今天记下新计划：\n我想学习 Rust。目标是明天开始。"
    message = source(f"之前谈过明天的天气。\n{note}下一条笔记。")
    assertion = {"quote": "学习 Rust", "content": content(
        modality="plan", time=[claim("observed")], target_time={"expression": "明天", "earliest": "2026-01-02"})}
    batch = RemoteSemanticAdapter(Reply(extract={"assertions": [assertion]})).extract(message)
    proposal, = batch.proposals
    evidence = proposal.evidence
    assert evidence.text == note == message.text[evidence.start:evidence.end]
    assert proposal.content.time.observed_on == AT.date()
    assert proposal.content.target_time.earliest == date(2026, 1, 2)
    assert batch.warnings == ("s1:p0:quote_expanded_to_basis",)


@pytest.mark.parametrize(("text", "quote", "expected"), [
    ("元旦记过笔记。\n我计划出门，大约在元旦前后\n另外一条", "我计划出门", "我计划出门，大约在元旦前后"),
    ("元旦。出门。元旦。", "出门", "元旦。出门。"),
    ("旧笔记；下次元旦前后出门！还有一条。", "出门！", "下次元旦前后出门！"),
])
def test_expanded_target_uses_nearest_occurrence_and_sentence_or_line_boundaries(text, quote, expected):
    assertion = {"quote": quote, "content": content(modality="plan", relation="安排", object="出门",
                                                    target_time={"expression": "元旦"})}
    batch = RemoteSemanticAdapter(Reply(extract={"assertions": [assertion]})).extract(source(text))
    proposal, = batch.proposals
    evidence = proposal.evidence
    assert evidence.text == expected == text[evidence.start:evidence.end]
    assert proposal.content.target_time.expression == "元旦" and proposal.content.target_time.earliest is None
    assert batch.warnings == ("s1:p0:quote_expanded_to_basis",)


def test_expanding_to_an_approximate_mention_cannot_ground_exact_target_bounds():
    message = source("我计划出门，大约在元旦前后。")
    assertion = {"quote": "我计划出门", "content": content(
        modality="plan", target_time={"expression": "元旦", "earliest": "2026-01-01"})}
    with pytest.raises(ValueError, match="target_time_boundary_without_basis"):
        RemoteSemanticAdapter(Reply(extract={"assertions": [assertion]})).extract(message)


@pytest.mark.parametrize("role", ["valid_from", "valid_to"])
def test_missing_validity_bases_do_not_expand_quote_to_another_sentence(role):
    message = source("我学习 Rust。从明天起我参加比赛。")
    assertion = {"quote": "我学习 Rust", "content": content(time=[claim(role, "2026-01-02", "明天")])}
    with pytest.raises(ValueError, match="time_basis_not_in_source"):
        RemoteSemanticAdapter(Reply(extract={"assertions": [assertion]})).extract(message)


@pytest.mark.parametrize(("quote", "fields", "error"), [
    ("学习 Rust", {"condition": availability("周末有空")}, "condition_basis_not_in_source"),
    ("学习 Rust", {"time": [claim("observed", "昨天", "昨天")]}, "time_basis_not_in_source"),
    ("参加比赛", {"condition": availability("周末有空")}, "extraction_quote_not_in_source"),
])
def test_quote_and_bases_cannot_be_borrowed_from_another_message(quote, fields, error):
    message = source("我学习 Rust。")
    previous = source("昨天参加比赛，周末有空。", "old")
    assertion = {"quote": quote, "content": content(**fields)}
    with pytest.raises(ValueError, match=error):
        RemoteSemanticAdapter(Reply(extract={"assertions": [assertion]})).extract(message, context_sources=(previous,))


def test_spliced_target_expression_drops_only_the_target_time(tmp_path):
    message = source("明天：少吃碳水，16:00加餐一个苹果。")
    target = {"expression": "明天16:00", "earliest": None, "latest": None}
    with pytest.raises(ValueError, match="target_time_expression_not_in_source"):
        normalize_target_time(**target, source_text=message.text, reference_at=AT)
    path = tmp_path / "meal_plan.db"
    result = remember(path, message,
                      content(modality="plan", relation="加餐", object="苹果", target_time=target),
                      content(modality="plan", relation="少吃", object="碳水", target_time={"expression": "明天"}))
    assert result.status == "completed"
    assert result.warnings == ("s1:p0:target_time_expression_ungrounded",)
    stored = {v.content.object: v.content for v in SQLiteStore(path).read_snapshot("test").versions}
    assert stored["苹果"].relation == "加餐" and stored["苹果"].modality == "plan" and stored["苹果"].target_time is None
    assert stored["碳水"].target_time.expression == "明天"


@pytest.mark.parametrize(("text", "terms", "start", "end", "warnings"), [
    ("今天看到他住甲地。", [claim("valid_from"), claim("observed")], None, None, ["valid_from_without_role_evidence"]),
    ("从今天起住甲地。", [claim("valid_from")], "2026-01-01", None, []),
    ("更正交付日为2026-01-01。", [claim("valid_from", basis="2026-01-01")],
     None, None, ["valid_from_without_role_evidence"]),
    ("更正交付日为三月末。", [claim("valid_from", basis="2026-01-01")],
     None, None, ["valid_from_message_clock_without_source"]),
    ("今天看到他住甲地。今天起我住乙地。", [claim("valid_from")],
     None, None, ["valid_from_without_role_evidence"]),
    ("今天看到他住甲地。今天起我住乙地。", [claim("valid_from", role_basis="今天起我住乙地")],
     "2026-01-01", None, []),
    ("从2026-01-01到2026-01-31住在甲地。",
     [claim("valid_from", basis="2026-01-01"), claim("valid_to", "2026-01-31", "2026-01-31")],
     "2026-01-01", "2026-01-31", []),
])
def test_grounded_time_roles_survive_reopen(tmp_path, text, terms, start, end, warnings):
    path = tmp_path / "time.db"
    fact = content(relation="居住", object="乙地" if terms[0].get("role_basis") else "甲地", time=terms)
    if text.startswith("更正"):
        fact = content(relation="交付日", object=text.removeprefix("更正交付日为").rstrip("。"), time=terms)
    result = remember(path, source(text), fact)
    assert result.status == "completed"
    stored = SQLiteStore(path).read_snapshot("test").versions[0].content.time
    assert stored.valid_from == (date.fromisoformat(start) if start else None)
    assert stored.valid_to == (date.fromisoformat(end) if end else None)
    assert stored.warnings == tuple(warnings)
    assert result.warnings == tuple(f"s1:p0:{warning}" for warning in warnings)
    if any(term["role"] == "observed" for term in terms):
        assert stored.observed_on == AT.date()


def test_v3_conditions_are_read_only_and_live_v4_rejects_scalar(tmp_path):
    message = source("仅周末有空时我学习 Rust。")
    raw = {"assertions": [{"quote": message.text, "content": content(condition="周末有空")}]}
    with pytest.raises(ValidationError):
        RemoteSemanticAdapter(Reply(extract=raw)).extract(message)
    replay = RecordedV3SemanticAdapter({"extract": raw}, bundle=ROOT / "docs/contracts/v1.1.0")
    assert replay.extract(message).proposals[0].content.condition == "周末有空"
    raw["assertions"][0]["target_version_id"] = "v99"
    with pytest.raises(ArchivedSchemaError):
        replay.extract(message)


@pytest.mark.parametrize(("text", "role_basis"), [
    ("今天看到他住甲地。今天起我住乙地。", "今天起我住乙地"),
    ("他住甲地。今天起我住乙地。", "今天起"),
    ("今天看到他住甲地，今天起我住乙地。", "今天起"),
    ("今天看到他住甲地。", "看到他"),
])
def test_other_assertion_cannot_lend_its_role_evidence(tmp_path, text, role_basis):
    result = remember(tmp_path / "scope.db", source(text), content(subject="他", relation="居住", object="甲地",
                      time=[claim("valid_from", role_basis=role_basis)]))
    assert result.proposals[0].content.time.valid_from is None
    assert result.warnings == ("s1:p0:valid_from_without_role_evidence",)


@pytest.mark.parametrize(("question", "proposed_date", "expected_mode", "needs_date"), [
    ("两条关联是否同一天成立？", None, "strict_history", True),
    ("两条关联是否同一天成立？", "2026-01-01", "strict_history", True),
    ("两条关联是否在2026-01-01同日成立？", "2026-01-01", "strict_history", False),
    ("两条关联无需在同一天成立。", None, "latest_known", False),
])
def test_model_cannot_relax_explicit_same_day_or_copy_the_request_clock(question, proposed_date, expected_mode, needs_date):
    adapter = RemoteSemanticAdapter(Reply(interpret={"mode": "latest_known", "wants_association": True,
                                                     "valid_on": proposed_date}))
    need = adapter.interpret(question, reference_at=AT)
    assert need.mode == expected_mode
    assert need.clarification_gaps == (("strict_history_requires_valid_on",) if needs_date else ())


@pytest.mark.parametrize("state", ["conditional", "unconditional"])
def test_condition_basis_must_be_in_the_assertion_and_question(state):
    proposed = {"state": state, "basis": "没有在原文出现"}
    message = source("我学习 Rust。")
    reply = {"assertions": [{"quote": message.text, "content": content(condition=proposed)}]}
    with pytest.raises(ValueError, match="condition_basis_not_in_source"):
        RemoteSemanticAdapter(Reply(extract=reply)).extract(message)
    with pytest.raises(ValueError, match="condition_basis_not_in_source"):
        RemoteSemanticAdapter(Reply(interpret={"condition": proposed})).interpret("学习吗？", reference_at=AT)


def test_three_states_and_paraphrases_through_public_use_cases(tmp_path):
    path = tmp_path / "conditions.db"
    first = remember(path, source("周末有空时我学习 Rust。"), content(condition=availability("周末有空")))
    again = remember(path, source("周末有空闲时我学习 Rust。", "s2"), content(condition=availability("周末有空闲")))
    assert first.changes[0].kind == "add" and again.changes[0].kind == "merge"
    requested = availability("周末有空闲")
    matched = ask(path, "周末有空闲时学习什么？", condition=requested)
    assert matched.status == "supported" and set(matched.source_citations) == {"s1", "s2"}
    for query in (availability("下周有空", "下周"), availability("周末没空", polarity="negated"),
                  availability("周末有空", project_scope="甲"), availability("周末有空", subject="同事")):
        assert ask(path, query["basis"] + "时学习什么？", condition=query).status == "unknown"
    assert ask(path, "记载了哪些学习陈述？", as_stated=True).status == "supported"
    assert ask(path, "我是否无条件学习？", condition={"state": "unconditional", "basis": "无条件"}).status == "unknown"
    explicit = remember(path, source("我无条件学习 Rust。", "s3"),
                        content(condition={"state": "unconditional", "basis": "无条件"}))
    missing = remember(path, source("我学习 Rust。", "s4"), content())
    assert not equivalent(missing.proposals[0].content, explicit.proposals[0].content)
    definite = ask(path, "我是否无条件学习？", condition={"state": "unconditional", "basis": "无条件"})
    assert {r.supporting_source_ids for r in definite.evidence.records} == {("s3",)}


def test_no_proposition_preserves_basis_without_authorizing_condition_match(tmp_path):
    path = tmp_path / "unresolved.db"
    item = {"state": "conditional", "basis": "到时候合适"}
    remember(path, source("到时候合适我就学习 Rust。"), content(condition=item))
    result = ask(path, "到时候合适我会学习什么？", condition=item)
    assert result.status == "unknown" and "condition_unresolved" in result.evidence.gaps
    assert result.evidence.witnesses[0].content.condition.basis == item["basis"]


def test_relative_condition_periods_follow_each_source_clock(tmp_path):
    path = tmp_path / "relative.db"
    text = "下周有空时我学习 Rust。"
    condition = availability("下周有空", "下周")
    first = remember(path, source(text), content(condition=condition))
    later = AT + timedelta(days=7)
    other = source(text, "s2").model_copy(update={"message_at": later, "known_at": later})
    second = remember(path, other, content(condition=condition))
    assert first.proposals[0].content.condition.proposition.time_scope == "2026-01-05/2026-01-11"
    assert second.proposals[0].content.condition.proposition.time_scope == "2026-01-12/2026-01-18"
    assert first.changes[0].kind == second.changes[0].kind == "add"


def test_ordinary_association_is_not_same_day_or_a_browse_edge(tmp_path):
    path = tmp_path / "paths.db"
    remember(path, source("我负责甲，在工程组。"),
             content(relation="负责", object="甲", context={"project": "工程组"}))
    remember(path, source("甲使用 Go。", "s2"), content(subject="甲", relation="使用", object="Go"))
    store = SQLiteStore(path)
    records = MemoryService().select_view(store.read_snapshot("test"), QueryTimeScope(reference_at=AT))
    browse = project(records)
    helper, = (e for e in browse.edges if e.role == "browse_context")
    assert not find_paths(browse, helper.source, helper.target)
    ordinary = ask(path, "我和 Go 有哪些关联？", object="Go", wants_association=True)
    assert ordinary.status == "supported" and ordinary.evidence.path_qualifications[0].reason == "known_association_only"
    strict = ask(path, "2026-01-01 是否同时成立？", object="Go", wants_association=True,
                 mode="strict_history", valid_on="2026-01-01")
    assert strict.status == "unknown" and strict.evidence.path_qualifications[0].status == "unknown"
    missing = QueryApplication(store=store, semantic=MockSemanticAdapter()).ask(QueryRequest(
        session_id="test", question="这些关联是否同一天成立？", reference_at=AT))
    assert missing.status == "needs_clarification" and "strict_history_requires_valid_on" in missing.evidence.gaps


def test_nx05_scopes_do_not_promote_plans_chapters_or_travel_approval(tmp_path):
    """Independent condition regression on public NX05 messages, without reading draft labels."""
    path = tmp_path / "nx05.db"
    lines = (ROOT / "data/acceptance/next-v0.1-draft/sources.jsonl").read_text(encoding="utf-8").splitlines()
    messages = {}
    for line in lines:
        raw = json.loads(line)
        if raw["session_id"] == "NX05":
            raw.pop("sequence")
            message = SourceMessage.model_validate_json(json.dumps(raw))
            messages[message.source_id] = message
    remember(path, messages["NX05-E01"], content(object="Rust 异步编程", modality="plan",
                                                 condition=availability("周末有空")))
    remember(path, messages["NX05-E02"], content(relation="完成课程", object="Python 数据处理课程"))
    remember(path, messages["NX05-E07"], content(relation="完成章节", object="Rust 异步课程第一章"),
             content(relation="完成课程", object="Rust 异步课程", polarity="negated"))
    remember(path, messages["NX05-E08"], content(object="第二章", modality="plan", condition=availability("下周有空", "下周")),
             content(subject="公司", relation="批准", object="差旅", polarity="negated"))
    courses = ask(path, "已完成哪些课？", session="NX05", relation="完成课程", modality="fact", polarity="affirmed")
    assert courses.source_citations == ("NX05-E02",)
    stronger = ask(path, "第二章已经完成吗？", session="NX05", relation="学习", object="第二章", modality="fact")
    assert stronger.status == "unknown" and not stronger.evidence.records
    approved = ask(path, "差旅批准了吗？", session="NX05", subject="公司", relation="批准", object="差旅",
                   modality="fact", polarity="negated")
    assert approved.status == "supported" and approved.source_citations == ("NX05-E08",)
