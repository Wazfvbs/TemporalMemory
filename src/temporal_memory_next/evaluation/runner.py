"""Comparable offline predictions from public A use cases. References enter only after sealing."""

from __future__ import annotations

from dataclasses import dataclass
from collections import Counter, defaultdict
from copy import deepcopy
from datetime import datetime
from functools import partial
import hashlib
import json
from pathlib import Path
from time import perf_counter

from temporal_memory_next.adapters.embedding import DeterministicEmbeddingAdapter
from temporal_memory_next.application.contracts import BrowseRequest, EvidenceBudget, QueryRequest
from temporal_memory_next.application.evidence import build_evidence
from temporal_memory_next.application.query import QueryApplication
from temporal_memory_next.application.write import WriteApplication
from temporal_memory_next.bootstrap import build_backend
from temporal_memory_next.memory.models import SourceMessage
from temporal_memory_next.retrieval.search import MemoryRetriever
from .controls import AppendOnlyMemory, EmbeddingOnlyRecall, omit_path_time
from .graphiti import GraphitiAdapter
from .layered_fixtures import LayeredSemanticFixture, read_jsonl
from .layered_replay import WRITE_CLOCK, digest


@dataclass(frozen=True)
class RunResult:
    case_id: str
    output: object


def run_case(case_id, operation):
    return RunResult(case_id=case_id, output=operation())


SYSTEMS = ("B0", "B2", "Ours", "Ablation")
WRITERS = {"B0":"append", "B2":"versioned", "Ours":"versioned", "Ablation":"versioned"}
PROTOCOL = "next-offline-comparison-v1"


def save_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


def line(handle, row):
    handle.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")


