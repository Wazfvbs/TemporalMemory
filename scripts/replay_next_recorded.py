"""Read local historical model replies, verify provenance, and replay available boundaries offline."""

import argparse
import ast
from collections import Counter
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory

from pydantic import ValidationError

from temporal_memory_next.application.answer import compose_answer
from temporal_memory_next.application.contracts import AnswerResult
from temporal_memory_next.memory.models import ComparisonResult
from temporal_memory_next.retrieval.contracts import QueryBinding
from temporal_memory_next.semantic.contracts import AnswerDraft
from temporal_memory_next.semantic.mock import RecordedResponseAdapter
from temporal_memory_next.semantic.model_io import ExtractionResponse, ModelQuery
from temporal_memory_next.semantic.remote import RemoteSemanticAdapter


ROOT = Path(__file__).resolve().parents[1]
CURRENT = {"extract": ExtractionResponse, "compare": ComparisonResult, "interpret": ModelQuery,
           "bind": QueryBinding, "answer": AnswerDraft}
LEGACY_TASK = {"extraction": "extract", "relations": "compare", "query_interpretation": "interpret",
               "query_binding": "bind", "query_answer": "answer"}
LEGACY_FILES = (
    "experiments/fixtures/assertion_v3/saved_replies_v1.json",
    "experiments/fixtures/workbench/v1/archive.json",
    "experiments/reports/phase5_assertion_live_validation_v1.json",
    "experiments/reports/phase5_layered_live_validation_v1.json",
    "tests/fixtures/query_binding_20261030.json", "tests/fixtures/query_intent_v1_refusals.json",
    "tests/fixtures/query_live_v2_responses.json", "tests/fixtures/query_plan_v3_failures.json",
    "tests/fixtures/query_time_whitespace_20261030.json",
)
# Calls reported in dated Next acceptance records. M3 and M1 comparison replays reuse these calls.
# The batch5 probe and preflight embed are diagnostic probes, outside the five task DTOs.
BATCHES = (
    ("semantic-live-v1-20261124", 30, 0, "S v1 five tasks", "SEMANTIC_TASKS_V1.md"),
    ("semantic-live-v2-20261124", 10, 0, "S v2 ten selected cases", "SEMANTIC_TASKS_V1.md"),
    ("next-boundaries-live-20261105T153508Z", 18, 2, "boundary rerun, includes M3 inputs", "NEXT_BOUNDARY_LIVE_20261105.md"),
    ("m-memory-diagnostic-20261125/live", 2, 0, "M1 two HTTP 503 replies", "MEMORY_IDENTITY_V1.md"),
    ("project-scope-paired-live-20261125/live-v1", 6, 1, "M2 paired original name", "PROJECT_SCOPE_RECALL_V1.md"),
    ("project-alias-a1-live-20261125/live", 3, 0, "M2 v3 alias", "PROJECT_SCOPE_RECALL_V1.md"),
    ("next-batch5-20261105T115351Z", 2, 2, "batch5 original", "NEXT_BATCH5_ACCEPTANCE.md"),
    ("next-batch5-20261105T115351Z/no-thinking", 26, 3, "batch5 four pre-bind tasks", "NEXT_BATCH5_ACCEPTANCE.md"),
    ("next-batch5-20261105T115351Z/minimal-probe", 1, 0, "generation probe", "NEXT_BATCH5_ACCEPTANCE.md"),
)
QWEN = "Qwen/Qwen3.5-35B-A3B"
DOCUMENTED_BATCHES = {spec[0] for spec in BATCHES}
V2_CASES = ("SX01", "SX02", "SX03", "SX06", "SX07", "SX08", "SC02", "SC05", "SI02", "SA03")
TASK_COUNTS = {
    BATCHES[2][0]: {"extract": 9, "compare": 8, "interpret": 1},
    BATCHES[3][0]: {"extract": 2},
    BATCHES[4][0]: {"extract": 1, "compare": 1, "interpret": 2, "bind": 1, "answer": 1},
    BATCHES[5][0]: {"extract": 1, "bind": 1, "answer": 1},
    BATCHES[6][0]: {"extract": 2},
    BATCHES[7][0]: {"extract": 9, "compare": 3, "interpret": 8, "answer": 6},
}


def read(path):
    return json.loads(path.read_bytes())


