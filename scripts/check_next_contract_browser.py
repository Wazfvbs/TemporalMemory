"""Isolated UI contract checks: static assets + routed fixtures, no backend/model calls.

Run after frontend build with a Python environment containing playwright.
Uses the installed Edge browser; it never starts or stops the user's services.
"""
import argparse
from copy import deepcopy
from datetime import datetime, timezone
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import threading
from urllib.parse import urlparse
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright


ROOT = Path(__file__).resolve().parents[1]
STAMP = "2026-11-23T09:00:00+08:00"
SOURCE = {"source_id": "source-one", "session_id": "workbench-next", "text": "我喜欢 Python",
          "message_at": STAMP, "known_at": STAMP}
CONTENT = {"subject": "我", "relation": "likes", "object": "Python", "object_type": "language",
           "modality": "preference", "polarity": "affirmed", "condition": None, "context": [],
           "target_time": None, "time": {"observed_at": None, "observed_on": None, "valid_from": None,
           "valid_to": None, "expression": None, "uncertainty": "unknown_boundary", "claims": []}}
MEMORY = {"memory_id": "memory-one", "content": CONTENT, "status": "active", "source_ids": ["source-one"],
          "version_ids": ["version-one"], "current_version_id": "version-one", "recorded_at": STAMP}


def event(sequence, stage, status="completed", proposal_id=None):
    return {"event_protocol": "next-events-v2", "run_id": "run-browser", "sequence": sequence,
            "stage": stage, "status": status, "step_id": f"step-{sequence}", "proposal_id": proposal_id,
            "occurred_at": STAMP, "artifact_ids": ["memory-one"] if stage == "commit" else [], "error": None}


def write_result(status="completed"):
    proposal = {"proposal_id": "proposal-two", "content": {**CONTENT, "object": "Go"}}
    return {"write_protocol": "next-write-v3", "status": status, "source_saved": True, "source": SOURCE,
            "changes": [], "commits": [] if status == "needs_clarification" else [
                {"memory_ids": ["memory-one"], "version_ids": ["version-one"], "change_set": {}}],
            "deferred": [{"proposal": proposal, "reason": "请补充 Go 所属的项目范围"}]
                if status in ("partial", "needs_clarification") else [],
            "warnings": [], "pending_proposal_ids": ["proposal-two"] if status == "incomplete" else []}


def query_result():
    return {"question": "我喜欢什么", "text": "你喜欢 Python。", "status": "supported",
            "answer_mode": "model", "answer_error": None, "memory_citations": ["memory-one"],
            "version_citations": ["version-one"], "source_citations": ["source-one"],
            "evidence": {"evidence_protocol": "next-evidence-v5", "read_protocol": "next-read-view-v2",
                "known_as_of": STAMP, "records": [MEMORY], "witnesses": [], "provenance_sources": [SOURCE],
                "status": "supported", "gaps": ["第二条关联的时间边界尚不明确"],
                "coverage": {"visible_count": 1, "returned_count": 1, "truncated": False},
                "qualifications": [{"version_id": "version-one", "memory_id": "memory-one",
                                    "status": "supported", "reason": "普通偏好依据原始陈述"}],
                "paths": [], "path_qualifications": [{"version_ids": ["version-one"],
                                      "status": "unknown", "reason": "路径时间边界未知"}]}}


def run_result(kind="write", state="completed", status="completed"):
    return {"api_protocol": "next-api-v1", "run_protocol": "next-runs-v2", "run_id": "run-browser",
            "session_id": "workbench-next", "kind": kind, "run_state": state,
            "created_at": STAMP, "updated_at": STAMP, "error": None,
            "result": write_result(status) if kind == "write" else query_result(),
            "events": [event(1, "source" if kind == "write" else "interpret"),
                       event(2, "commit" if kind == "write" else "graph_paths", proposal_id="proposal-one"),
                       event(3, "run")]}


