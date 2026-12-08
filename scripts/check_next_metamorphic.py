"""Offline metamorphic checks through public A use cases and the five S task contracts."""

from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from pydantic import ValidationError
from temporal_memory_next.application.contracts import BrowseRequest, EvidenceBudget, QueryRequest
from temporal_memory_next.bootstrap import build_backend
from temporal_memory_next.memory.models import SourceMessage
from temporal_memory_next.semantic.mock import MockSemanticAdapter
from temporal_memory_next.semantic.prompts import PROMPT_VERSION
from temporal_memory_next.semantic.remote import RemoteSemanticAdapter

if __package__:
    from .run_next_semantic_acceptance import invoke, projection_differences
else:
    from run_next_semantic_acceptance import invoke, projection_differences


ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "data/acceptance/semantic-v2/cases.json"
SESSION = "offline-trial"
AT = datetime(2026, 5, 1, 8, tzinfo=timezone.utc)
EAST = timezone(timedelta(hours=8))


def day(offset):
    return AT + timedelta(days=offset)


def check(ok, message):
    if not ok:
        raise AssertionError(message)


class OneReply:
    """One supplied raw semantic proposal. No data files, dispatch keys or network."""
    def __init__(self, reply):
        self.reply = reply
        self.calls = 0

    def complete(self, *, task, payload):
        self.calls += 1
        check(self.calls == 1, "unexpected repeat")
        return self.reply


class TrialAdapter(MockSemanticAdapter):
    def __init__(self):
        self.extract_reply = None
        self.query_reply = None

    def extract(self, source):
        if self.extract_reply is None:
            return super().extract(source)
        return RemoteSemanticAdapter(OneReply(self.extract_reply)).extract(source)

    def interpret(self, question, *, reference_at):
        if self.query_reply is None:
            return super().interpret(question, reference_at=reference_at)
        return RemoteSemanticAdapter(OneReply(self.query_reply)).interpret(question, reference_at=reference_at)


def fact(subject, relation, obj, **qualifiers):
    return {"subject": subject, "relation": relation, "object": obj, **qualifiers}


class Trial:
    def __init__(self, directory, name, *, graph=True):
        self.semantic = TrialAdapter()
        self.backend = build_backend(directory / (name + ".sqlite3"), semantic=self.semantic,
                                     use_graph=graph, write_clock=lambda: day(30))
        self.trace = []

    def write(self, sid, text, *contents, known=None, observed=None, intent=None):
        at = known or AT
        source = SourceMessage(session_id=SESSION, source_id=sid, text=text, known_at=at, message_at=observed or at)
        self.semantic.extract_reply = {"assertions": [
            {"content": c, "quote": text, "explicit_intent": intent} for c in contents]} if contents else None
        result = self.backend["write"].remember(source)
        self.trace.append({"write": text, "source": sid, "known_at": at.isoformat(),
                           "message_at": source.message_at.isoformat(), "status": result.status,
                           "changes": [c.kind for c in result.changes]})
        check(result.status == "completed", str(result))
        return result

    def ask(self, question, *, need=None, at=None, budget=None, reference=None):
        self.semantic.query_reply = need
        answer = self.backend["query"].ask(QueryRequest(session_id=SESSION, question=question,
            reference_at=reference or day(30), known_as_of=at, evidence_budget=budget))
        self.trace.append({"question": question, "known_as_of": at.isoformat() if at else None,
                           "text": answer.text, **answered(answer)})
        return answer

    def view(self):
        return self.backend["browse"].browse(BrowseRequest(session_id=SESSION))


def answered(answer):
    package = answer.evidence
    return {"status": answer.status, "records": sorted((r.content.model_dump(mode="json", exclude_defaults=True)
            for r in package.records), key=lambda row: json.dumps(row, sort_keys=True)),
        "versions": sorted(answer.version_citations), "sources": sorted(answer.source_citations),
        "provenance": sorted(s.source_id for s in package.provenance_sources),
        "coverage": package.coverage.model_dump(mode="json"), "gaps": list(package.gaps),
        "paths": [p.model_dump(mode="json") for p in package.paths]}


def values(answer):
    return {r.content.object for r in answer.evidence.records}


