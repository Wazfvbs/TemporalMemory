"""Browser -> real local HTTP -> Mock application -> fresh SQLite acceptance.

Uses built frontend assets and the project Python environment for the backend.
No API interception, .env loading, model service or user-service restart.
"""
import argparse
import json
import os
from pathlib import Path
import socket
import subprocess
import time
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlparse
from urllib.request import build_opener, ProxyHandler

from playwright.sync_api import expect, sync_playwright


ROOT = Path(__file__).resolve().parents[1]
SERVER = """
import sys, threading
import uvicorn
from temporal_memory_next.api import create_app
server = uvicorn.Server(uvicorn.Config(create_app(sys.argv[1], observe=False),
    host='127.0.0.1', port=int(sys.argv[2]), log_level='warning'))
def stop_on_eof():
    sys.stdin.buffer.read()
    server.should_exit = True
threading.Thread(target=stop_on_eof, daemon=True).start()
server.run()
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="New directory for the SQLite database, screenshots and results.")
    args = parser.parse_args()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    output = (args.output or ROOT / "runs" / f"next-mock-browser-{stamp}").resolve()
    output.mkdir(parents=True, exist_ok=False)
    print(f"Browser evidence: {output}", flush=True)
    case_dir = output / "backend"
    case_dir.mkdir()
    database = case_dir / "memory.sqlite3"
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    opener = build_opener(ProxyHandler({}))

    def read_json(path):
        with opener.open(base + path, timeout=2) as response:
            return json.load(response)

    env = {key: value for key, value in os.environ.items() if not key.startswith("TM_")}
    env.update(PYTHONPATH=str(ROOT / "src"), PYTHONUTF8="1", TM_OBSERVE="0")
    errors, posts, checks = [], [], []
    log = (case_dir / "server.log").open("w", encoding="utf-8")
    process = subprocess.Popen([str(ROOT / ".venv/Scripts/python.exe"), "-X", "utf8", "-c", SERVER,
                                str(database), str(port)], cwd=ROOT, env=env,
                               stdin=subprocess.PIPE, stdout=log, stderr=subprocess.STDOUT,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    outcome = {"database": str(database), "port": port, "checks": checks,
               "page_errors": errors, "model_mode": "MockSemanticAdapter", "paid_model_calls": 0,
               "api_interception": False, "user_services_changed": False}
    try:
        deadline = time.monotonic() + 15
        while True:
            if process.poll() is not None:
                raise RuntimeError(f"Isolated backend exited: {(case_dir / 'server.log').read_text(encoding='utf-8')}")
            try:
                health = read_json("/api/rebuild/health")
                assert health["semantic_mode"] == "mock"
                assert Path(health["database"]).resolve() == database.resolve()
                break
            except OSError:
                if time.monotonic() > deadline:
                    raise TimeoutError("Isolated Mock backend did not start")
                time.sleep(.1)
        checks.append("isolated_project_backend_mock_health_and_database")
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel="msedge", headless=True)
            page = browser.new_page(viewport={"width": 1440, "height": 1100}, reduced_motion="reduce")
            page.on("pageerror", lambda error: errors.append(str(error)))

            def track(request):
                if request.method == "POST" and urlparse(request.url).path.endswith(("/messages", "/queries")):
                    posts.append({"url": request.url, "request_key": request.headers.get("idempotency-key")})

            page.on("request", track)
            page.goto(base + "/?backend=next")
            page.get_by_placeholder("输入一条记忆，例如：我喜欢 Python").fill("我喜欢 Python、Go、Rust")
            page.get_by_role("button", name="写入记忆", exact=True).click()
            expect(page.get_by_role("heading", name="写入结果 · 已完成", exact=True)).to_be_visible(timeout=15000)
            write_id = parse_qs(urlparse(page.url).query)["run"][0]
            written = read_json(f"/api/rebuild/runs/{write_id}")
            assert written["run_protocol"] == "next-runs-v2" and written["result"]["status"] == "completed"
            assert len(written["result"]["commits"]) == 3
            (case_dir / "write.json").write_text(json.dumps(written, ensure_ascii=False, indent=2), encoding="utf-8")
            checks.append("browser_write_three_languages_via_real_http")

            page.get_by_placeholder("自然语言提问，例如：我喜欢什么编程语言？").fill("我喜欢什么编程语言")
            page.get_by_role("button", name="查询", exact=True).click()
            expect(page.get_by_role("heading", name="回答 · 有证据支持", exact=True)).to_be_visible(timeout=15000)
            query_id = parse_qs(urlparse(page.url).query)["run"][0]
            answer = read_json(f"/api/rebuild/runs/{query_id}")
            assert answer["result"]["evidence"]["evidence_protocol"] == "next-evidence-v7"
            for language in ("Python", "Go", "Rust"):
                assert language in answer["result"]["text"]
            assert len(answer["result"]["version_citations"]) == 3
            assert len(answer["result"]["memory_citations"]) == 3
            expect(page.get_by_text("next-evidence-v7 · 来源引用指向所引版本的直接支持来源。", exact=True)).to_be_visible()
            (case_dir / "query.json").write_text(json.dumps(answer, ensure_ascii=False, indent=2), encoding="utf-8")
            checks.append("browser_query_three_values_and_version_source_citations")

            current = page.get_by_role("heading", name="当前记忆", exact=True).locator("..")
            expect(current.locator("article.memory-card")).to_have_count(3)
            python_card = current.locator("article.memory-card").filter(has=page.locator("strong").filter(has_text="Python"))
            python_card.get_by_text("时间、版本与来源", exact=True).click()
            direct = python_card.get_by_role("group", name="当前版本的直接支持")
            expect(direct.locator("q")).to_have_text("Python")
            expect(python_card.get_by_text("累计修订来源", exact=True)).to_be_visible()
            source_id = written["result"]["source"]["source_id"]
            direct.get_by_role("button", name=f"查看直接来源 {source_id}", exact=True).click()
            expect(page.get_by_text("已保存的来源原文", exact=True)).to_be_visible()
            expect(python_card.get_by_role("button", name=source_id, exact=True)).to_be_visible()
            python_card.get_by_role("button", name="查看历史版本", exact=True).click()
            expect(page.get_by_text("记忆历史版本", exact=True)).to_be_visible()
            checks.append("real_source_and_revision_routes_from_memory_detail")

            count = len(posts)
            page.reload()
            expect(page.get_by_role("heading", name="回答 · 有证据支持", exact=True)).to_be_visible(timeout=10000)
            assert len(posts) == count
            page.screenshot(path=str(output / "next-mock-e2e.png"), full_page=True)
            page.get_by_role("heading", name="回答 · 有证据支持", exact=True).locator("..").screenshot(
                path=str(output / "next-mock-answer.png"))
            checks.append("refresh_recovers_actual_persisted_query_without_post")

            page.get_by_placeholder("自然语言提问，例如：我喜欢什么编程语言？").fill("当时喜欢什么编程语言")
            page.get_by_role("button", name="查询", exact=True).click()
            expect(page.get_by_role("heading", name="回答 · 需要补充说明", exact=True)).to_be_visible(timeout=10000)
            expect(page.get_by_text("需要补充查询条件，未调用回答模型", exact=True)).to_be_visible()
            clarification_id = parse_qs(urlparse(page.url).query)["run"][0]
            clarification = read_json(f"/api/rebuild/runs/{clarification_id}")
            assert clarification["result"]["answer_mode"] == "clarification"
            assert not any(event["stage"] == "answer" and event["status"] == "started" for event in clarification["events"])
            (case_dir / "clarification.json").write_text(json.dumps(clarification, ensure_ascii=False, indent=2), encoding="utf-8")
            checks.append("real_query_clarification_skips_answer_model")
            assert len(posts) == 3 and len({item["request_key"] for item in posts}) == 3
            assert all(item["request_key"] for item in posts)
            assert not errors, errors
            browser.close()
        outcome["status"] = "passed"
    except Exception as exc:
        outcome.update(status="failed", error_type=type(exc).__name__, failure=str(exc))
        raise
    finally:
        if process.stdin:
            process.stdin.close()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], capture_output=True, check=False)
            else:
                process.kill()
            process.wait(timeout=10)
        log.close()
        outcome.update(backend_exit_code=process.returncode, posts=posts, isolated_backend_stopped=True)
        (output / "mock-e2e-result.json").write_text(json.dumps(outcome, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"PASS actual Mock HTTP/browser/SQLite E2E: {len(checks)} checks; paid model calls 0")


if __name__ == "__main__":
    main()
