"""Run two isolated public-use-case replays from sources, questions and S fixtures."""

from collections import Counter, defaultdict
from copy import deepcopy
from datetime import date, datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
from time import perf_counter

from temporal_memory_next.application.contracts import BrowseRequest, QueryRequest
from temporal_memory_next.application.events import StageFailure
from temporal_memory_next.bootstrap import build_backend
from temporal_memory_next.memory.models import SourceMessage
from temporal_memory_next.retrieval.search import MemoryRetriever
from .layered_fixtures import LayeredSemanticFixture, read_jsonl


REPLAY_PROTOCOL = "next-layered-replay-v1"
WRITE_CLOCK = datetime(2030, 1, 1, tzinfo=timezone.utc)


def dump(obj):
    return obj.model_dump(mode="json")


def save_json(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def digest(obj):
    return sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


class _CaptureRetrieval:
    def __init__(self):
        self.strategy = MemoryRetriever()
        self.calls = []

    def find_for_write(self, proposal, records):
        result = self.strategy.find_for_write(proposal, records)
        self.calls.append({"proposal_id": proposal.proposal_id, **dump(result)})
        return result

    def recall(self, need, records):
        result = self.strategy.recall(need, records)
        self.calls.append({"need": dump(need), **dump(result)})
        return result


def _source(row):
    return SourceMessage.model_validate_json(json.dumps({k: row[k] for k in SourceMessage.model_fields}))


def _call(use_case, request, row, retrieval):
    retrieval.calls.clear()
    row.update(result=None, error=None, events=[])

    def record(stage, status, artifact_ids, *, step_id, proposal_id=None, error=None):
        row["events"].append({"stage": stage, "status": status, "artifact_ids": list(artifact_ids),
                              "step_id": step_id, "proposal_id": proposal_id, "error": dump(error) if error else None})

    then = perf_counter()
    try:
        row["result"] = dump(use_case(request, on_stage=record))
        row["execution"] = "COMPLETED"
    except StageFailure as exc:
        row["execution"] = "FIXTURE_MISSING" if "fixture_missing:" in exc.error.message else "ERROR"
        row["error"] = dump(exc.error)
        row["result"] = dump(exc.result) if exc.result is not None else None
    row["elapsed_ms"] = round((perf_counter() - then) * 1000, 3)
    row["retrieval"] = list(retrieval.calls)


def _view(app, session, cutoff, valid_on=None):
    view = app.browse(BrowseRequest(session_id=session, known_as_of=cutoff, valid_on=valid_on))
    versions = {r.memory_id: [dump(v) for v in app.versions(session, r.memory_id, known_as_of=cutoff)]
                for r in view.records}
    return dump(view), versions


def _save_line(handle, obj):
    handle.write(json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n")


def _session(mode, backend, retrieval, sources, questions, writes, queries, pairs, write_counts):
    session = sources[0]["session_id"]
    ids = {s["source_id"]: i + 1 for i, s in enumerate(sources)}
    # The prefix database advances to each successive checkpoint, with no future writes.
    questions = sorted(questions, key=lambda q: ids[q["checkpoint_after_source"]])
    written = 0
    failed_writes = []

    def advance(stop):
        nonlocal written
        while written < stop:
            raw = sources[written]
            source = _source(raw)
            row = {"mode": mode, "session_id": session, "source": raw}
            _call(backend["write"].remember, source, row, retrieval)
            row["view_after"], row["versions_after"] = _view(backend["browse"], session, source.known_at)
            if row["execution"] != "COMPLETED":
                failed_writes.append((source.known_at, source.source_id, row["execution"]))
            write_counts[row["execution"], (row["result"] or {}).get("status")] += 1
            _save_line(writes, row)
            written += 1

    for raw in questions:
        stop = ids[raw["checkpoint_after_source"]]
        advance(len(sources) if mode == "full" else stop)
        cutoff = datetime.fromisoformat(raw["known_as_of"])
        request = QueryRequest(session_id=session, question=raw["question"],
                               reference_at=datetime.fromisoformat(raw["reference_at"]), known_as_of=cutoff)
        row = {"mode": mode, "session_id": session, "query_id": raw["query_id"],
               "upstream_write_errors": [{"source_id": sid, "execution": status}
                                         for known, sid, status in failed_writes if known <= cutoff],
               "question": raw, "written_source_count": written}
        _call(backend["query"].ask, request, row, retrieval)
        result = row["result"] or {}
        valid_day = (result.get("query_need") or {}).get("valid_on")
        row["view"], row["versions"] = _view(backend["browse"], session, cutoff,
                                            date.fromisoformat(valid_day) if valid_day else None)
        _save_line(queries, row)
        pairs[raw["query_id"]][mode] = row
    advance(len(sources))


def _canonical(row):
    result = deepcopy(row["result"])
    if result:
        page = result["evidence"].get("page")
        if page:
            page.pop("snapshot_id")  # Per-execution opaque paging identity.
            if page["next_cursor"] is not None:
                page["next_cursor"] = f"page-{page['number'] + 1}"
    return {"outcome": row["execution"], "error": row["error"], "upstream_write_errors": row["upstream_write_errors"], "result": result,
            "retrieval": row["retrieval"], "view": row["view"], "versions": row["versions"]}


def _source_references(tree):
    if isinstance(tree, list):
        for value in tree:
            yield from _source_references(value)
    elif isinstance(tree, dict):
        for key, value in tree.items():
            if key == "source_id":
                yield value
            elif key in ("source_ids", "source_citations"):
                yield from value
            else:
                yield from _source_references(value)


def _compare(one, other, sources):
    a, b = _canonical(one), _canonical(other)
    cutoff = datetime.fromisoformat(one["question"]["known_as_of"])
    allowed = {s["source_id"] for s in sources if s["session_id"] == one["session_id"]
               and datetime.fromisoformat(s["known_at"]) <= cutoff}
    outside = {mode: sorted(set(_source_references(payload)) - allowed)
               for mode, payload in (("prefix", a), ("full", b))}
    differences = [k for k in a if a[k] != b[k]]
    failed = any(row["execution"] != "COMPLETED" or row["upstream_write_errors"] for row in (one, other))
    return {"query_id": one["query_id"], "prefix_sha256": digest(a), "full_sha256": digest(b),
            "outcome": "ERROR" if failed else "FAIL" if differences or any(outside.values()) else "PASS",
            "differences": differences, "outside_visible_sources": outside,
            "prefix_source_count": one["written_source_count"], "full_source_count": other["written_source_count"]}


def run_layered_replay(inputs, fixtures, output):
    """No expected-annotation path or data is accepted by this execution function."""
    inputs, fixtures, output = map(Path, (inputs, fixtures, output))
    output.mkdir(parents=True, exist_ok=False)
    sources, questions = (read_jsonl(inputs / name) for name in ("sources.jsonl", "queries.jsonl"))
    sessions = defaultdict(list)
    for source in sources:
        sessions[source["session_id"]].append(source)
    all_questions = defaultdict(list)
    for q in questions:
        all_questions[q["session_id"]].append(q)
    if (len({s["source_id"] for s in sources}) != len(sources) or
        len({q["query_id"] for q in questions}) != len(questions) or
        not set(all_questions) <= set(sessions)):
        raise ValueError("duplicate_identifiers_or_unknown_session_in_replay_inputs")
    pairs, counts = defaultdict(dict), Counter()
    with (output / "writes.jsonl").open("w", encoding="utf-8", newline="\n") as writes, (
        output / "queries.jsonl").open("w", encoding="utf-8", newline="\n") as queries:
        for mode in ("prefix", "full"):
            retrieval = _CaptureRetrieval()
            semantic = LayeredSemanticFixture.from_directory(fixtures)
            backend = build_backend(output / mode / "memory.sqlite3", semantic=semantic,
                                    retriever=retrieval, write_clock=lambda: WRITE_CLOCK)
            for session, rows in sessions.items():
                _session(mode, backend, retrieval, sorted(rows, key=lambda s: s["sequence"]),
                         all_questions[session], writes, queries, pairs, counts)
    checks = [_compare(pair["prefix"], pair["full"], sources) for pair in pairs.values()]
    files = [inputs / "sources.jsonl", inputs / "queries.jsonl", fixtures / "proposals.jsonl", fixtures / "intents.jsonl"]
    summary = {"protocol": REPLAY_PROTOCOL, "layer": "domain_with_authored_semantic_fixtures",
               "write_clock": WRITE_CLOCK.isoformat(), "paid_calls": 0,
               "sessions": len(sessions), "sources": len(sources), "questions": len(questions),
               "input_sha256": {p.name: sha256(p.read_bytes()).hexdigest() for p in files},
               "write_executions": [{"execution": k[0], "write_status": k[1], "count": v} for k, v in counts.items()],
               "query_executions": dict(Counter(r["execution"] for p in pairs.values() for r in p.values())),
               "answer_statuses": dict(Counter((r["result"] or {}).get("status", "NO_ANSWER")
                                               for p in pairs.values() for r in p.values())),
               "consistency": dict(Counter(c["outcome"] for c in checks)), "checks": checks}
    save_json(output / "comparison.json", summary)
    return summary