def seed_path(trial, names=("林", "云杉", "火山仪")):
    person, project, tool = names
    trial.write("s1", f"{person}参与{project}。", fact(person, "参与", project), known=day(1))
    trial.write("s2", f"{project}使用{tool}。", fact(project, "使用", tool), known=day(3))
    return {"subject": person, "object": tool, "wants_association": True}


def rename(directory):
    observations = []
    for name, names in (("base", ("林", "云杉", "火山仪")), ("renamed", ("霁言", "雪鹭", "流量计"))):
        trial = Trial(directory, name)
        need = seed_path(trial, names)
        result = trial.ask(f"{names[0]}与{names[2]}有什么关联？", need=need)
        output = answered(result)
        check(result.status == "supported" and len(result.evidence.paths) == 1, "expected a qualified path")
        path = result.evidence.paths[0]
        canonical = {entity: key for key, entity in enumerate(names)}
        structure = sorted((canonical[r.content.subject], r.content.relation, canonical[r.content.object])
                           for r in result.evidence.records)
        observations.append((structure, output["sources"], len(path.edge_ids), trial.trace))
    check(observations[0][:3] == observations[1][:3] and observations[0][2] == 2, "rename altered topology")
    return [o[-1] for o in observations]


def paraphrases(directory):
    trial = Trial(directory, "rephrase")
    trial.write("s1", "我喜欢青梅、松子。")
    outputs = [trial.ask(q) for q in ("我喜欢哪些东西？", "我的爱好都是什么？", "我有哪些偏好？")]
    check(all(a.status == "supported" and values(a) == {"青梅", "松子"} and answered(a) == answered(outputs[0])
              for a in outputs), "list paraphrases differed")
    return trial.trace


def future(directory):
    trial = Trial(directory, "future")
    trial.write("first", "我喜欢青梅。", known=day(1))
    before = trial.ask("我喜欢哪些？", at=day(2))
    trial.write("future", "我喜欢柚子。", known=day(3))
    after = trial.ask("我喜欢哪些？", at=day(2))
    latest = trial.ask("我喜欢哪些？", at=day(3))
    check(answered(before) == answered(after) and values(before) == {"青梅"} and values(latest) == {"青梅", "柚子"},
          "future insertion affected cutoff or failed positive control")
    return trial.trace


def order(directory):
    rows = (("one", "我喜欢青梅。", day(2)), ("two", "我使用相机。", day(1)))
    results = []
    for name, inserts in (("forward", rows), ("reverse", reversed(rows))):
        trial = Trial(directory, name)
        for sid, text, known in inserts:
            trial.write(sid, text, known=known)
        trial.ask("我喜欢什么？")
        trial.ask("我用什么工具？")
        results.append((sorted(r.model_dump_json() for r in trial.view().records), trial.trace))
    check(len(results[0][0]) == 2 and results[0][0] == results[1][0]
          and results[0][1][-2:] == results[1][1][-2:], "independent order changed view/answers")
    return [r[1] for r in results]


def offsets(directory):
    results = []
    for name, tz in (("utc", timezone.utc), ("offset", EAST)):
        trial = Trial(directory, name)
        for i, val in enumerate(("青梅", "松子")):
            trial.write(str(i), f"我喜欢{val}。", known=day(i).astimezone(tz))
        result = trial.ask("我喜欢什么？", at=day(0).astimezone(tz), reference=day(2).astimezone(tz))
        check(values(result) == {"青梅"}, "cutoff lost the boundary item or included a later item")
        results.append((answered(result), trial.trace))
    check(results[0][0] == results[1][0], "timezone representation changed evidence")
    return [r[1] for r in results]


def graph_disabled(directory):
    out = []
    for enabled in (True, False):
        trial = Trial(directory, str(enabled), graph=enabled)
        need = seed_path(trial)
        assoc = trial.ask("林与火山仪有什么关联？", need=need)
        direct = trial.ask("云杉使用什么？", need={"subject":"云杉", "relation":"使用"})
        out.append((assoc, answered(direct), trial.view(), trial.trace))
    a, b = out[0][0], out[1][0]
    check(a.status == "supported" and len(a.evidence.paths) == 1 and len(a.evidence.paths[0].edge_ids) == 2,
          "enabled graph did not provide the two-hop positive control")
    check(b.status == "unknown" and "graph_disabled" in b.evidence.gaps and not b.evidence.paths
          and not b.version_citations and not b.evidence.coverage.enumeration_complete, "missing disablement disclosure")
    check(out[0][1:3] == out[1][1:3] and out[0][1]["status"] == "supported", "toggle changed direct read/write")
    return [o[-1] for o in out]


