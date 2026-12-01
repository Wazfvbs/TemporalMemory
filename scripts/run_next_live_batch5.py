"""Opt-in bounded real-provider diagnostic, isolated from all existing databases."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import socket
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import uvicorn
from dotenv import dotenv_values

from temporal_memory_next.adapters.model import HttpModelTransport
from temporal_memory_next.api.routes import create_app
from temporal_memory_next.application.contracts import EvidencePackage, WriteResult
from temporal_memory_next.semantic.remote import RemoteSemanticAdapter


ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "data/acceptance/next-live-batch5-v1.json"


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--execute-live", action="store_true", help="Explicitly permit bounded paid Qwen requests")
    parser.add_argument("--max-requests", type=int, default=40, choices=range(1, 49), metavar="1..48")
    parser.add_argument("--disable-thinking", action="store_true", help="Explicit per-run override; never edits .env")
    args = parser.parse_args()
    if not args.execute_live:
        parser.error("Real requests require --execute-live")
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=True)
    if (out / "memory.sqlite3").exists() or (out / "calls").exists():
        parser.error("Output already contains a run; choose a new directory")
    values = dict(dotenv_values(ROOT / ".env", encoding="utf-8-sig", interpolate=False)) | dict(os.environ)
    def setting(name, default=None):
        return values.get("TEMPORAL_MEMORY_" + name) or default
    base, model = setting("QWEN_BASE_URL"), setting("QWEN_MODEL")
    if not base or not model:
        parser.error("Missing Qwen base URL or model configuration")
    thinking = setting("ENABLE_THINKING")
    transport = HttpModelTransport(
        base_url=base, model=model, api_key=setting("QWEN_API_KEY", ""), audit_dir=out / "calls",
        max_requests=args.max_requests, max_tokens=int(setting("MAX_TOKENS", "1024")),
        timeout=float(setting("QWEN_TIMEOUT_SECONDS", setting("TIMEOUT_SECONDS", "60"))),
        temperature=float(setting("TEMPERATURE", "0")),
        enable_thinking=False if args.disable_thinking else None if thinking is None else thinking.lower() == "true",
    )
    fixture = json.loads(CASES.read_text(encoding="utf-8"))
    save(out / "cases.json", fixture)
    files = [CASES, Path(__file__), *sorted((ROOT / "src/temporal_memory_next").rglob("*.py"))]
    save(out / "frozen-config.json", {
        "protocol": fixture["protocol"], "model": model, "host": urlsplit(base).hostname,
        "max_requests": transport.max_requests, "max_tokens": transport.max_tokens, "timeout": transport.timeout,
        "temperature": transport.temperature, "enable_thinking": transport.enable_thinking,
        "retry_count": 0, "cost": None, "bge_calls": 0,
        "retrieval": "open candidate recall + semantic version binding; no embedding adapter wired",
        "semantic_protocol": RemoteSemanticAdapter.protocol,
        "write_protocol": WriteResult.model_fields["write_protocol"].default,
        "evidence_protocol": EvidencePackage.model_fields["evidence_protocol"].default,
        "hashes": {p.relative_to(ROOT).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in files},
    })
    app = create_app(out / "memory.sqlite3", semantic=RemoteSemanticAdapter(transport))
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, log_level="error"))
    worker = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    worker.start()
    rows, stop_reason, failures, duplicate_checked = [], None, 0, False
    try:
        deadline = time.monotonic() + 10
        while not server.started:
            if not worker.is_alive() or time.monotonic() > deadline:
                raise RuntimeError("local_server_did_not_start")
            time.sleep(0.05)
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=300, trust_env=False) as client:
            save(out / "health.json", client.get("/api/rebuild/health").json())
            for session in sorted({item["session"] for item in fixture["messages"]}):
                client.post("/api/rebuild/sessions", json={"session_id": session}).raise_for_status()
            for kind, cases in (("messages", fixture["messages"]), ("queries", fixture["queries"])):
                for case in cases:
                    if transport.calls >= transport.max_requests:
                        stop_reason = "request_budget_exhausted"
                    row = {"case_id": case["id"], "kind": kind, "calls_before": transport.calls}
                    if stop_reason:
                        row.update(execution="NOT_RUN", reason=stop_reason)
                    else:
                        payload = ({"text": case["text"], "source_id": case["id"],
                                    "message_at": case["message_at"], "known_at": case["known_at"]}
                                   if kind == "messages" else
                                   {"question": case["question"], "reference_at": "2026-11-05T12:00:00+08:00",
                                    "known_as_of": case.get("known_as_of")})
                        route = f"/api/rebuild/sessions/{case['session']}/{kind}"
                        headers = {"Idempotency-Key": case["id"]}
                        started = time.perf_counter()
                        response = client.post(route, json=payload, headers=headers)
                        body = response.json()
                        run = body
                        save(out / f"{case['id']}.json", {"input": payload, "http_status": response.status_code, "run": run})
                        row.update(execution=run.get("run_state", "ERROR"), status=(run.get("result") or {}).get("status"),
                                   http_status=response.status_code, error=run.get("error"),
                                   calls_after=transport.calls, latency_seconds=round(time.perf_counter() - started, 3))
                        if run.get("run_id"):
                            events = run.get("events", [])
                            cursor = events[0]["sequence"] if events else 0
                            sse = client.get(f"/api/rebuild/runs/{run['run_id']}/events", headers={"Last-Event-ID": str(cursor)})
                            (out / f"{case['id']}.sse.txt").write_text(sse.text, encoding="utf-8")
                            received = [int(line[4:]) for line in sse.text.splitlines() if line.startswith("id: ")]
                            row["sse_resume_matches"] = received == [e["sequence"] for e in events if e["sequence"] > cursor]
                        if not duplicate_checked and response.is_success:
                            before = transport.calls
                            repeat = client.post(route, json=payload, headers=headers).json()
                            row["duplicate_same_run_no_call"] = repeat.get("run_id") == run.get("run_id") and transport.calls == before
                            duplicate_checked = True
                        calls = [json.loads(line) for line in (out / "calls/calls.jsonl").read_text(encoding="utf-8").splitlines()]
                        last = calls[-1] if calls else {}
                        failures = failures + 1 if last.get("status") == "error" else 0
                        if failures >= 2:
                            stop_reason = "two_consecutive_transport_failures"
                    rows.append(row)
                    save(out / "results.json", rows)
                    print(json.dumps(row, ensure_ascii=False), flush=True)
            for session in sorted({item["session"] for item in fixture["messages"]}):
                for view in ("memories", "graph"):
                    response = client.get(f"/api/rebuild/sessions/{session}/{view}")
                    save(out / f"{session}-{view}.json", {"http_status": response.status_code, "body": response.json()})
    finally:
        server.should_exit = True
        worker.join(timeout=10)
        sock.close()
        save(out / "results.json", rows)
        save(out / "execution.json", {"qwen_calls": transport.calls, "bge_calls": 0,
                                      "stop_reason": stop_reason, "server_stopped": not worker.is_alive()})


if __name__ == "__main__":
    main()