class FixtureAPI:
    def __init__(self, scenario="normal"):
        self.scenario = scenario
        self.posts, self.executions, self.reads, self.streams = [], 0, 0, []
        self.run, self.records = None, []
        self.observations = 0
        self.page_reads = []
        self.cancel_posts = 0

    def route(self, route):
        request = route.request
        path = urlparse(request.url).path

        def reply(value, status=200):
            route.fulfill(status=status, content_type="application/json", body=json.dumps(value, ensure_ascii=False))

        if path.endswith("/health"):
            reply({"semantic_mode": "Mock · browser contract fixture"}); return
        if path.endswith("/sessions"):
            reply({"session_id": "workbench-next"}); return
        if path.endswith("/memories"):
            reply({"session_id": "workbench-next", "records": self.records, "qualifications": [], "known_as_of": STAMP}); return
        if path.endswith("/graph"):
            if self.scenario == "graph_failure":
                reply({"api_protocol": "next-api-v1", "error": {"code": "graph_failed", "stage": "browse", "message": "图读取失败"}}, 503)
            else:
                reply({"graph": {"edges": [{"edge_id": "edge-one"}] if self.records else []}})
            return
        if "/sources/" in path:
            assert "known_as_of=" in request.url
            reply({"source": SOURCE}); return
        if path.endswith("/versions"):
            assert "known_as_of=" in request.url
            reply({"versions": [{"version_id": "version-one", "recorded_at": STAMP}]}); return
        if "/evidence-pages/" in path:
            self.page_reads.append((request.method, path))
            assert path == "/api/rebuild/sessions/workbench-next/evidence-pages/list-snapshot-2"
            page = deepcopy(self.run["result"]["evidence"])
            row = page["records"][0]
            row.update(memory_id="memory-two", current_version_id="version-two", version_ids=["version-two"],
                       source_ids=["source-two"])
            row["content"]["object"] = "Go"
            page["provenance_sources"][0].update(source_id="source-two", text="我也喜欢 Go。")
            page["qualifications"][0].update(version_id="version-two", memory_id="memory-two", source_ids=["source-two"])
            page["page"].update(number=2, next_cursor=None)
            reply(page); return
        if path.endswith("/cancel") and self.scenario == "queue_cancel":
            assert request.method == "POST" and self.run["run_state"] == "queued"
            self.cancel_posts += 1
            decision = event(1, "cancel")
            decision["run_id"] = self.run["run_id"]
            self.run.update(run_state="cancelled", events=[decision])
            reply(self.run); return
        if path.endswith(("/messages", "/queries")):
            key = request.headers.get("idempotency-key")
            assert key, "submission did not send an idempotency key"
            repeated = key in self.posts
            self.posts.append(key)
            if not repeated:
                self.executions += 1
                kind = "query" if path.endswith("/queries") else "write"
                status = self.scenario if self.scenario in ("partial", "needs_clarification") else "completed"
                self.run = run_result(kind, status=status)
                if status in ("partial", "needs_clarification"):
                    self.run["events"].insert(2, event(3, "clarification", proposal_id="proposal-two"))
                    self.run["events"][-1]["sequence"] = 4
                if self.scenario in ("failed_partial", "incomplete_diagnostic"):
                    self.run.update(run_state="failed", result=write_result("incomplete"), error={
                        "code": "comparison_failed", "stage": "comparison", "message": "第二条提案比较失败",
                        "proposal_id": "proposal-two"})
                if self.scenario == "reconnect":
                    self.run.update(run_state="running", result=None, events=[event(1, "source")])
                if self.scenario == "queue_cancel":
                    self.run.update(run_state="queued", result=None, events=[])
                if self.scenario == "query_clarification":
                    answer = self.run["result"]
                    answer.update(status="needs_clarification", answer_mode="clarification",
                                  text="请补充查询所指的日期。", memory_citations=[], version_citations=[], source_citations=[])
                    answer["evidence"].update(status="unknown", records=[], provenance_sources=[],
                                             qualifications=[], path_qualifications=[], gaps=["缺少明确的查询日期"])
                    self.run["events"] = [event(1, "interpret"), event(2, "clarification"), event(3, "run")]
                if self.scenario == "interrupted":
                    self.run.update(run_state="interrupted", result=None, error={"code": "execution_interrupted",
                        "stage": "run", "message": "运行中断，步骤结束信息未记录", "proposal_id": None})
                    self.run["events"] = [event(1, "source"), event(2, "retrieval", "started"), event(3, "run", "failed")]
                self.run["run_id"] = f"run-browser-{self.executions}"
                for item in self.run["events"]:
                    item["run_id"] = self.run["run_id"]
                if kind == "write":
                    self.records = [] if status == "needs_clarification" or self.scenario == "queue_cancel" else [deepcopy(MEMORY)]
            if self.scenario == "lost_receipt" and len(self.posts) == 1:
                route.abort("connectionfailed"); return
            reply(self.run, 202 if self.run["run_state"] == "running" else 200); return
        if path.endswith("/events"):
            # Let the isolated HTTP fixture observe native Last-Event-ID headers.
            route.continue_(); return
        if "/runs/run-browser-" in path and path.rsplit("/", 1)[1].startswith("run-browser-"):
            self.reads += 1
            if self.scenario == "reconnect" and self.reads == 1:
                route.abort("connectionfailed"); return
            reply(self.run); return
        if path.endswith("/diagnostics/architecture"):
            reply({"modules": [{"id": "S", "name": "语义理解", "description": "真实语义调用"}], "connections": []}); return
        if path.endswith("/observations"):
            self.observations += 1
            if self.scenario == "queue_cancel":
                reply({"run_id": self.run["run_id"], "run_state": self.run["run_state"], "spans": [],
                       "export_enabled": False}); return
            incomplete = self.scenario == "incomplete_diagnostic"
            pending = self.scenario == "live_span" and self.observations == 1
            span = {"run_id": self.run["run_id"], "span_id": "span-one", "trace_id": "trace-one", "parent_span_id": None,
                    "name": "S.extract", "status": "incomplete" if incomplete else "running" if pending else "completed",
                    "started_at": STAMP, "ended_at": None if incomplete or pending else STAMP,
                    "duration_ms": None if incomplete or pending else 12, "input_ref": "a" * 64,
                    "output_ref": None if incomplete or pending else "b" * 64, "error": None}
            reply({"run_id": self.run["run_id"], "run_state": "running" if pending else "completed", "spans": [span], "export_enabled": False}); return
        if "/artifacts/" in path:
            reply({"result": "OUTPUT_UPDATED" if path.endswith("b" * 64) else "INPUT_RECORDED"}); return
        raise AssertionError(f"unexpected API request: {request.method} {path}")

    def stream(self, last_event_id):
        self.streams.append(last_event_id)
        if self.scenario == "queue_cancel":
            return ": waiting\n\n" if self.run["run_state"] == "queued" else ""
        if len(self.streams) == 1:
            batch = [event(2, "semantic")]
        else:
            batch = [event(3, "commit", proposal_id="proposal-one"), event(4, "run")]
            run_id = self.run["run_id"]
            self.run = run_result()
            self.run["run_id"] = run_id
            self.run["events"] = [event(1, "source"), event(2, "semantic"), *batch]
        for item in [*batch, *self.run["events"]]:
            item["run_id"] = self.run["run_id"]
        return "retry: 100\n\n" + "".join(f"id: {e['sequence']}\ndata: {json.dumps(e, ensure_ascii=False)}\n\n" for e in batch)


