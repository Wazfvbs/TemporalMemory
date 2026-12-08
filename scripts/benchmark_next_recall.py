"""Measure public remember/ask operations with isolated, generated input and no network."""

import argparse
import json
import math
import shutil
import statistics
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from temporal_memory_next.application.contracts import QueryRequest
from temporal_memory_next.bootstrap import build_backend
from temporal_memory_next.memory.models import MemoryContent, MemoryProposal, SourceMessage, SourceQuote
from temporal_memory_next.retrieval.contracts import CandidateSet, Coverage, QueryNeed
from temporal_memory_next.retrieval.search import MemoryRetriever
from temporal_memory_next.semantic.contracts import MemoryProposalBatch
from temporal_memory_next.semantic.mock import MockSemanticAdapter


START = datetime(2026, 1, 1, tzinfo=timezone.utc)
SESSION = "scale"
SIZES = {"list": (49, 50, 51, 120), "interference": (0, 100, 1000),
         "sources": (1, 5, 20), "values": (3, 10, 30), "branches": (2, 10, 50)}


class StructuredInput(MockSemanticAdapter):
    """Tab-separated statements and questions; exact binding uses the existing offline adapter."""

    def __init__(self):
        self.compare_inputs = []

    def extract(self, source):
        subject, relation, value, project = source.text.split("\t")
        context = (("project", project),) if project else ()
        content = MemoryContent(subject=subject, relation=relation, object=value, context=context)
        quote = SourceQuote(source_id=source.source_id, start=0, end=len(source.text), text=source.text)
        return MemoryProposalBatch(proposals=(MemoryProposal(proposal_id=source.source_id + ":0",
            session_id=source.session_id, source_id=source.source_id, raw_text=source.text,
            evidence=quote, content=content),))

    def interpret(self, question, *, reference_at):
        kind, subject, relation, obj, project = question.split("\t")
        return QueryNeed(subject=subject, relation=relation or None, object=obj or None,
                         context=(("project", project),) if project else (),
                         wants_list=kind == "list", wants_association=kind == "graph")

    def compare(self, proposal, candidates):
        self.compare_inputs.append(len(candidates))
        return super().compare(proposal, candidates)


class FullEnumeration(MemoryRetriever):
    """Reference workload exposing every visible write candidate, as before bounded recall."""

    def find_for_write(self, proposal, records):
        return CandidateSet(candidates=records, coverage=Coverage(visible_count=len(records),
            matched_count=len(records), returned_count=len(records), enumeration_complete=True,
            reason="benchmark_full_visible_scope"))

    def recall(self, need, records):
        return self.find_for_write(None, records)


class Capture:
    def __init__(self, retriever):
        self.retriever = retriever
        self.rows = {}

    def find_for_write(self, proposal, records):
        result = self.retriever.find_for_write(proposal, records)
        self.rows["write"] = result.coverage.model_dump()
        return result

    def recall(self, need, records):
        result = self.retriever.recall(need, records)
        self.rows["query"] = result.coverage.model_dump()
        return result


def scenario(family, size):
    target = ("研究员", "使用", "工具", "")
    probe = ("研究员", "使用", "另一个工具", "")
    question = ("list", "研究员", "使用", "", "")
    if family in ("list", "values"):
        rows = [("研究员", "使用", f"工具-{i:04}", "") for i in range(size)]
    elif family == "sources":
        rows = [target] * size
    elif family == "interference":
        rows = [target]
        for i in range(size):
            rows.append(("研究员", "使用", f"样本-{i}", f"别的项目-{i}") if i % 2
                        else (f"成员-{i}", "负责", f"事项-{i}", ""))
        question = ("point", "研究员", "使用", "工具", "")
    else:
        rows = [("研究员", "参与", "小组", "")]
        rows.extend(("小组", "使用", f"工具-{i:04}", "") for i in range(size))
        question = ("graph", "研究员", "", f"工具-{size - 1:04}", "")
        probe = ("小组", "使用", "另一种工具", "")
    return rows, probe, "\t".join(question)


def source(index, row):
    at = START + timedelta(minutes=index)
    return SourceMessage(session_id=SESSION, source_id=f"s-{index}", text="\t".join(row),
                         message_at=at, known_at=at)


def prepare(path, rows):
    writer = build_backend(path, semantic=StructuredInput(), retriever=FullEnumeration())["write"]
    for index, row in enumerate(rows):
        result = writer.remember(source(index, row))
        if result.status != "completed":
            raise ValueError(f"seed {index}: {result.status} {result.warnings}")


