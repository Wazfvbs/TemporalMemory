"""Loopback-only HTTP GET service for the review workspace, with no write API."""

from __future__ import annotations

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
import webbrowser

from temporal_memory.review.data import ReviewRepository


def handler_for(repository):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def send(self, status, content, mime="application/json; charset=utf-8"):
            body = content.encode("utf-8") if isinstance(content, str) else content
            self.send_response(status)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'")
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            self.send(405, '{"error":"审查服务仅支持读取；笔记在浏览器本地保存和导出。"}')

        def do_GET(self):
            port = self.server.server_address[1]
            hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
            if self.headers.get("Host") not in hosts or (self.headers.get("Origin") and self.headers["Origin"] not in {"http://" + h for h in hosts}):
                self.send(403, '{"error":"仅允许本机审查页面访问。"}')
                return
            url = urlsplit(self.path)
            static = {"/": ("index.html", "text/html; charset=utf-8"), "/review.css": ("review.css", "text/css; charset=utf-8"),
                      "/review.js": ("review.js", "text/javascript; charset=utf-8"),
                      "/approval.js": ("approval.js", "text/javascript; charset=utf-8")}
            if url.path in static:
                name, mime = static[url.path]
                self.send(200, files("temporal_memory.review").joinpath("assets", name).read_bytes(), mime)
                return
            params = parse_qs(url.query, keep_blank_values=True)
            def value(key, default=None):
                values = params.get(key, [default])
                if len(values) != 1:
                    raise ValueError("ambiguous query parameter")
                return values[0]
            try:
                if url.path == "/api/manifest":
                    payload = repository.manifest()
                elif url.path == "/api/approval":
                    payload = repository.approval()
                elif url.path == "/api/overview":
                    payload = repository.overview(value("run", ""))
                elif url.path == "/api/scenario":
                    payload = repository.scenario(value("run", ""), value("id", ""))
                elif url.path == "/api/queries":
                    payload = repository.queries(value("run", ""), full=value("scope") == "dev")
                elif url.path == "/api/calls":
                    payload = repository.calls(value("run", ""))
                else:
                    self.send(404, '{"error":"没有此审查资源。"}')
                    return
                self.send(200, json.dumps(payload, ensure_ascii=False, allow_nan=False))
            except (ValueError, KeyError, FileNotFoundError):
                self.send(400, '{"error":"记录缺失、来源不匹配或审查参数无效。请检查本地运行产物。"}')
            except (OSError, TypeError):
                self.send(500, '{"error":"无法读取本地审查记录。"}')
    return Handler


def make_server(root, port=8765):
    return ThreadingHTTPServer(("127.0.0.1", port), handler_for(ReviewRepository(root)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--open", action="store_true", help="Open the local review page in your browser")
    args = parser.parse_args()
    with make_server(args.root, args.port) as server:
        url = f"http://127.0.0.1:{server.server_address[1]}/"
        print(f"TemporalMemory review: {url} (read-only, dev artifacts, no model calls)", flush=True)
        if args.open:
            webbrowser.open_new_tab(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