def digest(data):
    return sha256(data).hexdigest()


def trace_rows(value, pointer=""):
    if isinstance(value, dict):
        trace = value.get("trace")
        raw = value.get("response_text", value.get("response"))
        if isinstance(raw, str) and raw and isinstance(trace, dict) and trace.get("response_sha256"):
            yield pointer, value, raw, trace
        for key, child in value.items():
            yield from trace_rows(child, pointer + "/" + key.replace("~", "~0").replace("/", "~1"))
    elif isinstance(value, list):
        for i, child in enumerate(value):
            yield from trace_rows(child, f"{pointer}/{i}")


def validate(model, raw):
    try:
        model.model_validate_json(raw)
    except ValidationError as exc:
        return {"outcome": "REJECTED", "issues": sorted({item["type"] for item in exc.errors()})}
    return {"outcome": "ACCEPTED"}


def legacy_replay():
    # The offline migration tool can inspect frozen DTOs. No old import enters the Next package.
    from temporal_memory.extraction.assertions import AssertionExtractionOutput
    from temporal_memory.extraction.layered import WireOutput
    from temporal_memory.memory.retention import RetentionOutput
    from temporal_memory.query.contracts import AnswerOutput, QueryBinding as OldBinding, QueryIntent, complete_output

    models = {"extraction": AssertionExtractionOutput, "relations": RetentionOutput,
              "query_answer": complete_output(AnswerOutput), "query_binding": complete_output(OldBinding),
              "query_interpretation": complete_output(QueryIntent)}
    captured, source_hashes = {}, {}
    for filename in LEGACY_FILES:
        data = (ROOT / filename).read_bytes()
        source_hashes[filename] = digest(data)
        for pointer, item, raw, trace in trace_rows(json.loads(data)):
            body_hash = digest(raw.encode())
            if trace["response_sha256"] != body_hash or trace["model"]["is_mock"] is not False:
                raise ValueError(f"recorded_reply_provenance_mismatch:{filename}#{pointer}")
            task = trace["task"]
            identity = (item.get("attempt_id") or item.get("run_id"), task, trace.get("attempt"), body_hash)
            if identity not in captured:
                old = WireOutput if trace["prompt_version"] == "extraction-zh-v5-layered" else models[task]
                current = validate(CURRENT[LEGACY_TASK[task]], raw)
                captured[identity] = {
                    "producer_identity": identity[0], "task": task, "prompt": trace["prompt_version"],
                    "model": trace["model"]["model_id"], "attempt": identity[2], "sha256": body_hash,
                    "historical_trace_status": trace["status"], "content_kind": "original_assistant_text",
                    "historical_package_schema": validate(old, raw), "next_schema": current,
                    "applicability": "INCOMPATIBLE_PROTOCOL" if current["outcome"] == "REJECTED" else "PARTIAL",
                    "locations": [],
                }
            captured[identity]["locations"].append(filename + "#" + pointer)
    rows = list(captured.values())
    return {"source_sha256": source_hashes, "attempts": rows,
            "embedded_occurrences": sum(len(r["locations"]) for r in rows), "attempt_identities": len(rows),
            "distinct_body_hashes": len({r["sha256"] for r in rows}),
            "historical_schema": dict(Counter(r["historical_package_schema"]["outcome"] for r in rows)),
            "next_schema": dict(Counter(r["next_schema"]["outcome"] for r in rows))}


def replay_embedded_answer():
    filename = "tests/test_next_archived_evidence.py"
    tree = ast.parse((ROOT / filename).read_text(encoding="utf-8"))
    stored = next(ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
                  and any(isinstance(target, ast.Name) and target.id == "ARCHIVED_ANSWER" for target in node.targets))
    archived = AnswerResult.model_validate_json(json.dumps(stored))
    recorded = RecordedResponseAdapter({("answer", archived.question): archived.answer_draft})
    result = compose_answer(archived.question, archived.evidence, recorded)
    fields = ("text", "status", "answer_mode", "memory_citations", "version_citations", "source_citations")
    return {"source": filename + "#ARCHIVED_ANSWER", "archive_origin": "project-alias-a1-live-20261125/live/operations.json",
            "content_kind": "normalized_application_excerpt", "evidence": archived.evidence.evidence_protocol,
            "replayed": "A.compose_answer with recorded draft and stored evidence",
            "matches_stored": {k: getattr(result, k) == getattr(archived, k) for k in fields},
            "original_provider_envelope_available_in_excerpt": False}