class QuietFiles(SimpleHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        if urlparse(self.path).path.endswith("/events"):
            body = self.server.fixture.stream(self.headers.get("Last-Event-ID")).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(body)
            self.wfile.flush()
            self.close_connection = True
        else:
            super().do_GET()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="New directory for screenshots and the JSON report")
    args = parser.parse_args()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    output = args.output or ROOT / "runs" / f"next-contract-browser-{stamp}-{uuid4().hex[:8]}"
    output.mkdir(parents=True, exist_ok=False)
    print(f"Browser evidence: {output.resolve()}", flush=True)
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(QuietFiles, directory=str(ROOT / "frontend/dist")))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}/?backend=next"
    results, errors, scroll_checks = [], [], []
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel="msedge", headless=True)

            def opened(scenario="normal", viewport=None):
                context = browser.new_context(viewport=viewport or {"width": 1440, "height": 1100}, reduced_motion="reduce")
                api = FixtureAPI(scenario)
                if scenario == "long_scroll":
                    for i in range(30):
                        row = deepcopy(MEMORY)
                        row.update(memory_id=f"memory-{i}", current_version_id=f"version-{i}",
                                   version_ids=[f"version-{i}"])
                        row["content"]["object"] = f"长列表记录第 {i + 1} 条，核对中文内容与来源"
                        api.records.append(row)
                server.fixture = api
                context.route("**/api/rebuild/**", api.route)
                context.add_init_script("""(() => {
                    window.__streamAudit = {urls: [], messages: []};
                    const Native = window.EventSource;
                    window.EventSource = class extends Native {
                        constructor(...args) { super(...args); window.__streamAudit.urls.push(args[0]);
                            this.addEventListener('message', event => window.__streamAudit.messages.push(event.lastEventId)); }
                    };
                })();""")
                page = context.new_page()
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.goto(url)
                expect(page.get_by_role("heading", name="记忆工作台", exact=True)).to_be_visible()
                return context, page, api

            def write(page):
                page.get_by_placeholder("输入一条记忆，例如：我喜欢 Python").fill(SOURCE["text"])
                page.get_by_role("button", name="写入记忆", exact=True).click()

            def done(name):
                results.append(name)
                print(f"PASS {name}", flush=True)

            for width, height in ((1440, 900), (390, 844)):
                context, page, api = opened("long_scroll", viewport={"width": width, "height": height})
                start = page.get_by_role("heading", name="写入", exact=True)
                cards = page.locator("article.memory-card")
                expect(cards).to_have_count(len(api.records))
                end = cards.last.get_by_text(api.records[-1]["content"]["object"], exact=False)
                expect(start).to_be_in_viewport()
                expect(end).not_to_be_in_viewport()
                distance = page.evaluate("document.scrollingElement.scrollHeight")
                page.mouse.move(width // 2, height * 3 // 4)
                page.mouse.wheel(0, distance)
                expect(end).to_be_in_viewport(ratio=0.95)
                page.wait_for_function("document.scrollingElement.scrollHeight - innerHeight - scrollY <= 2")
                bottom = page.evaluate("scrollY")
                assert bottom > height, (width, height, bottom)
                cards.last.locator("summary").focus()
                page.keyboard.press("PageUp")
                page.wait_for_function("bottom => scrollY < bottom - 80", arg=bottom)
                after_page_up = page.evaluate("scrollY")
                page.mouse.wheel(0, -distance)
                page.wait_for_function("scrollY <= 1")
                expect(start).to_be_in_viewport()
                expect(end).not_to_be_in_viewport()
                scroll_checks.append({"viewport": [width, height], "wheel_bottom": bottom,
                                      "page_up": after_page_up, "wheel_top": page.evaluate("scrollY")})
                done(f"wheel_round_trip_and_keyboard_page_up_{width}x{height}")
                context.close()

            context, page, api = opened()
            write(page)
            expect(page.get_by_role("heading", name="写入结果 · 已完成", exact=True)).to_be_visible()
            page.get_by_role("button", name="查询", exact=True).is_enabled()
            page.get_by_placeholder("自然语言提问，例如：我喜欢什么编程语言？").fill("我喜欢什么")
            page.get_by_role("button", name="查询", exact=True).click()
            expect(page.get_by_role("heading", name="回答 · 有证据支持", exact=True)).to_be_visible()
            expect(page.get_by_text("你喜欢 Python。", exact=True)).to_be_visible()
            expect(page.get_by_text("版本引用：version-one", exact=True)).to_be_visible()
            expect(page.get_by_text("信息缺口：第二条关联的时间边界尚不明确", exact=True)).to_be_visible()
            expect(page.locator("summary").filter(has_text="图谱路径")).to_have_count(1)
            assert len(set(api.posts)) == 2
            page.screenshot(path=str(output / "query.png"), full_page=True)
            done("write_query_citations_and_graph_path_events")
            posts_before = len(api.posts)
            page.reload()
            expect(page.get_by_role("heading", name="回答 · 有证据支持", exact=True)).to_be_visible()
            assert len(api.posts) == posts_before
            done("refresh_restores_run_without_post")
            page.get_by_text("时间、版本与来源", exact=True).click()
            page.get_by_role("button", name="source-one", exact=True).click()
            expect(page.get_by_text("已保存的来源原文", exact=True)).to_be_visible()
            page.get_by_role("button", name="查看历史版本", exact=True).click()
            expect(page.get_by_text("记忆历史版本", exact=True)).to_be_visible()
            done("source_and_versions_use_visible_cutoff")
            context.close()

            context, page, api = opened("queue_cancel")
            write(page)
            page.get_by_role("button", name="取消排队", exact=True).click()
            expect(page.get_by_role("heading", name="数据流 · 已取消", exact=True)).to_be_visible()
            expect(page.get_by_role("button", name="取消排队", exact=True)).to_have_count(0)
            expect(page.get_by_role("button", name="写入记忆", exact=True)).to_be_enabled()
            expect(page.locator("summary").filter(has_text="取消排队 · 已完成")).to_have_count(1)
            page.reload()
            expect(page.get_by_role("heading", name="数据流 · 已取消", exact=True)).to_be_visible()
            assert api.cancel_posts == len(api.posts) == 1 and not api.records
            page.screenshot(path=str(output / "queue-cancelled.png"), full_page=True)
            done("queue_cancel_and_reload_show_saved_terminal_receipt")
            context.close()

            context, page, api = opened("query_clarification")
            page.get_by_placeholder("自然语言提问，例如：我喜欢什么编程语言？").fill("当时住在哪里")
            page.get_by_role("button", name="查询", exact=True).click()
            expect(page.get_by_role("heading", name="回答 · 需要补充说明", exact=True)).to_be_visible()
            expect(page.get_by_text("需要补充查询条件，未调用回答模型", exact=True)).to_be_visible()
            expect(page.get_by_text("模型依据证据回答", exact=True)).to_have_count(0)
            expect(page.get_by_text("请补充查询所指的日期。", exact=True)).to_be_visible()
            assert len(api.posts) == 1 and not api.records
            done("query_clarification_does_not_claim_answer_model")
            context.close()

            for scenario, title in [("partial", "部分完成"), ("needs_clarification", "需要补充说明"), ("failed_partial", "未完整执行")]:
                context, page, api = opened(scenario)
                write(page)
                expect(page.get_by_role("heading", name=f"写入结果 · {title}", exact=True)).to_be_visible()
                if scenario != "failed_partial":
                    expect(page.get_by_text("请补充 Go 所属的项目范围", exact=True)).to_be_visible()
                    expect(page.locator("summary").filter(has_text="提案 proposal-two")).to_have_count(1)
                else:
                    expect(page.get_by_text("尚未提交的提案：proposal-two", exact=True)).to_be_visible()
                    expect(page.get_by_role("list", name="逐项写入进度")).to_have_count(0)
                    cards = page.get_by_role("heading", name="当前记忆", exact=True).locator("..")
                    expect(cards.locator("article.memory-card > strong")).to_have_text("我 · likes · Python")
                done(scenario)
                context.close()

            context, page, api = opened()
            api.run = run_result(state="failed", status="partial")
            api.run.update(run_id="run-browser-progress", error={"stage": "commit", "code": "commit_failed",
                "proposal_id": "proposal-two", "message": "第二项引用不匹配"})
            api.run["events"] = [event(1, "source"), event(2, "commit", proposal_id="proposal-one"),
                                 event(3, "commit", "failed", "proposal-two"), event(4, "run", "failed")]
            for saved_event in api.run["events"]:
                saved_event["run_id"] = api.run["run_id"]
                if saved_event["status"] == "failed":
                    saved_event.update(error=api.run["error"], artifact_ids=[])
            api.run["result"].update(write_protocol="next-write-v4", deferred=[],
                pending_proposal_ids=["proposal-two", "proposal-three"],
                proposal_progress=[{"proposal_id": pid, "status": state} for pid, state in (
                    ("proposal-one", "committed"), ("proposal-two", "failed"), ("proposal-three", "pending"))])
            page.goto(url + "&run=run-browser-progress")
            progress = page.get_by_role("list", name="逐项写入进度")
            expect(progress.get_by_role("listitem")).to_have_text([
                "proposal-one · 已提交", "proposal-two · 执行失败", "proposal-three · 待处理"])
            assert not api.posts
            progress.screenshot(path=str(output / "write-progress.png"))
            done("v4_recorded_proposal_progress")
            context.close()

            context, page, api = opened()
            api.run = run_result("query")
            api.run.update(run_id="run-browser-paged")
            api.run["result"].update(status="partial", text="第一页记录了 Python。")
            api.run["result"]["evidence"].update(evidence_protocol="next-evidence-v7", read_protocol="next-read-view-v4",
                status="partial", gaps=["answer_budget_partial"], path_qualifications=[],
                page={"snapshot_id": "list-snapshot", "number": 1, "total_pages": 2, "eligible_facts": 2,
                      "omitted_versions": [], "next_cursor": "list-snapshot-2"})
            page.goto(url + "&run=run-browser-paged")
            expect(page.get_by_text("证据第 1 / 2 页 · 符合资格的事实共 2 条")).to_be_visible()
            page.get_by_role("button", name="查看下一页证据").click()
            second = page.get_by_role("region", name="第 2 页证据", exact=True)
            expect(second.get_by_text("我 · likes · Go")).to_be_visible()
            second.get_by_text("本页来源与完整证据", exact=True).click()
            expect(second.get_by_text("source-two · 我也喜欢 Go。", exact=True)).to_be_visible()
            expect(page.get_by_role("button", name="查看下一页证据")).to_have_count(0)
            assert api.page_reads == [("GET", "/api/rebuild/sessions/workbench-next/evidence-pages/list-snapshot-2")]
            assert not api.posts
            second.screenshot(path=str(output / "evidence-page-two.png"))
            done("v7_next_page_reads_saved_session_evidence")
            context.close()

            context, page, api = opened("lost_receipt")
            write(page)
            expect(page.get_by_role("button", name="恢复本次提交", exact=True)).to_be_enabled()
            page.reload()
            page.get_by_role("button", name="恢复本次提交", exact=True).click()
            expect(page.get_by_role("heading", name="写入结果 · 已完成", exact=True)).to_be_visible()
            assert len(api.posts) == 2 and api.posts[0] == api.posts[1] and api.executions == 1
            done("lost_receipt_refresh_reuses_request_key")
            context.close()

            context, page, api = opened("reconnect")
            write(page)
            expect(page.get_by_role("heading", name="写入结果 · 已完成", exact=True)).to_be_visible(timeout=15000)
            assert len(api.posts) == 1 and api.executions == 1 and api.reads >= 3
            assert len(api.streams) >= 2 and api.streams[1] == "2", (api.streams, page.evaluate("window.__streamAudit"))
            expect(page.locator("summary").filter(has_text="语义提案")).to_have_count(1)
            done("http_and_sse_reconnect_read_original_run")
            context.close()

            context, page, api = opened("graph_failure")
            write(page)
            expect(page.get_by_role("heading", name="写入结果 · 已完成", exact=True)).to_be_visible()
            expect(page.get_by_text("视图刷新未完成：", exact=False)).to_be_visible()
            done("graph_read_failure_does_not_change_write_result")
            context.close()

            context, page, api = opened("live_span")
            write(page)
            page.locator(".diagnostic-call").filter(has_text="S.extract").click()
            expect(page.locator(".diagnostic-detail pre").filter(has_text="OUTPUT_UPDATED")).to_be_visible(timeout=6000)
            done("selected_span_receives_latest_output")
            context.close()

            context, page, api = opened("incomplete_diagnostic")
            write(page)
            node = page.locator(".diagnostic-map .react-flow__node")
            expect(node).to_contain_text("结束信息未记录")
            expect(node).not_to_contain_text("执行完成")
            page.locator(".run-diagnostics").screenshot(path=str(output / "incomplete-diagnostic.png"))
            done("incomplete_span_is_not_completed")
            context.close()

            context, page, api = opened("interrupted")
            write(page)
            expect(page.get_by_role("heading", name="数据流 · 执行中断", exact=True)).to_be_visible()
            expect(page.locator("summary").filter(has_text="候选检索 · 已开始")).to_have_count(1)
            expect(page.locator("summary").filter(has_text="候选检索 · 执行失败")).to_have_count(0)
            expect(page.locator("summary").filter(has_text="候选检索 · 进行中")).to_have_count(0)
            done("interrupted_open_step_keeps_recorded_started_status")
            context.close()

            context, page, api = opened()
            api.run = run_result()
            api.run.update(run_id="run-browser-archive", run_protocol="next-runs-v1",
                           result={"text": "LEGACY_PAYLOAD", "citations": ["old-reference"]})
            page.goto(url + "&run=run-browser-archive")
            expect(page.get_by_role("heading", name="旧协议运行 · 只读归档", exact=True)).to_be_visible()
            page.get_by_text("原始运行记录", exact=True).click()
            expect(page.locator("pre").filter(has_text="LEGACY_PAYLOAD")).to_be_visible()
            assert not api.posts
            done("legacy_run_stays_read_only_and_untranslated")
            context.close()
            browser.close()
        assert not errors, errors
    finally:
        server.shutdown()
        server.server_close()
        (output / "result.json").write_text(json.dumps({"checks": results, "page_errors": errors, "scroll": scroll_checks,
            "model_calls": 0, "user_services_changed": False}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Passed {len(results)} browser scenarios; models called: 0")


if __name__ == "__main__":
    main()