def late_correction(directory):
    trial = Trial(directory, "correction")
    need = {"relation": "居住"}
    trial.write("initial", "我居住绍兴。", fact("我", "居住", "绍兴"), known=day(2))
    trial.write("later", "我喜欢青梅。", known=day(9))
    original = trial.ask("我住哪里？", need=need, at=day(4))
    trial.write("correct", "更正我此前的住所，实际是宁波。", fact("我", "居住", "宁波"),
                known=day(5), observed=day(1), intent="correct")
    past = trial.ask("我住哪里？", need=need, at=day(4))
    current = trial.ask("我住哪里？", need=need, at=day(6))
    check(answered(original) == answered(past) and values(past) == {"绍兴"} and values(current) == {"宁波"}
          and current.source_citations == ("correct",), "late correction broke previous cutoff or direct citations")
    return trial.trace


def conditional(phrase):
    return {"state": "conditional", "basis": phrase,
            "proposition": {"subject":"我", "predicate":"空闲", "polarity":"affirmed"}}


def duplicate_condition(directory):
    trial = Trial(directory, "conditional")
    for i, premise in enumerate(("有空时", "空闲时")):
        text = f"我{premise}计划去海边。"
        content = fact("我", "目的地", "海边", modality="plan", condition=conditional(premise))
        trial.write(str(i), text, content, known=day(i))
    replay = trial.write("1", text, content, known=day(1))
    stored = trial.view().records
    stated = trial.ask("我空闲时计划去哪里？", need={"relation":"目的地", "modality":"plan", "condition":conditional("空闲时")})
    actual = trial.ask("我已经到了海边吗？", need={"relation":"目的地", "modality":"fact"})
    check(len(stored) == 1 and not replay.commits and set(stored[0].supporting_source_ids) == {"0","1"}
          and stated.status == "supported" and set(stated.source_citations) == {"0","1"} and actual.status == "unknown",
          "duplicate support changed the premise or adopted a plan as accomplished")
    return trial.trace


def project_names(directory):
    trial = Trial(directory, "projects")
    for project, obj in (("远舟", "标注"), ("微光", "审计")):
        trial.write(project, f"林在{project}负责{obj}。", fact("林", "负责", obj, context={"project":project}))
    for project, obj in (("远舟", "标注"), ("微光", "审计")):
        read = trial.ask(f"林在{project}负责什么？", need={"subject":"林", "relation":"负责", "context":{"project":project}})
        check(values(read) == {obj} and read.source_citations == (project,), "same-name project leaked")
    return trial.trace


def list_budget(directory):
    trial = Trial(directory, "list")
    trial.write("s1", "我喜欢青梅、松子、柚子。")
    full = trial.ask("我喜欢哪些？")
    first = trial.ask("我喜欢哪些？", budget=EvidenceBudget(max_versions=2))
    check(first.status == "partial" and first.evidence.page is not None and first.evidence.page.next_cursor,
          "no disclosed continuation")
    second = trial.backend["query"].evidence_page(SESSION, first.evidence.page.next_cursor)
    remaining = {r.content.object for r in second.records}
    check(len(values(first)) == 2 and len(remaining) == 1 and not (remaining & values(first))
          and values(full) == values(first) | remaining and not second.page.next_cursor, "pagination omitted/duplicated values")
    return [*trial.trace, {"page":second.page.number, "values":sorted(remaining), "eligible":second.page.eligible_facts}]


def path_cutoff(directory):
    trial = Trial(directory, "path")
    need = seed_path(trial)
    before = trial.ask("林与火山仪有什么关联？", need=need, at=day(2))
    after = trial.ask("林与火山仪有什么关联？", need=need, at=day(3))
    check(before.status == "unknown" and not before.evidence.paths and not before.source_citations
          and after.status == "supported" and len(after.evidence.paths) == 1
          and len(after.evidence.paths[0].edge_ids) == 2 and set(after.source_citations) == {"s1","s2"},
          "withheld path edge entered an earlier result")
    return trial.trace


