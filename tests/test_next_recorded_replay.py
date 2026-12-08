"""Offline provenance checks. Synthetic envelopes below exercise only the recovery reader."""

from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

from scripts.replay_next_recorded import (
    BATCHES, QWEN, inspect_batch, legacy_replay, recovery_gate, replay_embedded_answer, replay_envelope,
)


def encoded(value):
    return json.dumps(value, ensure_ascii=False).encode()


def envelope(value):
    return encoded({"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(value)}}]})


def test_frozen_legacy_hashes_and_call_identities_are_not_counts_of_locations():
    replay = legacy_replay()
    assert len(replay["source_sha256"]) == 9
    assert (replay["embedded_occurrences"], replay["attempt_identities"], replay["distinct_body_hashes"]) == (114,69,63)
    assert replay["next_schema"] == {"REJECTED": 69}
    assert replay["historical_schema"] == {"ACCEPTED": 52, "REJECTED": 17}
    assert all(row["locations"] and row["historical_trace_status"] for row in replay["attempts"])
    answer = replay_embedded_answer()
    assert all(answer["matches_stored"].values()) and not answer["original_provider_envelope_available_in_excerpt"]


def test_restore_reader_distinguishes_missing_body_prior_timeout_and_real_http_error(tmp_path):
    spec = ("captured", 4, 1, "synthetic reader test", "test")
    assert inspect_batch(tmp_path, spec)["inventory"] == "MISSING_ORIGINALS"
    calls = tmp_path / spec[0] / "calls"
    calls.mkdir(parents=True)
    ledger = [{"sequence": n, "task": "answer", "status": status, "http_status": http, "error_type": error}
              for n,status,http,error in [(1,"ok",200,None),(2,"error",None,"ReadTimeout"),
                                          (3,"error",503,"ModelResponseError"),(4,"ok",200,None)]]
    (calls / "calls.jsonl").write_bytes(b"\n".join(map(encoded, ledger)))
    response = envelope({"text":"recorded","version_citations":[]})
    (calls / "001-answer.response.txt").write_bytes(response)
    (calls / "003-answer.response.txt").write_bytes(encoded({"error":"unavailable"}))
    for n in range(1,5):
        (calls / f"{n:03}-answer.request.json").write_bytes(encoded({"messages":[{"content":"{}"}]}))
    before = {p.name: sha256(p.read_bytes()).digest() for p in calls.iterdir()}
    replay = inspect_batch(tmp_path, spec)
    assert replay["inventory"] == "PARTIAL"
    assert [r["replay"]["outcome"] for r in replay["calls"]] == [
        "SCHEMA_ONLY","RECORDED_TIMEOUT_NO_RESPONSE","RECORDED_HTTP_ERROR","MISSING_RESPONSE_FILE"]
    assert before == {p.name: sha256(p.read_bytes()).digest() for p in calls.iterdir()}


def test_current_extraction_uses_original_request_quote_and_rejects_mismatched_span():
    body = envelope({"assertions":[{"content":{"subject":"我","relation":"喜欢","object":"茶"},"quote":"我喜欢茶"}]})
    def request(text):
        return {"messages":[{"content":json.dumps({"text":text,"message_at":"2026-01-01T00:00:00Z"})}]}
    assert replay_envelope("extract", body, request("我喜欢茶。"))["outcome"] == "ACCEPTED"
    assert replay_envelope("extract", body, request("原消息没有这句话。"))["stage"] == "extraction_quote_not_in_source"
    assert replay_envelope("extract", body, None)["outcome"] == "SCHEMA_ONLY"


def test_restored_semantic_ledger_uses_exact_recorded_case_inputs_not_reference(tmp_path):
    base = tmp_path / "semantic-live-test"
    calls = base / "calls"
    calls.mkdir(parents=True)
    clock = "2026-01-01T00:00:00+00:00"
    source = {"source_id": "a", "session_id":"b", "message_at":clock, "known_at":clock, "text":"我喜欢茶。"}
    case = {"case_id":"test","task":"extract","input":{"source":source},"call_sequences":[1],
            "status":"OK","result":None,"reference_response":{"broken_reference":True}}
    (base/"results.json").write_bytes(encoded([case]))
    (calls/"calls.jsonl").write_bytes(encoded({"sequence":1,"task":"extract","model":QWEN,"status":"ok",
                                             "http_status":200,"retry_count":0,"usage":None}))
    req = calls/"001-extract.request.json"
    def request(text):
        return encoded({"model":QWEN, "messages":[{"role":"user","content":json.dumps({"text":text,"message_at":clock})}]})
    req.write_bytes(request(source["text"]))
    (calls/"001-extract.response.txt").write_bytes(envelope({"assertions":[]}))
    spec = (base.name,1,0,"fixture","test")
    report = inspect_batch(tmp_path,spec)
    assert report["inventory"] == "LEDGER_AND_FILES_PRESENT"
    row = report["calls"][0]
    assert set(row["archived_hash_checks"].values()) == {"NO_ARCHIVED_HASH"}
    assert row["replay"]["outcome"] == row["semantic_case"]["outcome"] == "ACCEPTED"
    assert row["semantic_case"]["matches_archived_normalization"] is False
    req.write_bytes(request("其他原文"))
    assert inspect_batch(tmp_path,spec)["calls"][0]["semantic_case"]["stage"] == "original_input_projection_changed"
    (calls/"001-extract.response.txt").write_bytes(b"{broken")
    corrupt = inspect_batch(tmp_path,spec)
    assert corrupt["inventory"] == "PARTIAL"
    assert corrupt["calls"][0]["replay"]["outcome"] == "INCOMPATIBLE_PROTOCOL"


def test_native_ledger_requires_unique_sequence_task_and_complete_inventory(tmp_path):
    # Batch5's original transport started at 1, independent of the no-thinking transport.
    spec = BATCHES[6]
    calls = tmp_path / spec[0] / "calls"
    calls.mkdir(parents=True)
    request = encoded({"model":QWEN,"messages":[{"role":"user","content":json.dumps({"text":"记录"})}]})
    ledger = [{"sequence":n,"task":"extract","model":QWEN,"status":"error","error_type":"ReadTimeout"}
              for n in (1, 2)]
    def inspect(rows):
        (calls/"calls.jsonl").write_bytes(b"\n".join(encoded(item) for item in rows))
        return inspect_batch(tmp_path, spec)
    for n in (1,2):
        (calls/f"{n:03d}-extract.request.json").write_bytes(request)
    assert inspect(ledger)["inventory"] == "LEDGER_AND_FILES_PRESENT"
    nested = tmp_path/spec[0]/"no-thinking"/"calls"
    nested.mkdir(parents=True)
    (nested/"calls.jsonl").write_bytes(encoded(ledger[0]))
    assert inspect(ledger)["inventory"] == "LEDGER_AND_FILES_PRESENT"
    for invalid in ([ledger[0], ledger[0]], [ledger[1]], [ledger[0], {**ledger[1], "sequence":3}]):
        result = inspect(invalid)
        assert result["inventory"] == "PARTIAL"
        assert "sequence_set_not_exactly_once_1_to_N" in result["inventory_issues"]
    renamed = calls/"002-compare.request.json"
    renamed.write_bytes(request)
    wrong = inspect([ledger[0],{**ledger[1],"task":"compare"}])
    assert {"sequence_task_mismatch","request_task_unverified"} <= set(wrong["calls"][1]["provenance_issues"])
    (calls/"002-extract.request.json").unlink()
    assert "missing_request" in inspect(ledger)["calls"][1]["provenance_issues"]


def test_native_ledger_checks_model_optional_hash_and_expected_timeout_coverage(tmp_path):
    spec = ("recorded-test", 1, 0, "fixture", "test")
    calls = tmp_path / spec[0]
    calls.mkdir()
    payload = {"model":QWEN,"messages":[{"role":"user","content":json.dumps({"question":"问","context":{}})}]}
    request = calls/"001-answer.request.json"
    response = calls/"001-answer.response.txt"
    request.write_bytes(encoded(payload))
    response.write_bytes(envelope({"text":"答","version_citations":[]}))
    line = {"sequence":1,"task":"answer","model":QWEN,"status":"ok","http_status":200,
            "request_sha256":sha256(request.read_bytes()).hexdigest(),"response_sha256":sha256(response.read_bytes()).hexdigest()}
    def inspect(**overrides):
        (calls/"calls.jsonl").write_bytes(encoded({**line, **overrides}))
        return inspect_batch(tmp_path, spec)
    result = inspect()
    assert result["inventory"] == "LEDGER_AND_FILES_PRESENT"
    assert set(result["calls"][0]["archived_hash_checks"].values()) == {"MATCH"}
    assert inspect(response_sha256="0"*64)["calls"][0]["archived_hash_checks"]["response_sha256"] == "MISMATCH"
    for overrides in ({"model":"different"}, {"served_model":"different"}, {"request_sha256":"f"*64}):
        assert inspect(**overrides)["inventory"] == "PARTIAL"
    request.write_bytes(encoded({**payload,"model":"different"}))
    assert "model_mismatch" in inspect()["calls"][0]["provenance_issues"]
    response.unlink()
    missing = inspect(status="error",http_status=None,error_type="ReadTimeout")
    assert {"reported_body_count_mismatch","reported_timeout_count_mismatch"} <= set(missing["inventory_issues"])


def test_single_case_copy_recovers_exact_semantic_input_and_missing_call_metadata(tmp_path):
    base = tmp_path / "semantic-live-restored"
    calls = base / "calls"
    calls.mkdir(parents=True)
    (base / "cases").mkdir()
    when = "2026-11-24T01:00:00+00:00"
    text = "我使用 Go。"
    source = {"source_id":"original","session_id":"s","text":text,"known_at":when,"message_at":when}
    record = {"sequence":1,"task":"extract","model":QWEN,"status":"ok","http_status":200,"retry_count":0}
    case = {"case_id":"SX01","task":"extract","input":{"source":source},"status":"OK","result":{},
            "call_sequences":[1],"calls":[record],"reference_response":{"irrelevant":"not an observed response"}}
    single = base/"cases"/"SX01.json"
    single.write_bytes(encoded(case))
    req = {"model":QWEN,"messages":[{"role":"user","content":json.dumps({"text":text,"message_at":when})}]}
    (calls/"001-extract.request.json").write_bytes(encoded(req))
    (calls/"001-extract.response.txt").write_bytes(envelope({"assertions":[]}))
    spec = (base.name,1,0,"fixture","test")
    def inspect():
        return inspect_batch(tmp_path,spec)
    local = inspect()
    assert local["inventory"] == "PARTIAL"
    row = local["calls"][0]
    assert row["ledger"] is None and row["metadata_origin"] == "CASE_CALL_COPY"
    assert row["semantic_case"]["outcome"] == "ACCEPTED"
    provenance = row["call_copy_sources"][0]
    assert provenance == {"file":single.relative_to(tmp_path).as_posix(),"pointer":"/calls/0",
                          "file_sha256":sha256(single.read_bytes()).hexdigest()}
    summary = base/"results.json"
    summary.write_bytes(encoded([case]))
    assert len(inspect()["calls"][0]["call_copy_sources"]) == 2
    (calls/"calls.jsonl").write_bytes(encoded(record))
    complete = inspect()
    assert complete["inventory"] == "LEDGER_AND_FILES_PRESENT"
    assert complete["calls"][0]["metadata_origin"] == "NATIVE_LEDGER"
    single.write_bytes(encoded({**case,"result":{"other":True},"calls":[{**record,"http_status":503}]}))
    conflict = inspect()
    assert conflict["inventory"] == "PARTIAL" and "semantic_case" not in conflict["calls"][0]
    assert {"case_copy_conflict:1","copied_call_metadata_conflict:1"} <= set(conflict["inventory_issues"])
    assert "native_ledger_conflicts_with_case_call_copy" in conflict["calls"][0]["provenance_issues"]
    assert len(conflict["calls"][0]["case_sources"]) == 2
    assert conflict["calls"][0]["conflicting_call_copy_sources"][0]["file"].endswith("cases/SX01.json")
    assert conflict["calls"][0]["ledger_sha256"] == sha256((calls/"calls.jsonl").read_bytes()).hexdigest()
    assert {c["kind"] for c in conflict["case_conflicts"]} == {"case_projection", "call_metadata"}
    assert all(len(c["sources"]) == 2 for c in conflict["case_conflicts"])
    single.unlink()
    (calls/"calls.jsonl").unlink()
    restored = inspect()["calls"][0]
    assert restored["metadata_origin"] == "CASE_CALL_COPY" and restored["call_copy_sources"][0]["pointer"] == "/0/calls/0"


def test_minimal_probe_sibling_classifies_summary_and_envelope_without_call_identity(tmp_path):
    spec = BATCHES[8]
    base = tmp_path/spec[0]
    base.mkdir(parents=True)
    primary = base.parent/"service-probe.json"
    body = {"model":QWEN,"choices":[{"finish_reason":"stop","message":{"role":"assistant","content":'{"ok": true}'}}]}
    summary = {"http_status":200, "elapsed_seconds":0.906, "decoded":{"ok":True},
               "request":{"example":body},"gold":body,"expected_response":body}
    primary.write_bytes(encoded(summary))
    def inspect():
        return inspect_batch(tmp_path,spec)
    result = inspect()
    assert result["inventory"] == "PROBE_ATTACHMENT_ONLY"
    assert result["available_attempts"] == 0 and result["native_probe_layout"] == "UNCONFIRMED"
    attachment = result["probe_artifacts"][0]
    assert attachment["kind"] == "NO_PROVIDER_ENVELOPE" and attachment["envelopes"] == []
    assert attachment["file_sha256"] == sha256(primary.read_bytes()).hexdigest()
    (base/"reference.json").write_bytes(encoded(body))
    primary.write_bytes(encoded({**summary,"completion":{"body":json.dumps(body)}}))
    matched = inspect()
    assert len(matched["probe_artifacts"]) == 1
    captured = matched["probe_artifacts"][0]["envelopes"][0]
    assert captured["pointer"] == "/completion/body" and captured["outcome"] == "PROBE_CONTENT_MATCH"
    assert captured["provider_id_present"] is False and captured["call_identity"].startswith("UNVERIFIED")
    assert matched["available_attempts"] == 0 and matched["inventory"] == "PROBE_ATTACHMENT_ONLY"
    full = {"inventory":"LEDGER_AND_FILES_PRESENT"}
    assert recovery_gate([full, matched]) == "PARTIAL_RECOVERY_REVIEW_REQUIRED"
    assert recovery_gate([full, matched, {"inventory":"MISSING_ORIGINALS"}]) == "MISSING_ORIGINALS"
    (base/"response.json").write_bytes(encoded({**body,"id":"different-envelope"}))
    assert "probe_envelopes_conflict" in inspect()["inventory_issues"]
    primary.write_bytes(b"broken")
    assert inspect()["probe_artifacts"][0]["kind"] == "UNRECOGNIZED_FORMAT"


def test_network_disabled_cli_requires_new_evidence_and_keeps_missing_gate(tmp_path):
    script = Path(__file__).resolve().parents[1] / "scripts/replay_next_recorded.py"
    output = tmp_path / "report.json"
    argv = [sys.executable, "-X", "utf8", str(script), "--archive-root", str(tmp_path/"absent"), "--output", str(output)]
    subprocess.run(argv, check=True, capture_output=True)
    first = output.read_bytes()
    data = json.loads(first)
    assert data["gate"] == "MISSING_ORIGINALS" and data["model_calls"] == data["embedding_calls"] == 0
    assert sum(row["reported_attempts"] for row in data["next_batches"]) == 98
    assert all(row["available_attempts"] == 0 for row in data["next_batches"])
    assert subprocess.run(argv, capture_output=True).returncode != 0 and output.read_bytes() == first
