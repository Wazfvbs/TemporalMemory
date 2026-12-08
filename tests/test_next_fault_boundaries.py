"""Cases missing a direct check in the existing acceptance regressions."""

from datetime import date, datetime
import ast
import json
from pathlib import Path

from temporal_memory_next.application.contracts import BrowseRequest, EvidenceBudget, QueryRequest
from temporal_memory_next.bootstrap import build_backend
from temporal_memory_next.evaluation.query_checks import (
    AnnotatedClaim, AnnotatedPrediction, ExpectedQuery, check_query, summarize_checks,
)
from temporal_memory_next.temporal.models import QueryTimeScope, TimeAnnotation, TimeClaim
from temporal_memory_next.temporal.normalize import normalize_time
from temporal_memory_next.temporal.qualify import qualify
from temporal_memory_next.memory.models import MemoryContent, MemoryProposal, SourceMessage, SourceQuote
from temporal_memory_next.semantic.contracts import MemoryProposalBatch
from temporal_memory_next.semantic.mock import RecordedResponseAdapter


REF = datetime.fromisoformat("2027-01-01T00:30:00+08:00")


def test_evaluation_is_downstream_of_the_online_backend():
    package = Path(__file__).resolve().parents[1] / "src/temporal_memory_next"
    violations = []
    for path in package.rglob("*.py"):
        parts = path.relative_to(package).parts
        if parts[0] == "evaluation":
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf8"))):
            if isinstance(node, ast.Import):
                names = [item.name for item in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or "", *(item.name for item in node.names)]
            else:
                continue
            prohibited = {"temporal_memory", "evaluation"}
            if parts[0] in ("memory", "temporal"):
                prohibited |= {"fastapi", "sqlite3", "httpx", "openai", "adapters"}
            for name in names:
                if prohibited.intersection(name.split(".")):
                    violations.append((parts, node.lineno, name))
    assert not violations


def test_relative_day_across_new_year_preserves_event_precision():
    event = normalize_time((TimeClaim(role="observed", value="昨天", basis="昨天", precision="day"),),
                           source_text="昨天搬到苏州", reference_at=REF)
    assert event.observed_on == date(2026, 12, 31)
    assert event.valid_from is None and event.valid_to is None


def test_uncertain_move_is_not_an_interval_of_residence():
    claim = TimeClaim(role="observed", value="3 月上旬", basis="3 月上旬", precision="unknown")
    time = normalize_time((claim,), source_text="大概是 3 月上旬搬的，具体哪天忘了", reference_at=REF)
    assert time.expression == "3 月上旬" and time.uncertainty != "none"
    assert time.valid_from is None and time.valid_to is None
    for day in (1, 5, 10):
        scope = QueryTimeScope(mode="strict_history", reference_at=REF, valid_on=date(2026, 3, day))
        assert qualify(time, scope).status == "unknown"


def test_four_days_around_a_closed_february():
    observed = TimeAnnotation(valid_from=date(2026, 2, 1), valid_to=date(2026, 2, 28))
    dates = ("2026-01-31", "2026-02-01", "2026-02-28", "2026-03-01")
    statuses = [qualify(observed, QueryTimeScope(mode="strict_history", reference_at=REF,
                        valid_on=date.fromisoformat(day))).status for day in dates]
    assert statuses == ["not_applicable", "supported", "supported", "not_applicable"]


def test_late_observation_cannot_become_current_merely_by_arriving_last(tmp_path):
    semantic = RecordedResponseAdapter()
    app = build_backend(tmp_path / "late.sqlite3", semantic=semantic)

    def submit(city, observed, known, *, target=None):
        sid = "source-" + city
        text = f"{observed} 看到我住在{city}。"
        source = SourceMessage(source_id=sid, session_id="s", text=text, message_at=known, known_at=known)
        quote = SourceQuote(source_id=sid, text=text, start=0, end=len(text))
        item = MemoryProposal(source_id=sid, session_id="s", proposal_id=city, evidence=quote, raw_text=text,
                              explicit_intent="change" if target else None,
                              content=MemoryContent(subject="我", relation="住在", object=city,
                                                    time=TimeAnnotation(observed_on=date.fromisoformat(observed))))
        semantic.responses["extract", sid] = MemoryProposalBatch(proposals=(item,))
        if target:
            semantic.responses["compare", city] = {"relation": "contradictory", "target_memory_id": target}
        return app["write"].remember(source)

    april = datetime.fromisoformat("2026-04-07T09:00:00+08:00")
    may = datetime.fromisoformat("2026-05-01T09:00:00+08:00")
    june = datetime.fromisoformat("2026-06-01T09:00:00+08:00")
    first = submit("苏州", "2026-04-06", april)
    mid, = first.commits[0].memory_ids
    late = submit("杭州", "2026-01-06", may, target=mid)
    assert late.status == "needs_clarification" and not late.commits
    assert late.deferred[0].reason == "older_observation_cannot_supersede_current"
    assert app["browse"].source("s", "source-杭州", known_as_of=may).text.startswith("2026-01-06")
    for cutoff in (april, may):
        current, = app["browse"].browse(BrowseRequest(session_id="s", known_as_of=cutoff)).records
        assert current.content.object == "苏州"
    assert submit("宁波", "2026-05-31", june, target=mid).status == "completed"
    current, = app["browse"].browse(BrowseRequest(session_id="s")).records
    assert current.content.object == "宁波"


