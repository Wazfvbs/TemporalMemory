"""Probe historical-segment correction through the public offline write and query applications.

Emits a JSON diagnostic comparing the observed result to the intended behaviour.
Semantic proposals are fixtures. The probe makes no inference about live-model accuracy.
"""

import argparse
import json
from datetime import date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from temporal_memory_next.adapters.sqlite import SQLiteStore
from temporal_memory_next.application.contracts import QueryRequest
from temporal_memory_next.application.query import QueryApplication
from temporal_memory_next.application.write import WriteApplication
from temporal_memory_next.memory.models import (
    ComparisonResult, HistoricalTarget, MemoryContent, MemoryProposal, SourceMessage, SourceQuote,
)
from temporal_memory_next.semantic.contracts import MemoryProposalBatch, QueryNeed
from temporal_memory_next.semantic.mock import MockSemanticAdapter
from temporal_memory_next.temporal.models import TimeAnnotation


SESSION = "residence-history"
MESSAGES = (
    ("H1", 1, "我在2026-01-01至2026-01-31住在杭州。", "杭州", "add", "2026-01-01", "2026-01-31"),
    ("H2", 2, "我从2026-02-01起搬到上海居住。", "上海", "change", "2026-02-01", None),
    ("H3", 10, "更正：我说2026-01-01至2026-01-31住在杭州那条有误，那段时间其实住在苏州。",
     "苏州", "correct", "2026-01-01", "2026-01-31"),
)


def cutoff(day):
    return datetime.fromisoformat(f"2026-02-{day:02d}T12:00:00+08:00")


class FixtureSemantic(MockSemanticAdapter):
    """Substitute only the semantic tasks; A, R, M, T and SQLite execute normally."""

    def __init__(self, correction_comparison):
        self.correction_comparison = correction_comparison
        self.compared = {}

    def extract(self, source):
        sid, _, text, city, intent, start, end = next(item for item in MESSAGES if item[0] == source.source_id)
        assert text == source.text
        time = TimeAnnotation(valid_from=date.fromisoformat(start), valid_to=date.fromisoformat(end) if end else None)
        historical_target = (HistoricalTarget(old_value="杭州", scope="whole_segment",
                                              quote="2026-01-01至2026-01-31住在杭州那条有误")
                             if intent == "correct" else None)
        proposal = MemoryProposal(
            source_id=sid, session_id=SESSION, proposal_id=f"{sid}:p0", raw_text=text, explicit_intent=intent,
            evidence=SourceQuote(source_id=sid, text=text, start=0, end=len(text)),
            content=MemoryContent(subject="我", relation="居住在", object=city, time=time),
            historical_target=historical_target,
        )
        return MemoryProposalBatch(proposals=(proposal,))

    def compare(self, proposal, candidates):
        self.compared[proposal.source_id] = [
            {"memory_id": row.memory_id, "version_id": row.current_version_id, "value": row.content.object}
            for row in candidates
        ]
        # Match the old value and the named period from the utterance. S only
        # sees candidates supplied by A and cannot look up other versions.
        target = proposal.historical_target
        if target:
            matched = [row for row in candidates if row.content.object == target.old_value
                       and row.content.time.valid_from == proposal.content.time.valid_from
                       and row.content.time.valid_to == proposal.content.time.valid_to]
            if len(matched) != 1 or self.correction_comparison == "uncertain":
                return ComparisonResult(relation="uncertain")
            row = matched[0]
            return ComparisonResult(relation="contradictory", same_identity=True, target_memory_id=row.memory_id,
                                    target_version_id=row.current_version_id)
        memory_ids = {row.memory_id for row in candidates}
        if len(memory_ids) != 1:
            return ComparisonResult(relation="uncertain")
        return ComparisonResult(relation="contradictory", same_identity=True, target_memory_id=next(iter(memory_ids)))

    def interpret(self, question, *, reference_at):
        valid_on = {"2026-01-15我住在哪里？": date(2026, 1, 15), "2026-02-01我住在哪里？": date(2026, 2, 1),
                    "我最新的已知居住地是哪里？": None}[question]
        return QueryNeed(subject="我", relation="居住在", mode="strict_history" if valid_on else "latest_known",
                         valid_on=valid_on)