def file_hash(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class MeasuredEmbedding(DeterministicEmbeddingAdapter):
    def __init__(self):
        super().__init__()
        self.calls = self.texts = 0

    def embed(self, texts):
        self.calls += 1
        self.texts += len(texts)
        return super().embed(texts)


class CandidateCapture:
    def __init__(self, strategy):
        self.strategy = strategy
        self.calls = []

    def recall(self, need, records):
        result = self.strategy.recall(need, records)
        self.calls.append({"coverage":result.coverage.model_dump(mode="json"),
            "candidates":[{"version_id":r.current_version_id, "source_ids":list(r.source_ids)}
                          for r in result.candidates]})
        return result


def compose(directory, fixtures, limit):
    """Two independent storage policies, three readers on the actual same versioned store."""
    backends, readers, vectors = {}, {}, {}
    for name in ("append", "versioned"):
        adapter = LayeredSemanticFixture.from_directory(fixtures)
        embedding = vectors[name] = MeasuredEmbedding()
        retriever = (EmbeddingOnlyRecall(embedding, limit) if name == "append"
                     else MemoryRetriever(candidate_limit=limit, write_limit=limit, embedding=embedding))
        backend = build_backend(directory / name / "memory.sqlite3", semantic=adapter, retriever=retriever,
                                write_clock=lambda: WRITE_CLOCK)
        if name == "append":
            backend["write"] = WriteApplication(store=backend["store"], semantic=adapter,
                memory=AppendOnlyMemory(), retriever=retriever, clock=lambda: WRITE_CLOCK)
        backends[name] = backend
    for system in SYSTEMS:
        backend = backends[WRITERS[system]]
        embedding = vectors[system] = MeasuredEmbedding()
        strategy = (EmbeddingOnlyRecall(embedding, limit) if system == "B0"
                    else MemoryRetriever(candidate_limit=limit, write_limit=limit, embedding=embedding))
        recall = CandidateCapture(strategy)
        builder = (partial(build_evidence, path_time_rule=omit_path_time, edge_time_rule=omit_path_time)
                   if system == "Ablation" else build_evidence)
        readers[system] = (QueryApplication(store=backend["store"], semantic=backend["semantic"], retriever=recall,
            evidence_builder=builder, use_graph=system in ("Ours","Ablation"), use_project_index=system!="B0"), recall)
    return backends, readers, vectors


def source_references(tree):
    if isinstance(tree, dict):
        for key, value in tree.items():
            if key == "source_id":
                yield value
            elif key in ("source_ids", "source_citations"):
                yield from value
            else:
                yield from source_references(value)
    elif isinstance(tree, list):
        for value in tree:
            yield from source_references(value)


def capability(system, raw):
    request = raw["structured_request"]
    if request["kind"] == "association" and (system in ("B0","B2") or
            system == "Ablation" and request["mode"] == "strict_history"):
        return "PARTIAL"
    # Append-only does not reconstruct replacements, even with a visible cutoff.
    return "PARTIAL" if system == "B0" else "SUPPORTED"


def _public_view(backend, session, cutoff, valid_on=None):
    app = backend["browse"]
    view = app.browse(BrowseRequest(session_id=session, known_as_of=cutoff, valid_on=valid_on))
    return {"rows":[r.model_dump(mode="json") for r in view.records],
            "versions":{r.memory_id:[v.model_dump(mode="json") for v in app.versions(session, r.memory_id, known_as_of=cutoff)]
                        for r in view.records}}


def _session(mode, sources, questions, backends, readers, budget, writes, predictions):
    session = sources[0]["session_id"]
    positions = {s["source_id"]:i+1 for i,s in enumerate(sources)}
    written = 0
    upstream = defaultdict(list)

    def advance(stop):
        nonlocal written
        while written < stop:
            raw = sources[written]
            source = SourceMessage.model_validate_json(json.dumps({k:raw[k] for k in SourceMessage.model_fields}))
            for name, backend in backends.items():
                event = {"mode":mode,"writer":name,"session_id":session,"source_id":source.source_id,
                         "known_at":source.known_at.isoformat()}
                result = None
                try:
                    result = backend["write"].remember(source)
                    event["execution"] = "COMPLETED"
                except Exception as error:
                    event.update(execution="ERROR", error=f"{type(error).__name__}: {error}")
                    result = getattr(error, "result", None)
                if result is not None:
                    event.update(status=result.status, proposals=len(result.proposals),
                                 changes=[c.kind for c in result.changes], deferred=[d.reason for d in result.deferred])
                if event["execution"] != "COMPLETED":
                    upstream[name].append((source.known_at, source.source_id))
                line(writes, event)
            written += 1

    for raw in sorted(questions, key=lambda q: positions[q["checkpoint_after_source"]]):
        advance(len(sources) if mode=="full" else positions[raw["checkpoint_after_source"]])
        cutoff = datetime.fromisoformat(raw["known_as_of"])
        request = QueryRequest(session_id=session, question=raw["question"], reference_at=datetime.fromisoformat(raw["reference_at"]),
                               known_as_of=cutoff, evidence_budget=budget)
        for name,(reader,recall) in readers.items():
            then = perf_counter()
            recall.calls.clear()
            entry = {"mode":mode, "system":name, "writer":WRITERS[name], "case_id":raw["query_id"],
                     "question":raw["question"], "session_id":session, "known_as_of":raw["known_as_of"],
                     "capability":capability(name,raw), "written_sources":written,
                     "upstream_errors":[sid for date,sid in upstream[WRITERS[name]] if date<=cutoff]}
            try:
                answer = reader.ask(request)
                entry["elapsed_ms"] = round((perf_counter()-then)*1000, 3)
                entry.update(execution="COMPLETED", status=answer.status, text=answer.text,
                    source_citations=list(answer.source_citations), version_citations=list(answer.version_citations),
                    result=answer.model_dump(mode="json"),
                    **_public_view(backends[WRITERS[name]],session,cutoff,
                                   answer.query_need.valid_on if answer.query_need else None))
            except Exception as error:
                entry.update(execution="ERROR",error=f"{type(error).__name__}: {error}")
                entry.setdefault("elapsed_ms", round((perf_counter()-then)*1000, 3))
            entry["recall"] = list(recall.calls)
            line(predictions,entry)
    advance(len(sources))


def _projection(row):
    projected = deepcopy({k:v for k,v in row.items() if k not in ("mode","elapsed_ms","written_sources")})
    page = projected.get("result", {}).get("evidence", {}).get("page")
    if page is not None:
        # Each independent database generates its own snapshot and continuation ID.
        # Retain the actual IDs in the sealed prediction and compare page semantics.
        page.pop("snapshot_id")
        page["has_next"] = page.pop("next_cursor") is not None
    return projected


def outside_versions(row):
    allowed = {v["version_id"] for versions in row.get("versions", {}).values() for v in versions}
    result = row.get("result", {})
    bound = result.get("query_binding") or {}
    referenced = set(result.get("version_citations", ())) | set(bound.get("direct_version_ids", ()))
    for path in (*bound.get("paths", ()), *result.get("evidence", {}).get("paths", ())):
        referenced.update(path["version_ids"])
    for call in row.get("recall", ()):
        referenced.update(r["version_id"] for r in call["candidates"])
    return referenced - allowed


def compare_predictions(predictions, sources):
    pairs = defaultdict(dict)
    for row in predictions:
        key = (row["system"],row["case_id"])
        if row["mode"] in pairs[key]:
            raise ValueError("duplicate_prediction")
        pairs[key][row["mode"]] = row
    checks = []
    for (system,case), runs in pairs.items():
        p, f = (_projection(runs[mode]) for mode in ("prefix","full"))
        cutoff = datetime.fromisoformat(p["known_as_of"])
        allowed = {s["source_id"] for s in sources if s["session_id"]==p["session_id"]
                   and datetime.fromisoformat(s["known_at"])<=cutoff}
        outside = sorted((set(source_references(p)) | set(source_references(f))) - allowed)
        version_leaks = sorted(outside_versions(p) | outside_versions(f))
        differences = sorted(k for k in set(p)|set(f) if p.get(k)!=f.get(k))
        errored = any(r["execution"]!="COMPLETED" or r["upstream_errors"] for r in (p,f))
        checks.append({"case_id":case,"system":system,"outcome":"ERROR" if errored else "FAIL" if differences or outside or version_leaks else "PASS",
                       "prefix_sha256":digest(p),"full_sha256":digest(f),"different_fields":differences,
                       "outside_visible":outside, "outside_visible_versions":version_leaks})
    return checks


def run_comparison(inputs, fixtures, output, *, budget=None, limit=50, graphiti_version=None):
    """Prediction stage accepts public sources/questions, semantic fixtures and no expected labels."""
    inputs, fixtures, output = map(Path,(inputs,fixtures,output))
    budget = budget or EvidenceBudget()
    if type(limit) is not int or limit < 1:
        raise ValueError("invalid_candidate_limit")
    sources,questions = (read_jsonl(inputs / name) for name in ("sources.jsonl","queries.jsonl"))
    groups, requests = defaultdict(list), defaultdict(list)
    for s in sources:
        groups[s["session_id"]].append(s)
    for q in questions:
        requests[q["session_id"]].append(q)
    if not questions or not sources or not set(requests)<=set(groups) or len({q["query_id"] for q in questions})!=len(questions):
        raise ValueError("invalid_comparison_inputs")
    config = {"semantic":"LayeredSemanticFixture", "embedding":"DeterministicEmbeddingAdapter", "embedding_dimensions":64,
              "candidate_limit":limit, "evidence_budget":budget.model_dump(), "same_write_clock":WRITE_CLOCK.isoformat(),
              "input_sha256":{p.name:file_hash(p) for p in (inputs/"sources.jsonl",inputs/"queries.jsonl",
                                                          fixtures/"proposals.jsonl",fixtures/"intents.jsonl")}}
    graphiti = GraphitiAdapter(graphiti_version).common_tasks(sources,questions,configuration=config)
    output.mkdir(parents=True, exist_ok=False)
    accounting = {}
    with (output/"writes.jsonl").open("w",encoding="utf-8",newline="\n") as writes, (
          output/"predictions.jsonl").open("w",encoding="utf-8",newline="\n") as predictions:
        for mode in ("prefix","full"):
            backends,readers,vectors = compose(output/mode, fixtures, limit)
            for session,rows in groups.items():
                _session(mode,sorted(rows,key=lambda s:s["sequence"]),requests[session],backends,readers,budget,writes,predictions)
            accounting[mode] = {name:{"offline_batches":v.calls,"offline_texts":v.texts} for name,v in vectors.items()}
    rows = read_jsonl(output/"predictions.jsonl")
    checks = compare_predictions(rows,sources)
    full = {(r["system"],r["case_id"]):r for r in rows if r["mode"]=="full"}
    shared = defaultdict(set)
    for row in rows:
        if row["writer"] == "versioned":
            shared[row["mode"],row["case_id"]].add(digest([row.get("rows"),row.get("versions")]))
    changes = {}
    for q in questions:
        cid = q["query_id"]
        systems = {n:full[n,cid] for n in SYSTEMS}
        signature = lambda r: (r.get("status"), sorted(r.get("source_citations",())))
        if len({digest(signature(r)) for r in systems.values()}) > 1:
            changes[cid] = {n:{"status":r.get("status"),"citations":r.get("source_citations",[])} for n,r in systems.items()}
    summary = {"protocol":PROTOCOL,"layer":"offline_fixture_comparison","references":"not_loaded_at_prediction",
        "live":"NOT_RUN","paid_calls":0,"configuration":config,"graphiti":graphiti,"sessions":len(groups),
        "sources":len(sources),"questions":len(questions),"systems":list(SYSTEMS),"embedding_measurements":accounting,
        "prefix_full":dict(Counter(c["outcome"] for c in checks)),"checks":checks,"system_differences":changes,
        "shared_versioned_read_views":{"cases":len(shared),"different":sum(len(group)!=1 for group in shared.values())},
        "files":{name:file_hash(output/name) for name in ("predictions.jsonl","writes.jsonl")}}
    save_json(output/"manifest.json",summary)
    return summary


def score_comparison(run, inputs, draft):
    """Read sealed predictions first, then labels in a separate scoring invocation."""
    from .scorer import score_suite

    run,inputs,draft = map(Path,(run,inputs,draft))
    if (run/"scores.json").exists() or (run/"comparison.md").exists():
        raise FileExistsError("comparison_score_artifacts_already_exist")
    manifest = json.loads((run/"manifest.json").read_text(encoding="utf-8"))
    sealed = manifest.get("files", {})
    if (manifest.get("protocol") != PROTOCOL or set(sealed) != {"predictions.jsonl", "writes.jsonl"}
            or any(file_hash(run/name) != sha for name, sha in sealed.items())):
        raise ValueError("comparison_prediction_digest_mismatch")
    for name in ("sources.jsonl","queries.jsonl"):
        if file_hash(inputs/name)!=manifest["configuration"]["input_sha256"][name]:
            raise ValueError("comparison_input_digest_mismatch")
    predictions = [r for r in read_jsonl(run/"predictions.jsonl") if r["mode"]=="full"]
    predictions = [dict(row, execution="ERROR") if row.get("upstream_errors") else row for row in predictions]
    queries = {q["query_id"]:q for q in read_jsonl(inputs/"queries.jsonl")}
    sources = read_jsonl(inputs/"sources.jsonl")
    refs = []
    for raw in read_jsonl(draft):
        q = queries[raw["query_id"]]
        allowed = [s["source_id"] for s in sources if s["session_id"]==q["session_id"]
                   and datetime.fromisoformat(s["known_at"])<=datetime.fromisoformat(q["known_as_of"])]
        refs.append({"case_id":raw["query_id"],"expected_status":raw["expected_outcome"],
            "evidence_reference_scope":"partial",
            "sufficient_source_groups":raw["proposed_sufficient_source_sets"],"visible_source_ids":allowed,
            "time_mode":"bitemporal" if q["structured_request"]["valid_on"] and q["known_as_of"] else
                         "strict_history" if q["structured_request"]["valid_on"] else "current"})
    if len(refs)!=len(queries) or {r["case_id"] for r in refs}!=set(queries):
        raise ValueError("draft_does_not_cover_query_manifest")
    offline = (manifest.get("layer") == "offline_fixture_comparison" and manifest.get("live") == "NOT_RUN"
               and manifest["configuration"].get("semantic") == "LayeredSemanticFixture" and manifest.get("paid_calls") == 0)
    audit = {"calls": []} if offline else None
    scores = {name:score_suite(refs,[r for r in predictions if r["system"]==name],system=name,audit=audit)
              for name in SYSTEMS}
    report = {"protocol":PROTOCOL, "label_status":"draft_not_approved","live":"NOT_RUN","draft_sha256":file_hash(draft),
              "missing_annotations":["independently adjudicated answer claims","expected adopted storage histories",
                                     "semantic path sufficiency"],"scores":scores}
    save_json(run/"scores.json",report)
    (run/"comparison.md").write_text(summary_markdown(manifest,report),encoding="utf-8",newline="\n")
    return report


def summary_markdown(manifest, report):
    lines = ["# 四方案离线对照", "",
        f"{manifest['sessions']} 个会话，{manifest['sources']} 条消息，{manifest['questions']} 个查询。"
        f"前缀与全量在同一获知截止的比较结果为 `{manifest['prefix_full']}`。真实模型和 Graphiti 的执行状态均为 `NOT_RUN`。",
        "", "| 方案 | supported / unknown | partial / 待澄清 | 执行错误 / 未执行 | 状态相符 | 命中草案所列来源组 | 草案确定失败 / 待评分 | 本机 ask p50 / p95（ms） |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |"]
    for system, score in report["scores"].items():
        statuses, execution, metrics = score["status_counts"], score["execution_counts"], score["metrics"]
        agree, listed = metrics["status_agreement"], metrics["listed_group.match"]
        resources = score["resources"]
        latency = tuple(resources.get("case_latency_" + p + "_ms") for p in ("p50", "p95"))
        formatted = " / ".join(f"{v:.2f}" if v is not None else "未知" for v in latency)
        lines.append(f"| {system} | {statuses.get('supported',0)} / {statuses.get('unknown',0)}"
                     f" | {statuses.get('partial',0)} / {statuses.get('needs_clarification',0)}"
                     f" | {execution['ERROR']} / {execution['NOT_RUN']} | {agree['numerator']}/{agree['denominator']}"
                     f" | {listed['numerator']}/{listed['denominator']}"
                     f" | {score['outcome_counts']['FAIL']} / {score['unscored_completed']} | {formatted} |")
    lines.extend(["", "技术执行、语义状态与草案诊断按独立分母计数。完整维度、逐项缺标原因与调用量见 scores.json。"
        "没有人工回答断言和状态历史的评价项保留未评分。计价缺失，货币成本未知。", ""])
    return "\n".join(lines)