def test_fault_f15_missing_wrong_modality_future_and_all_unknown_have_distinct_results():
    def claim(value="Python", modality="fact"):
        return frozenset({AnnotatedClaim("甲", "使用", value, modality, "affirmed")})

    old, future = frozenset({"old"}), frozenset({"old", "tomorrow"})
    expected = ExpectedQuery(claim(), (old,), old)
    samples = (AnnotatedPrediction("answered", claim(), old), None,
               AnnotatedPrediction("answered", claim("Go"), old),
               AnnotatedPrediction("answered", claim(modality="plan"), old),
               AnnotatedPrediction("answered", claim(), future), AnnotatedPrediction("unknown"),
               AnnotatedPrediction("error"), AnnotatedPrediction("answered", claim()))
    rows = [check_query(expected, prediction) for prediction in samples]
    assert [x["outcome"] for x in rows] == ["PASS", "NOT_RUN", "FAIL", "FAIL", "FAIL", "FAIL", "ERROR", "FAIL"]
    assert rows[4]["claims_exact"] and rows[4]["inadmissible"] == ["tomorrow"]
    assert rows[7]["claims_exact"] and not rows[7]["sufficient"]
    assert summarize_checks(rows) == dict(assigned=8, answered=5, wrong_refusals=1, correct_unknowns=0,
                                           PASS=1, FAIL=5, ERROR=1, NOT_RUN=1)
    impossible = ExpectedQuery(frozenset(), (), frozenset(), unknown=True)
    refusals = [check_query(case, AnnotatedPrediction("unknown")) for case in (expected, expected, impossible)]
    assert summarize_checks(refusals) == dict(assigned=3, answered=0, wrong_refusals=2, correct_unknowns=1,
                                               PASS=1, FAIL=2, ERROR=0, NOT_RUN=0)


def test_nx07_two_paths_share_a_three_version_budget(tmp_path):
    from temporal_memory_next.evaluation.layered_fixtures import LayeredSemanticFixture, read_jsonl

    root = Path(__file__).resolve().parents[1]
    fixtures = root / "data/fixtures/next-layered-v1"
    data = root / "data/acceptance/next-v0.1-draft"
    semantic = LayeredSemanticFixture(read_jsonl(fixtures / "proposals.jsonl"), read_jsonl(fixtures / "intents.jsonl"))
    backend = build_backend(tmp_path / "paths.db", semantic=semantic, write_clock=lambda: REF)
    for row in read_jsonl(data / "sources.jsonl"):
        if row["session_id"] == "NX07":
            original = {key: row[key] for key in SourceMessage.model_fields}
            backend["write"].remember(SourceMessage.model_validate_json(json.dumps(original, ensure_ascii=False)))
    question = next(row for row in read_jsonl(data / "queries.jsonl") if row["query_id"] == "NX07-Q02")
    request = QueryRequest(session_id="NX07", question=question["question"],
                           reference_at=datetime.fromisoformat(question["reference_at"]),
                           known_as_of=datetime.fromisoformat(question["known_as_of"]))
    full = backend["query"].ask(request)
    answer = backend["query"].ask(request.model_copy(update={"evidence_budget": EvidenceBudget(max_versions=3)}))
    assert sum(p.status == "supported" for p in full.evidence.path_qualifications) == 2
    assert len(full.evidence.records) == 4
    assert answer.status == "partial" and len(answer.evidence.paths) == 1
    assert set(answer.version_citations) == set(answer.evidence.paths[0].version_ids)
    page = backend["query"].evidence_page(request.session_id, answer.evidence.page.next_cursor)
    assert len(page.paths) == 1 and set(page.paths[0].version_ids).isdisjoint(answer.version_citations)