def probe(path, comparison):
    semantic = FixtureSemantic(comparison)
    writes = []
    for sid, day, text, *_ in MESSAGES:
        source = SourceMessage(session_id=SESSION, source_id=sid, text=text, message_at=cutoff(day), known_at=cutoff(day))
        app = WriteApplication(store=SQLiteStore(path), semantic=semantic, clock=lambda: source.known_at)
        result = app.remember(source)
        writes.append({"source": source.model_dump(mode="json"), "status": result.status,
                       "candidates_for_compare": semantic.compared.get(sid, []),
                       "comparison": [item.model_dump(mode="json") for item in result.comparisons],
                       "changes": [change.kind for change in result.changes],
                       "deferred": [item.reason for item in result.deferred]})
    reopened = SQLiteStore(path)
    app = QueryApplication(store=reopened, semantic=semantic)
    queries = []
    # The expected values and source IDs are read only after the application returns.
    past_after = ("苏州", "H3") if comparison == "contradictory" else ("杭州", "H1")
    for day, question, city, sid in (
        (9, "2026-01-15我住在哪里？", "杭州", "H1"),
        (10, "2026-01-15我住在哪里？", *past_after),
        (10, "我最新的已知居住地是哪里？", "上海", "H2"),
        (10, "2026-02-01我住在哪里？", "上海", "H2"),
    ):
        answer = app.ask(QueryRequest(session_id=SESSION, reference_at=cutoff(10), known_as_of=cutoff(day),
                                      question=question))
        values = [row.content.object for row in answer.evidence.records]
        source_times = {source.source_id: source.known_at for source in answer.evidence.provenance_sources}
        visible = (all(at <= cutoff(day) for at in source_times.values())
                   and set(answer.source_citations) <= source_times.keys())
        queries.append({"question": question, "known_as_of": cutoff(day).isoformat(),
                        "expected": {"status": "supported", "values": [city], "source_citations": [sid]},
                        "actual": {"text": answer.text, "status": answer.status, "values": values,
                                   "source_citations": answer.source_citations, "version_citations": answer.version_citations,
                                   "qualifications": [q.model_dump(mode="json") for q in answer.evidence.qualifications],
                                   "provenance_sources": {key: at.isoformat() for key, at in source_times.items()},
                                   "gaps": answer.evidence.gaps},
                        "sources_visible_at_cutoff": visible,
                        "matches_expectation": answer.status == "supported" and values == [city]
                                               and answer.source_citations == (sid,) and city in answer.text and visible})
    h3 = writes[-1]
    expected_h3_status = "completed" if comparison == "contradictory" else "needs_clarification"
    expected_h3_changes = ["correction"] if comparison == "contradictory" else []
    return {"writes": writes, "queries": queries,
            "expected_correction_status": expected_h3_status, "expected_correction_changes": expected_h3_changes,
            "write_matches_expectation": h3["status"] == expected_h3_status and h3["changes"] == expected_h3_changes,
            "versions": [row.model_dump(mode="json") for row in reopened.read_snapshot(SESSION).versions]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="Optional path for the UTF-8 JSON report.")
    parser.add_argument("--check", action="store_true",
                        help="Return 1 if the targeted correction or the deliberately uncertain control fails.")
    args = parser.parse_args()
    with TemporaryDirectory() as directory:
        report = {"scenario": "m4-residence-history-v2", "semantic": "constructed proposals and Mock bind/answer",
                  "remote_model_calls": 0,
                  "cases": {comparison: probe(Path(directory) / f"{comparison}.sqlite3", comparison)
                            for comparison in ("contradictory", "uncertain")}}
    encoded = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(encoded, encoding="utf-8")
    else:
        print(encoded, end="")
    if args.check and not all(case["write_matches_expectation"] and all(q["matches_expectation"] for q in case["queries"])
                              for case in report["cases"].values()):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