def run_sample(path, seed, strategy, rows, probe, question):
    from temporal_memory_next.adapters.embedding import DeterministicEmbeddingAdapter

    shutil.copyfile(seed, path)
    semantic = StructuredInput()
    if strategy == "full":
        retriever = FullEnumeration()
    else:
        embedding = DeterministicEmbeddingAdapter() if strategy == "hybrid" else None
        retriever = MemoryRetriever(candidate_limit=50, write_limit=50, embedding=embedding)
    capture = Capture(retriever)
    app = build_backend(path, semantic=semantic, retriever=capture)
    at = START + timedelta(minutes=len(rows))
    start = time.perf_counter()
    answer = app["query"].ask(QueryRequest(session_id=SESSION, question=question, reference_at=at, known_as_of=at))
    query_ms = (time.perf_counter() - start) * 1000
    start = time.perf_counter()
    written = app["write"].remember(source(len(rows) + 1, probe))
    write_ms = (time.perf_counter() - start) * 1000
    return {"write_ms": round(write_ms, 3), "query_ms": round(query_ms, 3), **capture.rows,
            "compare_input_sizes": semantic.compare_inputs, "write_status": written.status,
            "query_status": answer.status, "facts": len(answer.evidence.records),
            "source_dependencies": answer.evidence.usage.provenance_source_count,
            "paths": [len(p.edge_ids) for p in answer.evidence.paths], "gaps": list(answer.evidence.gaps)}


def percentile95(values):
    return sorted(values)[math.ceil(len(values) * 0.95) - 1]


def validate(family, size, strategy, row):
    for name in ("write", "query"):
        counts = row[name]
        if counts["returned_count"] > counts["visible_count"] or (
                counts["enumeration_complete"] and counts["truncated"]):
            raise ValueError(f"inconsistent {name} coverage: {counts}")
    if strategy != "full" and max([row["write"]["returned_count"], *row["compare_input_sizes"]]) > 50:
        raise ValueError("write candidate limit exceeded")
    if family in ("list", "values") and (row["facts"] != size or row["query"]["truncated"]):
        raise ValueError("incomplete exhaustive list")
    if family == "sources" and row["source_dependencies"] != size:
        raise ValueError("repeat sources missing")
    if family == "interference" and row["facts"] != 1:
        raise ValueError("target displaced by another project or irrelevant material")
    if family == "branches" and row["paths"] != [2]:
        if (row["paths"] or not row["query"]["truncated"] or row["query_status"] not in ("unknown", "partial")
                or "candidate_scope_truncated" not in row["gaps"]):
            raise ValueError("missing two-hop path without a declared coverage gap")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path, help="New output JSON path")
    parser.add_argument("--samples", default=7, type=int)
    parser.add_argument("--family", action="append", choices=SIZES, help="Limit a diagnostic to this family")
    args = parser.parse_args()
    if args.samples < 1 or args.output.exists():
        parser.error("provide a positive sample count and a fresh output path")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    report = {"state": "running", "clock": START.isoformat(), "semantic": "generated_structured_input", "network_calls": 0,
              "strategies": ["full", "lexical", "hybrid"], "samples_per_cell": args.samples,
              "latency": "public A end-to-end, milliseconds, median and nearest-rank p95; seed/copy excluded",
              "cells": []}
    def save():
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf8", newline="\n")

    save()
    with TemporaryDirectory(prefix="tm-recall-scale-") as temp:
        work = Path(temp)
        for family in args.family or SIZES:
            for size in SIZES[family]:
                rows, probe, question = scenario(family, size)
                seed = work / f"{family}-{size}.db"
                prepare(seed, rows)
                for strategy in report["strategies"]:
                    samples = []
                    for i in range(args.samples):
                        path = work / f"{family}-{size}-{strategy}-{i}.db"
                        data = run_sample(path, seed, strategy, rows, probe, question)
                        validate(family, size, strategy, data)
                        samples.append(data)
                    cell = {"family": family, "size": size, "strategy": strategy, "samples": samples}
                    for name in ("query_ms", "write_ms"):
                        values = [r[name] for r in samples]
                        cell[name] = {"p50": statistics.median(values), "p95": percentile95(values)}
                    report["cells"].append(cell)
                print(f"{family} {size}: {args.samples} x 3", flush=True)
                save()
    report["state"] = "completed"
    save()


if __name__ == "__main__":
    main()