def replay_envelope(task, response, request):
    """Try current DTOs on original assistant bytes, then use recorded task inputs when available."""
    if task not in CURRENT:
        return {"outcome": "INCOMPATIBLE_PROTOCOL", "stage": "unrecognized_task"}
    try:
        envelope = json.loads(response)
        choice = envelope["choices"][0]
        if choice.get("finish_reason") != "stop":
            return {"outcome": "RECORDED_INCOMPLETE", "finish_reason": choice.get("finish_reason")}
        raw = choice["message"]["content"]
        value = CURRENT[task].model_validate_json(raw)
        if request is None:
            return {"outcome": "SCHEMA_ONLY", "stage": "missing_original_request"}
        inputs = json.loads(request["messages"][-1]["content"])
        if task == "extract":
            source = inputs["text"]
            clock = datetime.fromisoformat(inputs["message_at"])
            for assertion in value.assertions:
                if assertion.quote not in source:
                    return {"outcome": "REJECTED", "stage": "extraction_quote_not_in_source"}
                assertion.content.to_content(quote=assertion.quote, reference_at=clock)
        elif task == "interpret":
            value.to_need(reference_at=datetime.fromisoformat(inputs["reference_at"]), question=inputs["question"])
        elif task == "bind":
            allowed = {item["version_id"] for item in inputs["candidates"]}
            chosen = {*value.direct_version_ids, *(v for path in value.paths for v in path.version_ids)}
            if not chosen <= allowed:
                return {"outcome": "REJECTED", "stage": "binding_outside_candidates"}
        else:
            return {"outcome": "SCHEMA_ONLY", "stage": "no_application_use_case_input"}
    except ValidationError as exc:
        return {"outcome": "REJECTED", "stage": "current_dto_or_normalization",
                "issues": sorted({item["type"] for item in exc.errors()})}
    except (ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
        return {"outcome": "INCOMPATIBLE_PROTOCOL", "stage": type(exc).__name__}
    return {"outcome": "ACCEPTED", "stage": "recorded_task_inputs"}


def replay_semantic_case(task, content, request, archived):
    """Tie a numbered model reply to its original case, never to a reference answer."""
    if __package__:
        from .run_next_semantic_acceptance import invoke
    else:
        from run_next_semantic_acceptance import invoke

    class OneReply:
        def complete(self, *, task, payload):
            expected = json.loads(request["messages"][-1]["content"])
            actual = json.loads(payload["messages"][-1]["content"])
            if actual != expected:
                raise LookupError("original_input_projection_changed")
            return json.loads(content)

    result = {"case_id": archived["case_id"], "historical_status": archived["status"]}
    try:
        decoded = invoke(RemoteSemanticAdapter(OneReply()), task, archived["input"])
    except LookupError as exc:
        result.update(outcome="INCOMPATIBLE_PROTOCOL", stage=str(exc))
    except (ValueError, TypeError) as exc:
        result.update(outcome="REJECTED", stage=type(exc).__name__)
    else:
        observed = decoded.model_dump(mode="json")
        prior = archived.get("result")
        result.update(outcome="ACCEPTED", matches_archived_normalization=observed == prior,
                      changed_top_level_fields=sorted(k for k in observed.keys() | prior.keys()
                          if observed.get(k) != prior.get(k)) if isinstance(prior, dict) else None)
    return result


def identify_request(request):
    """Identify the task from the saved request independently of the ledger and filename."""
    try:
        message = request["messages"][-1]["content"]
        value = json.loads(message)
    except (TypeError, ValueError, KeyError, IndexError):
        return None
    if not isinstance(value, dict):
        return None
    if "proposal" in value and "candidates" in value:
        return "compare"
    if "question" in value:
        if "candidates" in value:
            return "bind"
        if "context" in value or "evidence" in value:
            return "answer"
        return "interpret"
    if "text" in value or "source" in value:
        return "extract"
    return None


def archived_sequences(name):
    if name in {BATCHES[0][0], BATCHES[1][0]}:
        corpus = read(ROOT / "data/acceptance/semantic-v1/cases.json")["records"]
        cases = [r for r in corpus if name == BATCHES[0][0] or r["case_id"] in V2_CASES]
        return {n: r["task"] for n, r in enumerate(cases, 1)}
    if name == BATCHES[2][0]:
        # The M3 report pins eleven replies. The boundary report pins the final three attempts.
        return {**dict.fromkeys([1, 4, 6, 8, 9, 16, 17], "extract"),
                **dict.fromkeys([2, 3, 5, 7, 10, 11], "compare"), 18: "interpret"}
    if name in {BATCHES[3][0], BATCHES[6][0]}:
        return {1: "extract", 2: "extract"}
    if name == BATCHES[4][0]:
        return dict(enumerate(("interpret", "extract", "compare", "interpret", "bind", "answer"), 1))
    if name == BATCHES[5][0]:
        return {1: "extract", 2: "bind", 3: "answer"}
    return {}


def read_request(path, problems):
    if not path.is_file():
        problems.append("missing_request")
        return None, None
    raw = path.read_bytes()
    try:
        parsed = json.loads(raw)
        if not isinstance(parsed, dict):
            raise ValueError
    except (ValueError, UnicodeError):
        problems.append("malformed_request")
        parsed = None
    return digest(raw), parsed


def check_archived_hash(line, row, field, problems):
    if field not in line:
        return "NO_ARCHIVED_HASH"
    if line[field] is None and row.get(field) is None:
        return "NO_ARCHIVED_HASH"
    if row.get(field) and row[field] == line[field]:
        return "MATCH"
    problems.append(field + "_mismatch")
    return "MISMATCH"


def load_case_archives(base, root, issues):
    """The S runner writes each final case twice, with verbatim copies of its call metadata."""
    paths = [base / "results.json", *sorted((base / "cases").glob("*.json"))]
    by_sequence = {}
    artifacts = []
    for path in paths:
        if not path.is_file():
            continue
        raw = path.read_bytes()
        source = {"file": path.relative_to(root).as_posix(), "file_sha256": digest(raw)}
        artifacts.append(source)
        try:
            data = json.loads(raw)
            aggregate = path == base / "results.json"
            if (aggregate and not isinstance(data, list)) or (not aggregate and not isinstance(data, dict)):
                raise ValueError
            for index, case in enumerate(data if aggregate else [data]):
                if (not isinstance(case, dict) or not isinstance(case.get("case_id"), str)
                    or not isinstance(case.get("task"), str) or not isinstance(case.get("input"), dict)
                    or not isinstance(case.get("status"), str) or not isinstance(case.get("call_sequences"), list)
                    or (not aggregate and case["case_id"] != path.stem)):
                    raise ValueError
                pointer = f"/{index}" if aggregate else ""
                copied = case.get("calls", [])
                if not isinstance(copied, list) or not all(isinstance(row, dict) for row in copied):
                    raise ValueError
                sequences = case["call_sequences"]
                if (any(type(n) is not int or n < 1 for n in sequences) or len(sequences) != len(set(sequences))
                    or any(row.get("sequence") not in sequences for row in copied)):
                    raise ValueError
                for n in sequences:
                    entries = [(i, row) for i, row in enumerate(copied) if row.get("sequence") == n]
                    if len(entries) > 1:
                        raise ValueError
                    record = {"source": {**source, "pointer": pointer}, "case": case}
                    if entries:
                        i, row = entries[0]
                        record.update(call=row, call_source={**source, "pointer": f"{pointer}/calls/{i}"})
                    by_sequence.setdefault(n, []).append(record)
        except (ValueError, TypeError):
            issues.append("malformed_case_artifact:" + source["file"])
    return by_sequence, artifacts


def collect_ledger_rows(journals, case_rows, issues):
    """Use a copied metadata row only for a sequence missing from every native journal."""
    records = []
    present = set()
    for journal in journals:
        contents = journal.read_bytes()
        journal_hash = digest(contents)
        for line_index, raw in enumerate(contents.splitlines(), 1):
            if not raw.strip():
                continue
            try:
                row = json.loads(raw)
                if not isinstance(row, dict) or type(row.get("sequence")) is not int:
                    raise ValueError
                present.add(row["sequence"])
                records.append((journal, journal_hash, line_index, row))
            except ValueError:
                issues.append("invalid_archived_call_identity")
    for n, copies in sorted(case_rows.items()):
        values = [rec["call"] for rec in copies if "call" in rec]
        if n not in present and values and all(v == values[0] for v in values):
            records.append((None, None, None, values[0]))
    return records


def probe_content(envelope):
    try:
        choice = envelope["choices"][0]
        payload = json.loads(choice["message"]["content"])
        return (choice["message"].get("role", "assistant") == "assistant"
                and choice["finish_reason"] == "stop" and isinstance(payload, dict)
                and set(payload) == {"ok"} and payload["ok"] is True)
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        return False


def probe_envelopes(value, pointer=""):
    """Only examine response data. A prompt example or a decoded {ok:true} is insufficient."""
    if isinstance(value, str):
        if not value.lstrip().startswith(("{", "[")):
            return
        try:
            value = json.loads(value)
        except ValueError:
            return
    if isinstance(value, dict) and isinstance(value.get("choices"), list):
        canonical = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
        yield {"pointer": pointer, "model": value.get("model"), "provider_id_present": bool(value.get("id")),
               "call_identity": "UNVERIFIED_WITHOUT_CORROBORATING_CALL_RECORD",
               "canonical_envelope_sha256": digest(canonical),
               "outcome": "PROBE_CONTENT_MATCH" if value.get("model") == QWEN and probe_content(value)
                          else "UNCONFIRMED_PROVIDER_RESPONSE"}
    elif isinstance(value, dict):
        for key, child in value.items():
            if re.search(r"request|prompt|example|reference|schema|messages|fixture|expected|input|gold|label|demo",
                         key, re.I):
                continue
            escaped = key.replace("~", "~0").replace("/", "~1")
            yield from probe_envelopes(child, pointer + "/" + escaped)
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from probe_envelopes(item, pointer + f"/{index}")


def probe_attachments(base, root):
    """The historical report names a sibling service-probe.json and a directory of unspecified layout."""
    primary = base.parent / "service-probe.json"
    files = [primary, *sorted(base.rglob("*.json")), *sorted(base.rglob("*.response.txt"))]
    artifacts = []
    for path in files:
        if (not path.is_file() or path.name.endswith(".request.json")
            or any(re.search(r"(^|[-_.])(gold|reference|expected|example|fixture|request|prompt)([-_.]|$)", part, re.I)
                   for part in path.relative_to(base.parent).parts)):
            continue
        raw = path.read_bytes()
        item = {"file": path.relative_to(root).as_posix(), "file_sha256": digest(raw)}
        try:
            data = json.loads(raw)
        except ValueError:
            item["kind"] = "UNRECOGNIZED_FORMAT"
        else:
            envelopes = list(probe_envelopes(data))
            item.update(kind="PROVIDER_ENVELOPE_PRESENT" if envelopes else "NO_PROVIDER_ENVELOPE",
                        envelopes=envelopes)
        artifacts.append(item)
    return artifacts


def inspect_batch(root, spec):
    name, reported, timeouts, purpose, source = spec
    base = root / name
    # The original batch5 and its two sub-runs must not count each other's files.
    search = base / "calls" if name.endswith("20261105T115351Z") else base
    found = []
    journals = sorted(search.rglob("calls.jsonl")) if search.is_dir() else []
    bodies = set(search.rglob("*.response.txt")) if search.is_dir() else set()
    seen = set()
    requests = set(search.rglob("*.request.json")) if search.is_dir() else set()
    indexed_requests = set()
    issues = []
    expected = archived_sequences(name)
    sequence_counts = Counter()
    case_rows, case_artifacts = load_case_archives(base, root, issues) if name.startswith("semantic-live-") else ({}, [])
    cases = {}
    case_conflicts = []
    for n, copies in case_rows.items():
        reference = copies[0]["case"]
        keys = ("case_id", "task", "status", "input", "result", "call_sequences")
        differing = [k for k in keys if any(rec["case"].get(k) != reference.get(k) for rec in copies)]
        if (len({row["source"]["file"] for row in copies}) != len(copies)
            or differing):
            issues.append(f"case_copy_conflict:{n}")
            case_conflicts.append({"sequence": n, "kind": "case_projection", "different_fields": differing,
                                   "sources": [rec["source"] for rec in copies]})
        else:
            cases[n] = reference
        copied = [rec["call"] for rec in copies if "call" in rec]
        if copied and any(row != copied[0] for row in copied):
            issues.append(f"copied_call_metadata_conflict:{n}")
            case_conflicts.append({"sequence": n, "kind": "call_metadata",
                                   "sources": [rec["call_source"] for rec in copies if "call" in rec]})
    ledgers = collect_ledger_rows(journals, case_rows, issues)
    for journal, journal_hash, line_index, line in ledgers:
        try:
            n, task = line["sequence"], line["task"]
            if type(n) is not int or n < 1 or not isinstance(task, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", task):
                raise ValueError
        except (ValueError, TypeError, KeyError):
            issues.append("invalid_archived_call_identity")
            continue
        sequence_counts[n] += 1
        problems = []
        stem = (journal.parent if journal else base / "calls") / f"{n:03d}-{task}"
        path = stem.with_suffix(".response.txt")
        seen.add(path)
        request = stem.with_suffix(".request.json")
        indexed_requests.add(request)
        request_hash, inputs = read_request(request, problems)
        row = {"sequence": n, "task": task, "ledger": journal.relative_to(root).as_posix() if journal else None,
               "ledger_sha256": journal_hash, "ledger_line": line_index,
               "metadata_origin": "NATIVE_LEDGER" if journal else "CASE_CALL_COPY",
               "http_status": line.get("http_status"), "historical_status": line.get("status"),
               "error_type": line.get("error_type"), "model": line.get("model"),
               "request_sha256": request_hash}
        if n in case_rows:
            row["case_sources"] = [r["source"] for r in case_rows[n]]
            row["call_copy_sources"] = [r["call_source"] for r in case_rows[n] if "call" in r]
            mismatched = [r["call_source"] for r in case_rows[n] if "call" in r and r["call"] != line]
            if journal and mismatched:
                problems.append("native_ledger_conflicts_with_case_call_copy")
                row["conflicting_call_copy_sources"] = mismatched
        if journal is None:
            issues.append(f"native_ledger_entry_missing_case_copy_available:{n}")
        if row["model"] != QWEN or (inputs is not None and inputs.get("model") != QWEN):
            problems.append("model_mismatch")
        if line.get("served_model") not in (None, QWEN):
            problems.append("served_model_mismatch")
        if n in expected and expected[n] != task:
            problems.append("sequence_task_mismatch")
        if n in cases and cases[n].get("task") != task:
            problems.append("case_task_mismatch")
        if row["historical_status"] not in {"ok", "error"}:
            problems.append("unknown_historical_transport_status")
        if name in DOCUMENTED_BATCHES:
            # Historical transport success includes later semantic conversion failures.
            if name == BATCHES[3][0]:
                if row["http_status"] != 503 or row["historical_status"] != "error":
                    problems.append("reported_503_mismatch")
            elif row["historical_status"] != "ok" and line.get("error_type") != "ReadTimeout":
                problems.append("reported_transport_status_mismatch")
        if inputs is not None:
            if name == BATCHES[8][0]:
                # The diagnostic did not use a semantic DTO. Its documented controls identify it.
                if inputs.get("max_tokens") != 128 or inputs.get("enable_thinking") is not False:
                    problems.append("probe_request_mismatch")
            elif identify_request(inputs) != task:
                problems.append("request_task_unverified")
        if path.is_file():
            content = path.read_bytes()
            row.update(response=path.relative_to(root).as_posix(), response_sha256=digest(content))
            try:
                envelope = json.loads(content)
            except (ValueError, UnicodeError):
                envelope = None
            if isinstance(envelope, dict) and envelope.get("model") not in (None, QWEN):
                problems.append("response_model_mismatch")
            if not content:
                problems.append("empty_response_file")
            if type(row["http_status"]) is not int:
                problems.append("response_without_http_status")
            if row["historical_status"] == "ok":
                try:
                    first = envelope["choices"][0]
                    valid_wire = (type(row["http_status"]) is int and 200 <= row["http_status"] < 300
                                  and first["finish_reason"] == "stop"
                                  and isinstance(json.loads(first["message"]["content"]), dict))
                except (ValueError, KeyError, IndexError, TypeError):
                    valid_wire = False
                if not valid_wire:
                    problems.append("original_transport_success_inconsistent_with_body")
            if type(row["http_status"]) is int and row["http_status"] >= 400:
                row["replay"] = {"outcome": "RECORDED_HTTP_ERROR"}
            else:
                row["replay"] = replay_envelope(task, content, inputs)
                if name == BATCHES[8][0]:
                    ok = probe_content(envelope)
                    row["replay"] = {"outcome": "PROBE_REPLAYED" if ok else "PROBE_MISMATCH"}
                    if not ok:
                        problems.append("probe_response_mismatch")
                elif n in cases and inputs and cases[n].get("task") == task:
                    if row["replay"]["outcome"] in {"ACCEPTED", "REJECTED", "SCHEMA_ONLY"}:
                        row["semantic_case"] = replay_semantic_case(
                            task, envelope["choices"][0]["message"]["content"], inputs, cases[n])
        elif line.get("error_type") == "ReadTimeout" and row["http_status"] is None and row["historical_status"] == "error":
            row["replay"] = {"outcome": "RECORDED_TIMEOUT_NO_RESPONSE"}
        else:
            row["replay"] = {"outcome": "MISSING_RESPONSE_FILE"}
            problems.append("missing_response")
        row["archived_hash_checks"] = {k: check_archived_hash(line, row, k, problems)
                                      for k in ("request_sha256", "response_sha256")}
        row["provenance_issues"] = problems
        found.append(row)
    for path in sorted(bodies - seen):
        match = re.fullmatch(r"(\d+)-([A-Za-z0-9_-]+)\.response\.txt", path.name)
        task = match.group(2) if match else "unknown"
        request = path.with_name(path.name.removesuffix(".response.txt") + ".request.json")
        raw = path.read_bytes()
        issues.append("response_without_ledger_entry")
        _, inputs = read_request(request, [])
        found.append({"response": path.relative_to(root).as_posix(), "response_sha256": digest(raw),
                      "ledger": None, "task": task, "replay": replay_envelope(task, raw, inputs)})
    if sequence_counts != Counter(range(1, reported + 1)):
        issues.append("sequence_set_not_exactly_once_1_to_N")
    orphan_requests = requests - indexed_requests
    if orphan_requests:
        issues.append("request_without_ledger_entry")
    probe = name == BATCHES[8][0]
    if len(journals) != 1 and (not probe or journals):
        issues.append("native_transport_ledger_count_mismatch")
    if name in TASK_COUNTS and Counter(r["task"] for r in found) != TASK_COUNTS[name]:
        issues.append("reported_task_counts_mismatch")
    if sum("response" in r for r in found) != reported - timeouts:
        issues.append("reported_body_count_mismatch")
    if sum(r["replay"]["outcome"] == "RECORDED_TIMEOUT_NO_RESPONSE" for r in found) != timeouts:
        issues.append("reported_timeout_count_mismatch")
    attachments = probe_attachments(base, root) if probe else []
    probe_hashes = {item["canonical_envelope_sha256"] for art in attachments for item in art.get("envelopes", [])}
    if len(probe_hashes) > 1:
        issues.append("probe_envelopes_conflict")
    complete = not issues and all(not r.get("provenance_issues") for r in found)
    if complete:
        inventory = "LEDGER_AND_FILES_PRESENT"
    elif journals or bodies or requests or case_artifacts:
        inventory = "PARTIAL"
    elif attachments:
        inventory = "PROBE_ATTACHMENT_ONLY"
    else:
        inventory = "MISSING_ORIGINALS"
    return {"path": name, "purpose": purpose, "source_report": source, "reported_attempts": reported,
            "reported_model": QWEN, "reported_body_count": reported - timeouts,
            "reported_timeouts": timeouts, "calls": found, "available_attempts": len(found),
            "inventory_issues": issues, "case_artifacts": case_artifacts, "case_conflicts": case_conflicts,
            **({"probe_artifacts": attachments, "native_probe_layout": "UNCONFIRMED"} if probe else {}),
            "unindexed_requests": sorted(p.relative_to(root).as_posix() for p in orphan_requests),
            "inventory": inventory}


def recovery_gate(batches):
    if any(row["inventory"] == "MISSING_ORIGINALS" for row in batches):
        return "MISSING_ORIGINALS"
    if any(row["inventory"] != "LEDGER_AND_FILES_PRESENT" for row in batches):
        return "PARTIAL_RECOVERY_REVIEW_REQUIRED"
    return "REVIEW_REQUIRED"


def run(archive_root):
    if __package__:
        from .verify_layered_repairs import run as run_assertions
    else:
        from verify_layered_repairs import run as run_assertions
    with TemporaryDirectory(prefix="tm-recorded-replay-") as temp:
        replay = run_assertions(ROOT, ROOT / LEGACY_FILES[0], None, Path(temp) / "historical")
    legacy = legacy_replay()
    legacy["source_grounded_assertion_replay"] = {k: replay[k] for k in (
        "attempt_status_before", "attempt_status_after", "event_status_before", "event_status_after",
        "assertion_count", "input_protocol", "runtime_protocol")}
    batches = [inspect_batch(archive_root, spec) for spec in BATCHES]
    return {"format": "next-recorded-response-replay-v3", "model_calls": 0, "embedding_calls": 0,
            "formal_research_score": False, "legacy": legacy, "next_application_excerpt": replay_embedded_answer(),
            "next_batches": batches,
            "documented_inputs": {
                "S": {"file": "data/acceptance/semantic-v1/cases.json", "v1_count": 30,
                      "v2_ids": list(V2_CASES),
                      "reported_conversion_failures": ["v1 SX02 quote not in source","v2 SX07 context=null"]},
                "M1": {"offline_fixed_scenarios": "tests/test_next_memory_scenarios.py",
                       "live_planned": {"writes": 6, "queries": 2}, "live_attempted": {"writes": 2, "queries": 0},
                       "not_run": {"writes": 4, "queries": 2}},
                "original_queries": {"file": "data/acceptance/next-live-batch5-v1.json",
                                     "count": 8, "boundary_attempted": 1, "boundary_not_run": 7},
                "NX": {"source": "data/acceptance/next-v0.1-draft", "messages": 64, "queries": 48,
                       "live_result": "NOT_RUN"}},
            "derived_replay_archives": ["semantic-optimization-20261124/live-replay-audit.json",
                "memory-optimization-20261125/archived-compare-replay.json",
                "memory-optimization-20261125/archived-compare-final.json",
                "m3-source-revisions-20261125/final-v1.1.0-archived-replay.json"],
            "scheduled_or_summary_only": ["runs/phase3-live-report.json","runs/phase3-live-report-tuned.json",
                "runs/phase3-live-verified.json","TemporalMemory-Review-v1.html",
                "TemporalMemory-Review-v1.zip","data/TemporalMemory-Eval-v0.1.0.zip"],
            "subsets": {"M3_from_boundary": {"extract": [1, 4, 6, 8, 9], "compare": [2, 3, 5, 7, 10, 11],
                        "operations": ["P-E1","P-E2","P-E3","J-E1","J-E2"]},
                        "M1_from_S": {"compare_responses": 7, "fixed_inputs": 5}},
            "separate_probes": [{"path": "next-diagnostic-20261105T092058Z/live_preflight.json",
                                 "file_present": (archive_root / "next-diagnostic-20261105T092058Z/live_preflight.json").is_file(),
                                 "reported": {"Qwen": "read_timeout", "BGE-M3": "1024 dimensions, 16 tokens"},
                                 "stage": "connectivity_probe", "semantic_case": False}],
            "not_run": ["NX01-NX08 full live acceptance", "nonempty live two-hop plus time/condition controls"],
            "gate": recovery_gate(batches)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive-root", default=ROOT / "runs", type=Path)
    parser.add_argument("--output", type=Path, required=True, help="New JSON path outside historical inputs.")
    args = parser.parse_args()
    if args.output.exists():
        parser.error("choose a fresh output path")
    def deny_network(event, _args):
        if event in {"socket.connect", "socket.getaddrinfo", "socket.sendto"}:
            raise RuntimeError("network_disabled_for_recorded_replay")
    sys.addaudithook(deny_network)
    result = run(args.archive_root)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8", newline="\n") as handle:
        json.dump(result, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    print(json.dumps({"gate": result["gate"], "legacy_identities": result["legacy"]["attempt_identities"],
                      "next_call_records": sum(r["available_attempts"] for r in result["next_batches"]),
                      "new_model_calls": 0}))


if __name__ == "__main__":
    main()