def negative_question(directory):
    trial = Trial(directory, "negation")
    trial.write("s1", "我不喜欢 Java。")
    before = trial.view()
    answer = trial.ask("我是不是喜欢 Java？")
    question = trial.write("q", "我是不是喜欢 Java？")
    check(len(before.records) == 1 and before.records[0].content.polarity == "negated"
          and not question.proposals and before == trial.view() and not answer.evidence.records,
          "negative statement or interrogative produced an affirmed preference")
    return trial.trace


def mixed_answer(directory):
    trial = Trial(directory, "modalities")
    contents = (
        ("我在 2026-05-17 看完了 Rust 异步课程第一章，整门课还没有完成。",
         (fact("我","完成","第一章"), fact("我","完成","整门课",polarity="negated"))),
        ("如果下周有空，我打算继续第二章。公司差旅仍未批准。",
         (fact("我","继续","第二章",modality="plan",condition=conditional("下周有空")),
          fact("公司","批准","差旅",polarity="negated"))),
    )
    for i, (text, assertions) in enumerate(contents):
        trial.write(str(i), text, *assertions, known=day(i))
    result = trial.ask("学习到哪里，接下来做什么？", need={"subject":"我","as_stated":True,"wants_list":True})
    check(values(result) == {"第一章","整门课","第二章"} and result.status == "supported"
          and "事实：我完成第一章" in result.text and "我未完成整门课" in result.text
          and "计划（下周有空）：我继续第二章" in result.text and set(result.source_citations) == {"0","1"},
          "answer lost the separate fact, negation or qualified plan")
    return trial.trace


RELATIONS = {
    "rename": rename, "three-paraphrases": paraphrases, "future-isolation": future,
    "independent-order": order, "utc-offset": offsets, "graph-disabled": graph_disabled,
    "late-correction": late_correction, "duplicate-condition": duplicate_condition,
    "same-name-project": project_names, "multi-value-budget": list_budget,
    "path-cutoff": path_cutoff, "B09": negative_question, "B10": mixed_answer,
}


def reference_case(row):
    transport = OneReply(row["reference_response"])
    try:
        actual = invoke(RemoteSemanticAdapter(transport), row["task"], row["inputs"]).model_dump(mode="json")
    except ValidationError as error:
        if row.get("expected_error") != "ValidationError":
            raise
        return {"error": type(error).__name__, "fields": [list(e["loc"]) for e in error.errors()]}
    check(not row.get("expected_error"), "invalid reply unexpectedly accepted")
    diffs = projection_differences(actual, row["expected_projection"])
    check(not diffs, str(diffs))
    return {"observed": actual}


def outcome(case, run):
    try:
        return {"case":case, "outcome":"PASS", "evidence":run()}
    except Exception as error:
        return {"case":case, "outcome":"FAIL" if isinstance(error, AssertionError) else "ERROR",
                "error":f"{type(error).__name__}: {error}"}


def run():
    corpus = json.loads(CORPUS.read_text(encoding="utf-8"))
    with TemporaryDirectory() as temp:
        relations = []
        for name, scenario in RELATIONS.items():
            directory = Path(temp) / name
            directory.mkdir()
            relations.append(outcome(name, lambda: scenario(directory)))
    references = [dict(outcome(row["case_id"], lambda: reference_case(row)), task=row["task"]) for row in corpus["records"]]
    counts = Counter(r["outcome"] for r in (*relations, *references))
    return {"protocol":"next-metamorphic-report-v1", "prompt_version":PROMPT_VERSION,
            "reference_review":corpus["independent_human_review"], "live":"NOT_RUN", "remote_calls":0,
            "counts":dict(counts), "relations":relations, "reference_replays":references}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    report = run()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps(report["counts"]))
    for entry in (*report["relations"], *report["reference_replays"]):
        if entry["outcome"] != "PASS":
            print(entry["case"], entry.get("error"))
    raise SystemExit(int(any(value for key, value in report["counts"].items() if key != "PASS")))
