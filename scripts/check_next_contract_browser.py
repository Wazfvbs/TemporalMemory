"""Isolated UI contract checks: static assets + routed fixtures, no backend/model calls.

Run after frontend build with a Python environment containing playwright.
Uses the installed Edge browser; it never starts or stops the user's services.
"""
from copy import deepcopy
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import threading
from urllib.parse import urlparse

from playwright.sync_api import expect, sync_playwright


ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "runs/contract-alignment-20261123/browser"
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
                    self.records = [] if status == "needs_clarification" else [deepcopy(MEMORY)]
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
    OUTPUT.mkdir(parents=True, exist_ok=True)
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(QuietFiles, directory=str(ROOT / "frontend/dist")))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}/?backend=next"
    results, errors = [], []
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel="msedge", headless=True)

            def opened(scenario="normal"):
                context = browser.new_context(viewport={"width": 1440, "height": 1100}, reduced_motion="reduce")
                api = FixtureAPI(scenario)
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
            page.screenshot(path=str(OUTPUT / "query.png"), full_page=True)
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
                    expect(page.get_by_text("尚未执行的提案：proposal-two", exact=True)).to_be_visible()
                    cards = page.get_by_role("heading", name="当前记忆", exact=True).locator("..")
                    expect(cards.locator("article.memory-card > strong")).to_have_text("我 · likes · Python")
                done(scenario)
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
            page.locator(".run-diagnostics").screenshot(path=str(OUTPUT / "incomplete-diagnostic.png"))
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
        (OUTPUT / "result.json").write_text(json.dumps({"checks": results, "page_errors": errors,
            "model_calls": 0, "user_services_changed": False}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Passed {len(results)} browser scenarios; models called: 0")


if __name__ == "__main__":
    main()
